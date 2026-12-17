"""Submit reproducible application analysis; each app gets an exclusive node."""
import argparse
import importlib.util
from pathlib import Path
from collect import APPS, SCALES, LARGE_SCALES, validate_scales
from scaling_cases import case_for, validate_series, NATIVE_MODES

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('prepare_cli', HERE / '00_prepare.py')
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)

if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--app', choices=(*APPS, 'all'), default='all')
    p.add_argument('--repetitions', type=int, default=2)
    p.add_argument('--scales', type=int, nargs='+')
    p.add_argument('--large', action='store_true',help='Add the remaining scales up to one physical node')
    p.add_argument('--hz', type=int, default=250)
    p.add_argument('--scaling', choices=('native','strong','weak','both','complement'), default='native',
                   help='native preserves archived inputs; complement collects the missing mode for each app')
    p.add_argument('--full',action='store_true',help='Collect small and large single-node scales together')
    a = p.parse_args()
    if a.repetitions<1 or a.hz<1:p.error('Positive repetitions and sampling frequency required')
    if a.app == 'all' and a.scales:
        p.error('--scales requires a single application')
    if sum(bool(v) for v in (a.large,a.full,a.scales))>1:p.error('--large, --full and --scales cannot be combined')
    jobs=[]
    for app in APPS if a.app == 'all' else (a.app,):
        scales = a.scales or (sorted(SCALES[app]+LARGE_SCALES[app]) if a.full else (LARGE_SCALES if a.large else SCALES)[app])
        try:validate_scales(app,scales)
        except ValueError as error:p.error(str(error))
        modes = ('strong','weak') if a.scaling=='both' else ((('strong' if NATIVE_MODES[app]=='weak' else 'weak'),) if a.scaling=='complement' else (a.scaling,))
        for mode in modes:
            if mode!='native':
                try:validate_series([case_for(app,n,mode) for n in scales])
                except ValueError as error:p.error(str(error))
            jobs.append((app,scales,mode))
    for app,scales,mode in jobs:
        args = ['--app', app, '--repetitions', a.repetitions, '--hz', a.hz, '--scaling',mode,'--scales', *scales]
        print('APP=' + app+' SCALING='+mode, flush=True)
        prepare.submit('analysis-' + app+('-'+mode if mode!='native' else ''), HERE / 'collect.py', args, cores=1, tasks=max(scales))
