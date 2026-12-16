"""Evidence-backed, composable analysis passes; data and workflow graphs stay separate."""
import fnmatch
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import statistics
from .analysis_nodes import AnalysisNode


def reports(evidence):
    return evidence.get('applications') or [evidence]


def selected_points(evidence, processes=None, mode=None):
    return [(report, point) for report in reports(evidence)
            if mode is None or report['protocol'].get('scaling') == mode
            for point in report['scales'] if processes is None or point['processes'] == processes]


class TraceEvidenceNode(AnalysisNode):
    def __init__(self, directory, post, output_path, application=None,
                 counter_trace=None, calibration=None, processes=None, collection_summary=None, name='trace'):
        super().__init__(name, {}, dict(evidence='AnalysisEvidence'))
        self.directory=directory;self.post=post;self.output=output_path
        self.application=application;self.counter_trace=counter_trace
        self.calibration=calibration;self.processes=processes
        self.collection_summary=collection_summary

    def execute(self, inputs):
        from ..analysis.trace_report import analyze_raw, raw_samples
        directory=Path(self.directory).resolve();output=Path(self.output).resolve()
        if output == directory or directory in output.parents:
            raise ValueError('Analysis output must be outside the trace directory')
        ranks,_=raw_samples(directory)
        if self.processes is not None and len(ranks)!=self.processes:
            raise ValueError('Trace rank count does not match requested application processes')
        evidence=analyze_raw(directory,output,Path(self.post),self.application,
            Path(self.counter_trace) if self.counter_trace else None,
            Path(self.calibration) if self.calibration else None)
        if self.collection_summary:
            collection=json.loads(Path(self.collection_summary).read_text())
            if Path(collection['samples']).resolve()!=directory or collection['processes']!=len(ranks):
                raise ValueError('Collection summary does not describe the input trace')
            evidence['collection']=collection
            evidence['overheads']=[dict(processes=len(ranks),repetition=1,mode=collection['sampling'],
                baseline_application_s=collection['runs']['baseline']['application_s'],
                measured_application_s=collection['runs'][collection['sampling']]['application_s'],
                baseline_launch_s=collection['runs']['baseline']['launch_wall_s'],
                measured_launch_s=collection['runs'][collection['sampling']]['launch_wall_s'],
                application_overhead_pct=collection['overhead_pct']['application_s'],
                launch_overhead_pct=collection['overhead_pct']['launch_wall_s'])]
            from ..analysis.evidence_viewer import export_report
            export_report(output,evidence)
        return dict(evidence=evidence)


