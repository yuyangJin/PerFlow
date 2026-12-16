"""A source-isolated analysis program, expressed as composable high-level passes."""
from pathlib import Path
from perflow import PerFlow


def declare_analysis(pflow,data,*,processes=None,mode=None):
    vertices=pflow.vertices(data,processes=processes,mode=mode)
    hot=pflow.hotspot_detection(vertices,top_n=20)
    communication=pflow.filter(vertices,name='MPI_*')
    communication_hot=pflow.hotspot_detection(communication,top_n=20,inclusive=True)
    imbalance=pflow.imbalance_analysis(communication_hot)
    breakdown=pflow.breakdown_analysis(imbalance)
    hardware=pflow.hardware_analysis(data,processes=processes)
    strong=pflow.scalability_analysis(data,mode='strong',function='MPI_*')
    weak=pflow.scalability_analysis(data,mode='weak',function='MPI_*')
    return dict(hotspots=hot,communication=communication_hot,imbalance=imbalance,
                breakdown=breakdown,hardware=hardware,strong_scalability=strong,weak_scalability=weak)


def archived_analysis(archive,case,processes,output,expected_sha=None):
    pflow=PerFlow(case+' archived analysis')
    data=pflow.read_archive(archive,case,expected_sha)
    return pflow.report(output=output,**declare_analysis(pflow,data,processes=processes,mode='weak'))


def live_analysis(binary,processes,arguments,output,*,sampling='fixed',frequency=1000,minimum_frequency=125,
                  application='lulesh',nodes=1,calibration=None,input_files=None):
    root=Path(__file__).resolve().parents[2];output=Path(output)
    pflow=PerFlow(application+' '+sampling+' analysis')
    data=pflow.run(binary=binary,arguments=arguments,nprocs=processes,nodes=nodes,
        application=application,sampling=sampling,frequency=frequency,minimum_frequency=minimum_frequency,
        output=output/'collection',post=root/'build/pattern-tools/post/bin/perflow_post_analysis',
        counter_library=root/'build/pattern-tools/probe.so',calibration=calibration,input_files=input_files)
    result=pflow.report(output=output/'analysis',**declare_analysis(pflow,data,processes=processes))
    result['collection']=data.collection
    return result
