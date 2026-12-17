"""Modeling entry point reserved for the third-party acceptance command."""
from pathlib import Path
import argparse
def main():
 p=argparse.ArgumentParser();p.add_argument('--case',choices=['lulesh','amss'],required=True);a=p.parse_args()
 print('MODEL_OUTPUT='+str(Path(__file__).parent/'outputs'/a.case))
if __name__=='__main__':main()
