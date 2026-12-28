"""Prepare the original OpenAI HumanEval checks for the WASI runner (not EvalPlus)."""
import argparse
import ast
import gzip
import hashlib
import json
from pathlib import Path
import sys
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from specguard.datasets import _write_dataset, extract_public_examples
from specguard.types import Task

URL = "https://raw.githubusercontent.com/openai/human-eval/master/data/HumanEval.jsonl.gz"
SHA256 = "b796127e635a67f93fb35c04f4cb03cf06f38c8072ee7cee8833d7bee06979ef"


def prepare(data, output):
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("HumanEval archive differs from the pinned dataset")
    rows = [json.loads(line) for line in gzip.decompress(data).splitlines() if line]
    if [r["task_id"] for r in rows] != [f"HumanEval/{i}" for i in range(164)]:
        raise ValueError("Expected all HumanEval tasks in order")
    tasks, hidden, refs = [], [], []
    for r in rows:
        task, prompt, name = r["task_id"], r["prompt"], r["entry_point"]
        if not name.isidentifier() or "def check(" not in r["test"]:
            raise ValueError(task)
        tasks.append(Task(task, prompt, name, extract_public_examples(prompt, name),
                          {"dataset": "humaneval-base", "split": "test"}))
        # The model returns a complete implementation; only reference completions need the prompt.
        # Some checks use helper functions defined in the public prompt. Keep
        # its preamble, never the incomplete entry point or reference body.
        entry = next(node for node in ast.parse(prompt).body
                     if isinstance(node, ast.FunctionDef) and node.name == name)
        preamble = "\n".join(prompt.splitlines()[:entry.lineno - 1])
        suite = preamble + "\n__import__('random').seed(42)\n" + r["test"] + "\ncheck(" + name + ")\n"
        hidden.append({"task_id": task, "hidden_tests": [suite]})
        refs.append({"task_id": task, "reference": prompt + r["canonical_solution"]})
    return _write_dataset(output, tasks, hidden, refs,
                          {"dataset": "humaneval-base", "split": "test", "upstream_url": URL,
                           "download_sha256": SHA256, "evaluation": "original check(entry_point) under WASI"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--output", type=Path, default=Path("data/prepared/humaneval-base"))
    args = parser.parse_args()
    if args.source:
        raw = args.source.read_bytes()
    else:
        with urlopen(URL, timeout=60) as response:
            raw = response.read()
    print(json.dumps(prepare(raw, args.output), indent=2))
