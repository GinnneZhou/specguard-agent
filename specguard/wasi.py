"""Execute one test per Wasmtime process, with no host files or network grants."""
import hashlib
import json
from pathlib import Path
import tempfile
import time
import uuid
import weakref

from .sandbox import _bounded_process, _program
from .types import TestResult

PYTHON_SHA256 = "658cb6add2bbf8dfe84d67fb85430956d5a8b2b1d694d33432d654cdf048f813"
RUNTIME_SHA256 = {
    "64dae1cf5080f3435ed4a06af7a371f9501f4bb459c6af081b28f3a627bf0bf7",  # Linux x86-64
    "e14e404d8238ae24edad2955ea3cf978537fa34427ec764762414975a9872917",  # macOS arm64
}


class WasiRunner:
    image = "wasmtime-51.0.0/cpython-3.11.3-wasi"

    def __init__(self, directory, timeout=10):
        self.timeout = timeout
        root = Path(directory).resolve()
        self.runtime = root / "wasmtime"
        self.module = root / "python-3.11.3.wasm"
        if hashlib.sha256(self.runtime.read_bytes()).hexdigest() not in RUNTIME_SHA256:
            raise ValueError("Unexpected Wasmtime binary")
        if hashlib.sha256(self.module.read_bytes()).hexdigest() != PYTHON_SHA256:
            raise ValueError("Unexpected CPython WASI binary")
        # Only trusted compiled interpreter code is cached, never guest state.
        temp = tempfile.TemporaryDirectory(prefix="specguard-wasi-")
        weakref.finalize(self, temp.cleanup)
        cache = Path(temp.name)
        config = cache / "cache.toml"
        config.write_text("[cache]\ndirectory = " + json.dumps(str(cache / "modules")) + "\n")
        self._command = [
            str(self.runtime), "run", "-C", f"cache-config={config}",
            "-O", "opt-level=0", "-W", "max-memory-size=268435456",
            "-S", "inherit-network=n,tcp=n,udp=n,allow-ip-name-lookup=n,inherit-env=n",
            str(self.module), "-I", "-B", "-",
        ]

    def run(self, code, test):
        start = time.monotonic()
        marker = "SPECGUARD_PASS_" + uuid.uuid4().hex
        # Supply just the program as stdin. No --dir, --env or shell access.
        with tempfile.TemporaryFile() as source:
            source.write(_program(code, test, marker).encode("utf-8"))
            source.seek(0)
            try:
                rc, out, status = _bounded_process(self._command, self.timeout, stdin=source)
            except OSError as exc:
                return TestResult(False, str(exc), time.monotonic() - start, "runner_error")
        passed = status == "ok" and rc == 0 and marker in out.splitlines()
        if status == "ok" and not passed:
            runtime_error = rc != 0 and out.startswith(("Error: failed to ", str(self.runtime) + ":"))
            status = "runner_error" if runtime_error else "failed"
        return TestResult(passed, out.replace(marker, "").strip()[-6000:],
                          time.monotonic() - start, status)
