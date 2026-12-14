#!/usr/bin/env python3
"""Compatibility entry point; implementation lives in perflow.analysis.work_model."""
import pathlib
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'python'))
from perflow.analysis.work_model import *
if __name__ == '__main__':
    main()
