import argparse,json,pathlib,statistics as st
def read(path):return json.loads(pathlib.Path(path).read_text())
p=argparse.ArgumentParser();p.add_argument('--root',required=True);p.add_argument('--job',required=True);p.add_argument('--app',required=True);a=p.parse_args();root=pathlib.Path(a.root)/'multinode-time-results'/a.job
for rep in (1,2,3):
    d=root/a.app/'I12'/f'rep{rep}'/'reference'/'measurement';rows=[read(d/f'rank_{r}.json') for r in range(256)]
    ordered=sorted(rows,key=lambda r:r['mpi_s'],reverse=True)
    print('REP',rep,'region',max(r['region_s'] for r in rows),'mpi_mean',st.fmean(r['mpi_s'] for r in rows),'compute_mean',st.fmean(r['compute_s'] for r in rows),flush=True)
    for row in ordered[:12]:
        funcs=sorted(row['functions'],key=lambda f:f['wall_s'],reverse=True)[:5]
        print(json.dumps(dict(rank=row['rank'],host=row['host'],cpu=row['cpu'],region=row['region_s'],compute=row['compute_s'],mpi=row['mpi_s'],functions=funcs)),flush=True)
