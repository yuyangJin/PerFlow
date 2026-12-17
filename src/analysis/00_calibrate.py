"""Submit same-platform positive/negative hardware and imbalance controls."""
import importlib.util
from pathlib import Path
here=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('prepare_cli',here/'00_prepare.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
if __name__=='__main__':module.submit('analysis-calibration',here/'calibrate.py',[],cores=1,tasks=8)
