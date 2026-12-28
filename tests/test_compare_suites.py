import unittest
from copy import deepcopy
from unittest.mock import Mock

from scripts.compare_suites import check_record, compare_task


class SuiteComparisonTests(unittest.TestCase):
    def setUp(self):
        self.old = {
            "task_id": "HumanEval/0", "initial_code": "same", "initial_success": False,
            "public_test_count": 1, "final_success": True, "hidden_test_count": 1,
            "evaluation_details": {"initial": [{"passed": False, "status": "failed"}],
                                   "final": [{"passed": True, "status": "ok"}]},
            "test_audit": {"accepted_count": 1, "correct_count": 0, "evaluated_count": 1,
                           "reference_only_posthoc": True},
            "generated_tests": [{"index": 0, "code": "assert f(1) == 2", "accepted": True,
                                 "reason": "spec_review_accepted"}],
        }
        self.new = deepcopy(self.old)
        self.new["generated_tests"][0].update(accepted=False, reason="repeated_public_example")
        self.new["test_audit"].update(accepted_count=0, evaluated_count=0)
        self.rows = {"gated": self.old, "gated_v2": self.new}

    def test_nonpassing_repeat_and_absent_method(self):
        runner = Mock()
        runner.run.return_value.status = "failed"
        runner.run.return_value.passed = False
        pair = compare_task(self.rows, runner, "ref")
        self.assertEqual(pair["oneshot_pass"], "")
        self.assertEqual(pair["gated_accepted_repeats"], 1)
        self.assertEqual(pair["gated_repeat_reference_pass"], 0)
        runner.run.assert_called_once_with("ref", "assert f(1) == 2")

    def test_already_rejected_repeat_is_not_subtracted_twice(self):
        self.old["generated_tests"][0].update(accepted=False, reason="nonliteral_arguments")
        pair = compare_task(self.rows)
        self.assertEqual(pair["v2_public_repeats"], 1)
        self.assertEqual(pair["gated_accepted_repeats"], 0)

    def test_mismatched_pair(self):
        self.new["generated_tests"][0]["index"] = 1
        with self.assertRaisesRegex(ValueError, "do not align"):
            compare_task(self.rows)
        self.new["initial_code"] = "changed"
        with self.assertRaisesRegex(ValueError, "initial candidates"):
            compare_task(self.rows)

    def test_provenance_and_outcomes(self):
        cfg = {"seed": 42, "method": "gated"}
        manifest = {"model": "example", "config": cfg}
        frozen = {"task_id": self.old["task_id"], "initial_code": "same"}
        digests = {"hidden_sha256": "input"}
        self.old.update(**cfg, is_mock=False, evaluated=True, evaluation_kind="held_out_tests",
                        status="completed", model="example", run_config=cfg, config=cfg,
                        usage={"accounting_complete": True}, evaluation_metadata=digests)
        check_record(self.old, frozen, manifest, 1, digests)
        for key, bad in (("initial_code", "changed"), ("final_success", False), ("is_mock", True),
                         ("evaluation_metadata", {"hidden_sha256": "changed"})):
            with self.subTest(key=key), self.assertRaises(ValueError):
                check_record(dict(self.old, **{key: bad}), frozen, manifest, 1, digests)


class SuiteRunnerTests(unittest.TestCase):
    def test_matrix_uses_only_public_tasks(self):
        from unittest.mock import patch
        from pathlib import Path
        from scripts.run_suites import run
        with patch("scripts.run_suites.subprocess.run") as launch:
            run(Path("output"), Path("config.json"), 42, True)
        self.assertEqual(launch.call_count, 3)
        for call, n in zip(launch.call_args_list, (2, 5, 5)):
            cmd = call.args[0]
            self.assertEqual(cmd[cmd.index("--tasks") + 1].name, "tasks.jsonl")
            self.assertNotIn("evaluator", str(cmd))
            self.assertIn("--resume", cmd)
            methods = cmd[cmd.index("--methods")+1:cmd.index("--seeds")]
            self.assertEqual(len(methods), n)
            self.assertIn("gated_v2", methods)

    def test_partial_matrix_prevents_evaluation(self):
        from pathlib import Path
        from unittest.mock import patch
        from scripts.run_suites import evaluation_jobs
        with patch("scripts.run_suites.read_jsonl", side_effect=[
                [{"task_id": f"MBPP/{i}"} for i in range(511, 601)], []]):
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                evaluation_jobs(Path("output"), 42)
