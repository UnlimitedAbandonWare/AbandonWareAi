# re-got integration results

Result: **FAIL**
UTC: 2026-11-29T09:17:55.932016+00:00
Contract SHA-256: `fbad3574d9627b04116d8c73cc9aac6a509bec017aaa1f5925858cb8dbcdb949`
Artifacts: `C:\AbandonWare\demo-1\demo-1\src\proc-toolkit\re-got\tests\artifacts\run-4mpch_ab`

Unit tests: 464 passed, 1 failed, 2 skipped, 0 expected failures; 467 run in 20 folders.
Suite status follows unittest.wasSuccessful(); skipped checks are NOT_RUN, not passed.
Cases: 5/5 passed.

Each folder runs in a separate Python process. Temporary writes are redirected into
the integration lane; external writes, networking, model executables and process
signalling are blocked. Mocked and synthetic unit checks are not live model proof.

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
| rag/tests | 18 | 17 | 0 | 1 | PASS |
| runners/codex/tests | 25 | 25 | 0 | 0 | PASS |
| runners/devin/tests | 21 | 21 | 0 | 0 | PASS |
| runners/prehook/tests | 18 | 18 | 0 | 0 | PASS |
| skills/tests | 9 | 8 | 1 | 0 | FAIL |
| tests/tests | 14 | 14 | 0 | 0 | PASS |
| winners/tests | 25 | 25 | 0 | 0 | PASS |

| Case | Expected verdict / exit | Observed verdict / JSON exit / process exit | Status |
|---|---|---|---|
| crash | PROMOTE / 3 | PROMOTE / 3 / 3 | PASS |
| zombie | PROMOTE / 3 | PROMOTE / 3 / 3 | PASS |
| timeout | RETRY / 2 | RETRY / 2 / 2 | PASS |
| permission | ABANDON / 4 | ABANDON / 4 / 4 | PASS |
| schema | RETRY / 2 | RETRY / 2 / 2 | PASS |

NOT_RUN: `fallback/tests` / `test_generated_brief_passes_external_linter (test_enqueue.EnqueueTests.test_generated_brief_passes_external_linter)`: external brief_lint.py absent; contract lint exercised instead

NOT_RUN: `rag/tests` / `test_symlink_files_and_directories_are_not_read (test_fetch.FetchTests.test_symlink_files_and_directories_are_not_read)`: symlink creation unavailable on this host

Goal tracking: NOT_RUN (goal tools require a persistent thread).
Live/provider/process recovery: NOT_RUN; all five cases omit --execute.
See FIXES.md and results.json for each failure and the captured log locations.
