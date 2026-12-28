#!/usr/bin/env python3
"""Generate all three AWQ suites before starting any held-out evaluations."""
import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from specguard.cli import ALL_METHODS, read_config
from specguard.datasets import read_jsonl

# MBPP has two new runs. Its four earlier baselines used a different engine.
SUITES = {
    "mbpp": ("prepared/mbpp-dev", 90, ("gated", "gated_v2")),
    "humaneval": ("prepared/humaneval-base", 164, ALL_METHODS),
    "custom": ("custom", 12, ALL_METHODS),
}


def run(output, config, seed, resume):
    for suite, (dataset, _, methods) in SUITES.items():
        cmd = [sys.executable, "scripts/run_matrix.py", "--config", config,
               "--tasks", ROOT / "data" / dataset / "tasks.jsonl", "--methods", *methods,
               "--seeds", str(seed), "--output", output / suite]
        if resume:
            cmd.append("--resume")
        subprocess.run(cmd, cwd=ROOT, check=True)


def evaluation_jobs(output, seed):
    jobs = []
    for suite, (dataset, n, methods) in SUITES.items():
        data = ROOT / "data" / dataset
        tasks = [r["task_id"] for r in read_jsonl(data / "tasks.jsonl")]
        if len(set(tasks)) != n or len(tasks) != n:
            raise ValueError(f"Expected {n} unique tasks in {data}")
        for method in methods:
            directory = output / suite / f"{method}-seed{seed}"
            results = directory / "results.jsonl"
            rows = read_jsonl(results)
            if (len(rows) != n or {r["task_id"] for r in rows} != set(tasks)
                    or any(r["method"] != method or r["seed"] != seed or r["is_mock"] is not False
                           or r["status"] != "completed" for r in rows)):
                raise ValueError(f"Incomplete or mismatched run in {directory}")
            jobs.append((results, data / "evaluator", directory / "evaluated.jsonl"))
    return jobs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "evaluate"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=ROOT / "configs/awq_v0.json")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    config, output = args.config.resolve(), args.output.resolve()
    seed = read_config(config)["seed"]
    if args.action == "run":
        run(output, config, seed, args.resume)
        return
    for results, evaluator, destination in evaluation_jobs(output, seed):
        if destination.exists():
            if args.resume:
                continue
            parser.error(f"{destination} already exists. Use --resume to skip existing files.")
        subprocess.run([sys.executable, "-m", "specguard", "evaluate", "--config", config,
                        "--results", results, "--hidden", evaluator / "hidden.jsonl",
                        "--references", evaluator / "references.jsonl", "--out", destination],
                       cwd=ROOT, check=True)


if __name__ == "__main__":
    main()
