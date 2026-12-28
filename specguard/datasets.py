"""Prepare task-only inputs; evaluator material is written to a separate directory."""
import ast
import doctest
import hashlib
import json
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path
from urllib.request import urlopen

from .types import Task

MBPP_URL = "https://raw.githubusercontent.com/google-research/google-research/master/mbpp/mbpp.jsonl"
EVALPLUS_VERSION = "0.3.1"
HUMANEVAL_VERSION = "v0.1.10"
HUMANEVAL_URL = "https://github.com/evalplus/humanevalplus_release/releases/download/v0.1.10/HumanEvalPlus.jsonl.gz"
HUMANEVAL_RECORDS_SHA256 = "0df1afb91f430bcc71fc7a192daf39c3abe11897a7d6e9da66dee67470603fde"
HUMANEVAL_EVALPLUS_HASH = "fe585eb4df8c88d844eeb463ea4d0302"


def read_jsonl(path):
    with Path(path).open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def write_jsonl(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def load_tasks(path):
    """Only this file, never an evaluator directory, is supplied to the agent."""
    rows = read_jsonl(path)
    allowed = {"task_id", "prompt", "entry_point", "public_tests", "metadata"}
    tasks = []
    seen = set()
    for row in rows:
        if set(row) - allowed:
            raise ValueError("Task input contains non-public fields: " + str(set(row) - allowed))
        task = Task.from_dict(row)
        if task.task_id in seen:
            raise ValueError("Duplicate task ID: " + task.task_id)
        seen.add(task.task_id)
        tasks.append(task)
    return tasks


def _write_dataset(output, tasks, hidden, references, manifest):
    output = Path(output)
    write_jsonl(output / "tasks.jsonl", [task.to_dict() for task in tasks])
    write_jsonl(output / "evaluator" / "hidden.jsonl", hidden)
    write_jsonl(output / "evaluator" / "references.jsonl", references)
    manifest = dict(manifest, prepared_at=datetime.now(timezone.utc).isoformat(),
                    tasks=len(tasks), public_file="tasks.jsonl",
                    tasks_with_public_tests=sum(bool(task.public_tests) for task in tasks),
                    tasks_without_public_tests=sum(not task.public_tests for task in tasks),
                    evaluator_only="evaluator/", schema_version=1)
    manifest["public_sha256"] = hashlib.sha256((output / "tasks.jsonl").read_bytes()).hexdigest()
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest


def prepare_demo(output):
    tasks = [
        Task("demo/add", "Implement add(a, b): return the arithmetic sum of two numbers.", "add",
             ["assert add(2, 3) == 5"], {"dataset": "demo", "split": "smoke", "synthetic": True}),
        Task("demo/palindrome", "Implement is_palindrome(text): ignore case and all non-alphanumeric characters; return whether the remaining string is a palindrome. Empty strings are palindromes.", "is_palindrome",
             ["assert is_palindrome('level') is True"], {"dataset": "demo", "split": "smoke", "synthetic": True}),
    ]
    hidden = [
        {"task_id": "demo/add", "hidden_tests": ["assert add(-2, 1) == -1", "assert add(0, 0) == 0", "assert add(0.5, 0.25) == 0.75"]},
        {"task_id": "demo/palindrome", "hidden_tests": ["assert is_palindrome('A man, a plan, a canal: Panama!') is True", "assert is_palindrome('hello') is False", "assert is_palindrome('') is True", "assert is_palindrome('0P') is False"]},
    ]
    references = [
        {"task_id": "demo/add", "reference": "def add(a, b):\n    return a + b\n"},
        {"task_id": "demo/palindrome", "reference": "def is_palindrome(text):\n    value = ''.join(c for c in text.lower() if c.isalnum())\n    return value == value[::-1]\n"},
    ]
    return _write_dataset(output, tasks, hidden, references, {"dataset": "demo", "purpose": "SMOKE TEST ONLY; not benchmark evidence"})


def mbpp_split(task_id):
    number = int(task_id)
    if 601 <= number <= 974:
        return "train"
    if 511 <= number <= 600:
        return "validation"
    if 11 <= number <= 510:
        return "test"
    if 1 <= number <= 10:
        return "prompt"
    raise ValueError("Unknown MBPP task id: " + str(number))


def _entry_point(public_test):
    calls = [node.func.id for node in ast.walk(ast.parse(public_test))
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)]
    helpers = {"len", "set", "list", "tuple", "str", "int", "float", "sorted", "round", "abs", "all", "any"}
    candidates = [name for name in calls if name not in helpers]
    if not candidates:
        raise ValueError("Cannot infer entry point from public test: " + public_test)
    return candidates[0]


