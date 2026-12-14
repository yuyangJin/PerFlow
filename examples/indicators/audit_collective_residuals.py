"""Decompose recorded training Allreduce time into arrival skew and post-arrival service."""
import argparse,collections,csv,json,math,pathlib,statistics


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--collection',required=True);parser.add_argument('--model',required=True)
    parser.add_argument('--output',required=True);args=parser.parse_args()
    model=json.loads(pathlib.Path(args.model).read_text());root=pathlib.Path(args.collection);results=[]
    for p in (8,27,64):
        directory=root/('P%d'%p)/'rep1';ranks=[];api=collections.defaultdict(lambda:dict(calls=0,wall_s=0))
        for rank in range(p):
            prefix=directory/'samples'/('perflow_comm_rank_%d'%rank)
            work=json.loads(prefix.with_suffix('.work.json').read_text())
            for part in work['components']:
                api[part['function']]['calls']+=part['calls']/p
                api[part['function']]['wall_s']+=part['communication']['wall_s']/p
            with prefix.with_suffix('.work.events.csv').open() as file:
                rows=[dict(start=float(row['start_s']),finish=float(row['start_s'])+float(row['duration_s']))
                    for row in csv.DictReader(file) if row['function']=='MPI_Allreduce']
            ranks.append(rows)
        assert len({len(rows) for rows in ranks})==1
        arrivals=[];services=[];invalid=0
        for group in zip(*ranks):
            latest=max(row['start'] for row in group)
            arrivals.append(latest-statistics.fmean(row['start'] for row in group))
            services.append(statistics.fmean(row['finish'] for row in group)-latest)
            invalid+=int(min(row['finish'] for row in group)<latest)
        ordered=sorted(services);quantile=lambda q:ordered[min(len(ordered)-1,int((len(ordered)-1)*q))]
        assert abs(sum(arrivals)+sum(services)-api['MPI_Allreduce']['wall_s'])<1e-5
        calibrated=model['collective_per_log2_s']['MPI_Allreduce']*max(math.log2(p),1)
        result=dict(processes=p,is_prediction=False,training_only=True,collectives=len(services),
            minimum_completion_before_latest_entry=invalid,recorded_mean_mpi_total_s=api['MPI_Allreduce']['wall_s'],
            arrival_skew_total_s=sum(arrivals),post_latest_entry_service_total_s=sum(services),
            mean_post_latest_entry_s=statistics.fmean(services),calibrated_per_call_s=calibrated,
            service_quantiles_s={str(q):quantile(q) for q in (0,.1,.5,.9,.99,1)},
            intrinsic_mean_minus_calibrated_total_s=sum(services)-len(services)*calibrated,
            recorded_api_means=dict(api),warning='Recorded service includes current timer boundaries and implementation effects; this decomposition is not a fitted wait model')
        results.append(result);print(json.dumps(result),flush=True)
    pathlib.Path(args.output).write_text(json.dumps(dict(is_prediction=False,results=results),indent=2)+'\n')


if __name__=='__main__':main()
