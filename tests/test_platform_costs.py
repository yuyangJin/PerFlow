import pathlib,sys,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'python'))
from perflow.analysis.platform_costs import domain_load,link_class,transfer_time


class PlatformCostTest(unittest.TestCase):
    def layout(self):
        return [dict(host='node',socket=s,numa=n,cpu=c) for s,n,c in ((0,0,0),(0,0,1),(0,1,32),(1,2,64))]

    def test_numa_and_socket_are_distinct_from_node(self):
        layout=self.layout()
        self.assertEqual(link_class(layout,0,1),'same_numa')
        self.assertEqual(link_class(layout,0,2),'same_socket')
        self.assertEqual(link_class(layout,0,3),'cross_socket')
        self.assertEqual(domain_load(layout,0),2)
        layout[3]['host']='other_node'
        self.assertEqual(link_class(layout,0,3),'cross_node')

    def test_only_incremental_service_is_added_for_new_class(self):
        calibration={'classes':{name:{'service_table':[dict(bytes=8,median_oneway_s=value)]}
                     for name,value in (('same_numa',5e-6),('same_socket',8e-6),('cross_socket',12e-6))}}
        model=dict(placements={'4':self.layout()},transport_coefficients_by_class={'same_numa':[1e-6,0],'same_socket':[2e-6,0]},
                   link_calibration=calibration)
        self.assertAlmostEqual(transfer_time(model,4,0,2,8),2e-6)
        self.assertAlmostEqual(transfer_time(model,4,0,3,8),6e-6)
        model['placements']['4'][3]['host']='other_node'
        with self.assertRaisesRegex(ValueError,'Cross-node'):transfer_time(model,4,0,3,8)


if __name__=='__main__':unittest.main()
