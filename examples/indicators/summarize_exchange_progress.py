"""Describe send-set completion evidence without inferring universal MPI rules."""
import argparse,collections,itertools,json,pathlib,statistics


def peers(processes,rank,pattern):
    side=round(processes**(1/3));x,y,z=rank%side,rank//side%side,rank//(side*side)
    outgoing=[];incoming=[]
    for dx,dy,dz in itertools.product((-1,0,1),repeat=3):
        a,b,c=x+dx,y+dy,z+dz
        if not (dx or dy or dz) or not (0<=a<side and 0<=b<side and 0<=c<side):continue
        if pattern=='face6' and abs(dx)+abs(dy)+abs(dz)!=1:continue
        peer=a+side*b+side*side*c
        if pattern!='directed26' or peer<rank:outgoing.append(peer)
        if pattern!='directed26' or peer>rank:incoming.append(peer)
    return outgoing,incoming


def main():
    parser=argparse.ArgumentParser();parser.add_argument('directory');args=parser.parse_args()
    root=pathlib.Path(args.directory);results=[];headers=[]
    for p in (8,27,64,125):
        records=[json.loads(line) for line in (root/('P%d.jsonl'%p)).read_text().splitlines()]
        header=[r for r in records if r['kind']=='header'];assert len(header)==1
        header=header[0];assert header['host']=='kp101' and header['processes']==p
        assert header['rank_cpus']==list(range(p)),header
        headers.append(header)
        groups=collections.defaultdict(dict)
        for row in records:
            if row['kind']!='measurement':continue
            key=(row['pattern'],row['bytes'],row['mode'],row['repetition'])
            assert row['rank'] not in groups[key]
            assert row['send_entry']<=row['post_end']<=row['send_wait_end']<=row['receive_wait_entry']<=row['receive_wait_end']
            groups[key][row['rank']]=row
        expected=set(itertools.product(('full26','face6','directed26'),(24,48,744,1488,21600,23064,46128,65536),(0,1),(1,2,3)))
        assert set(groups)==expected
        aggregate=collections.defaultdict(lambda:dict(eligible=0,completed_before_delayed_peer=0,send_wait_s=[]))
        for (pattern,size,mode,rep),rows in groups.items():
            assert set(rows)==set(range(p))
            if mode!=1:continue
            for rank,row in rows.items():
                outgoing,incoming=peers(p,rank,pattern)
                if not outgoing:continue
                late=[]
                for peer in outgoing:
                    peer_out,_=peers(p,peer,pattern)
                    entry=rows[peer]['send_entry'] if peer_out else rows[peer]['receive_wait_entry']
                    if entry>row['send_entry']+.005:late.append(entry)
                if late:
                    counts=aggregate[(pattern,size)];counts['eligible']+=1
                    counts['completed_before_delayed_peer']+=int(row['send_wait_end']<max(late)-.001)
                    counts['send_wait_s'].append(row['send_wait_end']-row['post_end'])
        for (pattern,size),counts in sorted(aggregate.items()):
            waits=counts.pop('send_wait_s')
            result=dict(processes=p,pattern=pattern,bytes=size,**counts,median_send_wait_s=statistics.median(waits))
            results.append(result);print(json.dumps(result),flush=True)
    result=dict(is_prediction=False,unprofiled=True,rank_placement=headers,results=results,cross_node_validated=False,
        interpretation='Set-level completion before at least one delayed peer enters MPI; absence is not a proof that each message needs that specific MPI entry')
    (root/'exchange-progress.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    print('EXCHANGE_PROGRESS_CALIBRATION_FINISHED',flush=True)


if __name__=='__main__':main()
