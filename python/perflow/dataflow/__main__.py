"""Generate and execute an analysis program from an independent workflow description."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from .codegen import compile_workflow


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workflow',type=Path,required=True)
    parser.add_argument('--bindings',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--generate-only',action='store_true')
    parser.add_argument('--parallel',action='store_true')
    args=parser.parse_args()
    output=args.output.resolve()
    if output.exists():parser.error('Output must be a new directory')
    spec=json.loads(args.workflow.read_text(encoding='utf-8'))
    bindings=json.loads(args.bindings.read_text(encoding='utf-8'))
    compile_workflow(spec,bindings,output/'generated')
    source=output/'generated/generated_analysis.py'
    print('GENERATED_ANALYSIS='+str(source),flush=True)
    if not args.generate_only:
        env=os.environ.copy();env['PYTHONPATH']=str(Path(__file__).resolve().parents[2])+os.pathsep+env.get('PYTHONPATH','')
        command=[sys.executable,str(source),'--output',str(output/'execution')]
        if args.parallel:command+=['--parallel']
        subprocess.run(command,env=env,check=True)


if __name__=='__main__':main()
