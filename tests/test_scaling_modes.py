"""Check decomposition invariants and detect actual-input/declared-work mismatches."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'examples/analysis'))
from collect import APPS,SCALES,LARGE_SCALES,prepare
from scaling_cases import case_for,validate_series,check_actual_input


class ScalingModeTests(unittest.TestCase):
    def test_full_strong_and_weak_series(self):
        for app in APPS:
            scales=sorted(SCALES[app]+LARGE_SCALES[app])
            for mode in ('strong','weak'):
                cases=[case_for(app,p,mode) for p in scales]
                validate_series(cases)
                self.assertEqual(cases[-1]['processes'],max(scales))

    def test_generated_inputs_match_both_modes_at_all_scales(self):
        with tempfile.TemporaryDirectory() as temp:
            for app in APPS:
                for mode in ('strong','weak'):
                    for p in sorted(SCALES[app]+LARGE_SCALES[app]):
                        path=Path(temp)/app/mode/str(p)
                        flags=prepare(app,path,p,mode)
                        (path/'run.json').write_text(json.dumps(dict(command=['mpirun','-n',str(p),'binary',*flags],processes=p)))
                        case=case_for(app,p,mode)
                        self.assertEqual(check_actual_input(path,case)['work_units'],case['work_units'])

    def test_input_tampering_is_detected_without_trusting_problem_json(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'case';flags=prepare('amss',path,8,'weak')
            (path/'run.json').write_text(json.dumps(dict(command=['binary',*flags],processes=8)))
            file=path/'case.input';file.write_text(file.read_text().replace('ABE::Steps = 36','ABE::Steps = 37'))
            with self.assertRaises(ValueError):check_actual_input(path,case_for('amss',8,'weak'))

    def test_invalid_workload_invariants_are_rejected(self):
        for mode in ('strong','weak'):
            cases=[case_for('lulesh',p,mode) for p in (1,8,27)]
            bad=copy.deepcopy(cases);key='work_units' if mode=='strong' else 'work_units_per_process'
            bad[-1][key]+=1
            with self.assertRaises(ValueError):validate_series(bad)

    def test_hpcg_never_relies_on_silent_minimum_size_clamping(self):
        for p in (1,2,4,8,16,32,64,128):
            case=case_for('hpcg',p,'strong')
            self.assertGreaterEqual(min(case['local_grid']),16)
            self.assertEqual(case['work_units'],128*64*64)

    def test_existing_inputs_stay_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            self.assertEqual(prepare('lulesh',root/'lulesh',8),['-s','30','-i','300'])
            self.assertEqual(prepare('hpcg',root/'hpcg',8),['--nx=32','--ny=32','--nz=32','--rt=0'])
            prepare('sweep3d',root/'sweep3d',9)
            self.assertEqual((root/'sweep3d/input').read_text().splitlines()[1],'96 96 96 6 1')


if __name__=='__main__':unittest.main()
