"""Reject incompatible trace batches before composing scalability evidence."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'examples/analysis'))
from merge_collections import plan
from scaling_cases import case_for

def save(path,value):path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(value))
def batch(root,scales,steps=300,binary='same'):
    save(root/'protocol.json',dict(app='lulesh',scaling='weak',repetitions=2,timer_hz=250,scales=scales))
    save(root/'collection-complete.json',dict(passed=True))
    save(root/'build-manifest.json',dict(binaries=dict(lulesh=dict(path='/bin/lulesh',sha256=binary))))
    save(root/'hardware-calibration.json',dict(passed=True,platform='same'))
    for p in scales:
        for rep in (1,2):
            for mode in ('baseline-counter','counter','baseline-timer','timer'):
                save(root/f'P{p}/rep{rep}/{mode}/run.json',dict(app='lulesh',processes=p,exit_code=0,command=['mpirun','-n',str(p),'/bin/lulesh','-s','30','-i',str(steps)]))

class MergeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
    def test_disjoint_compatible_scales(self):
        a=self.root/'a';b=self.root/'b';batch(a,[1,8,27]);batch(b,[64,125])
        _,scales,_=plan([a,b]);self.assertEqual(sorted(scales),[1,8,27,64,125])
    def test_duplicate_scale_rejected(self):
        a=self.root/'a';b=self.root/'b';batch(a,[1,8]);batch(b,[8,27])
        with self.assertRaisesRegex(ValueError,'Duplicate'):plan([a,b])
    def test_changed_problem_rejected(self):
        a=self.root/'a';b=self.root/'b';batch(a,[1,8]);batch(b,[27],steps=600)
        with self.assertRaisesRegex(ValueError,'problem size'):plan([a,b])
    def test_changed_binary_rejected(self):
        a=self.root/'a';b=self.root/'b';batch(a,[1,8]);batch(b,[27],binary='different')
        with self.assertRaisesRegex(ValueError,'binary'):plan([a,b])
    def test_failed_input_rejected(self):
        a=self.root/'a';batch(a,[1,8,27]);save(a/'collection-complete.json',dict(passed=False))
        with self.assertRaisesRegex(ValueError,'Incomplete'):plan([a])
    def test_explicit_strong_batches_allow_changing_local_grid(self):
        a=self.root/'a';b=self.root/'b';batch(a,[1,8]);batch(b,[27])
        for root,counts in ((a,[1,8]),(b,[27])):
            protocol=json.loads((root/'protocol.json').read_text());protocol.update(scaling='strong',workload_policy='explicit-scaling-v1')
            save(root/'protocol.json',protocol)
            for p in counts:
                for file in (root/f'P{p}').rglob('run.json'):
                    row=json.loads(file.read_text());row['command'][-3]=str(case_for('lulesh',p,'strong')['local_grid'][0]);save(file,row)
        _,scales,_=plan([a,b]);self.assertEqual(sorted(scales),[1,8,27])
    def test_strong_and_weak_batches_cannot_be_merged(self):
        a=self.root/'a';b=self.root/'b';batch(a,[1,8]);batch(b,[27])
        protocol=json.loads((b/'protocol.json').read_text());protocol['scaling']='strong';save(b/'protocol.json',protocol)
        with self.assertRaises(ValueError):plan([a,b])

if __name__=='__main__':unittest.main()
