"""Check a complete accelerated rebuild against an existing reference run."""
import argparse
import json
import os
from pathlib import Path
import pickle
from demo_common import read, save, verify_freeze


def normalized_model(value):
    if isinstance(value, dict):
        # Input paths and storage format are provenance, not fitted parameters.
        return {key: normalized_model(item) for key, item in value.items()
                if key not in ('template_file', 'template_sha256', 'template_format', 'path')}
    if isinstance(value, list):
        return [normalized_model(item) for item in value]
    return value


def load_templates(directory, model):
    path = directory/model['template_file']
    if model.get('template_format') == 'pickle-v4':
        with path.open('rb') as stream:
            return pickle.load(stream)
    return read(path)


def main():
    if not os.environ.get('SLURM_JOB_ID'):
        raise RuntimeError('Check through Slurm')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference', type=Path, required=True)
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    verify_freeze(args.candidate)
    old_model, new_model = read(args.reference/'model.json'), read(args.candidate/'model.json')
    if normalized_model(old_model) != normalized_model(new_model):
        raise ValueError('Fitted model parameters differ')
    old_templates, new_templates = load_templates(args.reference, old_model), load_templates(args.candidate, new_model)
    if old_templates != new_templates:
        raise ValueError('Full event templates differ')
    old_prediction, new_prediction = read(args.reference/'prediction.json'), read(args.candidate/'prediction.json')
    old_prediction.pop('model_sha256', None)
    new_prediction.pop('model_sha256', None)
    if old_prediction != new_prediction:
        # Save differing fields without treating a tolerance as exact equality.
        differing = [key for key in old_prediction.keys() | new_prediction.keys()
                     if old_prediction.get(key) != new_prediction.get(key)]
        save(args.output, dict(passed=False, differing_prediction_fields=differing))
        raise ValueError('Full prediction differs: '+repr(differing))
    save(args.output, dict(passed=True, model_parameters_exact=True, templates_exact=True,
        full_prediction_exact=True, source_and_raw_inputs_verified=True,
        events=sum(map(len, new_templates)), reference=str(args.reference), candidate=str(args.candidate),
        reference_timing=read(args.reference/'timing.json'), candidate_timing=read(args.candidate/'timing.json'),
        stats=read(args.candidate/'prediction-summary.json')['stats']))
    print('NATIVE_EQUIVALENCE', json.dumps(read(args.output)), flush=True)


if __name__ == '__main__':
    main()
