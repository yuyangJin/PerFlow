"""Small-scale configurations obey application decomposition and timing rules."""
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'examples/analysis'))
from collect import APPS,SCALES,LARGE_SCALES,prepare,sweep_grid,validate_scales,native_time

class SmallScaleTests(unittest.TestCase):
    def test_defaults_have_three_or_more_scales(self):
        for app in APPS:
            self.assertGreaterEqual(len(SCALES[app]),3)
            self.assertEqual(SCALES[app][0],1)
            validate_scales(app,SCALES[app])
            if app!='lulesh':self.assertLessEqual(max(SCALES[app]),9)
    def test_lulesh_uses_the_first_three_cubes(self):
        self.assertEqual(SCALES['lulesh'],[1,8,27])
        for scales in ([1,2,8],[0,1,8],[-1,1,8]):
            with self.assertRaises(ValueError):validate_scales('lulesh',scales)
    def test_square_sweep_grids_preserve_global_workload(self):
        with tempfile.TemporaryDirectory() as directory:
            for processes in (1,4,9):
                root=Path(directory)/str(processes);prepare('sweep3d',root,processes)
                lines=(root/'input').read_text().splitlines()
                i,j,*_=map(int,lines[0].split())
                self.assertEqual(i*j,processes);self.assertEqual(i,j)
                self.assertEqual(lines[1],'96 96 96 6 1')
    def test_old_sweep_cases_remain_supported(self):
        self.assertEqual(sweep_grid(8),(2,4));self.assertEqual(sweep_grid(16),(4,4))
        self.assertEqual(sweep_grid(25),(5,5))
        self.assertEqual(sweep_grid(121),(11,11))
        with self.assertRaises(ValueError):sweep_grid(3)
    def test_invalid_sequences_rejected_before_submit(self):
        for scales in ([1],[1,1,4],[8,4,1],[0,1,4]):
            with self.assertRaises(ValueError):validate_scales('hpcg',scales)
    def test_high_precision_lulesh_marker(self):
        text='Problem size = 30\nIteration count = 300\nGrind time (us/z/c) = 2.00000000\nElapsed time = 16\n'
        self.assertAlmostEqual(native_time('lulesh',None,text),16.2)
    def test_unrelated_native_marker_unchanged(self):
        self.assertEqual(native_time('amss',None,'This run used 4.81234 seconds'),4.81234)
    def test_extended_cases_stay_on_one_node_and_do_not_repeat_small_scales(self):
        for app,scales in LARGE_SCALES.items():
            validate_scales(app,scales)
            self.assertFalse(set(scales)&set(SCALES[app]))
        self.assertEqual(max(LARGE_SCALES['lulesh']),125)
        self.assertEqual(max(LARGE_SCALES['sweep3d']),121)
        for app in ('amss','hpcg','lammps'):self.assertEqual(max(LARGE_SCALES[app]),128)

if __name__=='__main__':unittest.main()
