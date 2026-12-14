import pathlib,sys,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'python'))
from perflow.analysis.work_mix import instruction_mix,fit_mix_cost,mix_cost,predict_mix_cost,calibrate_phase_mix


class WorkMixTest(unittest.TestCase):
    def test_distinct_instruction_mix_costs_predict_new_work(self):
        rows=[dict(instruction_mix=[bulk*1e9,material*1e9],seconds=bulk*.2+material*.5)
              for bulk,material in ((2,1),(1,3),(4,2))]
        costs=fit_mix_cost(rows)
        self.assertAlmostEqual(mix_cost(costs,[5e9,7e9]),4.5)
        same_total=mix_cost(costs,[9e9,3e9])
        self.assertNotAlmostEqual(same_total,4.5)

    def test_instruction_partition_conserves_total_and_occupancy_interpolates(self):
        work=instruction_mix(dict(unit=1e9,coefficients=[2,3,4]),[1,2,3])
        self.assertEqual(work,[14e9,6e9])
        model=dict(unit_cost_anchors=[dict(load=8,coefficients=[.2,.5]),dict(load=32,coefficients=[.4,.7])])
        self.assertAlmostEqual(predict_mix_cost(model,[1e9,2e9],20),1.5)
        self.assertAlmostEqual(predict_mix_cost(model,[1e9,2e9],64),1.8)

    def test_rank_block_validation_selects_real_mixture_not_vanishing_work(self):
        quantity=dict(unit=1e9,coefficients=[1,1]);rows=[]
        for repetition in range(3):
            for rank in range(12):
                bulk=1+rank%3;material=1+rank//3
                rows.append(dict(rank=rank,p=27,features=[bulk,material],instructions=(bulk+material)*1e9,
                    cache_misses=(bulk+material)*1e8,load=27,seconds=.2*bulk+.8*material))
        result=calibrate_phase_mix(rows,quantity)
        self.assertTrue(result['selected']);self.assertLess(result['rank_block_rmse'],1e-10)
        tiny=calibrate_phase_mix(rows,dict(unit=1e9,coefficients=[1,1e-9]))
        self.assertFalse(tiny['selected'])


if __name__=='__main__':unittest.main()
