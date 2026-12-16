import pathlib,sys,unittest,tempfile,json
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'python'))
from perflow.analysis.work_model import collective_service_s,apply_variability,freeze_model,read_templates,validate
from perflow.analysis.dependency_model import build_mpi_graph


class WorkCalibrationTest(unittest.TestCase):
    def test_frozen_templates_cannot_silently_change(self):
        with tempfile.TemporaryDirectory() as directory:
            path=pathlib.Path(directory)/'model.json'
            bundle=freeze_model({'training_processes':[8]},[{'instructions':123}],path)
            self.assertEqual(read_templates(bundle['parameters'],path),[{'instructions':123}])
            (path.parent/bundle['parameters']['template_file']).write_text('[{"instructions":456}]')
            with self.assertRaisesRegex(ValueError,'checksum mismatch'):read_templates(bundle['parameters'],path)

    def test_mismatched_measurement_regions_are_not_compared(self):
        with tempfile.TemporaryDirectory() as directory:
            samples=pathlib.Path(directory)/'samples';samples.mkdir()
            row=dict(rank=0,valid=True,trace_valid=True,coverage=1,region_definition='mpi_wtime_pair')
            (samples/'perflow_comm_rank_0.work.json').write_text(json.dumps(row))
            with self.assertRaisesRegex(ValueError,'measurement regions differ'):
                validate({'region_definition':'mpi_init_finalize'},directory)
    def test_collective_cost_does_not_include_arrival_imbalance(self):
        early=dict(function='MPI_Allreduce',start_s=1.0,duration_s=2.1)
        late=dict(function='MPI_Allreduce',start_s=3.0,duration_s=0.3)
        self.assertAlmostEqual(collective_service_s([early,late]),0.2)
        early['start_s']=-10; early['duration_s']=13.1
        self.assertAlmostEqual(collective_service_s([early,late]),0.2)

    def test_snapshot_span_is_not_compared_to_pmpi_call_only(self):
        with tempfile.TemporaryDirectory() as directory:
            samples=pathlib.Path(directory)/'samples';samples.mkdir()
            row=dict(rank=0,valid=True,trace_valid=True,coverage=1,region_definition='mpi_wtime_pair',mpi_wall_definition='pmpi_call_only')
            (samples/'perflow_comm_rank_0.work.json').write_text(json.dumps(row))
            with self.assertRaisesRegex(ValueError,'MPI wall definitions differ'):
                validate(dict(region_definition='mpi_wtime_pair'),directory)

    def test_collective_early_return_before_last_arrival_is_not_a_service_sample(self):
        inconsistent=[dict(function='MPI_Allreduce',start_s=1,duration_s=1.5),
                      dict(function='MPI_Allreduce',start_s=3,duration_s=.1)]
        self.assertLess(collective_service_s(inconsistent),0)

    def test_reduce_uses_root_completion(self):
        root=dict(function='MPI_Reduce',peer=0,start_s=1.0,duration_s=2.2)
        other=dict(function='MPI_Reduce',peer=0,start_s=3.0,duration_s=0.01)
        self.assertAlmostEqual(collective_service_s([root,other]),0.2)

    def test_compute_variability_preserves_phase_cost_and_is_reproducible(self):
        costs=[1,2,3,4]; phases=['a','b','a','b']; work=[1000000]*4
        profiles={'a':[0.5,1.5],'b':[0.5,1.5]}
        first=apply_variability(costs,phases,work,profiles,0)
        self.assertEqual(first,apply_variability(costs,phases,work,profiles,0))
        self.assertAlmostEqual(first[0]+first[2],4)
        self.assertAlmostEqual(first[1]+first[3],6)

    def test_unchanged_total_work_can_still_generate_more_dependency_wait(self):
        def run(work):
            traces=[[dict(function='MPI_Allreduce',bytes=8,work=t) for t in rank] for rank in work]
            return build_mpi_graph(traces,lambda r,e:e['work'],lambda r,e:0,lambda s,r,p:0,lambda e,p:0)[1]
        uniform=run([[1,1],[1,1]]); varying=run([[0.5,1.5],[1.5,0.5]])
        self.assertEqual(uniform['compute_s'],varying['compute_s'])
        self.assertEqual(uniform['program_s'],2)
        self.assertEqual(varying['program_s'],3)
        self.assertEqual(varying['communication_s'],[1,1])


if __name__=='__main__':unittest.main()
