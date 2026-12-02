BREADCRUMB: pex redact devin 20261109

# RESULT — pex lane `redact` (Devin dispatch 20261109-194800)

## Acceptance verdicts
- >=25 positive masked / >=15 negative untouched: **PASS** — 48 masked + 29 untouched
  cases in `redact/tests/test_redact.py:19` (POSITIVE) and `:75` (NEGATIVE); all pass.
- Idempotent: **PASS** — `test_idempotent` (`test_redact.py:123`); `***` is never
  re-matched (not in blob/token charsets, `Bearer ***` sub is stable).
- cmd_hash stable across secret values: **PASS** — `test_stable_across_secret_values`
  (`test_redact.py:147`); `--api-key=AAA` == `--api-key=BBB` == `--api-key=***`;
  also `mysql -pfoo` == `mysql -pbar` (`test_redact.py:154`).
- Fuzz 500 random strings, no exception: **PASS** — `test_fuzz_500_no_exception`
  (`test_redact.py:202`) covers redact_text / redact_cmdline / cmd_hash.
- redact_text masks Bearer and sk- in free text: **PASS** — `test_bearer`,
  `test_sk_in_text` (`test_redact.py:168`,`:173`); also kv `:`/`=` pairs, flag-value,
  URL creds, PEM blocks.
- `python -B -m unittest discover -s redact/tests -t .` exit 0: **PASS** —
  `Ran 19 tests in 0.551s / OK` (run from `C:\AbandonWare\demo-1\demo-1\src\proc-toolkit\pex`;
  log: `data/agent-handoff/pex-redact/green.log`).
- `python -B redact/redact.py --help` exit 0: **PASS** — prints usage, exit 0
  (`data/agent-handoff/pex-redact/help.log`).
- README.md <= 40 lines: **PASS** — `redact/README.md` is 29 lines.
- RESULT.json shape: `{"lane":"redact","status":"DONE","tests_run":19,"tests_failed":0,...}`.

## Contract fidelity notes
- `cmd_hash` = sha1[:12] of `"\x00".join(redacted_argv)` UTF-8 — verified against
  fixtures: empty argv -> `da39a3ee5e6b`, explorer -> `869c1ea271cb`,
  snap_a java argv (ending `--api-key=***`) -> `7bad6fd487e5` (`test_fixture_hashes`,
  `test_redact.py:139`). Hash is computed on redacted argv inside `cmd_hash`
  (`redact.py:183`), so collector passing raw or pre-redacted argv gets the same value.
- Secret-key match is component-exact after camel/delimiter splitting
  (`redact.py:77`): `OPENAI_API_KEY`, `--api-key`, `accessToken`,
  `-Dspring.datasource.password` match; `author`, `tokenize`, `passwordless`,
  `--no-auth` (negation set), `--server.port`, `PATH` do not.
- `-pPASS` masked only when `argv[0]` contains `mysql` (`redact.py:140`).
- URL creds keep user, mask pass: `scheme://user:***@host` (`redact.py:41`,
  brief's `https://user:***@host` form; collector's older `***:***@` is superseded).
- Bare `Bearer` argv element masks the next element (`redact.py:143`).

## Files
- `proc-toolkit/pex/redact/redact.py` — implementation + CLI
- `proc-toolkit/pex/redact/tests/test_redact.py` — 19 unittest tests
- `proc-toolkit/pex/redact/__init__.py`, `tests/__init__.py` — discoverable packages
- `proc-toolkit/pex/redact/README.md` — 29 lines

## Evidence
- `data/agent-handoff/pex-redact/green.log` — full unittest run, `Ran 19 tests ... OK`, exit 0
- `data/agent-handoff/pex-redact/help.log` — `redact.py --help` output, exit 0

## Known limits
- `scheme://u/p:w@h` (slash inside userinfo) is not matched — edge case, noted.
- >=32-char hex/blob words in prose (e.g. a git SHA) are masked by design.
