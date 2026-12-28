#!/usr/bin/env python3
"""Run the same tasks and budgets for selected methods; stop on infrastructure failures."""
import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from specguard.cli import ALL_METHODS, METHODS


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--tasks", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--config", default="configs/single_24gb.json")
    p.add_argument("--seeds", type=int, nargs="+", default=[42])
    p.add_argument("--methods", nargs="+", choices=ALL_METHODS, default=METHODS)
    p.add_argument("--limit", type=int)
    p.add_argument("--resume", action="store_true")
    args = p.parse_args()
    for seed in args.seeds:
        for method in args.methods:
            destination = Path(args.output) / (method + "-seed" + str(seed))
            command = [sys.executable, "-m", "specguard", "run", "--tasks", args.tasks,
                       "--out", str(destination), "--method", method, "--seed", str(seed),
                       "--config", args.config]
            if args.limit:
                command.extend(["--limit", str(args.limit)])
            if args.resume:
                command.append("--resume")
            subprocess.run(command, cwd=ROOT, check=True)


if __name__ == "__main__":
    main()
