"""Read-only training diagnostics, executed by Slurm."""
import collections,json,pathlib,sys
root=pathlib.Path(sys.argv[1])
for directory in sorted(root.glob('*/I*/rep*/trace/measurement')):
    counts=collections.Counter();examples=[]
    for path in directory.glob('rank_*.json'):
        row=json.loads(path.read_text());counts.update({str(k)+'='+str(row[k]):1 for k in ('valid','counter_valid','affinity_count')})
        if not row['valid'] or not row['counter_valid']:
            requested={e['request'] for e in row['events'] if e['request']};done={r for e in row['events'] for r in e['completed']}
            examples.append(dict(rank=row['rank'],valid=row['valid'],counter=row['counter_valid'],uncompleted=len(requested-done),unregistered=len(done-requested),
                functions=dict(collections.Counter(e['function'] for e in row['events'])),null_requests=sum(e['function'] in ('Isend','Irecv') and not e['request'] for e in row['events'])))
    print(directory,json.dumps(dict(counts=counts,examples=examples[:5])),flush=True)
