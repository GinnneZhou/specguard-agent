import unittest
from unittest.mock import patch
from pathlib import Path

from scripts.compare_mbpp import compare_task, load_group, summarize
from specguard.cli import METHODS


class PairedAnalysisTest(unittest.TestCase):
    def setUp(self):
        self.task = "MBPP/511"
        self.groups = {}
        for method in METHODS:
            tests = []
            if method in ("unfiltered", "gated"):
                tests = [
                    {"index": 0, "code": "assert f(1) == 1", "accepted": True},
                    {"index": 1, "code": "assert f(2) == 2", "accepted": method == "unfiltered",
                     "reason": "spec_review_rejected" if method == "gated" else "unfiltered_control"},
                ]
            count = sum(t["accepted"] for t in tests)
            self.groups[method] = {self.task: {
                "model": "model", "initial_code": "a", "initial_success": False,
                "final_code": "b" if tests else "a", "final_success": bool(tests),
                "evaluation_metadata": {"hidden_sha256": "h", "reference_sha256": "r"},
                "generated_tests": tests, "test_audit": {"correct_count": count, "accepted_count": count},
                "usage": {"calls": 3, "prompt_tokens": 10, "completion_tokens": 5},
                "calls": [{"stage": "generate"}, {"stage": "repair"}, {"stage": "repair"}],
                "duration_s": 1.0,
            }}
        self.gated = self.groups["gated"][self.task]

    def test_counts_passes_lost_and_repairs_per_task(self):
        pair = compare_task(self.task, self.groups)
        self.assertEqual(pair["filtered_reference_pass"], 1)
        self.assertEqual(pair["filtered_reference_nonpass"], 0)
        stats = summarize("gated", 42, self.groups["gated"])
        self.assertEqual((stats["repair_tasks"], stats["repair_calls"], stats["rescued"]), (1, 2, 1))

    def test_rejects_changed_generated_test(self):
        self.gated["generated_tests"][1]["code"] = "assert f(2) == 3"
        with self.assertRaisesRegex(ValueError, "align"):
            compare_task(self.task, self.groups)

    def test_rejects_different_initial_code_or_evaluator(self):
        self.gated["initial_code"] = "different"
        with self.assertRaisesRegex(ValueError, "initial_code"):
            compare_task(self.task, self.groups)
        self.gated["initial_code"] = "a"
        self.gated["evaluation_metadata"]["reference_sha256"] = "other"
        with self.assertRaisesRegex(ValueError, "reference_sha256"):
            compare_task(self.task, self.groups)

    def test_rejects_partial_or_duplicate_data(self):
        rows = [{"task_id": f"MBPP/{i}"} for i in range(511, 601)]
        for records in (rows[:5], rows + rows[:1]):
            with patch("scripts.compare_mbpp.read_jsonl", return_value=records):
                with self.assertRaisesRegex(ValueError, "exactly once"):
                    load_group(Path("unused"), "gated", 42)
