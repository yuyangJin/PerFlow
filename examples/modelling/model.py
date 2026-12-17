"""Modeling entry point reserved for the third-party acceptance command."""
from pathlib import Path
import argparse
def main():
 p=argparse.ArgumentParser();p.add_argument('--case',choices=['lulesh','amss'],required=True);a=p.parse_args()
 out=Path(__file__).parent/'outputs'/a.case;out.mkdir(parents=True,exist_ok=True);print('MODEL_OUTPUT='+str(out))
if __name__=='__main__':main()
