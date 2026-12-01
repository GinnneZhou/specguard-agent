#!/usr/bin/env python3
"""Prepare public agent inputs and separate evaluator-only assets."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from specguard.datasets import prepare_demo, prepare_mbpp, prepare_humaneval


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", choices=["demo", "mbpp", "humaneval"])
    parser.add_argument("--output", "--out", type=Path)
    parser.add_argument("--split", choices=["train", "validation"], default="validation")
    parser.add_argument("--source", type=Path, help="Previously downloaded raw MBPP JSONL; its SHA256 is recorded")
    args = parser.parse_args()
    output = args.output or Path("data") / ("mbpp_" + args.split if args.dataset == "mbpp" else args.dataset)
    if args.dataset == "demo":
        result = prepare_demo(output)
    elif args.dataset == "mbpp":
        result = prepare_mbpp(output, args.split, args.source)
    else:
        result = prepare_humaneval(output)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
