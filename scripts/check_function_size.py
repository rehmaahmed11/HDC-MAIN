#!/usr/bin/env python3
"""Cap function size so the codebase can only get more legible, never less.

PRD workstream A4.  The problem this solves is real and measured: at the
baseline, ``hdc/routes/tool_rental.py`` was a single 4,418-line ``register()``
containing 76 route functions, and 95 functions were 120+ lines long.  Nothing
stopped that from growing, so it did.

This check enforces two limits:

  * no function longer than ``MAX_FUNCTION_LINES`` (150)
  * no ``register()`` longer than ``MAX_REGISTER_LINES`` (600)

The existing offenders are recorded in ``qa/function_size_allowlist.json``.
The allow-list may only **shrink**: a function that is no longer oversized must
be removed from it, and adding a new oversized function is a failure.  That is
what makes progress permanent instead of something the next feature undoes.

Run:

    python scripts/check_function_size.py            # verify
    python scripts/check_function_size.py --update   # rewrite the allow-list
"""

import argparse
import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOWLIST = ROOT / 'qa' / 'function_size_allowlist.json'

MAX_FUNCTION_LINES = 150
MAX_REGISTER_LINES = 600

# Only the application package is policed.  `previous_app/` is a deliberate
# frozen snapshot and must keep its original, oversized functions.
SCAN_ROOT = ROOT / 'hdc'


def oversized():
    """Return {file: {function: lines}} for every function over its limit."""
    found = {}
    for path in sorted(SCAN_ROOT.rglob('*.py')):
        try:
            tree = ast.parse(path.read_text(encoding='utf-8'))
        except (SyntaxError, UnicodeDecodeError):
            continue
        rel = str(path.relative_to(ROOT))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            length = (node.end_lineno or node.lineno) - node.lineno + 1
            limit = MAX_REGISTER_LINES if node.name == 'register' else MAX_FUNCTION_LINES
            if length > limit:
                found.setdefault(rel, {})[node.name] = length
    return found


def load_allowlist():
    if not ALLOWLIST.exists():
        return {}
    return json.loads(ALLOWLIST.read_text())


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--update', action='store_true',
                    help='record the current offenders (shrink-only in practice)')
    args = ap.parse_args()

    current = oversized()

    if args.update:
        ALLOWLIST.parent.mkdir(parents=True, exist_ok=True)
        ALLOWLIST.write_text(json.dumps(current, indent=2, sort_keys=True) + '\n')
        total = sum(len(v) for v in current.values())
        print(f'function-size allow-list written: {total} oversized function(s) '
              f'in {len(current)} file(s)')
        return 0

    allowed = load_allowlist()

    # 1. brand new offenders
    new = {}
    for rel, funcs in current.items():
        for name, length in funcs.items():
            if length > allowed.get(rel, {}).get(name, 0):
                new.setdefault(rel, {})[name] = length

    # 2. entries that may now be removed (progress that must be banked)
    stale = {}
    for rel, funcs in allowed.items():
        for name in funcs:
            if name not in current.get(rel, {}):
                stale.setdefault(rel, []).append(name)

    failed = False
    if new:
        failed = True
        print('FUNCTION SIZE VIOLATION — new or grown oversized function(s):')
        for rel, funcs in sorted(new.items()):
            for name, length in sorted(funcs.items()):
                limit = MAX_REGISTER_LINES if name == 'register' else MAX_FUNCTION_LINES
                print(f'   {rel}:{name}() is {length} lines (limit {limit})')

    if stale:
        failed = True
        print('ALLOW-LIST NOT SHRUNK — these are no longer oversized;')
        print('remove them so the improvement is locked in:')
        for rel, names in sorted(stale.items()):
            for name in sorted(names):
                print(f'   {rel}:{name}()')

    if failed:
        return 1

    remaining = sum(len(v) for v in current.values())
    print(f'function size: OK — {remaining} known oversized function(s) '
          f'remaining in the allow-list (must only shrink)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
