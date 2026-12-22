#!/usr/bin/env python3
"""Reproduce the MBPP validation assertion experiment without executing task code."""
import argparse
import ast
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from specguard.datasets import load_tasks
from specguard.engine import static_test_check


def change_expected(value):
    if type(value) is bool:
        return not value
    if type(value) in (int, float):
        return value + 1
    if type(value) is str:
        return value + '!'
    if type(value) is dict:
        return {} if value else {'x': 1}
    if type(value) in (list, tuple):
        return value + type(value)([0])
    raise ValueError(f'Unsupported expected value type: {type(value).__name__}')


def expected_pair(test):
    """Return the same call and two same-type alternatives for a valid assertion."""
    expr = ast.parse(test).body[0].test
    call = ast.unparse(expr.left)
    value = ast.literal_eval(expr.comparators[0])
    other = change_expected(value)
    if type(other) is not type(value) or other == value:
        raise ValueError('Expected a different value of the same type')
    if ast.dump(ast.parse(call, mode='eval').body) != ast.dump(expr.left):
        raise ValueError('Mutation changed the function call')
    return call, value, other


def check_task(task, check_public=False):
    test, = task.public_tests
    examples = task.public_tests if check_public else ()
    accepted, reason = static_test_check(test, task.entry_point, examples)
    row = {'task_id': task.task_id, 'original': reason}
    if not accepted:
        return row

    call, value, other = expected_pair(test)
    row['expected_type'] = type(value).__name__
    variants = {'changed_expected': repr(other), 'self_comparison': call}
    for name, rhs in variants.items():
        variant = f'assert {call} == {rhs}'
        row[name] = static_test_check(variant, task.entry_point, examples)[1]
    return row


def validation_tasks(path):
    manifest = json.loads((ROOT / 'reports/mbpp-dev-manifest.json').read_text(encoding='utf-8'))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != manifest['public_sha256']:
        raise ValueError('MBPP validation input does not match reports/mbpp-dev-manifest.json')
    return digest, load_tasks(path)


def audit(path, check_public=False):
    digest, tasks = validation_tasks(path)
    rows = [check_task(task, check_public) for task in tasks]
    counts = {name: Counter(row[name] for row in rows if name in row)
              for name in ('original', 'changed_expected', 'self_comparison')}
    result = {'public_sha256': digest, 'counts': counts, 'rows': rows}
    if check_public:
        result['check_public'] = True
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tasks', type=Path, default=ROOT / 'data/prepared/mbpp-dev/tasks.jsonl')
    parser.add_argument('--check-public', action='store_true',
                        help='Check for contradictions with the original public assertion')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = audit(args.tasks, args.check_public)
    name = 'mbpp-public-audit.json' if args.check_public else 'mbpp-assertion-audit.json'
    output = args.output or ROOT / 'runs' / name
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result['counts'], indent=2))


if __name__ == '__main__':
    main()