class MergeEvidenceNode(AnalysisNode):
    def __init__(self,count,mode,post,output_path,name='compare_runs'):
        if count<2 or mode not in ('strong','weak'):raise ValueError('Comparison needs two or more runs and a strong/weak mode')
        super().__init__(name,{f'run_{i+1}':'AnalysisEvidence' for i in range(count)},dict(evidence='AnalysisEvidence'))
        self.mode=mode;self.post=post;self.output=output_path
    def execute(self,inputs):
        import subprocess
        from ..analysis.bottlenecks import scaling
        from ..analysis.evidence_viewer import export_report
        runs=list(inputs.values())
        if any('collection' not in run or len(run['scales'])!=1 for run in runs):
            raise ValueError('Cross-run scaling needs run() records with unprofiled baselines')
        collections=[run['collection'] for run in runs]
        if len({c['application'] for c in collections})!=1 or len({c['binary_sha256'] for c in collections})!=1:
            raise ValueError('Compared runs must use the same application binary')
        counts=[c['processes'] for c in collections]
        if len(set(counts))!=len(counts):raise ValueError('Scaling needs distinct application process counts')
        problems=[c.get('problem') for c in collections]
        if not all(problems):raise ValueError('Scaling needs problem metadata to establish strong/weak comparability')
        key='global_work' if self.mode=='strong' else 'per_process_work'
        if len({(p[key],p['iterations']) for p in problems})!=1:raise ValueError('Problem sizes do not satisfy requested '+self.mode+' scaling')
        native=all(c['runs']['baseline']['application_s'] is not None for c in collections)
        times={c['processes']:[c['runs']['baseline']['application_s' if native else 'launch_wall_s']] for c in collections}
        frequency={c['settings']['PERFLOW_SAMPLING_FREQ'] for c in collections}
        if len(frequency)!=1 or len({c['sampling'] for c in collections})!=1:
            raise ValueError('Sample scalability needs a common sampling mode and base frequency')
        output=Path(self.output).resolve();output.mkdir(parents=True,exist_ok=False)
        (output/'scaling').mkdir()
        ordered=sorted(runs,key=lambda r:r['collection']['processes'])
        command=[str(self.post),'--scalability',*[r['collection']['samples'] for r in ordered],
            '--'+self.mode,'--freq',next(iter(frequency)),'--json',str(output/'scaling')]
        with (output/'post.log').open('w') as log:subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=1800)
        result=dict(schema=1,application=collections[0]['application'],protocol=dict(scaling=self.mode,scales=sorted(counts),
            repetitions=1),scales=[r['scales'][0] for r in ordered],scaling=scaling(times,self.mode),
            sample_scalability=json.loads((output/'scaling/scalability.json').read_text()),
            overheads=[o for r in ordered for o in r.get('overheads',[])],
            evidence=[e for r in ordered for e in r.get('evidence',[])],source_manifest={},
            measurement_notes=['Cross-run scaling uses only unprofiled baselines and validates problem-size invariants.'],
            collection_sources=[r['collection'] for r in ordered])
        export_report(output,result)
        return dict(evidence=result)


class ArchiveEvidenceNode(AnalysisNode):
    def __init__(self,directory,case,output_path,expected_sha=None,name='archive'):
        super().__init__(name,{},dict(evidence='AnalysisEvidence'))
        self.directory=directory;self.case=case;self.output=output_path;self.expected=expected_sha

    def execute(self,inputs):
        from ..analysis.evidence_archive import validate
        from ..analysis.evidence_report import analyze
        from ..analysis.evidence_viewer import export_report
        root=Path(self.directory).resolve();output=Path(self.output).resolve()
        if output==root or root in output.parents:raise ValueError('Output must be outside the archived inputs')
        manifest,checksum=validate(root,self.case,self.expected)
        output.mkdir(parents=True,exist_ok=False)
        def analyze_mode(mode):
            return analyze(root/manifest['collections'][mode],output=output/mode,
                post=root/manifest['post'],archived_calibration=True,point_reports=None)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(analyze_mode,mode) for mode in ('strong','weak')]
            results=[future.result() for future in futures]
        validate(root,self.case,checksum)
        evidence=dict(schema=1,kind='strong_weak_bottleneck_bundle',applications=results,
            case=self.case,input_archive=dict(path=str(root),manifest_sha256=checksum),
            acceptance=dict(fresh_analysis=True,cached_results_reused=False,
                            application_executed=False,collector_executed=False))
        export_report(output,evidence)
        from ..analysis.evidence_verify import verify
        verify(output/'bottlenecks.json',output/'audit.json',expected_apps={self.case},verbose=False)
        return dict(evidence=evidence)


class FunctionVerticesNode(AnalysisNode):
    def __init__(self,processes=None,mode=None,name='vertices'):
        super().__init__(name,dict(evidence='AnalysisEvidence'),dict(vertices='AnalysisVertices'))
        self.processes=processes;self.mode=mode

    def execute(self,inputs):
        rows=[]
        for report,point in selected_points(inputs['evidence'],self.processes,self.mode):
            imbalance=point['sample_balance'];n=imbalance['num_ranks']
            shares={row['node_id']:row['pct_nonzero'] for row in imbalance['items']}
            def walk(node,path):
                current=[*path,node['name']];values=[0.0]*n
                for rank,value in shares.get(node['node_id'],[]):values[rank]=value
                if node['name']!='[root]':
                    rows.append(dict(node_id=node['node_id'],name=node['name'],path=current,
                        application=report['application'],mode=report['protocol'].get('scaling'),processes=n,
                        self_samples=node.get('self_samples',0),total_samples=node.get('total_samples',0),
                        self_pct=node.get('self_pct',0),total_pct=node.get('total_pct',0),
                        rank_percentages=values,location=dict(file=node.get('file'),line=node.get('line'),library=node.get('library'))))
                for child in node.get('children',[]):walk(child,current)
            walk(point['calltree'],[])
        if not rows:raise ValueError('No call-tree vertices at the requested process scale/mode')
        return dict(vertices=dict(kind='call_tree_vertices',vertices=rows,passes=[],
            measurement='Weighted sample occupancy and rank-normalized inclusive percentages; not directly timed function durations'))


