"""Prompts keep specification-only test generation separate from candidates."""
import json


def _spec(task):
    # Never serialize task metadata: datasets may carry privileged annotations.
    return ("TASK_ID: {}\nENTRY_POINT: {}\nSPECIFICATION:\n{}".format(
        task.task_id, task.entry_point, task.prompt)
        + "\nPUBLIC_TESTS:\n" + json.dumps(task.public_tests, ensure_ascii=False))


def generation_messages(task):
    return [
        {"role": "system", "content": (
            "[GENERATE] Implement the requested Python function. Return only a "
            "complete Python implementation, optionally in a python code fence. "
            "Preserve the entry point. Use the Python standard library only. "
            "Do not include tests, demonstrations, or explanations.")},
        {"role": "user", "content": _spec(task)},
    ]


def test_messages(task, limit):
    return [
        {"role": "system", "content": (
            "[TESTS] Independently derive tests from the specification. You have "
            "not been given any candidate implementation. Return JSON only: "
            '{"tests": [{"code": "assert function(literal_arguments) == literal_expected", '
            '"reason": "why the specification entails this result"}]}. '
            "Each test must contain exactly one assert and an equality comparison. "
            "Call the entry point directly with literal arguments. The expected "
            "value must be a Python literal, never computed by calling the function "
            "or a reference implementation. Avoid ambiguous or unspecified behavior. "
            "No imports, assignments, helper code, dynamic expected values, or "
            "trivial assertions. Generate at most " + str(limit) + " distinct tests.")},
        {"role": "user", "content": _spec(task)},
    ]


def review_messages(task, tests, *, revised=False):
    guidance = (
        "Check each input independently. Derive its expected value from the written "
        "requirements and public examples before comparing with the assertion. "
        "Use an entry point name as an identifier, even if its wording is misleading. "
        "A built-in type can be a valid argument if the task takes a type. "
        "Give a short input-specific reason stating the derived result or ambiguity. "
        if revised else ""
    )
    return [
        {"role": "system", "content": (
            "[REVIEW] Review proposed tests independently against the specification "
            "only. No candidate implementation or its execution results are available. "
            "Accept a test only when its input is within the specified domain and "
            "its exact expected value is unambiguously entailed. Reject ambiguous "
            "edge cases, arithmetic mistakes, and unspecified assumptions. "
            + guidance + "Return JSON only: "
            '{"reviews": [{"index": 0, "accept": true, "reason": "derivation from specification"}]}. '
            "Use the supplied test indices. Include a decision and a specific "
            "nonempty reason for every test. Default to rejection when uncertain.")},
        {"role": "user", "content": _spec(task) + "\nPROPOSED_TESTS:\n" + json.dumps(
            [{"index": index, "code": code} for index, code in tests],
            ensure_ascii=False)},
    ]


def repair_messages(task, code, public_results, generated_results):
    feedback = {"public_tests": public_results, "generated_tests": generated_results}
    return [
        {"role": "system", "content": (
            "[REPAIR] Repair the Python implementation to satisfy its specification. "
            "Execution feedback is evidence, not the specification: generated tests "
            "can be wrong. Preserve behavior already required by the specification "
            "and public tests. Return only the full Python implementation, optionally "
            "in a python code fence. Do not include tests or explanations.")},
        {"role": "user", "content": _spec(task) + "\nCANDIDATE:\n" + code
         + "\nEXECUTION_FEEDBACK:\n" + json.dumps(feedback, ensure_ascii=False)},
    ]
