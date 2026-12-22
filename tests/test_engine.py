import json
import unittest
from unittest.mock import patch

from specguard.backend import BackendError, HTTPBackend, ReplayBackend
from specguard.engine import parse_json, solve, static_test_check
from specguard.types import Completion, RunConfig, Task, TestResult

INITIAL = "def add(a, b):\n    return a - b\n"
REPAIRED = "def add(a, b):\n    return a + b\n"
PUBLIC = "assert add(1, 2) == 3"
CORRECT = "assert add(2, 3) == 5"
WRONG = "assert add(2, 3) == -1"


class ScriptedBackend:
    model = "unit-test-backend"
    is_mock = False

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def complete(self, messages, max_tokens, seed):
        self.requests.append({"messages": messages, "max_tokens": max_tokens, "seed": seed})
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        if isinstance(response, tuple):
            text, tokens = response
        else:
            text, tokens = response, 5
        return Completion(text, 7, tokens)


class MappingRunner:
    """Never executes generated code; fixture behavior is explicit."""
    def __init__(self, passes=None):
        self.passes = passes or {}
        self.requests = []

    def run(self, code, test):
        self.requests.append((code, test))
        passed = test in self.passes.get(code.strip(), set())
        return TestResult(passed, "" if passed else "AssertionError", 0.01)


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.task = Task("demo/add", "Return the sum of integers a and b.", "add", [PUBLIC],
                         {"reference": "SECRET_REFERENCE", "hidden_tests": "SECRET_TEST"})

    def test_static_gate_rejects_vacuous_dynamic_and_indirect_oracles(self):
        invalid = ["assert True", "assert add(1, 2)", "assert add(1, 2) == add(1, 2)",
                   "assert add(1, 2) == reference(1, 2)", "assert 3 == 3",
                   "expected = 3\nassert add(1, 2) == expected",
                   "assert add(*args) == 3", "assert add(x, 2) == 3",
                   "assert add(1, 2) == 3, malicious()", "assert add(1, 2) != 4"]
        for code in invalid:
            with self.subTest(code=code):
                self.assertFalse(static_test_check(code, "add")[0])
        self.assertTrue(static_test_check("assert add(-1, b=2) == 1", "add")[0])

    def test_json_parser_handles_fences_and_prose(self):
        self.assertEqual(parse_json('Here is JSON:\n```json\n{"tests": []}\n```'), {"tests": []})
        with self.assertRaises(ValueError):
            parse_json("this is not JSON")

    def test_conflicting_public_example_skips_review_and_execution(self):
        wrong = "assert add(1,2) == 4"
        generated = json.dumps({"tests": [wrong]})
        runner = MappingRunner({INITIAL.strip(): {PUBLIC}})
        backend = ScriptedBackend([INITIAL, generated])
        result = solve(self.task, RunConfig(), backend, runner)
        self.assertEqual(result["generated_tests"][0]["reason"], "public_expected_conflict")
        self.assertEqual(result["usage"]["calls"], 2)
        self.assertEqual(runner.requests, [(INITIAL, PUBLIC)])
        self.assertEqual(result["stop_reason"], "all_available_tests_pass")

        control = solve(self.task, RunConfig(method="unfiltered", max_repairs=0),
                        ScriptedBackend([INITIAL, generated]), runner)
        self.assertEqual(control["generated_total"], 1)
        self.assertIn((INITIAL, wrong), runner.requests)

    def test_public_check_matches_literal_calls_conservatively(self):
        examples = ["assert f([1]) == helper()", "assert f([True], x='abc') == {'n': 2}"]
        self.assertEqual(static_test_check('assert f([True],x="abc") == {}', "f", examples),
                         (False, "public_expected_conflict"))
        for code in ("assert f([1]) == 0", "assert f([1], x='abc') == {}",
                     "assert f([True], x='abc') == {'n': 2.0}", "assert f([True], 'abc') == {}"):
            with self.subTest(code=code):
                self.assertTrue(static_test_check(code, "f", examples)[0])

    def test_filter_does_not_renumber_tests_or_auto_approve_agreement(self):
        wrong = "assert add(1, 2) == 9"
        generated = json.dumps({"tests": [wrong, CORRECT, PUBLIC]})
        review = json.dumps({"reviews": [
            {"index": 1, "accept": True, "reason": "sum"},
            {"index": 2, "accept": False, "reason": "repeats a public example"}]})
        backend = ScriptedBackend([INITIAL, generated, review])
        result = solve(self.task, RunConfig(max_repairs=0), backend, MappingRunner())
        self.assertNotIn(wrong, backend.requests[2]["messages"][-1]["content"])
        self.assertEqual([t["reason"] for t in result["generated_tests"]],
                         ["public_expected_conflict", "spec_review_accepted", "spec_review_rejected"])

    def test_initial_input_and_seed_identical_for_every_method(self):
        initial_requests = []
        for method in ("oneshot", "feedback", "unfiltered", "gated"):
            backend = ScriptedBackend([INITIAL, '{"tests": []}'])
            solve(self.task, RunConfig(method=method, max_repairs=0), backend, MappingRunner())
            initial_requests.append(backend.requests[0])
        self.assertTrue(all(request == initial_requests[0] for request in initial_requests))
        self.assertIn(PUBLIC, initial_requests[0]["messages"][-1]["content"])

    def test_gate_does_not_reward_tests_that_agree_with_wrong_candidate(self):
        generated = json.dumps({"tests": [{"code": CORRECT}, {"code": WRONG}, {"code": "assert True"}]})
        reviews = json.dumps({"reviews": [
            {"index": 0, "accept": True, "reason": "2 + 3 = 5"},
            {"index": 1, "accept": False, "reason": "-1 is not the sum"}]})
        backend = ScriptedBackend([INITIAL, generated, reviews, REPAIRED])
        runner = MappingRunner({INITIAL.strip(): {WRONG}, REPAIRED.strip(): {PUBLIC, CORRECT}})
        result = solve(self.task, RunConfig(), backend, runner)
        self.assertEqual(result["final_code"], REPAIRED)
        self.assertTrue(result["generated_tests"][0]["accepted"])
        self.assertFalse(result["generated_tests"][1]["accepted"])
        self.assertFalse(result["generated_tests"][2]["accepted"])
        for request in backend.requests[1:3]:
            serialized = json.dumps(request["messages"])
            self.assertNotIn("return a - b", serialized)
            self.assertNotIn("SECRET_REFERENCE", serialized)
            self.assertNotIn("SECRET_TEST", serialized)
        self.assertEqual([call["stage"] for call in result["calls"]], ["generate", "tests", "review", "repair"])
        self.assertEqual(result["usage"]["completion_tokens"], 20)

    def test_public_passes_cannot_be_traded_for_more_generated_passes(self):
        extra_public = "assert add(0, 0) == 0"
        task = Task("regression", self.task.prompt, "add", [PUBLIC, extra_public])
        generated = json.dumps({"tests": [{"code": CORRECT}, {"code": WRONG}]})
        backend = ScriptedBackend([INITIAL, generated, REPAIRED])
        runner = MappingRunner({INITIAL.strip(): {PUBLIC}, REPAIRED.strip(): {extra_public, CORRECT, WRONG}})
        result = solve(task, RunConfig(method="unfiltered", max_repairs=1), backend, runner)
        self.assertEqual(result["final_code"], INITIAL)
        self.assertFalse(result["candidates"][1]["selected"])

    def test_empty_tests_never_report_verified(self):
        task = Task("empty", self.task.prompt, "add")
        backend = ScriptedBackend([INITIAL])
        result = solve(task, RunConfig(method="feedback"), backend, MappingRunner())
        self.assertFalse(result["verified_public"])
        self.assertEqual(result["stop_reason"], "no_tests_available")
        self.assertEqual(result["usage"]["calls"], 1)

    def test_call_budget_counts_test_generation_and_review(self):
        backend = ScriptedBackend([INITIAL, json.dumps({"tests": [{"code": CORRECT}]})])
        result = solve(self.task, RunConfig(max_calls=2), backend, MappingRunner())
        self.assertEqual(result["status"], "budget_exhausted")
        self.assertEqual(result["usage"]["calls"], 2)
        self.assertEqual(result["final_code"], INITIAL)
        self.assertFalse(result["generated_tests"][0]["accepted"])
        self.assertEqual(result["generated_tests"][0]["reason"], "review_not_completed")

    def test_output_budget_clamps_remaining_request(self):
        backend = ScriptedBackend([(INITIAL, 7), (REPAIRED, 3)])
        result = solve(self.task, RunConfig(method="feedback", max_output_tokens=10, per_call_tokens=8),
                       backend, MappingRunner({REPAIRED.strip(): {PUBLIC}}))
        self.assertEqual([item["max_tokens"] for item in backend.requests], [8, 3])
        self.assertEqual(result["usage"]["completion_tokens"], 10)
        self.assertTrue(result["verified_public"])

    def test_api_failure_retains_initial_code_and_marks_accounting_unknown(self):
        backend = ScriptedBackend([INITIAL, BackendError("HTTP 503")])
        result = solve(self.task, RunConfig(method="feedback"), backend, MappingRunner())
        self.assertEqual(result["status"], "backend_error")
        self.assertEqual(result["final_code"], INITIAL)
        self.assertEqual(result["usage"]["calls"], 2)
        self.assertFalse(result["usage"]["accounting_complete"])
        self.assertFalse(result["verified_public"])

    def test_sandbox_failure_stops_without_spending_repair_calls(self):
        class BrokenRunner:
            def run(self, code, test):
                return TestResult(False, "Docker daemon unavailable", 0.01, "runner_error")
        backend = ScriptedBackend([INITIAL])
        result = solve(self.task, RunConfig(method="feedback"), backend, BrokenRunner())
        self.assertEqual(result["status"], "sandbox_error")
        self.assertEqual(result["usage"]["calls"], 1)
        self.assertEqual(result["final_code"], INITIAL)
        self.assertEqual(result["errors"][0]["stage"], "execution")
        self.assertEqual(len(result["candidates"]), 1)

    def test_unknown_execution_status_also_stops(self):
        class UnknownRunner:
            def run(self, code, test):
                return TestResult(False, "worker unavailable", 0.01, "unavailable")
        result = solve(self.task, RunConfig(method="feedback"),
                       ScriptedBackend([INITIAL]), UnknownRunner())
        self.assertEqual(result["status"], "sandbox_error")
        self.assertFalse(result["verified_public"])

    def test_missing_or_duplicate_review_decisions_fail_closed(self):
        generated = json.dumps({"tests": [{"code": CORRECT}, {"code": WRONG}]})
        review = json.dumps({"reviews": [
            {"index": 0, "accept": True, "reason": "sum"},
            {"index": 0, "accept": True, "reason": "duplicate"}]})
        result = solve(self.task, RunConfig(max_repairs=0),
                       ScriptedBackend([INITIAL, generated, review]), MappingRunner())
        self.assertFalse(any(item["accepted"] for item in result["generated_tests"]))
        self.assertEqual(result["generated_tests"][0]["reason"], "duplicate_review_decision")
        self.assertEqual(result["generated_tests"][1]["reason"], "missing_review_decision")

    def test_unfiltered_control_keeps_structurally_bad_tests(self):
        generated = '{"tests": [{"code": "assert True"}]}'
        result = solve(self.task, RunConfig(method="unfiltered", max_repairs=0),
                       ScriptedBackend([INITIAL, generated]), MappingRunner())
        self.assertTrue(result["generated_tests"][0]["accepted"])
        self.assertEqual(result["generated_tests"][0]["reason"], "unfiltered_control")

    def test_replay_is_explicitly_mock(self):
        result = solve(self.task, RunConfig(max_repairs=1), ReplayBackend(),
                       MappingRunner({REPAIRED.strip(): {PUBLIC, CORRECT, "assert add(-1, 1) == 0"}}))
        self.assertTrue(result["is_mock"])
        self.assertIn("NOT-A-MODEL", result["model"])
        self.assertEqual(result["final_code"], REPAIRED)


class HTTPBackendTests(unittest.TestCase):
    class Response:
        def __init__(self, value):
            self.value = value
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def read(self):
            return json.dumps(self.value).encode()

    def test_missing_real_usage_is_rejected(self):
        value = {"choices": [{"message": {"content": "code"}}]}
        with patch("specguard.backend.urllib.request.urlopen", return_value=self.Response(value)):
            with self.assertRaisesRegex(BackendError, "real token usage"):
                HTTPBackend("http://localhost:8000/v1", "model").complete([], 20, 42)

    def test_real_usage_is_preserved(self):
        value = {"choices": [{"message": {"content": "code"}}],
                 "usage": {"prompt_tokens": 100, "completion_tokens": 12, "total_tokens": 112}}
        with patch("specguard.backend.urllib.request.urlopen", return_value=self.Response(value)) as request:
            result = HTTPBackend("http://localhost:8000/v1", "model").complete([], 20, 42)
        self.assertEqual(result.completion_tokens, 12)
        payload = json.loads(request.call_args[0][0].data)
        self.assertEqual(payload["seed"], 42)
        self.assertEqual(payload["max_tokens"], 20)


if __name__ == "__main__":
    unittest.main()
