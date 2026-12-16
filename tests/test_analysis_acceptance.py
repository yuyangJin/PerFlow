"""Acceptance boundaries: immutable inputs and fresh computation instead of cached reports."""
import copy
import json
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'examples/analysis'))
import acceptance_archive as archive
import analysis_demo
import report
import verify
import original_viewer


def fixture(root):
    root.mkdir()
    for mode in ('strong','weak'):
        directory=root/'collections'/mode;directory.mkdir(parents=True)
        archive.save(directory/'protocol.json',dict(app='lulesh',scaling=mode))
        archive.save(directory/'collection-complete.json',dict(passed=True))
    assets=root/'assets';assets.mkdir();(assets/'post').write_bytes(b'frozen analyzer')
    reference=root/'reference';reference.mkdir();(reference/'old.json').write_text('invalid cached JSON; never load for analysis')
    value=dict(schema=1,case='lulesh',collections={mode:'collections/'+mode for mode in ('strong','weak')},
        post='assets/post',symbol_dependencies=[],files=[dict(path=str(p.relative_to(root)),bytes=p.stat().st_size,sha256=archive.sha(p))
        for p in sorted(root.rglob('*')) if p.is_file()])
    archive.save(root/'manifest.json',value)
    return value


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)/'archive'
        self.value=fixture(self.root)
    def test_sealed_reference_is_not_parsed_as_input(self):
        value,_=archive.validate(self.root,'lulesh',archive.sha(self.root/'manifest.json'))
        self.assertEqual(set(value['collections']),{'strong','weak'})
    def test_changed_file_rejected(self):
        (self.root/'reference/old.json').write_text('changed')
        with self.assertRaisesRegex(ValueError,'checksum'):archive.validate(self.root,'lulesh')
    def test_extra_file_rejected(self):
        (self.root/'new-cache.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'member set'):archive.validate(self.root,'lulesh')
    def test_wrong_case_or_pinned_manifest_rejected(self):
        with self.assertRaisesRegex(ValueError,'case/schema'):archive.validate(self.root,'amss')
        with self.assertRaisesRegex(ValueError,'pinned'):archive.validate(self.root,'lulesh','wrong-hash')
    def test_traversal_rejected(self):
        with self.assertRaisesRegex(ValueError,'relative path'):archive.inside(self.root,'../escape')
    def test_both_modes_required(self):
        del self.value['collections']['weak'];archive.save(self.root/'manifest.json',self.value)
        with self.assertRaisesRegex(ValueError,'Both strong and weak'):archive.validate(self.root,'lulesh')
    def test_symbol_dependency_changes_fail_before_analysis(self):
        self.value['symbol_dependencies']=[dict(original_path=str(self.root/'missing-ELF'),backup='assets/post',sha256='expected')]
        archive.save(self.root/'manifest.json',self.value)
        with self.assertRaisesRegex(ValueError,'symbol dependency'):archive.validate(self.root,'lulesh')


class FreshAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.base=Path(self.temp.name)
        self.root=self.base/'archive';self.manifest=fixture(self.root);self.output=self.base/'output'
    def result(self,source,**kwargs):
        self.assertIsNone(kwargs['point_reports'])
        return dict(schema=1,application='lulesh',protocol=dict(scaling=source.name),
            scales=[dict(processes=p) for p in (1,8,27)],reused_point_analysis=[],
            postprocessor_invocations=[[str(self.root/'assets/post'),'raw-trace'] for _ in range(4)])
    def test_real_entry_requests_all_points_and_ignores_cached_json(self):
        with mock.patch.dict(os.environ,SLURM_JOB_ID='fixture'),\
             mock.patch.object(report,'analyze',side_effect=self.result) as analyze,\
             mock.patch.object(verify,'verify',return_value=dict(passed=True)) as audit,\
             mock.patch.object(original_viewer,'export_report'),\
             mock.patch.object(analysis_demo.os,'sched_setaffinity'):
            result=analysis_demo.analyze_case('lulesh',self.root,self.output,workers=2)
        self.assertEqual(analyze.call_count,2)
        self.assertEqual(audit.call_args.kwargs['expected_apps'],{'lulesh'})
        self.assertEqual(result['postprocessor_invocations'],8)
        self.assertTrue(result['archive_unchanged'])
        self.assertFalse(result['cached_results_reused']);self.assertFalse(result['application_executed']);self.assertFalse(result['collector_executed'])
        self.assertTrue((self.output/'acceptance-complete.json').exists())
    def test_reused_point_cannot_pass_acceptance(self):
        def cached(*args,**kwargs):
            result=self.result(*args,**kwargs);result['reused_point_analysis']=[dict(processes=1)];return result
        with mock.patch.dict(os.environ,SLURM_JOB_ID='fixture'),\
             mock.patch.object(report,'analyze',side_effect=cached),\
             mock.patch.object(analysis_demo.os,'sched_setaffinity'):
            with self.assertRaisesRegex(ValueError,'freshly executing'):analysis_demo.analyze_case('lulesh',self.root,self.output,workers=2)
        self.assertFalse((self.output/'acceptance-complete.json').exists())
    def test_output_cannot_modify_input_archive(self):
        with mock.patch.dict(os.environ,SLURM_JOB_ID='fixture'):
            with self.assertRaisesRegex(ValueError,'outside'):analysis_demo.analyze_case('lulesh',self.root,self.root/'report')
    def test_frontend_prints_report_even_before_final_log_flush(self):
        self.output.mkdir()
        archive.save(self.output/'acceptance-complete.json',dict(passed=True,job_id='42',report='/output/report.html'))
        stream=io.StringIO()
        with mock.patch('sys.stdout',stream),mock.patch.object(analysis_demo.subprocess,'run') as status:
            analysis_demo.watch('42',self.output/'not-yet-flushed.log',self.output)
        self.assertIn('ANALYSIS_ACCEPTANCE_READY=/output/report.html',stream.getvalue())
        status.assert_not_called()


if __name__=='__main__':unittest.main()