def convert_mbpp(rows, split):
    if split not in {"train", "validation"}:
        raise ValueError("Only official train/validation are allowed for development")
    tasks, hidden, references = [], [], []
    for row in rows:
        if mbpp_split(row["task_id"]) != split:
            continue
        tests = row["test_list"]
        if len(tests) < 3:
            raise ValueError("Expected three official MBPP tests")
        setup = row.get("test_setup_code", "")
        wrap = lambda test: (setup + "\n" + test).strip()
        task_id = "MBPP/" + str(row["task_id"])
        tasks.append(Task(task_id, row["text"], _entry_point(tests[0]), [wrap(tests[0])],
                          {"dataset": "mbpp", "split": split, "public_test_policy": "first official test only"}))
        hidden.append({"task_id": task_id, "hidden_tests": [wrap(test) for test in tests[1:] + row.get("challenge_test_list", [])]})
        references.append({"task_id": task_id, "reference": row["code"]})
    if not tasks:
        raise ValueError("No tasks selected")
    return tasks, hidden, references


def prepare_mbpp(output, split="validation", source=None):
    if source:
        raw = Path(source).read_bytes()
        source_description = str(Path(source).resolve())
    else:
        with urlopen(MBPP_URL, timeout=60) as response:
            raw = response.read()
        source_description = MBPP_URL
    rows = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    tasks, hidden, references = convert_mbpp(rows, split)
    manifest = _write_dataset(output, tasks, hidden, references,
                              {"dataset": "mbpp", "split": split, "source": source_description,
                               "upstream_url": MBPP_URL, "download_sha256": hashlib.sha256(raw).hexdigest(),
                               "downloaded_at": datetime.now(timezone.utc).isoformat() if source is None else None,
                               "source_records": len(rows)})
    # Raw records contain reference solutions and must never become agent input.
    (Path(output) / "evaluator" / "source.jsonl").write_bytes(raw)
    return manifest


def extract_public_examples(prompt, entry_point):
    """Convert simple official doctest expressions; never execute the prompt.

    Skip statements, multi-line expressions, nonliteral outputs, and examples
    requiring preceding variable assignments. No official hidden test is read.
    """
    try:
        tree = ast.parse(prompt)
        function = next(node for node in ast.walk(tree)
                        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == entry_point)
        docstring = ast.get_docstring(function) or ""
        examples = doctest.DocTestParser().get_examples(docstring)
    except (SyntaxError, ValueError, StopIteration):
        return []
    tests = []
    allowed_names = {entry_point, "str", "list", "set", "tuple", "dict", "int", "float", "len",
                     "sorted", "round", "abs", "min", "max", "sum", "bool", "range"}
    for example in examples:
        source = example.source.strip()
        if "\n" in source or not example.want.strip():
            continue
        try:
            expression = ast.parse(source, mode="eval")
            expected = ast.literal_eval(example.want.strip())
        except (SyntaxError, ValueError, TypeError):
            continue
        names = {node.id for node in ast.walk(expression) if isinstance(node, ast.Name)}
        if entry_point not in names or names - allowed_names:
            continue
        # Keep the expression verbatim, without a trailing doctest comment
        # that could swallow our closing parenthesis and comparison.
        code = ast.get_source_segment(source, expression.body)
        if code:
            tests.append("assert (" + code + ") == " + repr(expected))
    return list(dict.fromkeys(tests))


def convert_humaneval(problems):
    if len(problems) != 164 or set(problems) != {"HumanEval/" + str(i) for i in range(164)}:
        raise ValueError("HumanEval+ must contain all 164 standard task IDs")
    return [Task(task_id, value["prompt"], value["entry_point"],
                 extract_public_examples(value["prompt"], value["entry_point"]),
                 {"dataset": "humanevalplus", "split": "test", "version": HUMANEVAL_VERSION,
                  "public_test_policy": "Statically extracted simple official prompt doctests only; unsupported examples skipped"})
            for task_id, value in sorted(problems.items(), key=lambda item: int(item[0].split("/")[-1]))]


def prepare_humaneval(output):
    try:
        installed = metadata.version("evalplus")
        if installed != EVALPLUS_VERSION:
            raise RuntimeError("Install pinned evalplus==" + EVALPLUS_VERSION)
        from evalplus.data import get_human_eval_plus
    except ImportError as exc:
        raise RuntimeError("HumanEval preparation needs optional evalplus==0.3.1; no code execution occurs during preparation") from exc
    problems = get_human_eval_plus()
    tasks = convert_humaneval(problems)
    serialized = json.dumps(problems, sort_keys=True).encode("utf-8")
    loaded_hash = hashlib.sha256(serialized).hexdigest()
    if loaded_hash != HUMANEVAL_RECORDS_SHA256:
        raise ValueError("HumanEval+ contents differ from the verified v0.1.10 release; check cache/override settings")
    # No hidden/reference exports here: the Docker evaluator loads its own pinned copy.
    return _write_dataset(output, tasks, [], [],
                          {"dataset": "humanevalplus", "split": "test", "version": HUMANEVAL_VERSION,
                           "evalplus_version": installed, "upstream_url": HUMANEVAL_URL,
                           "loaded_records_sha256": loaded_hash,
                           "evaluation": "Official EvalPlus in Docker only; hidden.jsonl is intentionally empty"})
