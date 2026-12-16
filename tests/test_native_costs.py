import copy,pathlib,sys,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'python'))
from perflow.analysis.native_costs import fit_group,correction,calibrate


class NativeCostTest(unittest.TestCase):
    def rows(self):
        return [dict(repetition=rep,rank=rank,instructions=(rank+1)*1e9,
            reference_seconds=(rank+1)*.5,native_seconds=(rank+1)*.6*(1+noise),mpi_wait_s=1000*rank)
            for rep,noise in ((1,-.001),(2,0),(3,.001)) for rank in range(4)]

    def test_instruction_unit_cost_and_independent_repetition_gain(self):
        result=fit_group(self.rows())
        self.assertTrue(result['selected']);self.assertAlmostEqual(result['factor'],1.2)
        self.assertAlmostEqual(result['native_seconds_per_billion_instructions'],.6)
        self.assertAlmostEqual(result['reference_seconds_per_billion_instructions'],.5)
        self.assertLess(result['repeat_block_relative_rmse'],.01)

    def test_mpi_wait_measurements_never_change_compute_calibration(self):
        first=self.rows();second=copy.deepcopy(first)
        for row in second:row['mpi_wait_s']=1e9
        self.assertEqual(fit_group(first),fit_group(second))

    def test_cost_factors_interpolate_by_occupancy_and_keep_roles_separate(self):
        calibration=dict(anchors=[dict(function='MPI_Isend',role='bulk',load=8,factor=1.1,selected=True),
            dict(function='MPI_Isend',role='bulk',load=32,factor=1.3,selected=True)])
        self.assertAlmostEqual(correction(calibration,'MPI_Isend','bulk',20),1.2)
        self.assertEqual(correction(calibration,'MPI_Isend','origin',20),1)
        self.assertEqual(correction(calibration,'MPI_Wait','bulk',20),1)
        calibration['anchors'][0]['selected']=False
        self.assertAlmostEqual(correction(calibration,'MPI_Isend','bulk',20),1.15)

    def test_native_costs_cannot_use_heldout_computation(self):
        model=dict(mpi_wall_definition='pmpi_call_only',training_processes=[8,27,64])
        observations=dict(training_processes=[8,27,64],records=[dict(processes=125)])
        with self.assertRaisesRegex(ValueError,'Held-out'):calibrate(model,observations)
        with self.assertRaisesRegex(ValueError,'positive finite'):fit_group([dict(repetition=1,instructions=1e9,native_seconds=0,reference_seconds=1)])

    def test_calibration_changes_compute_unit_costs_without_fitting_service(self):
        model=dict(mpi_wall_definition='pmpi_call_only',training_processes=[8,27,64],local_api_s={'MPI_Wait':.1},
            collective_per_log2_s={'MPI_Allreduce':.2},transport_coefficients=[.3,.4],phases={
                'kernel':dict(instructions=dict(unit=1e9,coefficients=[1]),cache_misses=dict(unit=1,coefficients=[0]),
                    cost=dict(unit_cost_anchors=[dict(load=8,coefficients=[.5,0])]))})
        observations=dict(training_processes=[8,27,64],inputs=[],work_definition='instructions',time_definition='before MPI',records=[
            dict(processes=8,rank=1,repetition=rep,role='bulk',load=8,function='MPI_Wait',features=[1],phases=['kernel'],
                 instructions=1e9,native_seconds=.6) for rep in (1,2,3)])
        result=calibrate(model,observations)
        for field in ('local_api_s','collective_per_log2_s','transport_coefficients','phases'):self.assertEqual(result[field],model[field])
        self.assertNotIn('native_unit_cost_correction',model)
        self.assertAlmostEqual(correction(result['native_unit_cost_correction'],'MPI_Wait','bulk',8),1.2)


if __name__=='__main__':unittest.main()
