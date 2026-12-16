"""Submit reproducible application analysis; each app gets an exclusive node."""
import argparse
import importlib.util
from pathlib import Path
from collect import APPS, SCALES, LARGE_SCALES, validate_scales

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
    a = p.parse_args()
    if a.app == 'all' and a.scales:
        p.error('--scales requires a single application')
    if a.large and a.scales:p.error('--large and --scales cannot be combined')
    for app in APPS if a.app == 'all' else (a.app,):
        scales = a.scales or (LARGE_SCALES if a.large else SCALES)[app]
        try:validate_scales(app,scales)
        except ValueError as error:p.error(str(error))
        args = ['--app', app, '--repetitions', a.repetitions, '--hz', a.hz, '--scales', *scales]
        print('APP=' + app, flush=True)
        prepare.submit('analysis-' + app, HERE / 'collect.py', args, cores=1, tasks=max(scales))
