"""Run the isolated CAIST V5 backtest design, collection, or evaluation."""

import argparse
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.data import ecmwf_backtest_design as design
from src.data import ecmwf_backtest_runs as runs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="op", required=True)
    actions.add_parser("prepare")
    for name in ("collect", "evaluate"):
        actions.add_parser(name).add_argument("study_id")
    args = parser.parse_args()
    if args.op == "prepare":
        out, report = design.prepare(ROOT)
        print(out, json.dumps(report))
    elif args.op == "collect":
        print(json.dumps(runs.collect(ROOT, args.study_id)))
    else:
        from src.data import ecmwf_backtest_evaluate as evaluation
        out, report = evaluation.evaluate(ROOT, args.study_id)
        print(out, json.dumps(report))


if __name__ == "__main__":
    main()
