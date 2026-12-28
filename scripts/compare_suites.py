"""Match frozen AWQ trajectories by task and compare the two test review policies."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.compare_mbpp import summarize, write_csv
from scripts.run_suites import SUITES
from specguard.cli import ALL_METHODS, make_config, read_config
from specguard.datasets import read_jsonl
from specguard.wasi import WasiRunner


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_record(row, frozen, manifest, public_count, digests):
    task = row["task_id"]
    if any(row.get(k) != v for k, v in frozen.items()):
        raise ValueError(f"{task}: evaluated trajectory differs from frozen record")
    if (row["is_mock"] is not False or row["status"] != "completed"
            or not row["usage"]["accounting_complete"] or row["evaluated"] is not True
            or row["evaluation_kind"] != "held_out_tests" or row["model"] != manifest["model"]
            or row["run_config"] != manifest["config"] or row["config"] != manifest["config"]
            or row["method"] != manifest["config"]["method"] or row["seed"] != manifest["config"]["seed"]
            or row["public_test_count"] != public_count):
        raise ValueError(f"{task}: unexpected or incomplete model run")
    if any(row["evaluation_metadata"][k] != digest for k, digest in digests.items()):
        raise ValueError(f"{task}: evaluation data changed")
    for stage in ("initial", "final"):
        details = row["evaluation_details"][stage]
        if (not details or len(details) != row["hidden_test_count"]
                or row[stage + "_success"] is not all(d["passed"] for d in details)):
            raise ValueError(f"{task}: inconsistent {stage} verdict")
    audit = row["test_audit"]
    count = sum(t["accepted"] for t in row["generated_tests"])
    if not (audit["reference_only_posthoc"] and count == audit["accepted_count"]
            == audit["evaluated_count"] and 0 <= audit["correct_count"] <= count):
        raise ValueError(f"{task}: incomplete reference audit")


def load_group(folder, method, cfg, tasks, digests):
    manifest = json.loads((folder / "run.json").read_text())
    config = vars(make_config(cfg, method))
    if (manifest["config"] != config or manifest["model"] != cfg["model"]
            or manifest["model_revision"] != cfg["model_revision"] or manifest["is_mock"] is not False
            or manifest["tasks_sha256"] != digests["tasks_sha256"]
            or manifest["selected_task_ids"] != list(tasks)
            or any(manifest["execution_settings"].get(k) != cfg[k]
                   for k in ("sandbox", "sandbox_image", "sandbox_timeout", "vllm", "server_version"))):
        raise ValueError(f"{folder}: unexpected run configuration or task data")
    groups = []
    for name in ("results.jsonl", "evaluated.jsonl"):
        rows = read_jsonl(folder / name)
        by_id = {r["task_id"]: r for r in rows}
        if len(rows) != len(tasks) or by_id.keys() != tasks.keys():
            raise ValueError(f"{folder / name}: missing or duplicate tasks")
        groups.append(by_id)
    frozen, evaluated = groups
    hashes = {key: digests[key] for key in ("hidden_sha256", "reference_sha256")}
    for task, count in tasks.items():
        check_record(evaluated[task], frozen[task], manifest, count, hashes)
    return evaluated, manifest["source_sha256"]


def compare_task(rows, runner=None, reference=None):
    old, new = rows["gated"], rows["gated_v2"]
    task = old["task_id"]
    tests = old["generated_tests"]
    for method, r in rows.items():
        if r["initial_code"] != old["initial_code"] or r["initial_success"] != old["initial_success"]:
            raise ValueError(f"{task}: different initial candidates or outcomes")
        if method in ("oneshot", "feedback"):
            continue
        if [(t["index"], t["code"]) for t in r["generated_tests"]] != [
                (t["index"], t["code"]) for t in tests]:
            raise ValueError(f"{task}: generated tests do not align")
    # Only remove repeats the original gate actually accepted. Some public
    # examples disagree with the reference, so count passes by executing them.
    repeats = [t for t, u in zip(tests, new["generated_tests"])
               if t["accepted"] and u["reason"] == "repeated_public_example"]
    pair = {
        "task_id": task, "public_tests": old["public_test_count"],
        "initial_pass": int(old["initial_success"]),
        **{m + "_pass": int(rows[m]["final_success"]) if m in rows else "" for m in ALL_METHODS},
        "final_timeout_methods": "|".join(m for m, r in rows.items()
            if any(d["status"] == "timeout" for d in r["evaluation_details"]["final"])),
        "generated": len(tests),
    }
    for method in ("unfiltered", "gated", "gated_v2"):
        audit = rows[method]["test_audit"] if method in rows else {}
        pair[method + "_accepted"] = audit.get("accepted_count", "")
        pair[method + "_reference_pass"] = audit.get("correct_count", "")
    pair["v2_public_repeats"] = sum(t["reason"] == "repeated_public_example" for t in new["generated_tests"])
    pair["gated_accepted_repeats"] = len(repeats)
    if runner is not None:
        results = [runner.run(reference, t["code"]) for t in repeats]
        if any(r.status not in ("ok", "failed") for r in results):
            raise ValueError(f"{task}: repeat check inconclusive")
        pair["gated_repeat_reference_pass"] = sum(r.passed for r in results)
    return pair


def compare(root, output, cfg, runner=None):
    summaries, pairs, sources = [], [], set()
    for suite, (dataset, n, methods) in SUITES.items():
        data = ROOT / "data" / dataset
        public = read_jsonl(data / "tasks.jsonl")
        tasks = {t["task_id"]: len(t["public_tests"]) for t in public}
        if len(public) != n or len(tasks) != n:
            raise ValueError(f"Expected {n} unique tasks in {data}")
        refs = data / "evaluator/references.jsonl"
        digests = dict(tasks_sha256=sha(data / "tasks.jsonl"),
                       hidden_sha256=sha(data / "evaluator/hidden.jsonl"), reference_sha256=sha(refs))
        references = {r["task_id"]: r["reference"] for r in read_jsonl(refs)} if runner else {}
        groups = {}
        for m in methods:
            directory = root / suite / f"{m}-seed{cfg['seed']}"
            group, source = load_group(directory, m, cfg, tasks, digests)
            sources.add(source)
            groups[m] = group
            entry = dict(suite=suite, **summarize(m, cfg["seed"], group))
            for label, available in (("with_public", True), ("without_public", False)):
                subset = [r for task, r in group.items() if bool(tasks[task]) == available]
                entry[label] = len(subset)
                entry[label + "_pass"] = sum(r["final_success"] for r in subset)
            summaries.append(entry)
        for task in tasks:
            pair = compare_task({m: g[task] for m, g in groups.items()}, runner, references.get(task))
            pairs.append(dict(suite=suite, **pair))
    if len(sources) != 1 or not all(sources):
        raise ValueError("Mixed or missing agent source hashes")
    output.mkdir(parents=True, exist_ok=True)
    prefix = "awq-v0-seed" + str(cfg["seed"])
    write_csv(output / (prefix + ".csv"), summaries)
    write_csv(output / (prefix + "-pairs.csv"), pairs)
    print(f"{len(pairs)} tasks, {sum(row['evaluated'] for row in summaries)} evaluated trajectories")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--config", default=ROOT / "configs/awq_v0.json")
    parser.add_argument("--check-repeats", action="store_true",
                        help="Recheck accepted public repeats on references under WASI")
    args = parser.parse_args()
    settings = read_config(args.config)
    sandbox = WasiRunner(ROOT / "runs/wasi", settings["sandbox_timeout"]) if args.check_repeats else None
    compare(args.root, args.output, settings, sandbox)
