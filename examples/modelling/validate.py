import sys,os,subprocess,json,shutil
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2] / "python"))
from acceptance_cli import ROOT,run
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/modelling"))
from predict_rounds import digest
from verify_work_rounds import validate
def worker(case,out,job):
    models=sorted((p for p in out.glob(case+'-model-*') if (p/'freeze.json').is_file()),key=lambda p:p.stat().st_mtime)
    model=models[-1]; dest=out/(case+'-validate-'+job);dest.mkdir()
    for name in ('prediction.json','freeze.json'):shutil.copy2(model/name,dest/name)
    args=['--app',case,'--steps','150','--output-root',str(dest)]
    subprocess.run(['bash','scripts/adaptive/trace_demo.sbatch',*args],cwd=ROOT,check=True)
    subprocess.run([sys.executable,'src/modelling/collect_rounds.py',case,'8','5'],cwd=ROOT,check=True)
    ref=ROOT/'results/modelling/rounds-100-150/holdout'/case/'p8'/job
    (dest/'measurement').symlink_to(ref)
    (dest/'manifest.json').write_text(json.dumps([dict(summary=json.loads((ref/'summary.json').read_text()),directory='measurement',sha256=digest(ref/'summary.json'))]))
    results=validate(dest,dest)[case]
    fixed=next(dest.glob('*-n1-p8/*/fixed/run.json'))
    rows=''.join(f"<tr><td>{k}</td><td>{v['predicted']:.6f}</td><td>{v['measured']:.6f}</td><td>{v['error_pct']:.2f}%</td></tr>" for k,v in results.items())
    (dest/'report.html').write_text(f'<meta charset=utf-8><h1>{case} · P8 / 150</h1><p>分段采集预热 5 轮，第 6 轮用于计算和通信误差。端到端误差使用无采集基线。</p><p>Fixed sampling: {json.loads(fixed.read_text())["application_s"]} s</p><table><tr><th>Metric</th><th>Prediction (s)</th><th>Reference (s)</th><th>Error</th></tr>{rows}</table>')
    print(results)
run(worker,['lulesh','amss'],8)
