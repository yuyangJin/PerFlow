"""Semantic checks for chained passes and real-run configuration contracts."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'python'))
from perflow import PerFlow
from perflow.analysis.application_run import application_command,sampling_settings,exclusive_allocation,validate_application_output,run_application
from perflow.dataflow.pass_nodes import (FunctionVerticesNode,FilterVerticesNode,
    HotspotVerticesNode,ImbalanceVerticesNode,BreakdownVerticesNode,HardwareEvidenceNode,ScalingEvidenceNode,MergeEvidenceNode)


def evidence():
    tree=dict(node_id=0,name='[root]',children=[
        dict(node_id=1,name='MPI_Wait',self_samples=80,total_samples=80,self_pct=40.,total_pct=40.,children=[]),
        dict(node_id=2,name='compute',self_samples=120,total_samples=120,self_pct=60.,total_pct=60.,children=[])])
    return dict(application='fixture',protocol=dict(scaling=None),scales=[dict(processes=2,calltree=tree,
        sample_balance=dict(num_ranks=2,items=[dict(node_id=1,pct_nonzero=[[0,10.],[1,70.]]),dict(node_id=2,pct_nonzero=[[0,90.],[1,30.]])]),
        mpi_functions=[dict(function='MPI_Wait',calls=4,mpi_s=1.)],metrics=None,diagnoses=[])],
        scaling=dict(available=False,points=[dict(processes=2)],reason='Single trace'))


class HighLevelTest(unittest.TestCase):
    def setUp(self):
        self.evidence=evidence();self.vertices=FunctionVerticesNode().execute(dict(evidence=self.evidence))['vertices']

    def test_mpi_glob_filters_before_hotspots(self):
        filtered=FilterVerticesNode('MPI_*').execute(dict(vertices=self.vertices))['vertices']
        result=HotspotVerticesNode(top_n=10).execute(dict(vertices=filtered))['vertices']
        self.assertEqual([v['name'] for v in result['vertices']],['MPI_Wait'])
        self.assertEqual([p['pass_name'] for p in result['passes']],['filter','hotspots'])

    def test_balance_consumes_only_selected_hotspots(self):
        selected=FilterVerticesNode('MPI_*').execute(dict(vertices=self.vertices))['vertices']
        result=ImbalanceVerticesNode().execute(dict(vertices=selected))['vertices']
        self.assertEqual(len(result['vertices']),1)
        self.assertEqual(result['vertices'][0]['balance']['cv_pct'],75.)
        self.assertTrue(result['vertices'][0]['balance']['detected'])

    def test_empty_filter_remains_empty_through_passes(self):
        data=FilterVerticesNode('missing_*').execute(dict(vertices=self.vertices))['vertices']
        data=HotspotVerticesNode().execute(dict(vertices=data))['vertices']
        self.assertEqual(ImbalanceVerticesNode().execute(dict(vertices=data))['vertices']['vertices'],[])

    def test_breakdown_marks_aggregate_scope(self):
        result=BreakdownVerticesNode().execute(dict(vertices=self.vertices,evidence=self.evidence))['summary']['entries']
        self.assertEqual(result[0]['mpi_status'],'available_function_aggregate')
        self.assertEqual(result[1]['mpi_status'],'insufficient_evidence')

    def test_missing_pmu_and_multiple_scales_not_invented(self):
        self.assertEqual(HardwareEvidenceNode().execute(dict(evidence=self.evidence))['summary']['status'],'insufficient_evidence')
        result=ScalingEvidenceNode().execute(dict(evidence=self.evidence))['summary']
        self.assertEqual(result['status'],'insufficient_evidence')

    def test_unknown_process_scale_is_rejected(self):
        with self.assertRaisesRegex(ValueError,'requested process'):FunctionVerticesNode(processes=8).execute(dict(evidence=self.evidence))

    def test_actual_mpirun_count_must_match_analysis_count(self):
        binary=ROOT/'fixture-app'
        with self.assertRaisesRegex(ValueError,'must match'):application_command(binary,['mpirun','-np','4',str(binary)],8)
        app,args=application_command(binary,['mpirun','-np','8',str(binary),'-s','30'],8)
        self.assertEqual(args,['-s','30'])

    def test_smaller_mpi_runs_fit_the_same_reserved_allocation(self):
        environment=dict(SLURM_JOB_ID='fixture',SLURM_NTASKS='27',SLURM_JOB_NODELIST='kp101')
        with patch.dict(os.environ,environment):
            with self.assertRaisesRegex(ValueError,'exceeds the Slurm task reservation'):
                run_application('/missing/app',nprocs=28,output='/unused')
            with patch('perflow.analysis.application_run.subprocess.check_output',side_effect=[
                'kp101\n','NumCPUs=128 OverSubscribe=NO ','CPUTot=128 ThreadsPerCore=1 ']):
                with self.assertRaisesRegex(ValueError,'Missing runtime file'):
                    run_application('/missing/app',nprocs=8,output='/unused')

    def test_fixed_default_and_adaptive_minimum_use_separate_settings(self):
        self.assertEqual(sampling_settings('fixed',1000,125)['PERFLOW_TIMER_ADAPTIVE'],'0')
        adaptive=sampling_settings('adaptive',1000,125)
        self.assertEqual(adaptive['PERFLOW_TIMER_MIN_FREQ'],'125');self.assertEqual(adaptive['PERFLOW_TIMER_OVERHEAD_BUDGET'],'0')
        with self.assertRaises(ValueError):sampling_settings('adaptive',100,125)

    def test_slurm_exclusive_fields_support_current_and_old_versions(self):
        self.assertTrue(exclusive_allocation('NumCPUs=128 OverSubscribe=NO NumTasks=8 ',128))
        self.assertTrue(exclusive_allocation('Shared=0 NumCPUs=128 ',128))
        self.assertFalse(exclusive_allocation('NumCPUs=8 OverSubscribe=NO NumTasks=8 ',128))
        self.assertFalse(exclusive_allocation('NumCPUs=128 OverSubscribe=YES ',128))

    def test_lammps_exit_success_does_not_hide_numerical_error(self):
        with self.assertRaisesRegex(ValueError,'numerical/run error'):
            validate_application_output('lammps',ROOT,'Loop time of 2 seconds\nERROR: Lost atoms')

    def test_hpcg_requires_its_internal_validity_report(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'HPCG.txt';path.write_text('HPCG result is INVALID')
            with self.assertRaisesRegex(ValueError,'numerical validation'):validate_application_output('hpcg',directory,'')
            path.write_text('HPCG result is VALID');validate_application_output('hpcg',directory,'')

    def test_cross_workflow_values_rejected(self):
        a=PerFlow();b=PerFlow();value=a.read('/trace','/post')
        with self.assertRaisesRegex(ValueError,'another workflow'):b.hardware_analysis(value)

    def test_python_dsl_emits_real_chained_edges(self):
        flow=PerFlow();data=flow.read('/trace','/post',nprocs=8)
        selected=flow.filter(data.V,name='MPI_*');hot=flow.hotspot_detection(selected)
        imbalance=flow.imbalance_analysis(hot);breakdown=flow.breakdown_analysis(imbalance)
        with tempfile.TemporaryDirectory() as temporary:
            output=Path(temporary)/'analysis'
            flow.report(imbalance,breakdown,output=output,generate_only=True)
            plan=json.loads((output/'generated/plan.json').read_text())
            source=(output/'generated/generated_analysis.py').read_text()
        chain=[(e['from'],e['to']) for e in plan['edges']]
        self.assertIn((selected.node+'.vertices',hot.node+'.vertices'),chain)
        self.assertIn((hot.node+'.vertices',imbalance.node+'.vertices'),chain)
        self.assertIn('ops.FilterVerticesNode',source);self.assertIn('ops.BreakdownVerticesNode',source)

    def test_run_actually_invokes_collection_and_returns_analysis_reference(self):
        with patch('perflow.analysis.application_run.run_application',return_value=dict(samples='/new-trace',counter_samples='/new-pmu')) as run:
            value=PerFlow().run('/app',nprocs=8,post='/post',output='/new-collection')
        self.assertEqual(run.call_args.kwargs['sampling'],'fixed')
        self.assertEqual(value.kind,'AnalysisEvidence');self.assertEqual(value.collection['samples'],'/new-trace')

    def test_existing_model_and_dependency_backends_can_be_composed(self):
        flow=PerFlow();model=flow.load_model('/frozen.json');prediction=flow.predict(model,8)
        validation=flow.validate(prediction,'/holdout')
        dependency=flow.dependency_analysis('/holdout','/app',model=model)
        self.assertEqual(validation.kind,'ValidationReport');self.assertEqual(dependency.kind,'DependencyReport')
        self.assertEqual([n['operation'] for n in flow.nodes],['load_frozen_model','predict_components','validate_predictions','load_dependency_trace','diagnose_waits'])

    def test_model_analysis_output_cannot_modify_training_input_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            training=Path(temporary)/'training';training.mkdir()
            flow=PerFlow();model=flow.model([training])
            with self.assertRaisesRegex(ValueError,'outside analysis inputs'):
                flow.report(model,output=training/'analysis',generate_only=True)

    def test_scaling_does_not_use_profiled_runtime_as_baseline(self):
        with self.assertRaisesRegex(ValueError,'unprofiled baselines'):
            MergeEvidenceNode(2,'strong','/post','/new').execute(dict(run_1=self.evidence,run_2=self.evidence))

    def test_incompatible_problem_sizes_rejected_before_scaling(self):
        import copy
        a=copy.deepcopy(self.evidence);b=copy.deepcopy(self.evidence)
        for item,p,work in ((a,2,100),(b,4,200)):
            item['collection']=dict(application='fixture',binary_sha256='same',processes=p,
                problem=dict(global_work=work,per_process_work=50,iterations=10))
        with self.assertRaisesRegex(ValueError,'do not satisfy requested strong'):
            MergeEvidenceNode(2,'strong','/post','/new').execute(dict(run_1=a,run_2=b))


if __name__=='__main__':unittest.main()
