# Breadcrumb compaction

Python 3.11+, standard library only. No provider calls or process operations.

Usage (from the repository root):
```powershell
python -B proc-toolkit/re-got/breadcrumb/compact.py --run demo --context context.txt --budget-chars 60000 --store-root proc-toolkit/re-got/breadcrumb/store --out proc-toolkit/re-got/breadcrumb/out
```
Flags match `_contract/CONTRACT.md`; the default store is `<src>/var/re-store`.
Import `maybe_compact(run, text, budget, store_root, out) -> dict` for in-process use.
Budget counts Unicode characters. Below 80%, no artifacts are created and stdout
is exactly `{"compacted": false}`. At/above 80%, stdout contains only `compacted`
and `usage`, e.g. `{"compacted": true, "usage": 0.8}`.
Raw UTF-8 text, BOMs and original newline bytes are preserved under
`<store-root>/<run>/raw/<n>.txt`, starting at 1. Exclusive creation prevents
overwrites; each subsequent save uses a number greater than existing raw files.
`<out>/breadcrumb.md` is atomically refreshed and stays at or below 40 lines:
goal, decisions/verdicts/open suspects, raw pointers, and the last 10 input lines.
Heuristics retain decision/verdict/PASS/FAIL/ERROR/pid/port/NEXT/suspect signals.
Run IDs must be safe single directory names; secret context paths are rejected.
Failures print only a generic reason to stderr, without context or credentials.

Exit codes: 0 handled (including no-op); 2 invalid arguments/input; 1 I/O/internal
failure. CONTRACT.md defines no additional breadcrumb-specific error exit codes.

Reused: the read-only re-got CONTRACT.md interface; Python stdlib primitives.
`_shared/schema.py` validates probe results, so this module needs no shared import.
The named draft skill was absent; CONTRACT.md supplied the complete interface.

Verification (all test artifacts are temporary and stay inside this lane):
```powershell
python -B -m unittest discover -s proc-toolkit/re-got/breadcrumb/tests -p "test_*.py"
```
Fresh result: 17 tests PASS; logs: `tests/RED.log`, `tests/verification.log`.
Goal tracking: NOT_RUN; the goal tool requires a persistent thread here.
BLOCKED: none
