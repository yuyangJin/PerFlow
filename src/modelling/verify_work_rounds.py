"""Compare a frozen prediction to native runtime and per-rank measured partitions."""
import argparse
import json
import re
from statistics import fmean
from pathlib import Path
from predict_rounds import digest,read

def validate(model,holdout):
    path=model/'prediction.json'
    if digest(path)!=read(model/'freeze.json')['prediction_sha256']:
        raise ValueError('Prediction checksum mismatch')
    predictions=read(path)
    results={}
    for entry in read(holdout/'manifest.json'):
        directory=holdout/entry['directory']
        summary=directory/'summary.json'
        if digest(summary)!=entry['sha256']:raise ValueError('Holdout checksum mismatch')
        base,trace=read(summary)
        app=base['app']
        if app not in predictions:continue
        if (base['role'],base['processes'],base['steps'],base['mode'])!=('holdout',8,150,'baseline'):
            raise ValueError('Invalid verification baseline')
        actual={'program_s':base['seconds']}
        if app=='amss':
            rows=[read(directory/'rep1/trace/measurement'/f'rank_{r}.json') for r in range(8)]
            if not all(row['valid'] and row['rank']==r for r,row in enumerate(rows)):
                raise ValueError('AMSS reference quality')
            actual.update(compute_s=fmean(r['compute_s'] for r in rows),communication_s=fmean(r['mpi_s'] for r in rows))
        elif app=='lulesh':
            files=directory/'rep1/trace/measurement'
            rows=[read(files/f'perflow_comm_rank_{r}.work.json') for r in range(8)]
            if not all(row['valid'] and row['rank']==r for r,row in enumerate(rows)):
                raise ValueError('LULESH reference quality')
            actual.update(compute_s=fmean(r['compute']['wall_s'] for r in rows),
                          communication_s=fmean(r['communication']['wall_s'] for r in rows))
        else:
            log=(directory/'trace/run.log').read_text()
            for label,key in [('totcomp','compute_s'),('totcomm','communication_s')]:
                match=re.search(r'timer\s+\d+\(\s*'+label+r'\s*\)\s*:\s*\S+\s+\S+\s+(\S+)',log)
                actual[key]=float(match[1])
        results[app]={key:dict(measured=val,predicted=predictions[app][key],
            error_pct=100*abs(predictions[app][key]/val-1)) for key,val in actual.items()}
    if set(results)!=set(predictions):raise ValueError('Missing reference')
    (model/'validation.json').write_text(json.dumps(results,indent=2))
    return results

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('model',type=Path)
    parser.add_argument('holdout',type=Path)
    args=parser.parse_args()
    print(json.dumps(validate(args.model,args.holdout),indent=2))
