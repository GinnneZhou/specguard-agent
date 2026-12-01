#!/usr/bin/env python3
"""Summarize only measurements actually present in evaluation JSONL."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from specguard.datasets import read_jsonl
from specguard.reporting import write_report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=Path)
    parser.add_argument("--output", "--out", type=Path, default=Path("reports/summary"))
    args = parser.parse_args()
    records = [row for path in args.inputs for row in read_jsonl(path)]
    write_report(records, args.output)
    print(args.output / "summary.md")


if __name__ == "__main__":
    main()
