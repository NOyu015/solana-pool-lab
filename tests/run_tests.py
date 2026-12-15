"""Run the deterministic quant test functions using only the Python standard library."""

from __future__ import annotations

import inspect
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests import test_quant


def main() -> int:
    tests = [
        (name, function)
        for name, function in inspect.getmembers(test_quant, inspect.isfunction)
        if name.startswith("test_") and function.__module__ == test_quant.__name__
    ]
    failures = 0
    for name, function in tests:
        try:
            function()
        except Exception as exc:
            failures += 1
            print(f"FAIL {name}: {type(exc).__name__}: {exc}")
            traceback.print_exc()
        else:
            print(f"PASS {name}")

    passed = len(tests) - failures
    print(f"\nSummary: {passed}/{len(tests)} passed, {failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
