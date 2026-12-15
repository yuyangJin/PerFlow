"""Summarize complete fresh two-stage checks without rerunning applications."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
from demo_common import ROOT, read, save, sha, verify_freeze


def main():
    if not os.environ.get('SLURM_JOB_ID'):
        raise RuntimeError('Summarize through Slurm')
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--jobs',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();jobs=read(args.jobs);rows=[]
    for case,ids in jobs.items():
        model=ROOT/'results/modelling'/case/f"model-{ids['model']}"
        validation=ROOT/'results/modelling'/case/f"validate-{ids['validate']}"
        frozen=verify_freeze(model)
        report=read(validation/'report.json');prospective=read(validation/'prospective.json')
        if report['case']!=case or report['freeze_sha256']!=sha(model/'freeze.json'):
            raise ValueError('Report/model mismatch: '+case)
        if not report['fresh_prospective_validation'] or not prospective['target_started_after_freeze']:
            raise ValueError('Expected new target executions: '+case)
        expected=frozen['configuration']['processes']
        repetitions=[]
        for rep in report['repetitions']:
            if len(rep['ranks'])!=expected or sorted(row['rank'] for row in rep['ranks'])!=list(range(expected)):
                raise ValueError('Incomplete rank coverage: '+case)
            if datetime.fromisoformat(rep['baseline']['started_utc'])<=datetime.fromisoformat(frozen['created_utc']):
                raise ValueError('Target started before prediction freeze: '+case)
            repetitions.append(dict(repetition=rep['repetition'],baseline_s=rep['baseline']['application_s'],
                reference_s=rep['reference']['application_s'],observed=rep['observed'],
                error_pct=rep['error_pct'],reference_overhead_pct=rep['reference_overhead_pct'],
                time_accuracy_passed=rep['time_accuracy_passed'],reference_quality_passed=rep['reference_quality_passed']))
        row=dict(case=case,model_job=ids['model'],validation_job=ids['validate'],
            configuration=frozen['configuration'],script_completed=True,fresh_independent_validation=True,
            timing=read(model/'timing.json'),validation_and_export_s=report['validation_and_export_s'],
            accuracy_passed=all(rep['time_accuracy_passed'] for rep in report['repetitions']),
            reference_quality_passed=all(rep['reference_quality_passed'] for rep in report['repetitions']),
            acceptance_passed=report['passed'],repetitions=repetitions,
            report=str(validation/'report.html'),timeline=report.get('timeline'))
        rows.append(row)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    save(args.output,dict(all_scripts_completed=True,cases=rows))
    markdown=['# Four-case fresh two-stage check','',
        '| Case | Model job | Validation job | Model ready (s) | Prediction (s) | Total stage 1 (s) | Script | Accuracy | Reference |',
        '| --- | ---: | ---: | ---: | ---: | ---: | --- | --- | --- |']
    for row in rows:
        p=row['timing']['phases']
        markdown.append(f"| {row['case']} | {row['model_job']} | {row['validation_job']} | {p['model_ready_s']:.3f} | {p['prediction_and_save_s']:.3f} | {p['first_prediction_ready_s']:.3f} | complete | {row['accuracy_passed']} | {row['reference_quality_passed']} |")
    args.output.with_suffix('.md').write_text('\n'.join(markdown)+'\n')
    print('FOUR_CASE_SUMMARY='+str(args.output),flush=True)
    print('\n'.join(markdown),flush=True)


if __name__=='__main__':main()
