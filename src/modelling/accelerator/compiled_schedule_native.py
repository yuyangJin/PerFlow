"""Use the same compiled topology and a C++ numeric scheduler."""
from array import array
from contextlib import contextmanager
import ctypes
import hashlib
import os
from pathlib import Path
import subprocess
import time
from unittest.mock import patch
import weakref
from .compiled_schedule import CompiledSchedule

_LIBRARY=None


def library(stats):
    global _LIBRARY
    if _LIBRARY is not None:return _LIBRARY
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Compile and test through Slurm')
    from demo_common import ROOT
    source=Path(__file__).with_name('compiled_schedule.cpp')
    digest=hashlib.sha256(source.read_bytes()).hexdigest()[:20]
    cache=ROOT/'build/modelling-native';cache.mkdir(parents=True,exist_ok=True)
    target=cache/('compiled-schedule-'+digest+'.so')
    if not target.exists():
        started=time.monotonic();temporary=target.with_name(target.name+'.'+str(os.getpid()))
        subprocess.run(['g++','-std=c++17','-O3','-ffp-contract=off','-shared','-fPIC',str(source),'-o',str(temporary)],check=True)
        temporary.replace(target);stats['multi_schedule_compile_s']=time.monotonic()-started
    result=ctypes.CDLL(str(target));ip=ctypes.POINTER(ctypes.c_int);dp=ctypes.POINTER(ctypes.c_double)
    result.pf_schedule_create.argtypes=[ctypes.c_int,ip,ip,ip,ip,ip,ip,ctypes.c_int]
    result.pf_schedule_create.restype=ctypes.c_void_p
    result.pf_schedule_solve.argtypes=[ctypes.c_void_p,dp,dp,dp];result.pf_schedule_solve.restype=ctypes.c_int
    result.pf_schedule_destroy.argtypes=[ctypes.c_void_p]
    result.pf_schedule_destroy.restype=None
    _LIBRARY=result
    return result


def int_buffer(values):
    values=array('i',values)
    if values.itemsize!=4:raise RuntimeError('Scheduler requires 32-bit int')
    return (ctypes.c_int*len(values)).from_buffer(values)


class NativeCompiledSchedule(CompiledSchedule):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        offsets=[0];flat=[]
        for deps in self.dependencies:flat.extend(deps);offsets.append(len(flat))
        self._lib=library({})
        self._handle=self._lib.pf_schedule_create(self.size,int_buffer(offsets),int_buffer(flat),
            int_buffer(self.entry_rank),int_buffer(self.exit_rank),int_buffer(self.exit_work),int_buffer(self.gates),self.ranks)
        if not self._handle:raise RuntimeError('Cannot construct native schedule')
        self._finalizer=weakref.finalize(self,self._lib.pf_schedule_destroy,self._handle)

    def solve(self,costs=None,trace=True):
        if trace:return super().solve(costs,trace=True)
        costs=self.default_costs if costs is None else costs
        if len(costs)!=self.size:raise ValueError('Node cost must be finite and nonnegative')
        values=array('d',costs);starts=array('d',[0.])*self.size;finishes=array('d',[0.])*self.size
        if values.itemsize!=8:raise RuntimeError('Scheduler requires 64-bit double')
        pointer=ctypes.c_double*self.size
        status=self._lib.pf_schedule_solve(self._handle,pointer.from_buffer(values),pointer.from_buffer(starts),pointer.from_buffer(finishes))
        if status:
            raise ValueError({1:'Node cost must be finite and nonnegative',2:'MPI progress deadlock or dependency cycle',
                              3:'Overlapping MPI calls on one rank',4:'Native scheduler allocation failed'}[status])
        return dict(start=starts.tolist(),finish=finishes.tolist())


@contextmanager
def compiled_numeric(stats):
    from . import prediction_acceleration
    library(stats)
    with patch.object(prediction_acceleration,'CompiledSchedule',NativeCompiledSchedule):yield
