"""Post-run evaluation. Never import this module into the agent's repair loop."""
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
from pathlib import Path

from .datasets import HUMANEVAL_EVALPLUS_HASH, read_jsonl


INFRASTRUCTURE_STATUSES = {"unavailable", "sandbox_unavailable", "infrastructure_error", "docker_error", "runner_error", "blocked", "not_run"}


def _run_suite(code, tests, runner):
    if not tests or code is None:
        return None, []
    results = [runner.run(code, test) for test in tests]
    details = [asdict(result) for result in results]
    if any(result.status in INFRASTRUCTURE_STATUSES for result in results):
        return None, details
    return all(result.passed for result in results), details


def evaluate_record(record, hidden, runner, reference=None):
    """Return a NEW record after the complete agent trajectory has been frozen."""
    if hidden.get("task_id") != record["task_id"]:
        raise ValueError("Hidden tests do not match task_id")
    output = dict(record)
    if record.get("status") in {"backend_error", "sandbox_error"}:
        output.update(initial_success=None, final_success=None, evaluated=False,
                      evaluation_kind="not_evaluated", evaluation_reason="Trajectory interrupted by backend/infrastructure error")
        return output
    tests = hidden.get("hidden_tests", [])
    initial, initial_details = _run_suite(record.get("initial_code"), tests, runner)
    final, final_details = _run_suite(record.get("final_code"), tests, runner)
    output.update(initial_success=initial, final_success=final,
                  evaluated=initial is not None and final is not None,
                  evaluation_kind="held_out_tests", hidden_test_count=len(tests),
                  evaluation_details={"initial": initial_details, "final": final_details})
    # Optional, retrospective audit of generated tests against an independent
    # reference. The agent never receives this result or reference code.
    if reference is not None:
        accepted = [item["code"] for item in record.get("generated_tests", []) if item.get("accepted")]
        _, audit = _run_suite(reference, accepted, runner)
        valid = [item for item in audit if item["status"] not in INFRASTRUCTURE_STATUSES]
        output["test_audit"] = {"reference_only_posthoc": True, "accepted_count": len(accepted),
                                "evaluated_count": len(valid),
                                "correct_count": sum(item["passed"] for item in valid),
                                "precision": sum(item["passed"] for item in valid) / len(valid) if valid else None}
    return output


def evaluate_records(records, hidden_path, runner, reference_path=None):
    hidden_rows = read_jsonl(hidden_path)
    hidden = {row["task_id"]: row for row in hidden_rows}
    reference_rows = read_jsonl(reference_path) if reference_path else []
    references = {row["task_id"]: row["reference"] for row in reference_rows}
    if len(hidden) != len(hidden_rows) or len(references) != len(reference_rows):
        raise ValueError("Duplicate evaluator task IDs")
    metadata = {"hidden_sha256": hashlib.sha256(Path(hidden_path).read_bytes()).hexdigest(),
                "reference_sha256": hashlib.sha256(Path(reference_path).read_bytes()).hexdigest() if reference_path else None,
                "runner": type(runner).__name__, "image": getattr(runner, "image", None),
                "timeout_s": getattr(runner, "timeout", None),
                "evaluated_at": datetime.now(timezone.utc).isoformat()}
    output = []
    for record in records:
        if record["task_id"] not in hidden:
            result = dict(record, initial_success=None, final_success=None, evaluated=False,
                          evaluation_kind="not_evaluated", evaluation_reason="No held-out suite for task")
        else:
            result = evaluate_record(record, hidden[record["task_id"]], runner, references.get(record["task_id"]))
        result["evaluation_metadata"] = metadata
        output.append(result)
    return output


def export_evalplus_samples(records, stage="final"):
    if stage not in {"initial", "final"}:
        raise ValueError("stage must be initial or final")
    seen, samples = set(), []
    for row in records:
        if row.get("is_mock", True):
            raise ValueError("Mock or unlabelled runs cannot become benchmark samples")
        if row.get("status") in {"backend_error", "sandbox_error"}:
            raise ValueError("Retry interrupted trajectories before benchmark export")
        task_id = row["task_id"]
        if task_id in seen:
            raise ValueError("Use one method/seed file with one trajectory per task")
        seen.add(task_id)
        code = row.get(stage + "_code")
        if not isinstance(code, str):
            raise ValueError("Missing frozen " + stage + " code for " + task_id)
        samples.append({"task_id": task_id, "solution": code})
    expected = {"HumanEval/" + str(i) for i in range(164)}
    if seen != expected:
        raise ValueError("Official HumanEval+ evaluation requires all 164 tasks; found " + str(len(seen)))
    return samples


def _evalplus_success(result):
    if result is None:
        return None
    base, plus = result.get("base_status"), result.get("plus_status")
    if base is None or plus is None:
        return None
    return base == "pass" and plus == "pass"


def merge_evalplus_results(records, initial, final):
    """Read EvalPlus 0.3.1 output without executing any submitted solution."""
    if initial.get("hash") != final.get("hash"):
        raise ValueError("Initial/final evaluations used different datasets")
    if final.get("hash") != HUMANEVAL_EVALPLUS_HASH:
        raise ValueError("Expected the pinned HumanEval+ v0.1.10 dataset hash")
    output = []
    for record in records:
        task_id = record["task_id"]
        phases = []
        for stage, result_file in (("initial", initial), ("final", final)):
            rows = result_file.get("eval", {}).get(task_id, [])
            if len(rows) > 1:
                raise ValueError("Expected one frozen trajectory per task, not pass@k samples")
            if rows and rows[0].get("solution") != record.get(stage + "_code"):
                raise ValueError("Cached EvalPlus solution differs from frozen code for " + task_id)
            phases.append(_evalplus_success(rows[0] if rows else None))
        output.append(dict(record, initial_success=phases[0], final_success=phases[1],
                           evaluated=all(value is not None for value in phases),
                           evaluation_kind="HumanEval+_official_base_and_plus",
                           evalplus_version="0.3.1", evalplus_dataset_hash=final.get("hash")))
    return output
