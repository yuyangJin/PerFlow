"""Compare complete paired low-work and full-counter observations; no prediction."""
import argparse,collections,json,pathlib,statistics
from perflow.analysis.acceptance import elapsed


def summarize(directory,p):
    root=pathlib.Path(directory);rows=[]
    for rep in range(1,4):
        run=root/('rep%d'%rep);baseline=elapsed(run/'baseline-native.log');full_baseline=elapsed(run/'baseline-full.log')
        native_time=elapsed(run/'native.log');full_time=elapsed(run/'full.log')
        native=[json.loads(path.read_text()) for path in (run/'native').glob('*.partition.json')]
        full=[json.loads(path.read_text()) for path in (run/'full').glob('*.work.json')]
        assert {r['rank'] for r in native}==set(range(p)) and {r['rank'] for r in full}==set(range(p))
        native.sort(key=lambda r:r['rank']);full.sort(key=lambda r:r['rank'])
        assert {r['host'] for r in native}=={'kp101'} and [r['cpu'] for r in native]==list(range(p))
        for left,right in zip(native,full):
            assert left['valid'] and left['affinity_count']==1 and right['valid'] and right['coverage']>=.99
            assert abs(left['compute_s']+left['mpi_s']+left['observer_s']-left['region_s'])<1e-6
            assert abs(left['region_s']-left['native_region_s'])<1e-5
            assert abs(sum(row['wall_s'] for row in left['functions'])-left['mpi_s'])<1e-6
            assert right['region_definition']=='mpi_wtime_pair' and right['wtime_marks']==2
            grouped=collections.defaultdict(lambda:dict(calls=0,bytes=0))
            for item in right['components']:
                grouped[item['function']]['calls']+=item['calls'];grouped[item['function']]['bytes']+=item['bytes']
            for item in left['functions']:
                assert item['calls']==grouped[item['function']]['calls'],(left['rank'],item,grouped[item['function']])
                if item['function'] in ('MPI_Isend','MPI_Irecv'):assert item['bytes']==grouped[item['function']]['bytes']
        mean=statistics.fmean
        native_mpi=mean(r['mpi_s'] for r in native);full_mpi=mean(r['communication']['wall_s'] for r in full)
        value=dict(repetition=rep,baseline_native_s=baseline,native_s=native_time,native_overhead_pct=100*(native_time/baseline-1),
            baseline_full_s=full_baseline,full_s=full_time,full_overhead_pct=100*(full_time/full_baseline-1),
            native_mean_compute_s=mean(r['compute_s'] for r in native),native_mean_mpi_s=native_mpi,
            native_mean_observer_s=mean(r['observer_s'] for r in native),
            full_mean_compute_s=mean(r['compute']['wall_s'] for r in full),full_mean_mpi_s=full_mpi,
            full_mean_observer_s=mean(r['observer_s'] for r in full),
            full_minus_native_mpi_pct=100*(full_mpi/native_mpi-1),
            function_comparisons=[dict(function=fn,
                native_mean_s=mean(next(item['wall_s'] for item in r['functions'] if item['function']==fn) for r in native),
                full_mean_s=mean(sum(item['communication']['wall_s'] for item in r['components'] if item['function']==fn) for r in full))
                for fn in ('MPI_Isend','MPI_Irecv','MPI_Waitall','MPI_Wait','MPI_Allreduce')])
        rows.append(value);print(json.dumps(value),flush=True)
    result=dict(is_prediction=False,processes=p,repetitions=rows,
        protocol='Three repetitions, each baseline/native partition/baseline/full counters; all native regions identical; all runs retained',
        limitations=['Independent runs can have real computation/arrival variation; differences are not automatically causal',
            'Minimal PMPI timers still perturb execution and their inner clock cost is not removed from MPI duration'])
    (root/'partition-comparison.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('directory');parser.add_argument('--processes',type=int,default=8)
    args=parser.parse_args();summarize(args.directory,args.processes)
