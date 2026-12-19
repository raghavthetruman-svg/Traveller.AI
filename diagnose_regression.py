"""
Traveller.AI regression diagnostic runner.

Run from the project root:
    python diagnose_regression.py

This runs the same evaluations/test_*.py suite, suppresses noisy application
print output, and writes only the failing test names and full tracebacks to
regression_failure_report.txt. It does not modify any agent or test files.
"""

from __future__ import annotations

import contextlib
import io
import sys
import traceback
import unittest
from datetime import datetime
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent
EVALUATIONS_DIR = PROJECT_ROOT / "evaluations"
REPORT_PATH = PROJECT_ROOT / "regression_failure_report.txt"


def main() -> int:
    if not EVALUATIONS_DIR.is_dir():
        print(f"ERROR: Evaluations folder not found: {EVALUATIONS_DIR}")
        return 2

    # Capture both unittest's progress stream and application print/log output.
    runner_output = io.StringIO()
    noisy_stdout = io.StringIO()
    noisy_stderr = io.StringIO()

    loader = unittest.TestLoader()
    suite = loader.discover(
        start_dir=str(EVALUATIONS_DIR),
        pattern="test_*.py",
        top_level_dir=str(PROJECT_ROOT),
    )
    test_count = suite.countTestCases()

    runner = unittest.TextTestRunner(
        stream=runner_output,
        verbosity=2,
        failfast=False,
    )

    with contextlib.redirect_stdout(noisy_stdout), contextlib.redirect_stderr(noisy_stderr):
        result = runner.run(suite)

    lines: list[str] = [
        "TRAVELLER.AI REGRESSION FAILURE REPORT",
        f"Generated: {datetime.now().astimezone().isoformat(timespec='seconds')}",
        f"Project: {PROJECT_ROOT}",
        f"Tests discovered: {test_count}",
        f"Tests run: {result.testsRun}",
        f"Failures: {len(result.failures)}",
        f"Errors: {len(result.errors)}",
        f"Skipped: {len(result.skipped)}",
        f"Expected failures: {len(getattr(result, 'expectedFailures', []))}",
        f"Unexpected successes: {len(getattr(result, 'unexpectedSuccesses', []))}",
        "",
    ]

    if result.failures or result.errors:
        for heading, entries in (("FAILURES", result.failures), ("ERRORS", result.errors)):
            if not entries:
                continue
            lines.extend(["=" * 78, heading, "=" * 78, ""])
            for test, detail in entries:
                lines.extend([
                    f"TEST: {test.id()}",
                    "-" * 78,
                    detail.rstrip(),
                    "",
                ])
    else:
        lines.extend([
            "RESULT: ALL TESTS PASSED",
            "",
        ])

    lines.extend([
        "=" * 78,
        "SUMMARY",
        "=" * 78,
        runner_output.getvalue().strip(),
        "",
    ])

    report = "\n".join(lines)
    REPORT_PATH.write_text(report, encoding="utf-8")

    # Print only a short result to the terminal. Full details are in the report.
    print(f"Tests discovered: {test_count}")
    print(f"Tests run: {result.testsRun}")
    print(f"Failures: {len(result.failures)}")
    print(f"Errors: {len(result.errors)}")
    print(f"Skipped: {len(result.skipped)}")
    print(f"Full diagnostic report: {REPORT_PATH}")

    if result.failures or result.errors:
        print("\nFailed test(s):")
        for test, _ in result.failures + result.errors:
            print(f" - {test.id()}")
        print("\nOpen regression_failure_report.txt or upload it here.")
        return 1

    print("\nAll discovered regression tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
