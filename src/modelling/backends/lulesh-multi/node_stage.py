"""Stage rank exports on each compute node, then archive outside the timed run."""
import argparse,pathlib,socket,tarfile
p=argparse.ArgumentParser();p.add_argument('action',choices=['init','archive']);p.add_argument('--local',required=True);p.add_argument('--shared',required=True)
a=p.parse_args();local=pathlib.Path(a.local);shared=pathlib.Path(a.shared)
if a.action=='init':local.mkdir(parents=True,exist_ok=True)
else:
    shared.mkdir(parents=True,exist_ok=True)
    with tarfile.open(shared/(socket.gethostname()+'.tar.gz'),'w:gz') as archive:
        for path in sorted(local.iterdir()):
            if path.is_file():archive.add(path,arcname=path.name)
