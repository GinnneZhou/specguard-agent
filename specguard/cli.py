import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

from .backend import HTTPBackend, ReplayBackend
from .datasets import load_tasks, prepare_demo, read_jsonl, write_jsonl
from .engine import solve
from .evaluate import evaluate_records
from .reporting import write_report
from .sandbox import DockerRunner, TrustedLocalRunner
from .types import RunConfig
from .wasi import WasiRunner

# Keep the original four methods for smoke tests and the MBPP baseline.
METHODS = ("oneshot", "feedback", "unfiltered", "gated")
ALL_METHODS = METHODS + ("gated_v2",)
ROOT = Path(__file__).resolve().parents[1]


def read_config(path=None):
    return json.loads(Path(path or ROOT / "configs/single_24gb.json").read_text(encoding="utf-8"))


def make_config(settings, method, seed=None):
    keys = RunConfig.__dataclass_fields__
    values = {key: settings[key] for key in keys if key in settings}
    values["method"] = method
    if seed is not None:
        values["seed"] = seed
    return RunConfig(**values)


def make_backend(settings, name="http"):
    if name == "replay":
        return ReplayBackend()
    return HTTPBackend(settings["base_url"], settings["model"],
                       api_key=os.environ.get("SPECGUARD_API_KEY", ""),
                       temperature=settings.get("temperature", 0.2))


def make_runner(settings, is_mock=False):
    if is_mock:
        return TrustedLocalRunner(allow=True)
    executor = settings.get("sandbox", "docker")
    if executor == "wasi":
        return WasiRunner(ROOT / "runs/wasi", timeout=settings.get("sandbox_timeout", 10))
    if executor != "docker":
        raise ValueError(f"Unsupported sandbox: {executor}")
    return DockerRunner(image=settings.get("sandbox_image", "specguard-sandbox:py311"),
                        timeout=settings.get("sandbox_timeout", 10))


def _manifest(tasks_path, settings, config, backend):
    digest = hashlib.sha256()
    for source in sorted((ROOT / "specguard").glob("*.py")):
        digest.update(source.name.encode("utf-8"))
        digest.update(source.read_bytes())
    try:
        revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                  capture_output=True, text=True, timeout=3).stdout.strip() or None
    except (OSError, subprocess.TimeoutExpired):
        revision = None
    return {"schema_version": 1, "config": asdict(config), "model": backend.model,
            "model_revision": settings.get("model_revision", "UNRECORDED: record the served model revision before final experiments"),
            "is_mock": backend.is_mock, "tasks_sha256": hashlib.sha256(Path(tasks_path).read_bytes()).hexdigest(),
            "source_git_revision": revision, "python": sys.version, "platform": platform.platform(),
            "source_sha256": digest.hexdigest(),
            "execution_settings": {key: settings.get(key) for key in
                                   ("sandbox", "sandbox_image", "sandbox_timeout", "base_url", "server_version", "vllm")},
            "created_at": datetime.now(timezone.utc).isoformat()}


def run_tasks(args):
    settings = read_config(args.config)
    config = make_config(settings, args.method, args.seed)
    tasks = load_tasks(args.tasks)
    if args.limit is not None:
        if args.limit <= 0:
            raise ValueError("--limit must be positive")
        tasks = tasks[:args.limit]
    if not tasks:
        raise ValueError("Task file is empty")
    backend = make_backend(settings)
    runner = make_runner(settings)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    results_file, manifest_file = out / "results.jsonl", out / "run.json"
    manifest = _manifest(args.tasks, settings, config, backend)
    if settings.get("sandbox") == "wasi":
        manifest["execution_settings"]["sandbox_image"] = WasiRunner.image
    manifest["selected_task_ids"] = [task.task_id for task in tasks]
    previous = []
    if manifest_file.exists() or results_file.exists():
        if not args.resume or not manifest_file.exists():
            raise ValueError("Output already has a run; choose a new directory or use --resume")
        old = json.loads(manifest_file.read_text())
        for key in ("config", "model", "model_revision", "tasks_sha256", "is_mock", "selected_task_ids",
                    "source_sha256", "source_git_revision", "execution_settings"):
            if old.get(key) != manifest.get(key):
                raise ValueError("Resume would change experiment field: " + key)
        previous = read_jsonl(results_file) if results_file.exists() else []
        if len({row["task_id"] for row in previous}) != len(previous):
            raise ValueError("Existing results contain duplicate task IDs; cannot resume")
        failures = [row for row in previous if row.get("status") in {"backend_error", "sandbox_error"}]
        if failures:
            # Retain failure diagnostics but retry the task once the service is repaired.
            with (out / "failed_attempts.jsonl").open("a", encoding="utf-8") as audit:
                for row in failures:
                    audit.write(json.dumps(row, ensure_ascii=False) + "\n")
            previous = [row for row in previous if row.get("status") not in {"backend_error", "sandbox_error"}]
            staging = out / "results.resume.jsonl"
            write_jsonl(staging, previous)
            staging.replace(results_file)
    else:
        manifest_file.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    done = {record["task_id"] for record in previous}
    with results_file.open("a", encoding="utf-8") as handle:
        for index, task in enumerate(tasks, 1):
            if task.task_id in done:
                continue
            print("[{}/{}] {} {}".format(index, len(tasks), args.method, task.task_id), flush=True)
            record = solve(task, config, backend, runner)
            record["run_config"] = asdict(config)
            record["dataset_metadata"] = task.metadata
            record["seed"] = config.seed
            record["public_test_count"] = len(task.public_tests)
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            handle.flush()
            if record.get("status") in {"backend_error", "sandbox_error"}:
                print("Stopped after an error; inspect the recorded trace. No further tasks were run.", file=sys.stderr)
                return 2
    print("Saved frozen trajectories to " + str(results_file))
    print("Run held-out evaluation separately; public test passes are not benchmark success.")
    return 0


