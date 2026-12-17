"""Experimental cooperative-progress policy from independent exchange probes.

This is a calibrated envelope, not an MPI standard guarantee. Probe results
describe send sets; treating the tested large messages as receiver-assisted
handshakes is an explicit hypothesis to validate on application training and
subsequently fresh held-out runs.
"""
import json,pathlib


def calibrate_progress(path):
    from .work_model import sha256_file
    path=pathlib.Path(path);probe=json.loads(path.read_text())
    if probe.get('is_prediction') is not False or not probe.get('unprofiled') or probe.get('cross_node_validated') is not False:
        raise ValueError('Progress calibration needs independent single-node unprofiled probes')
    groups={}
    for row in probe['results']:
        key=(row['processes'],row['pattern'],row['bytes'])
        if key in groups or row['eligible']<3 or not 0<=row['completed_before_delayed_peer']<=row['eligible']:
            raise ValueError('Invalid or duplicate progress calibration groups')
        groups[key]=row
    worlds=(8,27,64,125);patterns=('full26','face6','directed26')
    sizes=sorted({key[2] for key in groups})
    if set(groups)!={(p,pattern,size) for p in worlds for pattern in patterns for size in sizes}:
        raise ValueError('Incomplete process/topology calibration envelope')
    small=[];large=[]
    for size in sizes:
        rows=[groups.get((p,pattern,size)) for p in worlds for pattern in patterns]
        if any(row is None for row in rows):raise ValueError('Incomplete process/topology calibration envelope')
        fractions=[row['completed_before_delayed_peer']/row['eligible'] for row in rows]
        if min(fractions)>=.95:small.append(size)
        elif max(fractions)==0:large.append(size)
        else:raise ValueError('Mixed progress evidence requires a more detailed policy')
    if not small or not large or max(small)>=min(large):raise ValueError('No separated progress regimes')
    hosts={row['host'] for row in probe['rank_placement']}
    if len(hosts)!=1:raise ValueError('Progress policy is single-node only')
    return dict(schema=1,kind='receiver_mpi_handshake_hypothesis',host=next(iter(hosts)),
        known_processes=list(worlds),known_patterns=list(patterns),
        eager_send_sizes=small,receiver_assisted_sizes=large,
        input=dict(path=str(path.resolve()),sha256=sha256_file(path)),
        application_validation_required=True,cross_node_validated=False,
        caveat='Set-level evidence supports this tested-envelope hypothesis; it is not a universal per-message MPI guarantee')


def progress_required(policy,send,receive,processes):
    if processes not in policy['known_processes']:raise ValueError('Progress policy process count outside calibration')
    size=int(send['bytes'])
    if size in policy['receiver_assisted_sizes']:return True
    if size in policy['eager_send_sizes']:return False
    raise ValueError('Message size outside independent progress calibration')


def attach_progress(model,policy):
    from .work_model import sha256_file
    if not model.get('application','').startswith('LULESH'):
        raise ValueError('This progress policy is validated only with the LULESH topology adapter')
    layouts=model.get('placements',{})
    if not layouts or any(row['host']!=policy['host'] for layout in layouts.values() for row in layout):
        raise ValueError('Model and progress calibration must use the same single node')
    if any(int(p) not in policy['known_processes'] for p in layouts if int(p)>1):
        raise ValueError('Model placement is outside progress calibration')
    if sha256_file(policy['input']['path'])!=policy['input']['sha256']:
        raise ValueError('Progress calibration changed since loading')
    result=dict(model,transport_progress=policy)
    result['platform_inputs']=list(model.get('platform_inputs',[]))+[policy['input']]
    return result
