"""MPI request/message dependencies and a longest-path evaluator.

Waiting has no fitted duration. API completion is gated by the predecessors
that produce its inputs. Costs are supplied separately from the topology, so
observed timestamps need not be used as prediction weights.
"""
import collections
import heapq
import math


class DependencyGraph:
    def __init__(self):
        self.nodes = []

    def node(self, kind, cost=0.0, dependencies=(), rank=None):
        if not math.isfinite(cost) or cost < 0:
            raise ValueError('Node cost must be finite and nonnegative')
        self.nodes.append(dict(kind=kind, cost=cost, deps=set(dependencies), rank=rank))
        return len(self.nodes)-1

    def evaluate(self):
        successors=[[] for _ in self.nodes]
        degrees=[]
        for node, data in enumerate(self.nodes):
            degrees.append(len(data['deps']))
            for before in data['deps']:
                if before < 0 or before >= len(self.nodes):
                    raise ValueError('Missing dependency node')
                successors[before].append(node)
        ready=collections.deque(i for i,d in enumerate(degrees) if not d)
        starts=[0.0]*len(self.nodes); finishes=[0.0]*len(self.nodes)
        predecessors=[None]*len(self.nodes); visited=0
        while ready:
            node=ready.popleft(); data=self.nodes[node]
            if data['deps']:
                predecessor=max(data['deps'],key=lambda p:finishes[p])
                predecessors[node]=predecessor; starts[node]=finishes[predecessor]
            finishes[node]=starts[node]+data['cost']; visited+=1
            for after in successors[node]:
                degrees[after]-=1
                if degrees[after]==0: ready.append(after)
        if visited != len(self.nodes):
            raise ValueError('Dependency cycle: invalid trace or transport assumptions')
        end=max(range(len(self.nodes)),key=lambda n:finishes[n]) if self.nodes else None
        path=[]; cursor=end
        while cursor is not None:
            path.append(cursor); cursor=predecessors[cursor]
        return dict(start=starts,finish=finishes,critical_path=path[::-1],
                    program_s=finishes[end] if end is not None else 0.0)

    def evaluate_mpi_progress(self, calls, gated_transfers):
        """Gate calibrated transfers on an actual receiver MPI opportunity.

        An MPI call can progress other outstanding requests while blocked.
        An earlier, already returned call cannot progress data produced later.
        The event scheduler selects the opportunity from predicted readiness,
        records its entry as a causal edge, then returns an ordinary DAG.
        Transfer service may continue after that opportunity; this is a
        handshake model, not a simulation of MPI implementation instructions.
        """
        if not gated_transfers:
            return self.evaluate()
        entries={};exits={}
        for rank,work,api,event in calls:
            ids=event.get('completed_requests',[])
            if event['function'] in ('MPI_Wait','MPI_Waitall','MPI_Waitany') and not ids:
                continue  # A wait on no active request need not poll MPI.
            entries[work]=(rank,api);exits[api]=(rank,work)
        successors=[[] for _ in self.nodes];degrees=[]
        for node,data in enumerate(self.nodes):
            degrees.append(len(data['deps']))
            for before in data['deps']:
                if before<0 or before>=len(self.nodes):raise ValueError('Missing dependency node')
                successors[before].append(node)
        starts=[0.0]*len(self.nodes);finishes=[0.0]*len(self.nodes)
        predecessors=[None]*len(self.nodes);active={};pending=collections.defaultdict(set)
        ready=[];visited=0

        def schedule(node):
            data=self.nodes[node]
            if node in gated_transfers:
                rank=gated_transfers[node]
                if rank not in active:
                    pending[rank].add(node);return
                # The entry has already happened. This edge cannot introduce
                # a dependency on this transfer's own completion.
                data['deps'].add(active[rank])
            if data['deps']:
                before=max(data['deps'],key=lambda n:finishes[n])
                starts[node]=finishes[before];predecessors[node]=before
            finishes[node]=starts[node]+data['cost']
            heapq.heappush(ready,(finishes[node],node))

        for node,degree in enumerate(degrees):
            if degree==0:schedule(node)
        while ready:
            _,node=heapq.heappop(ready);visited+=1
            if node in exits:
                rank,work=exits[node]
                if active.get(rank)==work:del active[rank]
            if node in entries:
                rank,_=entries[node]
                if rank in active:raise ValueError('Overlapping MPI calls on one rank')
                active[rank]=node
                for transfer in sorted(pending.pop(rank,())):schedule(transfer)
            for after in successors[node]:
                degrees[after]-=1
                if degrees[after]==0:schedule(after)
        if visited!=len(self.nodes):
            raise ValueError('MPI progress deadlock or dependency cycle')
        end=max(range(len(self.nodes)),key=lambda n:finishes[n]) if self.nodes else None
        path=[];cursor=end
        while cursor is not None:
            path.append(cursor);cursor=predecessors[cursor]
        return dict(start=starts,finish=finishes,critical_path=path[::-1],
                    program_s=finishes[end] if end is not None else 0.0)


