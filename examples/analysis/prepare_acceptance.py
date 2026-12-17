"""Prepare immutable per-application analysis inputs before third-party testing."""
import argparse
import importlib.util
from pathlib import Path
from acceptance_archive import prepare

HERE=Path(__file__).resolve().parent

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS)
    args=parser.parse_args()
    if args.worker:prepare(args.bundle,args.output)
    else:
        spec=importlib.util.spec_from_file_location('prepare_cli',HERE/'00_prepare.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        module.submit('prepare-acceptance',Path(__file__).resolve(),
            ['--worker','--bundle',args.bundle.resolve(),'--output',args.output.resolve()],
            cores=4,job_script=HERE/'acceptance.sbatch')

if __name__=='__main__':main()
