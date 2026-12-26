from argparse import Namespace
from dataclasses import asdict
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from specguard.cli import ROOT, make_runner, run_tasks
from specguard.datasets import prepare_demo, read_jsonl
from specguard.sandbox import DockerRunner, TrustedLocalRunner


class RunnerTests(unittest.TestCase):
    def test_unknown_sandbox_is_rejected(self):
        with self.assertRaises(ValueError):
            make_runner({"sandbox": "local"})

    @unittest.skipUnless((ROOT / "runs/wasi/wasmtime").is_file(), "optional WASI runtime")
    def test_wasi_execution(self):
        runner = make_runner({"sandbox": "wasi"})
        with patch.dict("os.environ", {"SPECGUARD_TEST_SECRET": "private"}):
            result = runner.run("import os, math", "assert math.sqrt(4) == 2\n"
                                "assert 'SPECGUARD_TEST_SECRET' not in os.environ\n"
                                f"assert not os.path.exists({str(Path(__file__).resolve())!r})")
        self.assertTrue(result.passed, result.output)
        self.assertEqual(runner.run("x = 1", "assert x == 2").status, "failed")
        self.assertFalse(runner.run("raise SystemExit(0)", "assert False").passed)
        self.assertEqual(runner.run("print('a'*100000)", "assert True").status, "output_limit")
        runner.timeout = 0.5
        self.assertEqual(runner.run("while True: pass", "assert True").status, "timeout")

    def test_fixture_requires_explicit_optin(self):
        with self.assertRaises(ValueError):
            TrustedLocalRunner()

    def test_fixture_success_failure_exit_and_timeout(self):
        runner = TrustedLocalRunner(allow=True, timeout=0.15)
        self.assertTrue(runner.run("def add(a,b): return a+b", "assert add(1,2)==3").passed)
        self.assertFalse(runner.run("def add(a,b): return a-b", "assert add(1,2)==3").passed)
        self.assertFalse(runner.run("raise SystemExit(0)", "assert False").passed)
        self.assertEqual(runner.run("while True: pass", "assert True").status, "timeout")

    def test_output_is_bounded(self):
        result = TrustedLocalRunner(allow=True).run("print('x' * 100000)", "assert True")
        self.assertFalse(result.passed)
        self.assertEqual(result.status, "output_limit")
        self.assertLessEqual(len(result.output), 6000)

    def test_docker_has_required_isolation(self):
        with patch("specguard.sandbox.shutil.which", return_value="/bin/docker"):
            command = DockerRunner().command(Path("/tmp/test"), "test-container")
        for value in ("--read-only", "--network", "none", "--cap-drop", "ALL", "--pids-limit", "--memory", "--user", "65534:65534"):
            self.assertIn(value, command)
        self.assertIn("type=bind,src=/tmp/test,dst=/workspace,readonly", command)


class ResumeTests(unittest.TestCase):
    def test_resume_retries_service_failure_without_duplicate_tasks(self):
        class Backend:
            model, is_mock = "test-model", False
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prepare_demo(root / "data")
            args = Namespace(config=None, method="gated", seed=42,
                             tasks=str(root / "data/tasks.jsonl"), limit=1,
                             out=str(root / "run"), resume=False)
            failed = {"task_id": "demo/add", "status": "backend_error", "errors": ["offline"]}
            ok = {"task_id": "demo/add", "status": "completed", "errors": []}
            with patch("specguard.cli.make_backend", return_value=Backend()), patch("specguard.cli.make_runner"), patch("specguard.cli.solve", return_value=failed):
                self.assertEqual(run_tasks(args), 2)
            args.resume = True
            with patch("specguard.cli.make_backend", return_value=Backend()), patch("specguard.cli.make_runner"), patch("specguard.cli.solve", return_value=ok) as solve:
                self.assertEqual(run_tasks(args), 0)
                self.assertEqual(solve.call_count, 1)
            rows = read_jsonl(root / "run/results.jsonl")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["status"], "completed")
            self.assertTrue((root / "run/failed_attempts.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
