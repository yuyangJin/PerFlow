"""Export measured partitions and one coherent frozen-model schedule on Slurm.

The numerical backends are imported from their frozen application versions.
Only the solver's already-computed schedule is captured; no target durations
are supplied to prediction. Measured partitions are explicitly reconstructed
on a cumulative observer-excluded axis because event timestamps were not saved.
"""
import argparse
import collections
import gzip
import hashlib
import json
import os
from pathlib import Path
import pickle
import random
import statistics
import sys
import time


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024), b''):
            h.update(block)
    return h.hexdigest()


def read(path):
    return json.loads(path.read_text())


class ScheduleCapture:
    def __init__(self, ranks):
        self.ranks = ranks
        self.labels = []
        self.label_ids = {}
        self.records = {r:[] for r in ranks}
        self.transfers = {r:[] for r in ranks}
        self.links = []
        self.previous = []
        self.last_by_rank = {}
        self.end_times = {}
        self.event_offsets = collections.Counter()
        self.phase_offsets = collections.Counter()
        self.signatures = {r:[] for r in ranks}
        self.node_rows = {}
        self.blocks = 0

    def label(self, e, compute=False):
        function = e['function']
        key = ('compute:' + str(e['site']) + ':' + function) if compute else 'MPI_' + function
        if key not in self.label_ids:
            self.label_ids[key] = len(self.labels)
            name = ('计算尾段' if function == 'TAIL' else '计算 → MPI_' + function) if compute else 'MPI_' + function
            self.labels.append(dict(key=key, name=name, category='compute' if compute else 'mpi'))
        return self.label_ids[key]

    @staticmethod
    def signature(e):
        return (e['function'], e['site'], e['bytes'], e['peer'], e['tag'], e['root'], len(e['completed']))

    def add(self, graph, solution, events):
        base = len(self.previous)
        work = collections.defaultdict(list)
        for i,n in enumerate(graph.nodes):
            if n['kind'] == 'compute':
                work[n['rank']].append(i)
        event_for_node = {}
        iteration_for_node = {}
        offset_for_rank = {}
        for rank,row in enumerate(events):
            if len(work[rank]) != len(row):
                raise ValueError('Compute nodes do not match original model events')
            offset_for_rank[rank] = self.event_offsets[rank]
            phase = self.phase_offsets[rank]
            for i,e in zip(work[rank],row):
                event_for_node[i] = e
                iteration_for_node[i] = phase
                if e['function'] in ('Bcast','Allreduce') and (len(events) == 8 or e['function'] == 'Allreduce'):
                    # This is a template block marker, not a claimed source
                    # function boundary. Allreduce counts are not LULESH steps
                    # for arbitrary applications; only these frozen cases.
                    if e['function'] == ('Bcast' if len(events) == 8 else 'Allreduce'):
                        phase += 1
            self.phase_offsets[rank] = phase
            if rank in self.ranks:
                self.signatures[rank].extend(self.signature(e) for e in row)
            self.event_offsets[rank] += len(row)
        local_index = {node:i for rank,nodes in work.items() for i,node in enumerate(nodes)}
        api_work = {}
        for i,n in enumerate(graph.nodes):
            deps = n['deps']
            predecessor = max(deps,key=lambda j:solution['finish'][j]) if deps else None
            if n['kind'] == 'previous_step':
                previous = self.last_by_rank.get(n['rank'],-1)
            else:
                previous = base+predecessor if predecessor is not None else -1
            self.previous.append(previous)
            if n['rank'] is not None and n['kind'] not in ('compute','previous_step','rank_start_offset'):
                candidates = [j for j in deps if graph.nodes[j]['kind']=='compute' and graph.nodes[j]['rank']==n['rank']]
                if candidates:
                    api_work[i] = candidates[0]
            if n['kind'] == 'compute' or i in api_work:
                rank = n['rank']
                wi = i if n['kind']=='compute' else api_work[i]
                e = event_for_node[wi]
                self.last_by_rank[rank] = base+i
                self.end_times[rank] = solution['finish'][i]
                if rank not in self.ranks:
                    continue
                event = offset_for_rank[rank] + local_index[wi]
                compute = n['kind']=='compute'
                begin = solution['start'][i] if compute else solution['finish'][wi]
                end = solution['finish'][i]
                wait = 0.0 if compute else max(0.,solution['start'][i]-begin)
                label = self.label(e,compute)
                # [begin,end,label,event,site,block,bytes,peer,wait,node,critical]
                record = [begin,end,label,event,str(e['site']),iteration_for_node[wi],e['bytes'],e['peer'],wait,base+i,False]
                self.records[rank].append(record)
                self.node_rows[base+i] = record
        successors = collections.defaultdict(list)
        for i,n in enumerate(graph.nodes):
            for dep in n['deps']:
                successors[dep].append(i)
        for i,n in enumerate(graph.nodes):
            if n['kind'] != 'message_transfer' or n['cost'] <= 0:
                continue
            send = next((j for j in n['deps'] if graph.nodes[j]['kind'] in ('Isend','Send')), None)
            recv = next((j for j in n['deps'] if graph.nodes[j]['kind'] in ('Irecv','Recv')), None)
            if recv is None:
                continue
            receiver = graph.nodes[recv]['rank']
            if receiver not in self.ranks:
                continue
            e = event_for_node[api_work[recv]]
            if 'transfer' not in self.label_ids:
                self.label_ids['transfer'] = len(self.labels)
                self.labels.append(dict(key='transfer',name='模型消息传输',category='transfer'))
            record = [solution['start'][i],solution['finish'][i],self.label_ids['transfer'],
                      offset_for_rank[receiver]+local_index[api_work[recv]],str(e['site']),
                      iteration_for_node[api_work[recv]],e['bytes'],graph.nodes[send]['rank'] if send is not None else -1,
                      0.,base+i,False]
            self.transfers[receiver].append(record)
            self.node_rows[base+i] = record
            if send is not None and base+send in self.node_rows:
                self.links.append([base+send,base+i,'发送发布 → 传输'])
            for request in successors[i]:
                if graph.nodes[request]['kind'] != 'request_completion':
                    continue
                for wait in successors[request]:
                    if base+wait in self.node_rows and graph.nodes[wait]['kind'] in ('Wait','Waitall','Waitany'):
                        self.links.append([base+i,base+wait,'消息完成 → Wait 返回'])
        self.blocks += 1

    def finish(self):
        rank = max(self.end_times,key=self.end_times.get)
        cursor = self.last_by_rank[rank]
        seen = set()
        while cursor >= 0:
            if cursor in seen:
                raise ValueError('Captured critical-path cycle')
            seen.add(cursor)
            if cursor in self.node_rows:
                self.node_rows[cursor][10] = True
            cursor = self.previous[cursor]
        for records in list(self.records.values()) + list(self.transfers.values()):
            records.sort(key=lambda r:(r[0],r[1]))
        return dict(tracks=[dict(rank=r,records=self.records[r]) for r in self.ranks],
            transfers=[dict(rank=r,records=self.transfers[r]) for r in self.ranks],links=self.links,
            critical_rank=rank,program_s=self.end_times[rank],graph_nodes=len(self.previous),blocks=self.blocks)
