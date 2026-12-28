"""Budgeted function-repair agent with implementation-blind test admission."""
import ast
import json
import re
import time
from dataclasses import asdict

from . import prompts
from .backend import BackendError


class BudgetExhausted(RuntimeError):
    pass


class SandboxError(RuntimeError):
    pass


def parse_json(text):
    """Accept JSON in a code fence or surrounded by brief model prose."""
    text = text.strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    decoder = json.JSONDecoder()
    for match in re.finditer(r"[\[{]", text):
        try:
            value, _ = decoder.raw_decode(text[match.start():])
            return value
        except ValueError:
            continue
    raise ValueError("no valid JSON object or array found")


def extract_code(text):
    fenced = re.search(r"```(?:python|py)?\s*\n(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
    return (fenced.group(1) if fenced else text).strip() + "\n"


_TYPE_ARGS = {"bool", "int", "float", "complex", "str", "bytes", "list", "tuple", "set", "dict"}


def _parse_test(code, entry_point, *, allow_types=False):
    """Require literal arguments (optionally built-in types) and a literal expected result.

    This intentionally narrow prototype does not admit exception tests, helper
    code, property tests, or floating-point tolerance predicates. It proves the
    test's structure, not that its expected value matches the specification.
    """
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, TypeError):
        return None, "invalid_python"
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.Assert):
        return None, "require_single_assert"
    assertion = tree.body[0]
    comparison = assertion.test
    if (not isinstance(comparison, ast.Compare) or len(comparison.ops) != 1
            or not isinstance(comparison.ops[0], ast.Eq)):
        return None, "require_exact_equality_assertion"
    call = comparison.left
    if (not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name)
            or call.func.id != entry_point):
        return None, "require_direct_entry_point_call"
    if any(isinstance(argument, ast.Starred) for argument in call.args):
        return None, "dynamic_arguments"
    if any(keyword.arg is None for keyword in call.keywords):
        return None, "dynamic_arguments"
    try:
        for value in list(call.args) + [keyword.value for keyword in call.keywords]:
            if allow_types and isinstance(value, ast.Name) and value.id in _TYPE_ARGS:
                continue
            ast.literal_eval(value)
    except (ValueError, TypeError, SyntaxError):
        return None, "nonliteral_arguments"
    try:
        ast.literal_eval(comparison.comparators[0])
    except (ValueError, TypeError, SyntaxError):
        return None, "nonliteral_expected_value"
    if assertion.msg is not None:
        try:
            ast.literal_eval(assertion.msg)
        except (ValueError, TypeError, SyntaxError):
            return None, "dynamic_assertion_message"
    return comparison, "static_structure_valid"


def static_test_check(code, entry_point, public_tests=(), *, revised=False):
    """Reject contradictions only for the same literal call as a public example."""
    comparison, reason = _parse_test(code, entry_point, allow_types=revised)
    if comparison is None:
        return False, reason
    if public_tests:
        # Match syntax trees, not Python argument equality (True == 1).
        # Keep keyword order, and never infer bindings or run a function.
        call = ast.dump(comparison.left)
        expected = ast.literal_eval(comparison.comparators[0])
        repeated = False
        for test in public_tests:
            public, _ = _parse_test(test, entry_point, allow_types=revised)
            if public is None or ast.dump(public.left) != call:
                continue
            if ast.literal_eval(public.comparators[0]) != expected:
                return False, "public_expected_conflict"
            repeated = True
        if revised and repeated:
            return False, "repeated_public_example"
    return True, reason


