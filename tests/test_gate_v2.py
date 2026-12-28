import ast
import json
import unittest

from specguard.datasets import extract_public_examples
from specguard.engine import static_test_check, solve
from specguard.types import RunConfig, Task
from test_engine import MappingRunner, ScriptedBackend, INITIAL, CORRECT, PUBLIC


class GateV2Tests(unittest.TestCase):
    def test_types_only_as_direct_arguments(self):
        for code in ["assert f([1], int) == []", "assert f([1], kind=str) == [1]"]:
            self.assertFalse(static_test_check(code, "f")[0])
            self.assertTrue(static_test_check(code, "f", revised=True)[0])
        for code in ["assert f(helper) == []", "assert f(int(2)) == 2",
                     "assert f([int]) == 0", "assert f(str.upper) == 1",
                     "assert f(0) == bool", "assert f(**args) == 3"]:
            self.assertFalse(static_test_check(code, "f", revised=True)[0])

    def test_repeated_public_distinct_from_conflict(self):
        public = ["assert f([1], int)==[]"]
        self.assertEqual(static_test_check("assert f([1],int) == []", "f", public, revised=True),
                         (False, "repeated_public_example"))
        self.assertEqual(static_test_check("assert f([1],int) == [1]", "f", public, revised=True),
                         (False, "public_expected_conflict"))

    def test_only_review_changes_and_indices_survive(self):
        task = Task("test/add", "sum", "add", [PUBLIC], {"hidden_tests": "HIDDEN"})
        requests = []
        for method in ("gated", "gated_v2"):
            backend = ScriptedBackend([INITIAL, json.dumps({"tests": [PUBLIC, CORRECT]}),
                                      json.dumps({"reviews": [{"index": 1, "accept": True, "reason": "sum"}]})])
            record = solve(task, RunConfig(method=method, max_repairs=0), backend, MappingRunner())
            self.assertTrue(record["generated_tests"][1]["accepted"])
            requests.append(backend.requests)
        self.assertEqual(requests[0][:2], requests[1][:2])
        self.assertNotEqual(requests[0][2]["messages"][0], requests[1][2]["messages"][0])
        self.assertNotIn("HIDDEN", json.dumps(requests))
        self.assertNotIn("return a - b", json.dumps(requests[1][2]))
        self.assertEqual(record["generated_tests"][0]["reason"], "repeated_public_example")

    def test_doctest_inline_comment(self):
        prompt = 'def f(s):\n    """>>> f("#") # comment\n    1\n    """\n'
        tests = extract_public_examples(prompt, "f")
        self.assertEqual(len(tests), 1)
        self.assertEqual(ast.literal_eval(ast.parse(tests[0]).body[0].test.left.args[0]), "#")

    def test_humaneval_separates_reference_and_public_helpers(self):
        import gzip
        import hashlib
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from scripts import prepare_humaneval_base as base
        from specguard.datasets import read_jsonl
        prompt = "def helper():\n    return 1\n\ndef f():\n    \"\"\"Return one.\"\"\"\n"
        task = dict(prompt=prompt, entry_point="f", canonical_solution="    return helper()\n",
                    test="def check(candidate):\n    assert candidate() == 1")
        data = gzip.compress(b"\n".join(json.dumps(dict(task, task_id=f"HumanEval/{i}")).encode()
                                      for i in range(164)))
        with tempfile.TemporaryDirectory() as directory, patch.object(
                base, "SHA256", hashlib.sha256(data).hexdigest()):
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, "archive"):
                base.prepare(data + b"extra", root)
            base.prepare(data, root)
            public = read_jsonl(root / "tasks.jsonl")[0]
            hidden = read_jsonl(root / "evaluator/hidden.jsonl")[0]["hidden_tests"][0]
            reference = read_jsonl(root / "evaluator/references.jsonl")[0]["reference"]
            self.assertEqual(public["prompt"], prompt)
            self.assertNotIn("check(candidate)", str(public))
            self.assertIn("def helper()", hidden)
            self.assertIn("check(f)", hidden)
            self.assertNotIn("def f()", hidden)
            self.assertEqual(reference, prompt + task["canonical_solution"])
