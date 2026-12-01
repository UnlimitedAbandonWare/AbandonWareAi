# re-got integration lane

Usage: `python -B proc-toolkit/re-got/tests/run_all.py`.
Focused tests: `python -B -m unittest discover -s proc-toolkit/re-got/tests/tests -p "test_*.py"`.
Python 3.11+, stdlib only; no install, live model calls or process termination.

Exit 0: every discovered suite succeeds and all five contract cases pass.
Exit 1: any test, schema, verdict, exit code or required artifact fails.
Exit 2: invalid runner arguments (argparse).
Suite success follows unittest; skipped checks are counted as NOT_RUN.
Optional `--timeout-seconds N` bounds each subprocess wait without killing it.

Reused: CONTRACT's expected table, existing lane unittest suites, and the real
`loop/re_got.py --case ... --run ... --out ... --attempt 0` CLI (no --execute).
Discovery covers `*/tests/test_*.py` and `*/*/tests/test_*.py`, separately.
No replacement orchestrator or mock result can satisfy the five real cases.

RESULTS.md and results.json contain counts, cases, captured log paths and status.
FIXES.md records failures for their owners; this lane edits no sibling source.
Artifacts and subprocess temporary files stay below this folder.
The integration guard blocks external writes, network, model commands and signals.
Existing tests of forbidden live operations may fail under this guard.
Goal tracking: NOT_RUN; goal service requires a persistent thread.

BLOCKED: none.
