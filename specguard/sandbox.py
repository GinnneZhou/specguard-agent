"""Process limits, Docker execution and trusted replay.

The local runner is deliberately limited to the bundled deterministic replay.
It is NOT an isolation boundary for generated or downloaded code.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from .types import TestResult


def _program(code, test, marker):
    return ("import builtins\n"
            "_print = builtins.print\n"
            "_ns = {'__name__': '__candidate__'}\n"
            "exec(compile(" + repr(code) + ", '<candidate>', 'exec'), _ns)\n"
            "exec(compile(" + repr(test) + ", '<test>', 'exec'), _ns)\n"
            "_print(" + repr(marker) + ")\n")


def _bounded_process(command, timeout, limit=32768, *, stdin=None):
    """Drain output without allowing arbitrary output to exhaust host memory."""
    process = subprocess.Popen(command, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    chunks = []
    overflow = threading.Event()

    def read_output():
        size = 0
        while True:
            block = process.stdout.read(4096)
            if not block:
                break
            remaining = limit - size
            if remaining > 0:
                chunks.append(block[:remaining])
            size += len(block)
            if size > limit:
                overflow.set()
                process.kill()
                break

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    status = "ok"
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        status = "timeout"
        process.kill()
        process.wait()
    reader.join(timeout=2)
    if not reader.is_alive():
        process.stdout.close()
    if overflow.is_set():
        status = "output_limit"
    return process.returncode, b"".join(chunks).decode("utf-8", errors="replace"), status


class DockerRunner:
    def __init__(self, image="specguard-sandbox:py311", timeout=10.0,
                 memory="256m", cpus="1"):
        self.image, self.timeout = image, timeout
        self.memory, self.cpus = memory, cpus
        if not shutil.which("docker"):
            raise RuntimeError("Docker unavailable. Install Docker or configure the WASI sandbox.")

    def command(self, directory, name):
        return ["docker", "run", "--rm", "--name", name, "--network", "none",
                "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                "--user", "65534:65534", "--memory", self.memory, "--memory-swap", self.memory,
                "--cpus", self.cpus, "--pids-limit", "64",
                "--tmpfs", "/tmp:rw,noexec,nosuid,size=32m",
                "--mount", "type=bind,src=" + str(directory) + ",dst=/workspace,readonly",
                self.image, "python", "-I", "-B", "/workspace/main.py"]

    def run(self, code, test):
        start = time.monotonic()
        marker = "SPECGUARD_PASS_" + uuid.uuid4().hex
        name = "specguard-" + uuid.uuid4().hex[:20]
        with tempfile.TemporaryDirectory(prefix="specguard-") as temp:
            directory = Path(temp).resolve()
            os.chmod(directory, 0o755)
            script = directory / "main.py"
            script.write_text(_program(code, test, marker), encoding="utf-8")
            os.chmod(script, 0o644)
            try:
                rc, output, status = _bounded_process(self.command(directory, name), self.timeout)
            except OSError as exc:
                return TestResult(False, str(exc), time.monotonic() - start, "runner_error")
            finally:
                # Killing the docker client alone does not reliably stop its container.
                try:
                    subprocess.run(["docker", "rm", "-f", name], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=10, check=False)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        passed = rc == 0 and marker in output.splitlines() and status == "ok"
        if status == "ok" and rc in (125, 126, 127):
            status = "runner_error"
        elif status == "ok" and not passed:
            status = "failed"
        return TestResult(passed, output.replace(marker, "").strip()[-6000:],
                          time.monotonic() - start, status)


class TrustedLocalRunner:
    """Only for our own replay fixture. Never use with an HTTP/LLM backend."""
    def __init__(self, allow=False, timeout=2.0):
        if not allow:
            raise ValueError("TrustedLocalRunner requires explicit fixture-only authorization")
        self.timeout = timeout

    def run(self, code, test):
        start = time.monotonic()
        marker = "SPECGUARD_PASS_" + uuid.uuid4().hex
        rc, output, status = _bounded_process(
            [sys.executable, "-I", "-B", "-c", _program(code, test, marker)], self.timeout)
        passed = rc == 0 and marker in output.splitlines() and status == "ok"
        return TestResult(passed, output.replace(marker, "").strip()[-6000:],
                          time.monotonic() - start, status if status != "ok" else ("ok" if passed else "failed"))
