import pathlib,sys,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'python'))
from perflow.analysis.work_quantity_model import nnls,fit_quantity,predict_quantity,fit_cost,predict_cost,locality_load

class WorkQuantityModelTest(unittest.TestCase):
    def test_costs_cannot_be_negative(self):
        coefficients=nnls([[1,0],[0,1],[1,1]],[2,-1,1])
        self.assertGreaterEqual(min(coefficients),0)

    def test_geometric_neighbor_work_saturates(self):
        processes=[1,8,27,64]
        values=[300+1800*(1-p**(-1/3)) for p in processes]
        model=fit_quantity(processes,values,32)
        self.assertAlmostEqual(predict_quantity(model,125),1740,places=6)
        self.assertEqual(model['training_processes'],processes)

    def test_partial_locality_domain(self):
        self.assertEqual(locality_load(125,32,0),32)
        self.assertEqual(locality_load(125,32,124),29)
        self.assertAlmostEqual(locality_load(125,32),(3*32**2+29**2)/125)

    def test_work_to_cost_calibration(self):
        samples=[]
        for p in (1,8,27,64):
            for i in (1,2,3):
                load=locality_load(p,32)
                samples.append(dict(p=p,instructions=i*1e9,cache_misses=i*1e7,
                                    load=load,seconds=i*(0.25+0.01*load)))
        model=fit_cost(samples)
        prediction=predict_cost(model,2e9,2e7,locality_load(125,32))
        self.assertAlmostEqual(prediction,2*(0.25+0.01*locality_load(125,32)),places=6)
        self.assertNotIn(125,model['training_processes'])

if __name__=='__main__':unittest.main()
