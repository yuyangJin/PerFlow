"""Check archive boundaries, immutable artifacts and existing-model equivalence."""
import argparse
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from demo_common import prepare_inputs,verify_freeze,save,sha,read


class Boundaries(unittest.TestCase):
    def test_prepared_raw_training_is_checked_before_it_is_linked(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);prepared=root/'training.prepared';prepared.mkdir()
            raw=prepared/'events.bin';raw.write_bytes(b'complete raw event fixture')
            manifest=dict(target_measurements_included=False,files=[dict(path='events.bin',sha256=sha(raw))],
                prepared_raw_training=dict(models_included=False,predictions_included=False,
                    all_events_retained=True,original_raw_files_retained=True,source_archive_sha256='source-sha'))
            def seal():
                save(prepared/'manifest.json',manifest)
                prepared.with_name(prepared.name+'.sha256').write_text(sha(prepared/'manifest.json')+'\n')
            seal()
            prepare_inputs(prepared,root/'valid-inputs')
            self.assertEqual((root/'valid-inputs/events.bin').read_bytes(),raw.read_bytes())
            raw.write_bytes(b'changed raw events')
            with self.assertRaises(ValueError):prepare_inputs(prepared,root/'tampered-inputs')
            self.assertFalse((root/'tampered-inputs').exists())
            raw.write_bytes(b'complete raw event fixture')
            manifest['target_measurements_included']=True;seal()
            with self.assertRaises(ValueError):prepare_inputs(prepared,root/'target-inputs')

    def test_changed_artifact_asset_and_algorithm_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);(root/'inputs/assets').mkdir(parents=True);(root/'source-snapshot').mkdir()
            asset=root/'inputs/assets/probe.so';asset.write_bytes(b'original probe')
            source=root/'source-snapshot/algorithm.py';source.write_text('original algorithm\n')
            prediction=root/'prediction.json';save(prediction,dict(value=1))
            save(root/'inputs/manifest.json',dict(files=[dict(path='assets/probe.so',sha256=sha(asset))]))
            save(root/'freeze.json',dict(artifacts=[dict(path='prediction.json',sha256=sha(prediction))],
                algorithm_sources=[dict(path='nonexistent-working-tree.py',snapshot='source-snapshot/algorithm.py',sha256=sha(source))],
                input_manifest_sha256=sha(root/'inputs/manifest.json'),target_data_read=False))
            verify_freeze(root)
            for path in (prediction,asset,source):
                original=path.read_bytes();path.write_bytes(original+b'changed')
                with self.assertRaises(ValueError):verify_freeze(root)
                path.write_bytes(original)
            verify_freeze(root)

    def test_archive_cannot_write_outside_inputs_or_include_target_data(self):
        for name,target in [('../escape',False),('manifest.json',True)]:
            with self.subTest(name=name),tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary);archive=root/'training.tar.gz'
                payload=json.dumps(dict(target_measurements_included=target,files=[])).encode()
                with tarfile.open(archive,'w:gz') as stream:
                    item=tarfile.TarInfo(name);item.size=len(payload);stream.addfile(item,io.BytesIO(payload))
                (root/'training.sha256').write_text(sha(archive)+'  training.tar.gz\n')
                with self.assertRaises(ValueError):prepare_inputs(archive,root/'inputs')
                self.assertFalse((root/'escape').exists())


def main():
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Execute checks through Slurm')
    parser=argparse.ArgumentParser();parser.add_argument('--model',type=Path,action='append',default=[])
    parser.add_argument('--platform',type=Path);parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Boundaries))
    if not result.wasSuccessful():raise RuntimeError('Archive/freeze boundary checks failed')
    references={'amss-single':'amss-results/7492/prediction.json','lulesh-single':'goal-results/7344/prediction-P125.json',
        'lulesh-multi':'multinode-time-results/7522/model/lulesh-prediction.json'}
    records=[]
    for directory in args.model:
        frozen=verify_freeze(directory);case=frozen['case']
        record=dict(case=case,model=str(directory),freeze_verified=True)
        if case in references:
            if not args.platform:raise ValueError('Equivalence checks need --platform')
            expected=read(args.platform/references[case]);actual=read(directory/'prediction.json')
            record.update(exact_json_equal=actual==expected,reference_sha256=sha(args.platform/references[case]))
            record['numeric_fields_equal']={key:value for key,value in actual.items() if key!='model_sha256'}=={key:value for key,value in expected.items() if key!='model_sha256'}
            if actual!=expected:
                record['differing_top_level_keys']=[key for key in actual.keys()|expected.keys() if actual.get(key)!=expected.get(key)]
            if not record['numeric_fields_equal']:raise ValueError('New prediction numerical fields differ from frozen reference: '+case)
        records.append(record)
    save(args.output,dict(boundary_tests_passed=True,predictions=records,existing_predictions_read_only_after_new_predictions_produced=True))
    print('MODELLING_CONTRACT_CHECK',json.dumps(records),flush=True)


if __name__=='__main__':main()