class _Calls:
    def __init__(self, config, backend, record):
        self.config, self.backend, self.record = config, backend, record

    def ask(self, stage, messages, seed):
        usage = self.record["usage"]
        if usage["calls"] >= self.config.max_calls:
            raise BudgetExhausted("max_calls")
        remaining = self.config.max_output_tokens - usage["completion_tokens"]
        if remaining <= 0:
            raise BudgetExhausted("max_output_tokens")
        limit = min(self.config.per_call_tokens, remaining)
        call = {"stage": stage, "seed": seed, "max_tokens": limit,
                "prompt_tokens": None, "completion_tokens": None,
                "duration_s": 0.0, "status": "requested"}
        self.record["calls"].append(call)
        usage["calls"] += 1
        start = time.monotonic()
        accounted = False
        try:
            response = self.backend.complete(messages, max_tokens=limit, seed=seed)
            counts = (response.prompt_tokens, response.completion_tokens)
            if any(type(value) is not int or value < 0 for value in counts):
                raise BackendError("backend returned invalid token accounting")
            if not isinstance(response.text, str) or not response.text.strip():
                raise BackendError("backend returned empty text")
            if not self.backend.is_mock and any(value == 0 for value in counts):
                raise BackendError("non-mock backend returned zero token usage")
            usage["prompt_tokens"] += response.prompt_tokens
            usage["completion_tokens"] += response.completion_tokens
            call["prompt_tokens"], call["completion_tokens"] = counts
            accounted = True
            if response.completion_tokens > limit:
                raise BackendError("backend exceeded requested output token limit")
            call["status"] = "completed"
            return response.text
        except Exception as error:
            call["status"] = "error"
            call["error"] = str(error)
            if not accounted:
                self.record["usage"]["accounting_complete"] = False
            raise BackendError("{}: {}".format(stage, error)) from error
        finally:
            call["duration_s"] = time.monotonic() - start


def _evaluate(code, tests, runner):
    results = []
    for test in tests:
        try:
            outcome = runner.run(code, test)
            value = asdict(outcome)
            value["passed"] = bool(value["passed"]) and value.get("status", "ok") == "ok"
            value["output"] = str(value.get("output", ""))[:4000]
        except Exception as error:
            value = {"passed": False, "output": "runner error: {}".format(error),
                     "duration_s": 0.0, "status": "runner_error"}
        value["test"] = test
        results.append(value)
    return results


def _candidate(code, index, task, accepted, runner):
    public = _evaluate(code, task.public_tests, runner)
    generated = _evaluate(code, accepted, runner)
    return {"index": index, "code": code,
            "public_results": public, "generated_results": generated,
            "public_passed": sum(item["passed"] for item in public),
            "generated_passed": sum(item["passed"] for item in generated)}


def _check_runner(candidate):
    results = candidate["public_results"] + candidate["generated_results"]
    if any(item["status"] not in {"ok", "failed", "timeout", "output_limit"} for item in results):
        raise SandboxError("execution infrastructure failed; inspect candidate test results")


def _passed_public(candidate):
    return {index for index, result in enumerate(candidate["public_results"])
            if result["passed"]}


def _prefer(candidate, current):
    # A higher aggregate score cannot conceal a newly failing public test.
    if not _passed_public(current).issubset(_passed_public(candidate)):
        return False
    return (candidate["public_passed"], candidate["generated_passed"]) > (
        current["public_passed"], current["generated_passed"])


def _feedback(results):
    return [{"test": item["test"], "passed": item["passed"],
             "status": item["status"], "output": item["output"]}
            for item in results]


