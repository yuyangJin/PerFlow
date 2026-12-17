"""Initialize node-local paths or archive exports, one invocation per node."""
import argparse
from pathlib import Path
import socket
import tarfile
parser=argparse.ArgumentParser();parser.add_argument('action',choices=['init','archive']);parser.add_argument('--local',type=Path,required=True);parser.add_argument('--shared',type=Path,required=True);args=parser.parse_args()
if args.action=='init':args.local.mkdir(parents=True,exist_ok=True)
else:
    args.shared.mkdir(parents=True,exist_ok=True)
    with tarfile.open(args.shared/(socket.gethostname().split('.')[0]+'.tar.gz'),'x:gz') as stream:
        for path in sorted(args.local.iterdir()):
            if path.is_file():stream.add(path,arcname=path.name)