class FilterVerticesNode(AnalysisNode):
    def __init__(self,pattern='*',case_sensitive=False,name='filter'):
        super().__init__(name,dict(vertices='AnalysisVertices'),dict(vertices='AnalysisVertices'))
        self.pattern=pattern;self.case_sensitive=case_sensitive
    def execute(self,inputs):
        source=inputs['vertices'];pattern=self.pattern if self.case_sensitive else self.pattern.casefold()
        rows=[v for v in source['vertices'] if fnmatch.fnmatchcase(v['name'] if self.case_sensitive else v['name'].casefold(),pattern)]
        return dict(vertices=dict(source,vertices=rows,passes=[*source['passes'],dict(pass_name='filter',pattern=self.pattern)]))


class HotspotVerticesNode(AnalysisNode):
    def __init__(self,top_n=10,minimum_pct=0.0,inclusive=False,name='hotspots'):
        super().__init__(name,dict(vertices='AnalysisVertices'),dict(vertices='AnalysisVertices'))
        if top_n<1 or not 0<=minimum_pct<=100:raise ValueError('Invalid hotspot limits')
        self.top=top_n;self.minimum=minimum_pct;self.inclusive=inclusive
    def execute(self,inputs):
        source=inputs['vertices'];field='total_pct' if self.inclusive else 'self_pct'
        rows=sorted((v for v in source['vertices'] if v[field]>0 and v[field]>=self.minimum),key=lambda v:-v[field])[:self.top]
        return dict(vertices=dict(source,vertices=rows,passes=[*source['passes'],dict(pass_name='hotspots',metric=field,top_n=self.top)]))


class ImbalanceVerticesNode(AnalysisNode):
    def __init__(self,threshold_pct=10.0,minimum_mean_pct=1.0,only_imbalanced=False,name='imbalance'):
        super().__init__(name,dict(vertices='AnalysisVertices'),dict(vertices='AnalysisVertices'))
        if threshold_pct<0 or minimum_mean_pct<0:raise ValueError('Negative balance threshold')
        self.threshold=threshold_pct;self.minimum=minimum_mean_pct;self.only=only_imbalanced
    def execute(self,inputs):
        source=inputs['vertices'];rows=[]
        for item in source['vertices']:
            values=item['rank_percentages'];mean=statistics.fmean(values)
            cv=100*statistics.pstdev(values)/mean if mean else 0.0
            detected=mean>=self.minimum and cv>self.threshold
            row=dict(item,balance=dict(mean_pct=mean,cv_pct=cv,detected=detected,max_rank=max(range(len(values)),key=values.__getitem__)))
            if not self.only or detected:rows.append(row)
        return dict(vertices=dict(source,vertices=rows,passes=[*source['passes'],dict(pass_name='imbalance',threshold_cv_pct=self.threshold,minimum_mean_pct=self.minimum)]))