def smoke(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if (out / "results.jsonl").exists():
        raise ValueError("Smoke output exists; use a fresh --out directory")
    prepare_demo(out / "data")
    tasks = load_tasks(out / "data/tasks.jsonl")
    settings = read_config()
    runner = make_runner(settings, is_mock=True)
    records = []
    for method in METHODS:
        for task in tasks:
            config = make_config(settings, method)
            record = solve(task, config, ReplayBackend(), runner)
            record["seed"] = config.seed
            record["public_test_count"] = len(task.public_tests)
            records.append(record)
    write_jsonl(out / "results.jsonl", records)
    evaluated = evaluate_records(records, out / "data/evaluator/hidden.jsonl", runner,
                                 out / "data/evaluator/references.jsonl")
    write_jsonl(out / "evaluated.jsonl", evaluated)
    write_report(evaluated, out / "summary")
    gated = [row for row in evaluated if row["method"] == "gated"]
    if not gated or not all(row.get("final_success") for row in gated):
        raise RuntimeError("Bundled deterministic smoke test failed")
    print("PASS: offline replay pipeline. This is NOT a real-model benchmark.")
    print("Results: " + str(out.resolve()))
    return 0


def evaluate(args):
    records = read_jsonl(args.results)
    if any(record.get("is_mock") is not False for record in records):
        raise ValueError("Use the smoke command for trusted replay; this evaluator requires real-model records")
    runner = make_runner(read_config(args.config))
    evaluated = evaluate_records(records, args.hidden, runner, args.references)
    destination = Path(args.out)
    if destination.exists():
        raise ValueError("Evaluation output already exists")
    write_jsonl(destination, evaluated)
    write_report(evaluated, destination.parent / "summary")
    print("Saved " + str(destination))
    return 0


def doctor(args):
    settings = read_config(args.config)
    checks = {"python": sys.version.split()[0], "sandbox": settings.get("sandbox", "docker"),
              "nvidia_smi": shutil.which("nvidia-smi"), "model": settings["model"],
              "endpoint": settings["base_url"], "gpu_test_completed": False}
    commands = {"gpu": ["nvidia-smi", "--query-gpu=name,memory.total,memory.free,driver_version", "--format=csv,noheader"]}
    if checks["sandbox"] == "wasi":
        try:
            checks["wasi"] = make_runner(settings).run("x = 1", "assert x == 1").status
        except (OSError, ValueError) as exc:
            checks["wasi"] = str(exc)
    else:
        checks["docker_executable"] = shutil.which("docker")
        commands["docker_daemon"] = ["docker", "info", "--format", "{{.ServerVersion}}"]
    for name, command in commands.items():
        if shutil.which(command[0]):
            try:
                result = subprocess.run(command, capture_output=True, text=True, timeout=10)
                checks[name] = result.stdout.strip() if result.returncode == 0 else "unavailable"
            except subprocess.TimeoutExpired:
                checks[name] = "timeout"
    print(json.dumps(checks, indent=2, ensure_ascii=False))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="SpecGuard: reproducible test-guided Python coding agent")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("smoke", help="Offline deterministic fixtures; no GPU or dependencies")
    p.add_argument("--out", default="runs/smoke")
    p.set_defaults(func=smoke)
    p = sub.add_parser("run", help="Run the model and freeze trajectories in the configured sandbox")
    p.add_argument("--tasks", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--method", choices=ALL_METHODS, default="gated")
    p.add_argument("--config")
    p.add_argument("--seed", type=int)
    p.add_argument("--limit", type=int)
    p.add_argument("--resume", action="store_true")
    p.set_defaults(func=run_tasks)
    p = sub.add_parser("evaluate", help="Post-run held-out evaluation in the configured sandbox")
    p.add_argument("--results", required=True)
    p.add_argument("--hidden", required=True)
    p.add_argument("--references")
    p.add_argument("--out", required=True)
    p.add_argument("--config")
    p.set_defaults(func=evaluate)
    p = sub.add_parser("doctor")
    p.add_argument("--config")
    p.set_defaults(func=doctor)
    p = sub.add_parser("web", help="Local interactive demo on 127.0.0.1")
    p.add_argument("--backend", choices=("replay", "http"), default="replay")
    p.add_argument("--port", type=int, default=7860)
    p.add_argument("--config")
    p.add_argument("--out", default="runs/web")
    p.set_defaults(func=lambda args: __import__("specguard.web", fromlist=["serve"]).serve(args))
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (OSError, ValueError, RuntimeError) as exc:
        print("ERROR: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
