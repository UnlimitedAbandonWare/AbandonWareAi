BREADCRUMB: pex loops devin 20261109

# pex loops lane — RESULT

Status: DONE (all acceptance items verified below).

## Files
- `loops/loops.py` — detect() + load_series() + CLI
- `loops/tests/test_loops.py` — 19 unittest cases (fixture-only)
- `loops/README.md` — 35 lines (<=40)
- `loops/__init__.py`, `loops/tests/__init__.py` — required for `-t .` discovery

## Acceptance evidence (cwd = proc-toolkit/pex)
- series s1..s5 -> exactly one loop: `detect(load_series(_contract/fixtures/series))`
  crash findings == 1, key `python.exe|0e2874cd3940`, restarts 5, uids 5,
  period_s 60.0, error_class crash, score 1.0 — test_python_worker_crash_loop PASS;
  CLI `--dir _contract/fixtures/series` exit 2, counts {crash:1, zombie:1}
  (evidence: data/agent-handoff/pex-loops/cli-series.json).
- s5 node 6000 zombie -> one zombie finding: error_class zombie,
  key `node.exe|0d82b57f86b5`, uid `6000@1762681800` — test_zombie_finding PASS.
- window_s=100 -> python restarts counted within window only (<5):
  detect(window_s=100,min=3) -> no crash finding; detect(window_s=100,min=2)
  -> restarts==2 <5 — test_window_limits_counted_restarts PASS;
  CLI `--window 100 --min 2` prints `restarts=2 ... uids=2`.
- malformed file in dir -> schema finding, no traceback: load_series(FIXTURES)
  yields pseudo-snap; detect -> schema findings (malformed.json JSONDecodeError,
  inspect_pid.json no procs list) — test_malformed_json_becomes_schema_pseudo_snap
  PASS; CLI `--dir _contract/fixtures` exit 2, counts {schema:2}
  (evidence: data/agent-handoff/pex-loops/cli-fixtures.json).
- CLI exit 2 on fixtures series dir — verified above (exit=2).
- `python -B -m unittest discover -s loops/tests -t .` exit 0:
  `Ran 19 tests in 0.660s` / `OK` (log: data/agent-handoff/pex-loops/green.log).
- `python -B loops/loops.py --help` exit 0.
- loops/README.md = 35 lines; loops/RESULT.json present.

## Decisions (documented in code + README)
- `restarts` = distinct uid count inside the widest window (acceptance wants 5
  for s1..s5), window anchored at each uid's event time, `<= window_s` inclusive.
- Event time = proc create_time when numeric, else snapshot taken_at epoch;
  uids with no time always count toward the window (they are real evidence).
- `first`/`last` = min/max event epoch seconds (float) — deterministic, tz-free.
- Score boost for period<120s chosen as x1.5 capped at 1.0 (brief leaves the
  boost unspecified); zombie score fixed 0.9, schema passthrough 0.5.
- `--state` delegated to the gitstate lane via importlib when it exists
  (log n=50 -> show each rev); unavailable lane -> schema JSON error, exit 1.
- Snapshot-level `errors[]` (collector permission/schema etc.) pass through as
  findings so a partial-permission series is still auditable; deduped by
  (class, stage, detail).

## Commands run (cwd = proc-toolkit/pex)
- `python -B -m unittest discover -s loops/tests -t .` -> exit 0, 19 tests OK
- `python -B loops/loops.py --help` -> exit 0
- `python -B loops/loops.py --dir _contract/fixtures/series` -> exit 2, {crash:1,zombie:1}
- `python -B loops/loops.py --dir _contract/fixtures` -> exit 2, {schema:2}
- `python -B loops/loops.py --dir _contract/fixtures/series --window 100 --min 2 --format text` -> exit 2, `restarts=2`

NOT_RUN: `--state` end-to-end (gitstate lane not yet built; guarded import +
error path covered by code review only).