def build_mpi_graph(events_by_rank, compute_cost, local_api_cost, transfer_cost,
                    collective_cost, eager_bytes=0, diagnostics=False,receiver_progress=None):
    """Build a WORLD-communicator graph from nonblocking request lifetimes.

    Each event supplies function, event, peer, tag, bytes, request_id and
    completed_requests. Blocking point-to-point calls, wildcard receives and
    non-WORLD communicators are deliberately rejected by the trace contract.
    Current collective completion is an all-arrivals gate (also for Reduce);
    non-root early returns are not represented by this initial implementation.
    """
    graph=DependencyGraph()
    sends=collections.defaultdict(list); receives=collections.defaultdict(list)
    requests={}; waiting=[]; collectives=collections.defaultdict(list)
    calls=[]; rank_ends=[]; compute_nodes=[]; components={}
    supported={'MPI_Isend','MPI_Irecv','MPI_Wait','MPI_Waitall','MPI_Waitany',
               'MPI_Allreduce','MPI_Reduce','MPI_Barrier','COMPUTE_TAIL'}
    ranks=len(events_by_rank)
    for rank,events in enumerate(events_by_rank):
        previous=None; collective_index=0; rank_compute=[]
        for event in events:
            function=event['function']
            if function not in supported:
                raise ValueError('Unsupported dependency operation: '+function)
            work=graph.node('compute',compute_cost(rank,event),() if previous is None else (previous,),rank)
            phase=event.get('phase',function)
            component=components.setdefault(phase,dict(compute_s=[0.0]*ranks,communication_s=[0.0]*ranks))
            component['compute_s'][rank]+=graph.nodes[work]['cost']
            if diagnostics: graph.nodes[work].update(event=event.get('event'),phase=phase)
            rank_compute.append(work)
            if function=='COMPUTE_TAIL':
                previous=work; continue
            api=graph.node(function,local_api_cost(rank,event),(work,),rank)
            calls.append((rank,work,api,event))
            if function in ('MPI_Isend','MPI_Irecv'):
                peer=int(event['peer']); request=int(event.get('request_id',0))
                if peer>=0:
                    if peer>=ranks: raise ValueError('Peer outside WORLD')
                    if not request:
                        raise ValueError('Immediate null request needs an explicit completion event')
                    key=(rank,peer,int(event['tag'])) if function=='MPI_Isend' else (peer,rank,int(event['tag']))
                    stream=sends if function=='MPI_Isend' else receives
                    stream[key].append((rank,event,work,api))
                    if request:
                        identity=(rank,request)
                        if identity in requests: raise ValueError('Duplicate request identity')
                        requests[identity]=graph.node('request_completion')
            elif function in ('MPI_Wait','MPI_Waitall','MPI_Waitany'):
                completed=event.get('completed_requests',[])
                if isinstance(completed,str): completed=[int(i) for i in completed.split(';') if i]
                waiting.append((rank,api,completed))
            else:
                collectives[collective_index].append((rank,event,work,api))
                collective_index+=1
            previous=api
        if previous is None: raise ValueError('Empty rank trace')
        compute_nodes.append(rank_compute); rank_ends.append(previous)
    if sends.keys()!=receives.keys(): raise ValueError('Unmatched message streams')
    messages=0;gated_transfers={}
    for key,outgoing in sends.items():
        incoming=receives[key]
        if len(outgoing)!=len(incoming): raise ValueError('Unmatched message count')
        for send,recv in zip(outgoing,incoming):
            sr,se,sw,sa=send; rr,re,rw,ra=recv
            if int(se['bytes'])!=int(re['bytes']): raise ValueError('Message size mismatch')
            # Rendezvous transfer needs both send data and a posted receive.
            transfer=graph.node('message_transfer',transfer_cost(se,re,ranks),(sa,ra))
            if receiver_progress is not None and receiver_progress(se,re,ranks):
                gated_transfers[transfer]=rr
            for rank,event,is_send in ((sr,se,True),(rr,re,False)):
                request=int(event.get('request_id',0))
                if request:
                    completion=requests[(rank,request)]
                    eager=is_send and int(se['bytes'])<=eager_bytes
                    graph.nodes[completion]['deps'].add(sa if eager else transfer)
            messages+=1
    completed_ids=set()
    for rank,api,ids in waiting:
        for identity in ids:
            key=(rank,int(identity))
            if key not in requests or key in completed_ids:
                raise ValueError('Unmatched or repeated request completion')
            graph.nodes[api]['deps'].add(requests[key]); completed_ids.add(key)
    if completed_ids!=requests.keys(): raise ValueError('Outstanding requests at trace end')
    for group in collectives.values():
        if len(group)!=ranks or len({e['function'] for _,e,_,_ in group})!=1:
            raise ValueError('Collective order/count mismatch')
        if len({int(e['bytes']) for _,e,_,_ in group})!=1:
            raise ValueError('Collective payload mismatch')
        operation=graph.node('collective_transfer',collective_cost(group[0][1],ranks),[work for _,_,work,_ in group])
        for _,_,_,api in group: graph.nodes[api]['deps'].add(operation)
    solution=graph.evaluate_mpi_progress(calls,gated_transfers) if receiver_progress is not None else graph.evaluate()
    compute=[sum(graph.nodes[n]['cost'] for n in nodes) for nodes in compute_nodes]
    communication=[0.0]*ranks; blocked=[0.0]*ranks
    waiting=[]
    for rank,work,api,event in calls:
        duration=solution['finish'][api]-solution['finish'][work]
        delay=solution['start'][api]-solution['finish'][work]
        communication[rank]+=duration
        blocked[rank]+=delay
        components[event.get('phase',event['function'])]['communication_s'][rank]+=duration
        if diagnostics and delay>0:
            cursor=max(graph.nodes[api]['deps'],key=lambda n:solution['finish'][n]); chain=[]
            while True:
                data=graph.nodes[cursor]; chain.append(cursor)
                if data['kind']=='compute' and data['cost']>1e-4: break
                if not data['deps']: break
                cursor=max(data['deps'],key=lambda n:solution['finish'][n])
            origin=graph.nodes[cursor]
            waiting.append(dict(rank=rank,function=event['function'],event=event.get('event'),
                phase=event.get('phase'),dependency_wait_s=delay,measured_mpi_s=event.get('duration_s'),
                origin_rank=origin['rank'],origin_kind=origin['kind'],origin_phase=origin.get('phase'),
                origin_event=origin.get('event'),origin_compute_s=origin['cost'],chain_kinds=[graph.nodes[n]['kind'] for n in chain]))
    solution.update(compute_s=compute,communication_s=communication,dependency_blocked_s=blocked,
                    rank_end_s=[solution['finish'][n] for n in rank_ends],messages=messages,
                    nodes=len(graph.nodes),collectives=len(collectives),components=components)
    if diagnostics: solution['waiting_causes']=sorted(waiting,key=lambda w:w['dependency_wait_s'],reverse=True)
    if receiver_progress is not None:solution['receiver_progress_gated_messages']=len(gated_transfers)
    return graph,solution
