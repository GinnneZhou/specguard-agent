import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from specguard.cli import read_config
from specguard.serve import check_snapshot, main, server_command


class AwqTest(unittest.TestCase):
    def test_server_matches_agent(self):
        cfg = read_config()
        command = server_command(cfg, "/models/awq", 18148)
        for flag, value in [("--model", "/models/awq"), ("--served-model-name", cfg["model"]),
                            ("--quantization", "awq"), ("--dtype", "half"), ("--port", "18148"),
                            ("--max-model-len", "8192"), ("--max-num-seqs", "1"),
                            ("--gpu-memory-utilization", "0.4")]:
            self.assertEqual(command[command.index(flag) + 1], value)
        self.assertTrue(cfg["model"].endswith("-AWQ"))
        self.assertEqual(cfg["sandbox"], "wasi")
        self.assertIn("--enforce-eager", command)
        self.assertNotIn("--enable-chunked-prefill", command)

    def test_v0_launch(self):
        env = {"VLLM_USE_V1": "1"}
        with patch("sys.argv", ["serve", "--config", "configs/awq_v0.json"]), \
                patch("specguard.serve.snapshot", return_value="/models/awq"), \
                patch("specguard.serve.os.environ", env), patch("os.execv") as run, \
                patch("builtins.print"):
            main()
        self.assertEqual(env["VLLM_USE_V1"], "0")
        args = run.call_args.args[1]
        self.assertIn("--enable-chunked-prefill", args)
        self.assertEqual(args[args.index("--max-num-batched-tokens") + 1], "2048")
        self.assertEqual(args[args.index("--port") + 1], "18157")

    def test_snapshot_rejects_fp16_and_incomplete_download(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            config = path / "config.json"
            config.write_text("{}")
            with self.assertRaisesRegex(ValueError, "AWQ"):
                check_snapshot(path)
            config.write_text(json.dumps({"quantization_config": {"bits": 4, "quant_method": "awq"}}))
            index = {"metadata": {"total_size": 8},
                     "weight_map": {"a": "one.safetensors", "b": "two.safetensors"}}
            (path / "model.safetensors.index.json").write_text(json.dumps(index))
            for name in ["generation_config.json", "tokenizer_config.json", "tokenizer.json",
                         "merges.txt", "vocab.json", "one.safetensors"]:
                (path / name).write_bytes(b"test")
            with self.assertRaises(FileNotFoundError):
                check_snapshot(path)
            (path / "two.safetensors").write_bytes(b"x")
            with self.assertRaisesRegex(ValueError, "Truncated"):
                check_snapshot(path)
            (path / "two.safetensors").write_bytes(b"test")
            self.assertEqual(check_snapshot(path), path)