class BreakdownVerticesNode(AnalysisNode):
    def __init__(self,name='breakdown'):
        super().__init__(name,dict(vertices='AnalysisVertices',evidence='AnalysisEvidence'),dict(summary='BreakdownReport'))
    def execute(self,inputs):
        rows=[]
        for item in inputs['vertices']['vertices']:
            points=selected_points(inputs['evidence'],item['processes'],item['mode'])
            point=next((point for report,point in points if report['application']==item['application']),{})
            mpi=next((row for row in point.get('mpi_functions',[]) if row['function'].casefold()==item['name'].casefold()),None)
            # PMU companion runs have function totals, not call-path-resolved timing.
            rows.append(dict(vertex=item,mpi_function_aggregate=mpi,
                mpi_status='available_function_aggregate' if mpi else 'insufficient_evidence',
                limitation='MPI totals may come from an independent companion run; sampled waits do not establish the upstream cause'))
        return dict(summary=dict(kind='function_breakdown',entries=rows,
            hardware_attribution='Use hardware_analysis for measured compute-region counters; no invented per-function PMU attribution'))


class HardwareEvidenceNode(AnalysisNode):
    def __init__(self,processes=None,name='hardware'):
        super().__init__(name,dict(evidence='AnalysisEvidence'),dict(summary='HardwareReport'));self.processes=processes
    def execute(self,inputs):
        from ..analysis.bottlenecks import diagnose
        rows=[dict(application=report['application'],mode=report['protocol'].get('scaling'),processes=point['processes'],
              metrics=point.get('metrics'),diagnoses=diagnose(point['metrics'],report.get('calibration')) if point.get('metrics') else point.get('diagnoses',[]))
              for report,point in selected_points(inputs['evidence'],self.processes)]
        return dict(summary=dict(kind='hardware_bottlenecks',status='available' if any(r['metrics'] for r in rows) else 'insufficient_evidence',points=rows))


class ScalingEvidenceNode(AnalysisNode):
    def __init__(self,mode='both',function=None,name='scalability'):
        super().__init__(name,dict(evidence='AnalysisEvidence'),dict(summary='ScalabilityReport'))
        if mode not in ('both','strong','weak'):raise ValueError('Scaling mode must be strong, weak or both')
        self.mode=mode;self.function=function
    def execute(self,inputs):
        from ..analysis.bottlenecks import scaling
        rows=[]
        for report in reports(inputs['evidence']):
            if self.mode!='both' and report['protocol'].get('scaling')!=self.mode:continue
            baseline_scaling=report['scaling']
            if baseline_scaling.get('available',True) and len(baseline_scaling['points'])>1:
                times={}
                if report.get('collection_sources'):
                    native=all(c['runs']['baseline']['application_s'] is not None for c in report['collection_sources'])
                    times={c['processes']:[c['runs']['baseline']['application_s' if native else 'launch_wall_s']] for c in report['collection_sources']}
                elif report.get('collected_directory'):
                    for point in report['scales']:
                        values=[]
                        for rep in range(1,report['protocol']['repetitions']+1):
                            for mode in ('counter','timer'):
                                path=Path(report['collected_directory'])/('P'+str(point['processes']))/('rep'+str(rep))/('baseline-'+mode)/'run.json'
                                base=json.loads(path.read_text());values.append(base['application_s'] if base['application_s'] is not None else base['launch_wall_s'])
                        times[point['processes']]=values
                if times:baseline_scaling=scaling(times,report['protocol']['scaling'])
            functions=[]
            if self.function:
                for _,point in selected_points(report):
                    matches=[]
                    def walk(node):
                        if fnmatch.fnmatchcase(node['name'].casefold(),self.function.casefold()):matches.append(dict(node_id=node['node_id'],name=node['name'],self_pct=node.get('self_pct'),total_pct=node.get('total_pct')))
                        for child in node.get('children',[]):walk(child)
                    walk(point['calltree']);functions.append(dict(processes=point['processes'],paths=matches))
            rows.append(dict(application=report['application'],baseline_scaling=baseline_scaling,
                sample_scalability=report.get('sample_scalability'),function_pattern=self.function,function_trends=functions,
                limitation='Function trends are sampled occupancy; baseline efficiency uses unprofiled application runtime'))
        return dict(summary=dict(kind='strong_weak_scalability',status='available' if any(r['baseline_scaling'].get('available',True) and len(r['baseline_scaling']['points'])>1 for r in rows) else 'insufficient_evidence',series=rows))
