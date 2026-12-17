"""Create node-local output directories or archive rank exports after MPI exit."""
import argparse,pathlib,socket,tarfile
p=argparse.ArgumentParser();p.add_argument('action',choices=['init','archive']);p.add_argument('--samples',required=True);p.add_argument('--numeric');p.add_argument('--shared',required=True);a=p.parse_args()
samples=pathlib.Path(a.samples)
if a.action=='init':
    samples.mkdir(parents=True,exist_ok=True)
    if a.numeric:pathlib.Path(a.numeric).mkdir(parents=True,exist_ok=True)
else:
    shared=pathlib.Path(a.shared);shared.mkdir(parents=True,exist_ok=True)
    hostname=socket.gethostname().split('.')[0]
    with tarfile.open(shared/(hostname+'.tar.gz'),'x:gz') as archive:
        for path in sorted(samples.iterdir()):
            if path.is_file():archive.add(path,arcname=path.name)
