"""Generated analyses must preserve graph semantics, isolate writes and execute fresh code."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'python'))
from perflow.dataflow.codegen import compile_workflow,normalize


def fixture():
    return dict(schema=1,name='GeneratedControlRead',inputs=dict(directory='path'),nodes=[
        dict(id='source',operation='load_sampling_results',parameters=dict(directory={'$input':'directory'},executables={})),
        dict(id='report',operation='report_analysis',parameters=dict(input_types=dict(data='SamplingCollection')))],
        edges=[{'from':'source.collection','to':'report.data'}],outputs=dict(analysis='report.report'))


class CodeGenerationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.input=self.root/'input';self.input.mkdir();self.protocol=self.input/'protocol.json'
        self.protocol.write_text('{"revision":1}')
        self.spec=fixture();self.bindings=dict(directory=str(self.input))
    def generate(self,spec=None):return compile_workflow(spec or self.spec,self.bindings,self.root/'generated')
    def execute(self,name='execution'):
        env=os.environ.copy();env['PYTHONPATH']=str(ROOT/'python')
        return subprocess.run([sys.executable,str(self.root/'generated/generated_analysis.py'),'--output',str(self.root/name)],env=env,text=True,capture_output=True)
    def test_concrete_node_constructors_and_wiring_are_generated(self):
        manifest=self.generate();text=(self.root/'generated/generated_analysis.py').read_text()
        self.assertIn('ops.SamplingCollectionNode',text);self.assertIn('graph.connect(node_source, node_report',text)
        self.assertEqual((manifest['nodes'],manifest['edges']),(2,1))
    def test_generated_program_executes_and_observes_changed_input(self):
        self.generate();first=self.execute();self.assertEqual(first.returncode,0,first.stderr)
        self.protocol.write_text('{"revision":2}');second=self.execute('second');self.assertEqual(second.returncode,0,second.stderr)
        def revision(name):return json.loads((self.root/name/'results.json').read_text())['outputs']['analysis']['parts']['data']['protocol']['revision']
        self.assertEqual(revision('execution'),1);self.assertEqual(revision('second'),2)
        record=json.loads((self.root/'second/execution.json').read_text())
        self.assertTrue(record['passed']);self.assertTrue(all(n['state']=='completed' for n in record['nodes']))
    def test_missing_and_mistyped_bindings_rejected(self):
        for bindings in ({},dict(directory=8),dict(directory='x',extra='y')):
            with self.assertRaises(ValueError):normalize(self.spec,bindings)
    def test_unknown_operation_rejected(self):
        self.spec['nodes'][0]['operation']='os.system'
        with self.assertRaisesRegex(ValueError,'Unsupported'):self.generate()
        self.assertFalse((self.root/'generated').exists())
    def test_unknown_constructor_parameter_rejected(self):
        self.spec['nodes'][0]['parameters']['typo']=1
        with self.assertRaisesRegex(ValueError,'parameters'):self.generate()
    def test_duplicate_node_rejected(self):
        self.spec['nodes'].append(copy.deepcopy(self.spec['nodes'][0]))
        with self.assertRaisesRegex(ValueError,'Duplicate node'):self.generate()
    def test_bad_port_type_and_duplicate_target_rejected(self):
        self.spec['nodes'][1]['parameters']['input_types']['data']='PredictionReport'
        with self.assertRaisesRegex(ValueError,'type mismatch'):self.generate()
        self.spec=fixture();self.spec['edges'].append(copy.deepcopy(self.spec['edges'][0]))
        with self.assertRaisesRegex(ValueError,'Multiple edges'):self.generate()
    def test_cycle_and_missing_input_rejected_before_execution(self):
        spec=dict(schema=1,name='cycle',inputs={},nodes=[dict(id=n,operation='report_analysis',parameters=dict(input_types=dict(x='AnalysisReport'))) for n in ('a','b')],
            edges=[{'from':'a.report','to':'b.x'},{'from':'b.report','to':'a.x'}],outputs=dict(result='a.report'))
        with self.assertRaisesRegex(ValueError,'cycle'):normalize(spec,{})
        self.spec['edges']=[]
        with self.assertRaisesRegex(ValueError,'unconnected'):self.generate()
    def test_literal_text_cannot_become_python_code(self):
        self.bindings['directory']="name');raise RuntimeError('injected')#"
        self.generate();text=(self.root/'generated/generated_analysis.py').read_text()
        self.assertIn('json.loads(',text)
        compile(text,'generated','exec')
    def test_application_path_cannot_be_used_as_analysis_output(self):
        self.spec['nodes'][1]['parameters']['output_path']=str(self.protocol)
        with self.assertRaisesRegex(ValueError,'explicit \$output'):self.generate()
        self.assertEqual(self.protocol.read_text(),'{"revision":1}')
        self.spec['nodes'][1]['parameters']['output_path']={'$output':'../application.cpp'}
        with self.assertRaisesRegex(ValueError,'inside'):self.generate()
    def test_explicit_output_artifact_stays_in_execution_directory(self):
        self.spec['nodes'][1]['parameters']['output_path']={'$output':'reports/analysis.json'}
        self.generate();result=self.execute();self.assertEqual(result.returncode,0,result.stderr)
        self.assertTrue((self.root/'execution/reports/analysis.json').is_file())
    def test_changed_generated_source_is_not_accepted(self):
        self.generate();path=self.root/'generated/generated_analysis.py';path.write_text(path.read_text()+'\n# changed\n')
        result=self.execute();self.assertNotEqual(result.returncode,0);self.assertIn('compilation manifest',result.stderr)
    def test_failed_node_does_not_run_report(self):
        self.generate();self.protocol.unlink();result=self.execute();self.assertNotEqual(result.returncode,0)
        record=json.loads((self.root/'execution/failure.json').read_text())
        self.assertEqual([n['state'] for n in record['nodes']],['failed','pending'])
        self.assertFalse((self.root/'execution/results.json').exists())
    def test_changed_application_descriptor_is_rejected(self):
        sys.path.insert(0,str(ROOT/'examples/pattern'))
        from pattern_demo import sha,verify_archived_file
        path=self.input/'build-manifest.json';path.write_text('{"executable":"original"}')
        expected={path.name:dict(bytes=path.stat().st_size,sha256=sha(path))}
        verify_archived_file(self.input,path,expected)
        path.write_text('{"executable":"changed"}')
        with self.assertRaisesRegex(ValueError,'checksum mismatch'):verify_archived_file(self.input,path,expected)
    def test_missing_highest_rank_cannot_silently_reduce_the_case_size(self):
        sys.path.insert(0,str(ROOT/'examples/pattern'))
        from pattern_demo import sha,verify_profile_directory
        samples=self.input/'samples';samples.mkdir();expected={}
        for rank in (0,1):
            for suffix in ('.pflw','.libmap'):
                path=samples/('perflow_mpi_rank_'+str(rank)+suffix);path.write_bytes(b'archived bytes')
                expected[str(path.relative_to(self.input))]=dict(bytes=path.stat().st_size,sha256=sha(path))
        verify_profile_directory(self.input,samples,expected)
        (samples/'perflow_mpi_rank_1.pflw').unlink();(samples/'perflow_mpi_rank_1.libmap').unlink()
        with self.assertRaisesRegex(ValueError,'file set'):verify_profile_directory(self.input,samples,expected)


if __name__=='__main__':unittest.main()
