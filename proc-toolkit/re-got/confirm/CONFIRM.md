CONFIRM: PASS

UTC: 2026-11-09T07:54:29.077437+00:00
Scope: SOL 6.1 final confirmation; immutable CONTRACT.md is the interface SSOT.
Contract SHA-256 from the final suite: `fbad3574d9627b04116d8c73cc9aac6a509bec017aaa1f5925858cb8dbcdb949`.
Two suite rounds completed (limit: three). No implementation fixes were required.
Round 1: 458/459 unit tests passed; 0 failed; 1 skipped; 5/5 fixture cases passed.
Round 2: 466/467 unit tests passed; 0 failed; 1 skipped; 5/5 fixture cases passed.
The additional eight tests are the independent confirm-folder contract checks.

## Per-folder final unit-test counts

| Folder | Run | Passed | Failed | Skipped | Status |
|---|---:|---:|---:|---:|---|
| breadcrumb/tests | 17 | 17 | 0 | 0 | PASS |
| confirm/tests | 8 | 8 | 0 | 0 | PASS |
| errnorm/tests | 86 | 86 | 0 | 0 | PASS |
| fallback/tests | 26 | 25 | 0 | 1 | PASS |
| got/breakgate/tests | 25 | 25 | 0 | 0 | PASS |
| got/graph/tests | 14 | 14 | 0 | 0 | PASS |
| loop/tests | 23 | 23 | 0 | 0 | PASS |
| probes/deadpid/tests | 17 | 17 | 0 | 0 | PASS |
| probes/load/tests | 17 | 17 | 0 | 0 | PASS |
| probes/logfail/tests | 28 | 28 | 0 | 0 | PASS |
| probes/portscan/tests | 16 | 16 | 0 | 0 | PASS |
| probes/reportstate/tests | 36 | 36 | 0 | 0 | PASS |
| probes/restartloop/tests | 24 | 24 | 0 | 0 | PASS |
| rag/tests | 18 | 18 | 0 | 0 | PASS |
| runners/codex/tests | 25 | 25 | 0 | 0 | PASS |
| runners/devin/tests | 21 | 21 | 0 | 0 | PASS |
| runners/prehook/tests | 18 | 18 | 0 | 0 | PASS |
| skills/tests | 9 | 9 | 0 | 0 | PASS |
| tests/tests | 14 | 14 | 0 | 0 | PASS |
| winners/tests | 25 | 25 | 0 | 0 | PASS |

Total: 467 run; 466 passed; 0 failed; 1 skipped; 0 expected failures.

## Five-case verdict table (attempt 0, max_retry 1)

| Case | Expected verdict / exit | Actual verdict / JSON exit / process exit | Result |
|---|---|---|---|
| crash | PROMOTE / 3 | PROMOTE / 3 / 3 | PASS |
| zombie | PROMOTE / 3 | PROMOTE / 3 / 3 | PASS |
| timeout | RETRY / 2 | RETRY / 2 / 2 | PASS |
| permission | ABANDON / 4 | ABANDON / 4 / 4 | PASS |
| schema | RETRY / 2 | RETRY / 2 / 2 | PASS |

## CLI contract confirmation

The independent tests invoked real CLI entry points without --execute. They checked:
- Exact run.json, graph.json, verdict.json, rag.json and runner result.json key sets.
- All six probe key sets, suspect fields, bounded scores, and fixture/winner source provenance.
- Five process exits and JSON exits; healthy PASS; exhausted schema and timeout retries; permission priority.
- Malformed JSON handled by all six probes with exit 0, schema, and no traceback.
- Invalid loop CLI argument combinations rejected before producing an output directory.
- SOL runner dry_run status, gpt-6.1-sol / ultra, and absence of a dry-run fallback queue.
- No missing-module diagnostics or stub probes in the five fixture runs.
The complete suite also exercised the existing runners, prehook, RAG, breadcrumb, fallback, and other lane tests.
Deviations from CONTRACT.md: none observed in the required fixture and CLI checks.

## One read-only live invocation

`python -B proc-toolkit/re-got/loop/re_got.py --live --run confirm-live --out <temp>`
Temporary output: `C:\AbandonWare\demo-1\demo-1\src\proc-toolkit\re-got\confirm\confirm-live-xu1vm0w8`.
Observed verdict: **ABANDON**; process exit 4; run.json exit 4; primary class `permission`.
Exactly one live invocation was made. It omitted --execute; the guard activation check exited 0.
The opt-in confirm/_support/sitecustomize.py guard enforced the explicit ownership/safety limits:
excluded grokbot-tools dispatch state could not be opened; secret reads, writes outside confirm,
network operations, non-Python children, and process signalling were blocked.
reportstate attempted its normal excluded pool-state read and received a handled permission finding.
That finding is an enforced scope boundary, not proof of an operating-system permission defect.
Other live probes reported their bounded observations; timeout findings were not retried.

| Probe | Live error_class |
|---|---|
| portscan | null |
| deadpid | timeout |
| restartloop | timeout |
| reportstate | permission |
| logfail | null |
| load | timeout |

Live missing/internal component diagnostics: 0.
Full dispatch-state diagnosis and live process/model recovery: NOT_RUN.
The CONTRACT excludes live probes from fixture acceptance; this observed live verdict does not change fixture PASS.

## Fixes applied and files written

- Implementation fixes: none. Both suite rounds and all five cases passed.
- Added confirm/tests/test_contract.py: eight independent offline CLI contract tests.
- Added confirm/_support/sitecustomize.py: opt-in boundary for the single live run.
- Added confirm/README.md and this CONFIRM.md; preserved raw logs and JSON evidence under confirm/.
- The required run_all.py command regenerated its normal tests/ reports and artifacts; no source outside confirm was edited.
- No CONTRACT edit, application-source patch, real queue write, dependency installation, Git write, or live model invocation.

## Remaining FAILs and NOT_RUN evidence

Remaining required FAILs: none.
Optional skip: fallback/tests/test_generated_brief_passes_external_linter;
external brief_lint.py absent; the fallback lane exercised its local contract lint instead.
Goal tracking: NOT_RUN. tools.get_goal failed once with "Goal tools require a persistent thread";
no goal was created or completed, and the unavailable operation was not retried.
No unrelated goal state was changed. BLOCKED: none for required acceptance.

## Required command tails

`python -B -m unittest discover -s proc-toolkit/re-got/confirm/tests -p "test_*.py"` (exit 0):

```text
........
----------------------------------------------------------------------
Ran 8 tests in 4.882s

OK
```

`python -B proc-toolkit/re-got/tests/run_all.py` (round 2, exit 0):

```text
RESULT: PASS | unit 466/467 passed, 0 failed | cases 5/5
Reports: C:\AbandonWare\demo-1\demo-1\src\proc-toolkit\re-got\tests\RESULTS.md; C:\AbandonWare\demo-1\demo-1\src\proc-toolkit\re-got\tests\results.json; C:\AbandonWare\demo-1\demo-1\src\proc-toolkit\re-got\tests\FIXES.md
```

Evidence: suite-round-1.json/.log, suite-round-2.json/.log, confirm-tests-final.log,
live-summary.json, live.log, guard-check.log, and the named temporary live output directory.
