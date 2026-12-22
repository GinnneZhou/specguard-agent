#!/usr/bin/env python3
"""Compare MBPP expected values with and without a public example, in both orders."""
import argparse
from collections import Counter
import json
from pathlib import Path
import platform
import time

from audit_mbpp_assertions import ROOT, expected_pair, validation_tasks
from specguard.engine import static_test_check

MODEL = "Qwen/Qwen2.5-0.5B"
REVISION = "060db6499f32faf8b98477b0a26969ef7d8b9987"
CONDITIONS = ("spec_only", "with_public")


def questions(tasks):
    for task in tasks:
        test, = task.public_tests
        if not static_test_check(test, task.entry_point)[0]:
            continue
        call, original, changed = expected_pair(test)
        for condition in CONDITIONS:
            example = f"Public example: assert {call} == {original!r}\n" if condition == "with_public" else ""
            for a, b in [(original, changed), (changed, original)]:
                prompt = (f"{task.prompt}\n{example}What does {call} return? Choose A or B.\n"
                          f"A: {a!r}\nB: {b!r}\nAnswer:")
                yield task.task_id, condition, prompt


def classify(first, second):
    """The original is A in the first prompt and B in the second."""
    if first == 0 or second == 0:
        return "tie"
    if first > 0:
        return "both_original" if second < 0 else "always_A"
    return "always_B" if second < 0 else "both_changed"


def summarize(rows, condition):
    counts = Counter(classify(*row[condition]) for row in rows)
    correct = sum((a > 0) + (b < 0) for a, b in (row[condition] for row in rows))
    return {"pairs": len(rows), "correct_choices": correct, "choices": len(rows) * 2,
            "order_outcomes": counts}


def probe(tasks, offline):
    import torch
    import transformers
    from transformers import AutoModelForCausalLM, AutoTokenizer

    torch.set_num_threads(4)
    options = dict(revision=REVISION, local_files_only=offline)
    tokenizer = AutoTokenizer.from_pretrained(MODEL, **options)
    model = AutoModelForCausalLM.from_pretrained(
        MODEL, dtype=torch.float32, use_safetensors=True, **options).eval()
    labels = [tokenizer.encode(label, add_special_tokens=False) for label in (" A", " B")]
    if any(len(ids) != 1 for ids in labels):
        raise ValueError("Expected a single token per option label")
    label_ids = [ids[0] for ids in labels]
    records = {}
    input_tokens = 0
    start = time.monotonic()
    with torch.inference_mode():
        for i, (task_id, condition, prompt) in enumerate(questions(tasks), 1):
            inputs = tokenizer(prompt, return_tensors="pt", add_special_tokens=False)
            logits = model(**inputs, use_cache=False, logits_to_keep=1).logits[0, -1, label_ids]
            if not torch.isfinite(logits).all():
                raise ValueError(f"Non-finite logits at {task_id}")
            input_tokens += inputs.input_ids.shape[1]
            row = records.setdefault(task_id, {"task_id": task_id})
            row.setdefault(condition, []).append((logits[0] - logits[1]).item())
            if i % 40 == 0:
                print(f"{i} prompts: {time.monotonic() - start:.1f} s", flush=True)
    rows = list(records.values())
    return {"model": MODEL, "revision": REVISION, "device": "cpu", "dtype": "float32",
            "python": platform.python_version(), "torch": torch.__version__,
            "transformers": transformers.__version__, "threads": torch.get_num_threads(),
            "input_tokens": input_tokens, "scoring_seconds": round(time.monotonic() - start, 2),
            "metric": "logit(' A') - logit(' B'), original value first then second",
            "label_token_ids": label_ids, "counts": {k: summarize(rows, k) for k in CONDITIONS},
            "rows": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks", type=Path, default=ROOT / "data/prepared/mbpp-dev/tasks.jsonl")
    parser.add_argument("--output", type=Path, default=ROOT / "runs/mbpp-choices.json")
    parser.add_argument("--offline", action="store_true", help="Use only cached model files")
    args = parser.parse_args()
    digest, tasks = validation_tasks(args.tasks)
    result = {"public_sha256": digest, **probe(tasks, args.offline)}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["counts"], indent=2))


if __name__ == "__main__":
    main()
