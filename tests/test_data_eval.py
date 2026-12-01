import json
import tempfile
import unittest
from pathlib import Path

from specguard.datasets import (HUMANEVAL_EVALPLUS_HASH, convert_humaneval, convert_mbpp, extract_public_examples,
                                load_tasks, mbpp_split, prepare_demo, prepare_mbpp, read_jsonl)
from specguard.evaluate import evaluate_record, evaluate_records, export_evalplus_samples, merge_evalplus_results
from specguard.reporting import paired_bootstrap, summarize, write_report
from specguard.types import TestResult
from scripts.evaluate_evalplus import prepare_bundle


class FakeRunner:
    def __init__(self, infrastructure=False):
        self.calls = []
        self.infrastructure = infrastructure

    def run(self, code, test):
        self.calls.append((code, test))
        if self.infrastructure:
            return TestResult(False, "Docker unavailable", 0.0, "runner_error")
        return TestResult(code == "correct", "", 0.01, "ok" if code == "correct" else "failed")


def record(**updates):
    row = {"task_id": "demo/add", "method": "gated", "model": "fixture", "is_mock": True,
           "seed": 42, "initial_code": "wrong", "final_code": "correct", "usage": {"completion_tokens": 12},
           "duration_s": 0.5}
    row.update(updates)
    return row