def _admit_tests(text, task, config, record):
    value = parse_json(text)
    proposed = value.get("tests") if isinstance(value, dict) else value
    if not isinstance(proposed, list):
        raise ValueError("test response must contain a tests list")
    seen = set()
    for index, item in enumerate(proposed):
        code = item if isinstance(item, str) else item.get("code", item.get("test")) if isinstance(item, dict) else None
        entry = {"index": index, "code": code if isinstance(code, str) else "",
                 "generation_reason": item.get("reason", "") if isinstance(item, dict) else "",
                 "accepted": False, "reason": "pending", "review": None}
        record["generated_tests"].append(entry)
        if index >= config.max_generated_tests:
            entry["reason"] = "over_test_limit"
            continue
        if not isinstance(code, str) or not code.strip():
            entry["reason"] = "missing_test_code"
            continue
        code = code.strip()
        entry["code"] = code
        if code in seen:
            entry["reason"] = "duplicate_test"
            continue
        seen.add(code)
        if config.method == "unfiltered":
            entry.update(accepted=True, reason="unfiltered_control")
            continue
        valid, reason = static_test_check(code, task.entry_point, task.public_tests,
                                          revised=config.method == "gated_v2")
        entry["reason"] = "pending_spec_review" if valid else reason
    return [(item["index"], item["code"]) for item in record["generated_tests"]
            if item["reason"] == "pending_spec_review"]


def _apply_reviews(text, record):
    value = parse_json(text)
    reviews = value.get("reviews") if isinstance(value, dict) else value
    if not isinstance(reviews, list):
        raise ValueError("review response must contain a reviews list")
    by_index, duplicates = {}, set()
    for review in reviews:
        if not isinstance(review, dict) or type(review.get("index")) is not int:
            continue
        index = review["index"]
        if index in by_index:
            duplicates.add(index)
        by_index[index] = review
    for item in record["generated_tests"]:
        if item["reason"] != "pending_spec_review":
            continue
        review = by_index.get(item["index"])
        item["review"] = review
        if item["index"] in duplicates:
            item["reason"] = "duplicate_review_decision"
        elif review is None:
            item["reason"] = "missing_review_decision"
        elif type(review.get("accept")) is not bool:
            item["reason"] = "invalid_review_decision"
        elif not isinstance(review.get("reason"), str) or not review["reason"].strip():
            item["reason"] = "missing_review_reason"
        elif review["accept"]:
            item.update(accepted=True, reason="spec_review_accepted")
        else:
            item["reason"] = "spec_review_rejected"


