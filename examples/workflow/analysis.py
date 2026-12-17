from pathlib import Path
import sys,json
sys.path.insert(0,str(Path(__file__).resolve().parents[2] / "python"))
from acceptance_cli import ROOT,run
def worker(case,out,job):
    from perflow import PerFlow
    spec=json.loads((ROOT/'src/analysis/cases.json').read_text())['cases'][case]
    flow=PerFlow(case+' acceptance')
    data=flow.read_archive(ROOT/spec['archive'],case,spec['manifest_sha256'])
    ranks=flow.imbalance_analysis(flow.vertices(data,processes=8,mode='strong'))
    strong=flow.scalability_analysis(data,mode='strong')
    weak=flow.scalability_analysis(data,mode='weak')
    result=flow.report(output=out/(case+'-'+job),balance=ranks,strong=strong,weak=weak)
    print(result)
run(worker,['lulesh'],8)
