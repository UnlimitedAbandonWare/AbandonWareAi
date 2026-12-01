"""Run one isolated unittest directory and emit machine-readable counts."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import traceback
import unittest


def main():
    folder, destination = map(Path, sys.argv[1:3])
    try:
        suite = unittest.TestLoader().discover(str(folder), pattern="test_*.py",
                                            top_level_dir=str(folder))
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        failures = [{"test": str(test), "traceback": trace}
                    for test, trace in result.failures + result.errors]
        failures.extend({"test": str(test), "traceback": "Unexpected success"}
                        for test in result.unexpectedSuccesses)
        def parent_ids(items):
            return {id(getattr(test, "test_case", test)) for test in items}

        failed_ids = parent_ids([test for test, _ in result.failures + result.errors]
                                + list(result.unexpectedSuccesses))
        skipped_ids = parent_ids([test for test, _ in result.skipped]) - failed_ids
        expected_ids = parent_ids([test for test, _ in result.expectedFailures]) - failed_ids - skipped_ids
        failed, skipped, expected = map(len, (failed_ids, skipped_ids, expected_ids))
        payload = {
            "tests_run": result.testsRun,
            "passed": result.testsRun - failed - skipped - expected,
            "failed": failed, "failure_events": len(failures),
            "skipped": skipped, "expected_failures": expected,
            "failures": failures,
            "skipped_details": [{"test": str(test), "reason": reason}
                                for test, reason in result.skipped],
            # Preserve unittest's exit semantics; skipped checks remain visible
            # and are never added to the passed count.
            "all_passed": result.wasSuccessful() and result.testsRun > 0,
        }
    except Exception:
        payload = {"tests_run": 0, "passed": 0, "failed": 1, "skipped": 0,
                   "expected_failures": 0, "all_passed": False,
                   "failures": [{"test": "discovery", "traceback": traceback.format_exc()}]}
    destination.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return 0 if payload["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
