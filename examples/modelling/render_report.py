"""Self-contained interactive numeric validation report, requiring no server."""
import json
from pathlib import Path


def render_report(report,path):
    template=Path(__file__).with_name('report_template.html').read_text(encoding='utf-8')
    payload=json.dumps(report,ensure_ascii=True,allow_nan=False).replace('</','<\\/')
    Path(path).write_text(template.replace('/*REPORT_JSON*/',payload),encoding='utf-8')
