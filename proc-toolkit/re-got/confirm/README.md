# SOL 6.1 final confirmation

Run from the repository root (Python 3.11 stdlib only):
`python -B -m unittest discover -s proc-toolkit/re-got/confirm/tests -p "test_*.py"`
`python -B proc-toolkit/re-got/tests/run_all.py`

The confirm tests invoke real fixture CLIs; model runners remain dry-run.
Tests check exact JSON keys, fixture verdicts, malformed input, retry exhaustion,
permission priority, runner model/effort, and invalid argument rejection.
Unittest and integration-suite exit codes: 0 success, 1 failure; unittest usage 2.
Loop/judge: PASS 0, internal error 1, RETRY 2, PROMOTE 3, ABANDON 4.
Probes: handled finding 0; internal error 1. Runner: ok/dry-run 0,
failed/blocked/cap_full 2, timeout 3, internal error 1.

Reused: CONTRACT.md, shared fixtures, all existing lane CLIs, the integration
suite, and its fixture safety harness; no application implementation changes.
CONFIRM.md contains per-folder counts, the five-case table, logs, and live result.
The one live run omits --execute and uses an opt-in sitecustomize audit hook:
set PYTHONPATH to confirm/_support and RE_GOT_CONFIRM_GUARD=live for that call.
It blocks excluded dispatch-state reads, secret reads, external writes,
network operations, non-Python children, and process signalling.
A resulting permission verdict describes that boundary, not an OS diagnosis.

BLOCKED: none
