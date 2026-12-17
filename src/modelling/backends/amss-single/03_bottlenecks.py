"""Indicator 3: actual AMSS source hotspots, balance, scaling and MPI causes."""
import argparse
import pathlib
from collect import read_run
from reports import frozen, diagnosis, scaling
from predict import save
from perflow.analysis.profile import load_profile, hotspots, balance
if __name__=='__main__':
    p=argparse.ArgumentParser()
    for key in ('training','target','model','executable','output'):p.add_argument('--'+key,required=True)
    a=p.parse_args();parameters,_,_=frozen(a.model);profile=load_profile(pathlib.Path(a.target)/'adaptive/measurement',a.executable)
    result=dict(hotspots=hotspots(profile),sample_balance=balance(profile),
        component_diagnosis=diagnosis(parameters,read_run(pathlib.Path(a.target)/'trace',True),a.executable),
        strong_scalability=scaling(a.training,a.target))
    save(a.output,result);print('AMSS_SOURCE_BALANCE_SCALABILITY_AND_WAIT_ANALYSIS_COMPLETE')
