BREADCRUMB: pex guard devin 20261109

# pex guard lane — RESULT

Status: DONE. Lane `guard` of pex implemented per `_contract/CONTRACT.md` §8
plus brief additions (PEX_AGENT_ID owner check, tree kill, audit log).

## Files
- `proc-toolkit/pex/guard/guard.py` — public API `own_add()`, `own_list()`,
  `can_kill()`, `kill()` + CLI (`own-add|own-list|can-kill|kill`)
- `proc-toolkit/pex/guard/tests/test_guard.py` — 14 unittest cases
- `proc-toolkit/pex/guard/README.md` — 39 lines (cap 40)
- `proc-toolkit/pex/guard/__init__.py`, `guard/tests/__init__.py` — package
  markers for unittest discover (same pattern as sibling lanes)

## Acceptance evidence (cwd `proc-toolkit/pex`)
- unowned pid -> refused: `test_unowned_pid_refused` (reason `not-owned`);
  CLI `guard.py can-kill <live unowned pid>` -> exit 2
  (`test_can_kill_unowned_exit2`, `{"reason":"not-owned"}` on stdout).
- owned pid with changed create_time -> refused `uid-mismatch`:
  `test_uid_mismatch_refused` rewrites the ledger entry uid then can_kill.
- protected name refused even if owned: `test_protected_name_refused_even_owned`
  (fixture snap svchost.exe + ledger entry) -> `(False, "protected")`.
- spawned `python -c sleep 60`: `test_dry_run_leaves_alive_execute_kills` —
  dry-run plan leaves `p.poll() is None`, `kill(execute=True)` ->
  `killed == [pid]`, process exits. `test_execute_unowned_refused_no_signal`
  proves refused pids are never signalled.
- ledger path from env PEX_LEDGER: `test_ledger_env_path_and_own_add`
  asserts the temp-path ledger file holds the new entry (by/uid/note).
- `python -B -m unittest discover -s guard/tests -t .` ->
  `Ran 14 tests in 5.944s` / `OK`, exit 0.
- `python -B guard/guard.py --help` -> exit 0.
- `guard/README.md` 39 lines; `guard/RESULT.json` present.

## Contract/API details
- `can_kill(snap, pid)` — snap dict resolves identity from `procs`;
  `snap=None` resolves live via psutil (`_resolve`, guard.py:190).
- `_decide` order: self/ancestor -> protected -> not-alive -> unverifiable ->
  not-owned -> owner-mismatch -> uid-mismatch (guard.py:218). Protected names
  case-insensitive, `.exe` stripped, `devin*`/`codex*` = prefixes (guard.py:52).
- `kill` targets sorted deepest-first; execute re-validates uid against live
  `create_time` right before `terminate()` then `wait_procs(5s)` -> `kill()`
  (guard.py:300-336).
- Ledger `<path>.lock` O_EXCL mutex (stale >60s), `os.replace` atomic write
  (guard.py:110-154). Audit appends one NDJSON line per decision to
  `guard/audit.ndjson`, env `PEX_AUDIT` override (guard.py:78-90).
- `own_add` records `by` = PEX_AGENT_ID or `"unknown"`; owner check skipped
  when either side is `unknown` (guard.py:234-238).
- `cmd_hash` prefers sibling lane `redact.cmd_hash` via file-path import,
  falls back to local sha1[:12] of NUL-joined argv (guard.py:93-106).

## Notes
- RED: `data/agent-handoff/pex-guard_20261109/red.log` (discover exit 1, no
  lane). GREEN: `green.log` (`Ran 14 tests in 7.497s OK`, exit 0; rerun
  5.944s OK).
- Tests signal ONLY test-spawned `python -c sleep` children. uv-managed
  python execs a short shim chain, so descendants can appear a beat late;
  the tree test iterates own_add over not-owned refusals until clean.
- No secrets read/printed; no git writes; no foreign process signalled.
- rulecheck NOT_RUN (`scripts/rulecheck/run.py` absent in this checkout).
