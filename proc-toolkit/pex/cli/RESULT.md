BREADCRUMB: pex cli devin 20261109

# RESULT — pex lane `cli`

Status: DONE. Agent-facing CLI `pex` built per `_contract/CONTRACT.md` §CLI:
13 verbs, one JSON document per verb, thin dispatch to lane modules by file
path, missing lane -> `{"ok":false,"error_class":"crash","detail":"lane <x>
missing"}` exit 1.

## Files
- `cli/pex.py` — argparse CLI; `_lane()` importlib loader; `_snap_arg` resolves
  file | `live` | gitstate rev; exit-code mapping (2 findings, 3 timeout,
  4 permission, 1 internal/missing/schema-input).
- `cli/pex.cmd` — `python -B "%~dp0pex.py" %*` wrapper.
- `cli/SKILL.md` — `pex-process-explorer` agent skill (when/verbs/exit/safety).
- `cli/README.md` (<=40 lines), `cli/__init__.py`, `cli/tests/__init__.py`.
- `cli/tests/test_pex_cli.py` — subprocess tests; stub lanes via `PEX_ROOT`.

## Evidence (commands run from `proc-toolkit/pex/`)
- `python -B cli/pex.py --help` -> exit 0, lists all 13 verbs.
- `python -B -m unittest discover -s cli/tests -t .` -> exit 0:
  `Ran 14 tests in 4.085s` / `OK`.
- `python -B cli/pex.py tree --from _contract/fixtures/snap_a.json` -> exit 0,
  valid JSON, roots=2 orphans=2 (real tree lane).
- `python -B cli/pex.py ports --listen --from _contract/fixtures/snap_b.json`
  -> exit 2, `conflicts` non-empty (18180 fixture conflict).
- `python -B cli/pex.py diff snap_a snap_b` -> exit 0, `summary` present.
- `python -B cli/pex.py inspect 1` -> `{"ok":false,"error_class":"crash",
  "detail":"lane modules missing"}` exit 1 (modules lane absent; documented).
- `python -B cli/pex.py doctor` -> exit 0, `{"ok":true,"psutil":true,
  "git":true,...}`.
- Stub-lane tests: every verb dispatches + parses as JSON; missing tree/
  modules lane -> crash JSON exit 1, no Traceback; exit 2 on conflict /
  no-owner / loop finding / kill refused; exit 3/4 on lane error_class
  timeout/permission; malformed --from -> error_class schema exit 1.

## Notes
- `commit-state` = collect -> `gitstate.log/show` last snapshot -> `diff.diff`
  -> `loops.detect` over <=20 stored snaps + current -> `gitstate.commit_state`
  with `diff_summary`; missing/empty store skips diff+loops gracefully.
- Defaults: repo = `git rev-parse --show-toplevel` (fallback cwd); store =
  `PEX_STATE_DIR` or `<repo>/../../worktrees/pex-proc-state` (contract §Git state).
- stdout JSON is ASCII-escaped (cp949-safe); lane exceptions propagate only
  their `error_class` + sanitized detail (no raw exception text for foreign
  exceptions). `kill` stays dry-run unless `--execute`.
- NOT_RUN: none of the Acceptance items; live `snapshot`/`commit-state` against
  the real store not exercised by unit tests (writes a git worktree) — stub
  covered dispatch only.
- rulecheck NOT_RUN: `scripts/rulecheck/run.py` does not exist in this tree.
