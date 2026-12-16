"""Trace-only acceptance boundaries: incomplete inputs never invent metrics."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock

HERE=Path(__file__).resolve().parents[1]/'examples/analysis'
sys.path.insert(0,str(HERE))
import analyze_trace

def fixture(root,rank=0):
    raw=struct.pack('<IHBBQI',0x50464c57,1,0,0,1,128).ljust(64,b'\0')+struct.pack('<IIQQ',1,0,7,0x401000)
    (root/f'perflow_mpi_rank_{rank}.pflw').write_bytes(raw)
    name=b'/example/app'
    header=bytearray(64);struct.pack_into('<IH',header,0,0x504c4d50,1);struct.pack_into('<I',header,12,1)
    mapping=bytes(header)+struct.pack('<QQB7xII',0x400000,0x500000,1,len(name),0)+name
    (root/f'perflow_mpi_rank_{rank}.libmap').write_bytes(mapping)

class InputTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory();self.root=Path(self.temporary.name)
        self.addCleanup(self.temporary.cleanup)
    def test_complete_raw_trace(self):
        fixture(self.root);fixture(self.root,1)
        ranks,evidence=analyze_trace.raw_samples(self.root)
        self.assertEqual([row['rank'] for row in ranks],[0,1]);self.assertEqual(ranks[0]['weighted_samples'],7)
        self.assertEqual(len(evidence),4)
    def test_gap_and_missing_rank_zero(self):
        fixture(self.root,1)
        with self.assertRaisesRegex(ValueError,'complete rank'):analyze_trace.raw_samples(self.root)
    def test_missing_map(self):
        fixture(self.root);(self.root/'perflow_mpi_rank_0.libmap').unlink()
        with self.assertRaises(FileNotFoundError):analyze_trace.raw_samples(self.root)
    def test_truncated_trace(self):
        fixture(self.root);(self.root/'perflow_mpi_rank_0.pflw').write_bytes(b'invalid')
        with self.assertRaisesRegex(ValueError,'Truncated'):analyze_trace.raw_samples(self.root)
    def test_output_must_be_separate(self):
        args=argparse.Namespace(trace=self.root,output=self.root/'output',post=None,calibration=None,counter_trace=None,app=None)
        with mock.patch.dict(os.environ,SLURM_JOB_ID='test'):
            with self.assertRaisesRegex(ValueError,'outside'):analyze_trace.worker(args)
    def test_sample_occupancy_is_rank_normalized(self):
        tree=dict(node_id=0,name='[root]',children=[dict(node_id=1,name='kernel',children=[])])
        equal=dict(num_ranks=2,items=[dict(node_id=1,pct_nonzero=[[0,10.],[1,10.]])])
        skew=dict(num_ranks=2,items=[dict(node_id=1,pct_nonzero=[[0,10.],[1,50.]])])
        self.assertFalse(analyze_trace.sample_balance(tree,equal)['exists'])
        self.assertTrue(analyze_trace.sample_balance(tree,skew)['exists'])
    def test_raw_only_report_never_claims_hardware_or_scaling(self):
        trace=self.root/'input';trace.mkdir();fixture(trace)
        output=self.root/'output'
        def post(command,**kwargs):
            self.assertEqual(command[0],'existing-postprocessor')
            target=Path(command[-1]);target.mkdir(exist_ok=True)
            (target/'calltree.json').write_text(json.dumps(dict(node_id=0,name='[root]',total_samples=7,self_samples=0,children=[])))
            (target/'node_imbalance.json').write_text(json.dumps(dict(num_ranks=1,items=[])))
        with mock.patch.dict(os.environ,SLURM_JOB_ID='test'),mock.patch.object(analyze_trace.subprocess,'run',side_effect=post):
            result=analyze_trace.analyze_raw(trace,output,'existing-postprocessor')
        self.assertFalse(result['capabilities']['hardware']);self.assertFalse(result['capabilities']['scalability'])
        self.assertIsNone(result['scales'][0]['metrics']);self.assertEqual(result['overheads'],[])
        self.assertTrue((output/'viewer/bottlenecks-data.js').exists())
        self.assertTrue((output/'viewer/json_out/calltree.json').exists())
        standalone=(output/'report.html').read_text(encoding='utf-8')
        self.assertIn('window.PERFLOW_REPORT_BUNDLE = ',standalone)
        self.assertIn('id="treeRoot"',standalone)
        self.assertIn('id="imbalanceSubpanelsFused"',standalone)
        self.assertIn('id="hardwarePanel"',standalone)
        self.assertNotIn('src="bottlenecks',standalone)
        self.assertNotIn('href="bottlenecks.css"',standalone)

if __name__=='__main__':unittest.main()
