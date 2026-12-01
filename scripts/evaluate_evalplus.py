#!/usr/bin/env python3
"""Export frozen HumanEval+ samples and a pinned Docker evaluation script.

By default no solution or reference code is executed. Use --execute to build
the image and evaluate in Docker; --import-only reads existing JSON results.
"""
import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from specguard.datasets import read_jsonl, write_jsonl
from specguard.evaluate import export_evalplus_samples, merge_evalplus_results

DOCKERFILE = '''FROM python:3.11.11-slim-bookworm
ENV XDG_CACHE_HOME=/opt/evalplus-cache PYTHONDONTWRITEBYTECODE=1
RUN python -m pip install --no-cache-dir evalplus==0.3.1
RUN python -m pip freeze > /opt/evalplus-packages.txt
# Download once and compute official reference outputs INSIDE Docker.
RUN python -c "from evalplus.data import get_human_eval_plus, get_human_eval_plus_hash; from evalplus.evaluate import get_groundtruth; p=get_human_eval_plus(); h=get_human_eval_plus_hash(); assert h=='fe585eb4df8c88d844eeb463ea4d0302'; get_groundtruth(p, h, [])"
WORKDIR /work
'''


def prepare_bundle(records, output):
    output = Path(output).resolve()
    # Validate the complete experiment before writing any output.
    initial = export_evalplus_samples(records, "initial")
    final = export_evalplus_samples(records, "final")
    groups = {(row.get("method"), row.get("model"), row.get("seed")) for row in records}
    if len(groups) != 1:
        raise ValueError("Export one method/model/seed at a time")
    output.mkdir(parents=True, exist_ok=True)
    (output / "samples").mkdir(exist_ok=True)
    (output / "results").mkdir(exist_ok=True)
    write_jsonl(output / "samples" / "initial.jsonl", initial)
    write_jsonl(output / "samples" / "final.jsonl", final)
    write_jsonl(output / "trajectories.jsonl", records)
    (output / "Dockerfile.evalplus").write_text(DOCKERFILE, encoding="utf-8")
    image = "specguard-evalplus:0.3.1"
    commands = ["#!/bin/sh", "set -eu", 'cd -- "$(dirname -- "$0")"',
                "docker build -f Dockerfile.evalplus -t " + image + " .",
                "docker image inspect " + image + " > image-inspect.json",
                "docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges " + image + " cat /opt/evalplus-packages.txt > packages.txt"]
    for stage in ("initial", "final"):
        inside = ("mkdir -p /tmp/evaluation && cp /input/" + stage + ".jsonl /tmp/evaluation/" + stage + ".jsonl && "
                  "evalplus.evaluate --dataset humaneval --parallel 2 --samples /tmp/evaluation/" + stage + ".jsonl && "
                  "cp /tmp/evaluation/" + stage + "_eval_results.json /results/" + stage + "_eval_results.json")
        command = ["docker", "run", "--rm", "--network", "none", "--read-only", "--cap-drop", "ALL",
                   "--security-opt", "no-new-privileges", "--memory", "4g", "--memory-swap", "4g",
                   "--cpus", "2", "--pids-limit", "256", "--tmpfs", "/tmp:rw,noexec,nosuid,size=1g",
                   "--mount", "type=bind,src=" + str(output / "samples") + ",dst=/input,readonly",
                   "--mount", "type=bind,src=" + str(output / "results") + ",dst=/results",
                   image, "sh", "-c", inside]
        commands.append(shlex.join(command))
    script = output / "run_evalplus.sh"
    script.write_text("\n".join(commands) + "\n", encoding="utf-8")
    script.chmod(0o755)
    return script


def import_results(records, output):
    output = Path(output)
    files = [output / "results" / (stage + "_eval_results.json") for stage in ("initial", "final")]
    if not all(path.exists() for path in files):
        raise FileNotFoundError("Run the Docker script first; both initial/final EvalPlus result files are required")
    initial, final = [json.loads(path.read_text(encoding="utf-8")) for path in files]
    rows = merge_evalplus_results(records, initial, final)
    path = output / "evaluated.jsonl"
    write_jsonl(path, rows)
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, help="164 frozen real trajectories, one method/model/seed")
    parser.add_argument("--output", "--out", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--execute", action="store_true")
    mode.add_argument("--import-only", action="store_true")
    args = parser.parse_args()
    records = read_jsonl(args.results)
    if args.import_only:
        print(import_results(records, args.output))
        return
    script = prepare_bundle(records, args.output)
    if args.execute:
        subprocess.run(["sh", str(script)], check=True)
        print(import_results(records, args.output))
    else:
        print("Prepared only; no benchmark has been run. Execute: " + shlex.join(["sh", str(script)]))
        print("Then import results with the same command plus --import-only.")


if __name__ == "__main__":
    main()
