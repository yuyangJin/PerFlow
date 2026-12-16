import copy,json,pathlib,sys,tempfile,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'python'))
from perflow.analysis.components import analyze_balance,analyze_scalability,aggregate_repetitions,validate_details
from perflow.analysis.scalability import load_runs


def run(p,instructions,times,baseline=10):
    return dict(processes=p,directory='fixture',region_definition='mpi_wtime_pair',local_edge=30,iterations=300,
        baseline_s=baseline,mean_region_s=baseline,components=[dict(phase='kernel',source_frames=[dict(file='fixture.cpp',line=7)],
        instructions=instructions,cache_misses=[0]*p,compute_s=times,mpi_s=[0]*p,calls=[1]*p,payload_bytes=[0]*p)])


class ComponentsTest(unittest.TestCase):
    def test_work_and_execution_cost_are_distinguished(self):
        balanced=run(8,[2e9]*8,[2]*8)
        self.assertFalse(analyze_balance([balanced])['exists'])
        work=run(8,[8e9]+[2e9]*7,[8]+[2]*7)
        report=analyze_balance([work]);entry=report['entries'][0]
        self.assertTrue(report['exists']);self.assertEqual(entry['max_rank'],0)
        self.assertEqual(entry['explanations'],['measured instruction-work imbalance'])
        cost=run(8,[2e9]*8,[8]+[2]*7)
        self.assertEqual(analyze_balance([cost])['entries'][0]['explanations'],
                         ['measured execution-cost variation beyond instruction work'])

    def test_scaling_separates_added_work_from_unit_cost(self):
        small=run(8,[2e9]*8,[2]*8)
        large=run(27,[4e9]*27,[6]*27,baseline=20)
        result=analyze_scalability([small,large]);entry=result['issues'][0]
        self.assertEqual(entry['scale_interval'],[8,27]);self.assertEqual(entry['efficiency'],0.5)
        self.assertEqual(entry['components'][0]['work_adjusted_compute_increase_s'],2)
        self.assertEqual(entry['components'][0]['source_frames'][0]['line'],7)
        large['local_edge']=40
        with self.assertRaisesRegex(ValueError,'equal verified'):analyze_scalability([small,large])

    def test_repetitions_cannot_mix_measurement_regions(self):
        first=run(8,[2e9]*8,[2]*8);second=copy.deepcopy(first);second['region_definition']='mpi_init_finalize'
        with self.assertRaisesRegex(ValueError,'different regions'):aggregate_repetitions([first,second])

    def test_component_repetitions_and_scales_cannot_mix_mpi_wall_definitions(self):
        first=run(8,[2e9]*8,[2]*8);second=copy.deepcopy(first);second['mpi_wall_definition']='pmpi_call_only'
        with self.assertRaisesRegex(ValueError,'different regions'):aggregate_repetitions([first,second])
        larger=run(27,[2e9]*27,[2]*27);larger['mpi_wall_definition']='pmpi_call_only'
        with self.assertRaisesRegex(ValueError,'MPI wall definitions'):analyze_scalability([first,larger])
        prediction=dict(processes=8,region_definition='mpi_wtime_pair',mpi_wall_definition='pmpi_call_only',components=[dict(phase='kernel')])
        with self.assertRaisesRegex(ValueError,'MPI wall definition differs'):validate_details(prediction,[first])

    def test_high_level_run_loader_rejects_mixed_rank_and_run_definitions(self):
        with tempfile.TemporaryDirectory() as directory:
            def files(name,p,definitions):
                root=pathlib.Path(directory)/name;(root/'samples').mkdir(parents=True)
                (root/'summary.json').write_text(json.dumps(dict(ranks=p,baseline_s=2,overhead_pct=0)))
                (root/'baseline.log').write_text('Problem size = 30\nIteration count = 300\n')
                for rank,definition in enumerate(definitions):
                    row=dict(rank=rank,valid=True,coverage=1,region_definition='mpi_wtime_pair',mpi_wall_definition=definition,
                        compute=dict(wall_s=1,instructions=2e9),communication=dict(wall_s=.1))
                    (root/'samples'/('perflow_comm_rank_%d.work.json'%rank)).write_text(json.dumps(row))
                return str(root)
            old=files('old',1,['work_snapshot_span']);new=files('new',2,['pmpi_call_only']*2)
            mixed=files('mixed',2,['work_snapshot_span','pmpi_call_only'])
            with self.assertRaisesRegex(ValueError,'across ranks'):load_runs([mixed])
            with self.assertRaisesRegex(ValueError,'across runs'):load_runs([old,new])

    def test_cumulative_loss_is_not_misreported_as_new_interval_degradation(self):
        small=run(8,[2e9]*8,[2]*8)
        medium=run(27,[2e9]*27,[2]*27,baseline=20)
        large=run(64,[2e9]*64,[2]*64,baseline=20)
        last=analyze_scalability([small,medium,large])['issues'][-1]
        self.assertEqual(last['scale_interval'],[8,64]);self.assertEqual(last['previous_scale_interval'],[27,64])
        self.assertEqual(last['interval_efficiency'],1);self.assertEqual(last['interval_extra_wall_s'],0)


if __name__=='__main__':unittest.main()