def solve(task, config, backend, runner):
    """Return an audit record. Success against hidden tests is never inferred.

    ``runner.run(code, test)`` must isolate untrusted code; the engine does not
    execute it. Official references, hidden tests, and metadata are excluded
    from every model message. The selected implementation never loses an
    already-passing public test, even if generated-test agreement increases.
    """
    if config.method not in {"oneshot", "feedback", "unfiltered", "gated", "gated_v2"}:
        raise ValueError("unknown method: {}".format(config.method))
    for name in ("max_repairs", "max_calls", "max_output_tokens", "max_generated_tests"):
        if type(getattr(config, name)) is not int or getattr(config, name) < 0:
            raise ValueError(name + " must be a nonnegative integer")
    if type(config.per_call_tokens) is not int or config.per_call_tokens <= 0:
        raise ValueError("per_call_tokens must be a positive integer")
    started = time.monotonic()
    record = {"task_id": task.task_id, "method": config.method,
              "model": backend.model, "is_mock": bool(backend.is_mock),
              "seed": config.seed, "config": asdict(config),
              "initial_code": "", "final_code": "", "selected_candidate": None,
              "status": "running", "stop_reason": "",
              "verified_public": False, "public_passed": 0,
              "public_total": len(task.public_tests), "generated_passed": 0,
              "generated_total": 0, "usage": {"calls": 0, "prompt_tokens": 0,
                  "completion_tokens": 0, "accounting_complete": True},
              "duration_s": 0.0, "candidates": [], "generated_tests": [],
              "calls": [], "errors": []}
    calls = _Calls(config, backend, record)
    best = None
    initial = ""
    accepted = []
    try:
        # This message and seed are identical across all methods.
        initial = extract_code(calls.ask("generate", prompts.generation_messages(task), config.seed))
        record["initial_code"] = initial
        if config.method in {"unfiltered", "gated", "gated_v2"} and config.max_generated_tests > 0:
            generated = calls.ask("tests", prompts.test_messages(task, config.max_generated_tests), config.seed + 1000)
            try:
                pending = _admit_tests(generated, task, config, record)
            except ValueError as error:
                record["errors"].append({"stage": "test_parse", "error": str(error)})
                pending = []
            if config.method in {"gated", "gated_v2"} and pending:
                messages = prompts.review_messages(task, pending, revised=config.method == "gated_v2")
                reviewed = calls.ask("review", messages, config.seed + 2000)
                try:
                    _apply_reviews(reviewed, record)
                except ValueError as error:
                    record["errors"].append({"stage": "review_parse", "error": str(error)})
                    for item in record["generated_tests"]:
                        if item["reason"] == "pending_spec_review":
                            item["reason"] = "invalid_review_json"
        accepted = [item["code"] for item in record["generated_tests"] if item["accepted"]]
        best = _candidate(initial, 0, task, accepted, runner)
        best["selected"] = True
        record["candidates"].append(best)
        _check_runner(best)
        if config.method == "oneshot":
            record["stop_reason"] = "oneshot_complete"
        else:
            for attempt in range(config.max_repairs):
                total = len(best["public_results"]) + len(best["generated_results"])
                passed = best["public_passed"] + best["generated_passed"]
                if total == 0:
                    record["stop_reason"] = "no_tests_available"
                    break
                if passed == total:
                    record["stop_reason"] = "all_available_tests_pass"
                    break
                repaired = extract_code(calls.ask(
                    "repair", prompts.repair_messages(task, best["code"],
                        _feedback(best["public_results"]), _feedback(best["generated_results"])),
                    config.seed + 3000 + attempt))
                candidate = _candidate(repaired, attempt + 1, task, accepted, runner)
                candidate["selected"] = False
                record["candidates"].append(candidate)
                _check_runner(candidate)
                if _prefer(candidate, best):
                    best["selected"] = False
                    candidate["selected"] = True
                    best = candidate
                if repaired.strip() == record["candidates"][-2]["code"].strip():
                    record["stop_reason"] = "unchanged_candidate"
                    break
            if not record["stop_reason"]:
                total = len(best["public_results"]) + len(best["generated_results"])
                passed = best["public_passed"] + best["generated_passed"]
                record["stop_reason"] = "all_available_tests_pass" if total and passed == total else "max_repairs"
        record["status"] = "completed_with_warnings" if record["errors"] else "completed"
    except BudgetExhausted as error:
        record["status"], record["stop_reason"] = "budget_exhausted", str(error)
    except SandboxError as error:
        record["status"], record["stop_reason"] = "sandbox_error", "execution_failed"
        record["errors"].append({"stage": "execution", "error": str(error)})
    except BackendError as error:
        record["status"], record["stop_reason"] = "backend_error", "model_request_failed"
        record["errors"].append({"stage": "backend", "error": str(error)})
    finally:
        for item in record["generated_tests"]:
            if item["reason"] == "pending_spec_review":
                item["reason"] = "review_not_completed"
        accepted = [item["code"] for item in record["generated_tests"] if item["accepted"]]
        # A later API failure must retain and evaluate the initial artifact.
        if best is None and initial:
            best = _candidate(initial, 0, task, accepted, runner)
            best["selected"] = True
            record["candidates"].append(best)
            try:
                _check_runner(best)
            except SandboxError as error:
                if record["status"] != "backend_error":
                    record["status"], record["stop_reason"] = "sandbox_error", "execution_failed"
                record["errors"].append({"stage": "execution", "error": str(error)})
        if best is not None:
            record["final_code"] = best["code"]
            record["selected_candidate"] = best["index"]
            record["public_passed"] = best["public_passed"]
            record["generated_passed"] = best["generated_passed"]
            record["verified_public"] = bool(task.public_tests) and best["public_passed"] == len(task.public_tests)
        record["generated_total"] = len(accepted)
        record["duration_s"] = time.monotonic() - started
    return record
