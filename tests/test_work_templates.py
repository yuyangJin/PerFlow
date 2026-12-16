import pathlib,sys,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'python'))
from perflow.analysis.work_templates import coordinates,material_work,generate,fit_phase_work,phase_work
from perflow.analysis.dependency_model import build_mpi_graph


class WorkTemplateTest(unittest.TestCase):
    def test_cache_work_uses_calibrated_locality_occupancy(self):
        samples=[dict(p=p,load=load,features=[1,work],value=work*load)
                 for p,load in ((8,8),(27,27),(64,32)) for work in (1,2,3)]
        model=fit_phase_work(samples)
        self.assertAlmostEqual(phase_work(model,[1,2],29),58)
        self.assertAlmostEqual(phase_work(model,[1,2],32),64)

    def test_material_partition_is_deterministic_and_conserves_elements(self):
        first=material_work(17)
        self.assertEqual(first,material_work(17))
        self.assertEqual(sum(first['region_elements']),27000)
        self.assertGreaterEqual(first['weighted_elements'],27000)
        self.assertLessEqual(first['weighted_elements'],540000)
        self.assertNotEqual(first,material_work(18))

    def test_generated_neighbors_match_and_complete_without_target_trace(self):
        prototypes=[]
        for rank in range(27):
            xyz=coordinates(rank,3); peers=[]
            for dim in range(3):
                for direction in (-1,1):
                    new=list(xyz);new[dim]+=direction
                    if 0<=new[dim]<3: peers.append(new[0]+3*new[1]+9*new[2])
            events=[]
            for function in ('MPI_Irecv','MPI_Isend'):
                for peer in peers:
                    identity=len(events)+1
                    events.append(dict(event=identity,function=function,phase='body',peer=peer,tag=1,bytes=100,
                        request_id=identity,completed_requests=[],compute_instructions=1,compute_cache_misses=0,compute_s=1,compute_cpu_s=1))
            events.append(dict(event=len(events)+1,function='MPI_Waitall',phase='body',peer=-1,tag=-1,bytes=0,
                request_id=0,completed_requests=list(range(1,len(events)+1)),compute_instructions=1,compute_cache_misses=0,compute_s=1,compute_cpu_s=1))
            prototypes.append(events)
        constant=dict(unit=1,coefficients=[1,0,0,0,0,0])
        traces,quantities=generate(prototypes,27,64,{'body':dict(instructions=constant,cache_misses=constant)},32)
        graph,result=build_mpi_graph(traces,lambda r,e:e['compute_instructions'],lambda r,e:0,
                                    lambda s,r,p:0,lambda e,p:0)
        self.assertEqual(result['messages'],6*4*4*3)
        self.assertTrue(all(abs(t-1)<1e-10 for t in result['compute_s']))
        self.assertEqual(len(traces),64)


if __name__=='__main__':unittest.main()
