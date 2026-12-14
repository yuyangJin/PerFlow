import pathlib,sys,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'python'))
from perflow.analysis.work_roles import application_role,calibrate_origin_cost,predict_origin_cost
from perflow.analysis.work_model import variability_profiles_for_role,apply_variability


class WorkRolesTest(unittest.TestCase):
    def test_role_is_defined_by_application_geometry(self):
        self.assertEqual(application_role(0,125),'origin');self.assertEqual(application_role(1,125),'bulk')
        with self.assertRaisesRegex(ValueError,'geometry'):application_role(0,9)
        with self.assertRaisesRegex(ValueError,'geometry'):application_role(125,125)

    def test_cost_is_calibrated_from_work_and_independent_repetitions(self):
        quantity=dict(unit=1e9,coefficients=[2,0])
        phase=dict(instructions=quantity,cache_misses=quantity,instruction_mix_cost=dict(unit_cost_anchors=[
            dict(load=8,coefficients=[.2,.2]),dict(load=32,coefficients=[.4,.4])]))
        rows=[dict(rank=0,p=p,load=load,source_run='%d/%d'%(p,rep),features=[1,0],instructions=2e9,
                   seconds=2*cost*factor) for p,load,cost in ((8,8,.3),(64,32,.6)) for rep,factor in enumerate((.99,1,1.01))]
        model=calibrate_origin_cost(rows,phase)
        self.assertTrue(model['selected']);self.assertLess(model['repeat_block_rmse'],.02)
        self.assertAlmostEqual(predict_origin_cost(model,3e9,32),1.8)
        self.assertAlmostEqual(predict_origin_cost(model,3e9,20),1.35)
        self.assertFalse(calibrate_origin_cost([dict(row,rank=1) for row in rows],phase)['selected'])
        matched=[dict(row,seconds=2*(.2 if row['load']==8 else .4)) for row in rows]
        self.assertFalse(calibrate_origin_cost(matched,phase)['selected'])

    def test_role_variability_keeps_other_phases_and_preserves_work_cost(self):
        model=dict(compute_cost_variability=dict(a=[1],b=[.9,1.1]),
                   compute_cost_variability_by_role=dict(origin=dict(a=[.5,1.5])))
        origin=variability_profiles_for_role(model,'origin');bulk=variability_profiles_for_role(model,'bulk')
        self.assertEqual(origin['a'],[.5,1.5]);self.assertEqual(bulk['a'],[1]);self.assertEqual(origin['b'],bulk['b'])
        values=apply_variability([1,2,3],['a','b','a'],[1000000]*3,origin,0)
        self.assertAlmostEqual(values[0]+values[2],4);self.assertEqual(values[1],2)


if __name__=='__main__':unittest.main()