class DatasetTests(unittest.TestCase):
    def test_official_mbpp_boundaries(self):
        for task_id, expected in ((1, "prompt"), (10, "prompt"), (11, "test"), (510, "test"),
                                  (511, "validation"), (600, "validation"), (601, "train"), (974, "train")):
            self.assertEqual(mbpp_split(task_id), expected)
        with self.assertRaises(ValueError):
            mbpp_split(975)

    def test_mbpp_separates_reference_and_heldout(self):
        rows = [{"task_id": task_id, "text": "Add one.", "code": "REFERENCE_SECRET",
                 "test_list": ["assert increment(1) == 2", "assert increment(991) == 992", "assert increment(999) == 1000"],
                 "test_setup_code": "", "challenge_test_list": []} for task_id in (510, 511, 600, 601)]
        tasks, hidden, references = convert_mbpp(rows, "validation")
        self.assertEqual([task.task_id for task in tasks], ["MBPP/511", "MBPP/600"])
        public = json.dumps([task.to_dict() for task in tasks])
        self.assertNotIn("REFERENCE_SECRET", public)
        self.assertNotIn("991", public)
        self.assertEqual(tasks[0].entry_point, "increment")
        self.assertEqual(len(hidden[0]["hidden_tests"]), 2)
        self.assertEqual(references[0]["reference"], "REFERENCE_SECRET")
        with self.assertRaises(ValueError):
            convert_mbpp(rows, "test")

    def test_mbpp_provenance_and_source_isolation(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "raw.jsonl"
            source.write_text(json.dumps({"task_id": 511, "text": "Add", "code": "SECRET",
                                          "test_list": ["assert add(1, 2) == 3"] * 3}) + "\n", encoding="utf-8")
            output = Path(directory) / "prepared"
            manifest = prepare_mbpp(output, source=source)
            self.assertEqual(len(manifest["download_sha256"]), 64)
            self.assertTrue((output / "evaluator/source.jsonl").exists())
            self.assertNotIn("SECRET", (output / "tasks.jsonl").read_text())

    def test_demo_load_and_reject_mixed_input(self):
        with tempfile.TemporaryDirectory() as directory:
            prepare_demo(directory)
            tasks = load_tasks(Path(directory) / "tasks.jsonl")
            self.assertEqual([task.task_id for task in tasks], ["demo/add", "demo/palindrome"])
            with self.assertRaises(ValueError):
                load_tasks(Path(directory) / "evaluator/references.jsonl")

    def test_doctest_extraction_does_not_execute(self):
        prompt = '''def increment(x):
    """Add one.
    >>> increment(1)
    2
    >>> value = 2
    >>> increment(value)
    3
    >>> __import__('os').system('do-not-execute')
    0
    """
'''
        self.assertEqual(extract_public_examples(prompt, "increment"), ["assert (increment(1)) == 2"])

    def test_humaneval_all_164_prompt_unchanged_no_secret(self):
        prompt = 'def f(x):\n    """>>> f(1)\n    2\n    """\n'
        problems = {"HumanEval/" + str(i): {"prompt": prompt, "entry_point": "f",
                    "canonical_solution": "SECRET_SOLUTION", "base_input": ["SECRET_TEST"], "plus_input": []} for i in range(164)}
        tasks = convert_humaneval(problems)
        self.assertEqual(len(tasks), 164)
        self.assertEqual(tasks[0].prompt, prompt)
        self.assertNotIn("SECRET", json.dumps([task.to_dict() for task in tasks]))
        del problems["HumanEval/163"]
        with self.assertRaises(ValueError):
            convert_humaneval(problems)


class EvaluationTests(unittest.TestCase):
    def test_frozen_initial_final_and_posthoc_audit(self):
        original = record(generated_tests=[{"code": "assert f(1)", "accepted": True}])
        runner = FakeRunner()
        output = evaluate_record(original, {"task_id": "demo/add", "hidden_tests": ["hidden"]}, runner, "correct")
        self.assertFalse(output["initial_success"])
        self.assertTrue(output["final_success"])
        self.assertTrue(output["evaluated"])
        self.assertEqual(output["test_audit"]["precision"], 1)
        self.assertNotIn("final_success", original)
        self.assertEqual(runner.calls[-1], ("correct", "assert f(1)"))

    def test_missing_and_infrastructure_are_not_failures(self):
        hidden = {"task_id": "demo/add", "hidden_tests": ["hidden"]}
        result = evaluate_record(record(), hidden, FakeRunner(infrastructure=True))
        self.assertIsNone(result["final_success"])
        self.assertFalse(result["evaluated"])
        result = evaluate_record(record(), dict(hidden, hidden_tests=[]), FakeRunner())
        self.assertIsNone(result["initial_success"])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "hidden.jsonl"
            path.write_text("", encoding="utf-8")
            self.assertFalse(evaluate_records([record()], path, FakeRunner())[0]["evaluated"])
        interrupted = evaluate_record(record(status="backend_error"), hidden, FakeRunner())
        self.assertFalse(interrupted["evaluated"])

    def test_export_requires_real_complete_single_trajectories(self):
        rows = [record(task_id="HumanEval/" + str(i), is_mock=False) for i in range(164)]
        self.assertEqual(len(export_evalplus_samples(rows)), 164)
        with self.assertRaises(ValueError):
            export_evalplus_samples(rows[:-1])
        with self.assertRaises(ValueError):
            export_evalplus_samples([dict(row, is_mock=True) for row in rows])
        with self.assertRaises(ValueError):
            export_evalplus_samples(rows + [rows[0]])

    def test_evalplus_requires_base_and_plus_and_matching_solution(self):
        row = record(is_mock=False)
        initial = {"hash": HUMANEVAL_EVALPLUS_HASH, "eval": {row["task_id"]: [{"solution": "wrong", "base_status": "pass", "plus_status": "fail"}]}}
        final = {"hash": HUMANEVAL_EVALPLUS_HASH, "eval": {row["task_id"]: [{"solution": "correct", "base_status": "pass", "plus_status": "pass"}]}}
        result = merge_evalplus_results([row], initial, final)[0]
        self.assertFalse(result["initial_success"])
        self.assertTrue(result["final_success"])
        final["eval"][row["task_id"]][0]["solution"] = "stale"
        with self.assertRaises(ValueError):
            merge_evalplus_results([row], initial, final)

    def test_docker_export_is_offline_and_does_not_mount_host_script_writable(self):
        rows = [record(task_id="HumanEval/" + str(i), is_mock=False) for i in range(164)]
        with tempfile.TemporaryDirectory() as directory:
            script = prepare_bundle(rows, directory)
            command = script.read_text()
            self.assertIn("--network none", command)
            self.assertIn("dst=/input,readonly", command)
            self.assertIn("dst=/results", command)
            self.assertNotIn("dst=/work", command)
            self.assertEqual(len(read_jsonl(Path(directory) / "samples/final.jsonl")), 164)
            self.assertFalse((Path(directory) / "results/final_eval_results.json").exists())


class ReportTests(unittest.TestCase):
    def test_unmeasured_and_mock_never_pollute_real_rate(self):
        rows = [record(evaluated=True, initial_success=False, final_success=True, is_mock=False),
                record(task_id="demo/second", evaluated=False, initial_success=None, final_success=None, is_mock=False),
                record(evaluated=True, initial_success=False, final_success=False, is_mock=True)]
        summaries = summarize(rows)
        real = next(row for row in summaries if row["mode"] == "real")
        mock = next(row for row in summaries if row["mode"] == "mock")
        self.assertEqual(real["final_success_rate"], 1)
        self.assertEqual(real["evaluated"], 1)
        self.assertEqual(real["unevaluated"], 1)
        self.assertEqual(mock["final_success_rate"], 0)
        self.assertEqual(real["mean_completion_tokens"], 12)

    def test_empty_measurements_remain_null_and_exports_exist(self):
        rows = [record(usage={}, duration_s=None)]
        summary = summarize(rows)[0]
        self.assertIsNone(summary["final_success_rate"])
        self.assertIsNone(summary["mean_completion_tokens"])
        self.assertEqual(paired_bootstrap(rows), (None, None))
        with tempfile.TemporaryDirectory() as directory:
            write_report(rows, directory)
            for name in ("summary.json", "summary.csv", "summary.md", "success.svg"):
                self.assertTrue((Path(directory) / name).exists())
            self.assertIn("not evaluated", (Path(directory) / "summary.md").read_text())

    def test_incomplete_token_accounting_excluded(self):
        summary = summarize([record(usage={"completion_tokens": 3, "accounting_complete": False}), record()])[0]
        self.assertEqual(summary["mean_completion_tokens"], 12)
        self.assertEqual(summary["token_observations"], 1)
        self.assertEqual(summary["token_missing_or_incomplete"], 1)


if __name__ == "__main__":
    unittest.main()
