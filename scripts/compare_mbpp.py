#!/usr/bin/env python3
"""Compare four evaluated AWQ runs on MBPP validation, without running candidate code."""
import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from specguard.cli import METHODS
from specguard.datasets import read_jsonl


def load_group(root, method, seed):
    path = root / f"{method}-seed{seed}" / "evaluated.jsonl"
    records = read_jsonl(path)
    rows = {r["task_id"]: r for r in records}
    if len(rows) != len(records) or set(rows) != {f"MBPP/{i}" for i in range(511, 601)}:
        raise ValueError(f"{path}: expected MBPP/511–600 exactly once")
    for task, r in rows.items():
        if (r["method"] != method or r["seed"] != seed or r["is_mock"] is not False
                or r["model"] != "Qwen/Qwen2.5-Coder-7B-Instruct-AWQ"
                or r["status"] != "completed" or not r["evaluated"]
                or r["evaluation_kind"] != "held_out_tests" or r["hidden_test_count"] != 2
                or not all(isinstance(r[k], bool) for k in ("initial_success", "final_success"))
                or not r["usage"]["accounting_complete"]):
            raise ValueError(f"{path}: incomplete or unexpected record at {task}")
        audit = r["test_audit"]
        count = sum(t["accepted"] for t in r["generated_tests"])
        if not (audit["reference_only_posthoc"]
                and count == audit["accepted_count"] == audit["evaluated_count"]
                and 0 <= audit["correct_count"] <= count):
            raise ValueError(f"{path}: incomplete reference audit at {task}")
    return rows


def compare_task(task, groups):
    rows = {m: group[task] for m, group in groups.items()}
    for key in ("model", "initial_code", "initial_success"):
        if len({r[key] for r in rows.values()}) != 1:
            raise ValueError(f"{task}: different {key}")
    for key in ("hidden_sha256", "reference_sha256"):
        hashes = {r["evaluation_metadata"][key] for r in rows.values()}
        if len(hashes) != 1 or not all(hashes):
            raise ValueError(f"{task}: different or missing {key}")

    # A difference of audit counts is meaningful only for nested, paired test sets.
    raw, gated = rows["unfiltered"], rows["gated"]
    left, right = raw["generated_tests"], gated["generated_tests"]
    if len(left) != len(right):
        raise ValueError(f"{task}: different number of generated tests")
    removed = []
    for a, b in zip(left, right):
        if (a["index"], a["code"]) != (b["index"], b["code"]) or (b["accepted"] and not a["accepted"]):
            raise ValueError(f"{task}: generated tests or acceptance sets do not align")
        if a["accepted"] and not b["accepted"]:
            removed.append(b["reason"])
    passed = raw["test_audit"]["correct_count"] - gated["test_audit"]["correct_count"]
    if not 0 <= passed <= len(removed):
        raise ValueError(f"{task}: inconsistent reference counts")
    return {
        "task_id": task, "initial_pass": int(rows["oneshot"]["initial_success"]),
        **{f"{m}_pass": int(r["final_success"]) for m, r in rows.items()},
        "same_final_code_ug": int(raw["final_code"] == gated["final_code"]),
        "filtered": len(removed), "filtered_reference_pass": passed,
        "filtered_reference_nonpass": len(removed) - passed,
        "filter_reasons": "|".join(sorted(set(removed))),
    }


def summarize(method, seed, group):
    rows = group.values()
    repairs = [sum(c["stage"] == "repair" for c in r["calls"]) for r in rows]
    return {
        "method": method, "seed": seed, "evaluated": len(group),
        "initial_pass": sum(r["initial_success"] for r in rows),
        "final_pass": sum(r["final_success"] for r in rows),
        "rescued": sum(not r["initial_success"] and r["final_success"] for r in rows),
        "regressed": sum(r["initial_success"] and not r["final_success"] for r in rows),
        "generated": sum(len(r["generated_tests"]) for r in rows),
        "accepted": sum(r["test_audit"]["accepted_count"] for r in rows),
        "reference_pass": sum(r["test_audit"]["correct_count"] for r in rows),
        "repair_tasks": sum(n > 0 for n in repairs), "repair_calls": sum(repairs),
        **{k: sum(r["usage"][k] for r in rows) for k in ("calls", "prompt_tokens", "completion_tokens")},
        "mean_duration_s": round(sum(r["duration_s"] for r in rows) / len(group), 4),
    }


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="directory containing the four method-seed folders")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    groups = {m: load_group(args.root, m, args.seed) for m in METHODS}
    paired = [compare_task(task, groups) for task in sorted(groups["oneshot"])]
    totals = [summarize(m, args.seed, group) for m, group in groups.items()]
    args.output.mkdir(parents=True, exist_ok=True)
    prefix = f"mbpp-awq-seed{args.seed}"
    write_csv(args.output / f"{prefix}.csv", totals)
    write_csv(args.output / f"{prefix}-pairs.csv", paired)


if __name__ == "__main__":
    main()
