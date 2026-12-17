"""Package the original timeline workspace and the three prediction errors offline."""
import argparse
import base64
import gzip
import hashlib
import json
from statistics import median
from pathlib import Path

HERE = Path(__file__).parent


def metrics(data):
    if "validation" in data:
        return [[name, data["validation"][key]["measured"], data["validation"][key]["predicted"]]
                for name, key in [("计算开销预测误差", "compute_s"), ("通信开销预测误差", "communication_s"),
                                  ("端到端时间预测误差", "program_s")]]
    measured = data["measurements"][0]
    prediction = data["prediction"]
    ranks = set(data["displayed_ranks"])

    def average(group, category):
        return sum(row[1] - row[0] for track in group["tracks"] if track["rank"] in ranks
                   for row in track["records"] if data["labels"][row[2]]["category"] == category) / len(ranks)

    return [[name, average(measured, key), average(prediction, key)]
            for name, key in [("计算开销预测误差", "compute"), ("通信开销预测误差", "mpi")]] + [
                ["端到端时间预测误差", measured["baseline"]["application_s"], prediction["program_s"]]]


def sampled_bands(data):
    """Estimate support between nearby samples, leaving long unobserved gaps blank."""
    for measurement in data["measurements"]:
        for track in measurement["tracks"]:
            rows = track["records"]
            times = [row[0] for row in rows]
            cadence = median(b-a for a,b in zip(times,times[1:]) if b>a)
            bands = []
            for i, row in enumerate(rows):
                t = times[i]
                left = t if i==0 else max((times[i-1]+t)/2, t-cadence)
                right = t if i+1==len(rows) else min((times[i+1]+t)/2, t+cadence)
                if bands and bands[-1][2]==row[2] and bands[-1][1]==left:
                    bands[-1][1]=right
                else:
                    bands.append([left,right,*row[2:]])
            track["records"] = bands
    data["measurement_axis"] = "sample-bands"


def build(output, paths):
    demos, errors, options = {}, {}, []
    for path in paths:
        raw = path.read_bytes()
        data = json.loads(gzip.decompress(raw))
        if data.get("measurement_axis")=="sample":
            sampled_bands(data)
            raw=gzip.compress(json.dumps(data,separators=(",",":")).encode(),compresslevel=4,mtime=0)
        app = data["application"].lower()
        demos[app] = dict(data=base64.b64encode(raw).decode(), sha256=hashlib.sha256(raw).hexdigest())
        errors[app] = metrics(data)
        options.append(f'<option value="{app}">{app.upper()} · {data["processes"]} rank / {data["steps"]} 步</option>')
    original = (HERE / "model-timeline.html").read_text(encoding="utf8")
    workspace = '<section class="workspace">' + original.split('<section class="workspace">', 1)[1].split('</section>', 1)[0] + '</section>'
    css = "\n".join((HERE / name).read_text(encoding="utf8") for name in
                    ["timeline.css", "model-timeline.css", "visual-comparison.css"])
    script = (HERE / "model-timeline.js").read_text(encoding="utf8")
    template = (HERE / "comparison-template.html").read_text(encoding="utf-8-sig")
    for key, value in [("STYLE", css), ("OPTIONS", "".join(options)), ("WORKSPACE", workspace),
                       ("METRICS", json.dumps(errors)), ("DEMOS", json.dumps(demos)), ("SCRIPT", script)]:
        template = template.replace("{{" + key + "}}", value)
    output.write_text(template, encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("timelines", nargs="+", type=Path)
    args = parser.parse_args()
    build(args.output, args.timelines)
