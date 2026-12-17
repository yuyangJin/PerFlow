"""Export the original call-tree/imbalance viewer with a hardware extension."""
import json
from pathlib import Path
import re
import shutil

REPO=Path(__file__).resolve().parents[2]
ASSETS=REPO/'web_viewer'

def dump(value):
    return json.dumps(value,ensure_ascii=False,allow_nan=False)

def export_single_html(output,result):
    html=(ASSETS/'analysis-report.html').read_text(encoding='utf-8')
    payload='window.PERFLOW_REPORT_BUNDLE = '+dump(result).replace('<','\\u003c')+';\n'
    def style(match):
        return '<style>'+(ASSETS/match[1]).read_text(encoding='utf-8')+'</style>'
    def script(match):
        content=payload if match[1]=='analysis-data.js' else (ASSETS/match[1]).read_text(encoding='utf-8')
        return '<script>'+content.replace('</script','<\\/script')+'</script>'
    html=re.sub(r'<link rel="stylesheet" href="([a-zA-Z0-9_-]+\.css)"\s*/?>',style,html)
    html=re.sub(r'<script src="([a-zA-Z0-9_-]+\.js)"></script>',script,html)
    (Path(output)/'report.html').write_text(html,encoding='utf-8')

def export_report(output,result):
    output=Path(output);viewer=output/'viewer'
    shutil.copytree(ASSETS,viewer,dirs_exist_ok=True)
    text=json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+'\n'
    (output/'bottlenecks.json').write_text(text,encoding='utf-8')
    (viewer/'bottlenecks.json').write_text(text,encoding='utf-8')
    (viewer/'analysis-data.js').write_text('window.PERFLOW_REPORT_BUNDLE = '+dump(result).replace('<','\\u003c')+';\n',encoding='utf-8')
    # Keep previously exported alternate-dashboard links functional with the
    # same report; the primary entry remains the original index.html layout.
    (viewer/'bottlenecks-data.js').write_text('window.PERFLOW_BOTTLENECKS_DATA = '+dump(result).replace('<','\\u003c')+';\n',encoding='utf-8')
    first=(result.get('applications') or [result])[0]
    scale=first['scales'][0]
    json_out=viewer/'json_out';json_out.mkdir(exist_ok=True)
    for name,value in (('calltree.json',scale['calltree']),('node_imbalance.json',scale['sample_balance']),('scalability.json',first.get('sample_scalability'))):
        if value is not None:(json_out/name).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    (output/'index.html').write_text('<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url=report.html"><a href="report.html">打开分析报告</a>',encoding='utf-8')
    export_single_html(output,result)
