"""Independent invariants for scaling and evidence-based hardware diagnosis."""
import copy
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'python'))
from perflow.analysis.bottlenecks import counters,scaling,diagnose

def rank(index=0):
    return dict(rank=index,host='test',cpu=index,valid=True,coverage=1.,affinity_count=1,scope='test',
        region_s=1.5,observer_s=.1,
        compute=dict(instructions=1000,cycles=2000,cache_misses=10,wall_s=1.,cpu_s=.9),
        mpi=dict(instructions=50,cycles=100,cache_misses=0,wall_s=.4,cpu_s=.2))

class EvidenceTests(unittest.TestCase):
    def test_strong_scaling_uses_baseline_and_process_ratio(self):
        report=scaling({8:[10.,14.],16:[6.,6.]},'strong')
        self.assertEqual(report['points'][1]['efficiency'],1.)
        self.assertEqual(report['points'][1]['ideal_s'],6.)
    def test_weak_scaling_has_constant_ideal(self):
        report=scaling({8:[10.,10.],16:[15.,15.]},'weak')
        self.assertAlmostEqual(report['points'][1]['efficiency'],2/3)
        self.assertTrue(report['exists'])
    def test_duplicate_missing_rank_and_cpu_rejected(self):
        for rows in ([rank(),rank()],[rank(1)],[rank(),dict(rank(1),cpu=0)]):
            with self.assertRaises(ValueError):counters(rows)
    def test_bad_coverage_and_accounting_rejected(self):
        for change in (dict(coverage=.98),dict(valid=False),dict(region_s=3.)):
            with self.assertRaises(ValueError):counters([dict(rank(),**change)])
    def test_cache_misses_alone_do_not_imply_hardware_bottleneck(self):
        metrics=counters([rank()]);metrics['ipc']=2.
        calibration=dict(compute=dict(ipc=2.,cache_mpki=.1),job_id='test')
        memory=next(r for r in diagnose(metrics,calibration) if r['kind']=='memory')
        self.assertEqual(memory['status'],'not_detected')
    def test_no_calibration_never_claims_hardware_cause(self):
        memory=next(r for r in diagnose(counters([rank()])) if r['kind']=='memory')
        self.assertEqual(memory['status'],'insufficient_evidence')
    def test_mpi_wait_not_mislabelled_network(self):
        communication=next(r for r in diagnose(counters([rank()])) if r['kind']=='communication')
        self.assertEqual(communication['status'],'detected')
        self.assertIn('网络',communication['limitation'])
    def test_global_ipc_uses_counter_sums(self):
        rows=[rank(),rank(1)];rows[1]['compute']['instructions']=3000
        result=counters(rows)
        self.assertEqual(result['ipc'],1.)
        self.assertEqual(result['cache_mpki'],5.)

if __name__=='__main__':unittest.main()
