BREADCRUMB: pex ports devin 20261109

# pex ports lane — RESULT

Status: DONE (all acceptance items verified below).

## Files
- `ports/ports.py` — public API + CLI
- `ports/tests/test_ports.py` — 21 unittest cases (fixture-only)
- `ports/README.md` — <=40 lines
- `ports/__init__.py`, `ports/tests/__init__.py` — required for `-t .` discovery

## Acceptance evidence
- `who_owns(snap_a,18180)` -> java.exe pid 2100, ancestors `[pwsh.exe, explorer.exe]`
  — `python -B ports/ports.py --from _contract/fixtures/snap_a.json --who-owns 18180` exit 0,
  JSON owners[0].pid=2100, name=java.exe, ancestors=[pwsh.exe, explorer.exe].
- `conflicts(snap_b)` == `[18180]` (pids 2101, 2500) — CLI `--conflicts` exit 2, stdout `[18180]`;
  test test_snap_b_18180_conflict PASS.
- listen_only filters ESTABLISHED — test_listen_only_filters_established PASS
  (snap_a: 4 rows -> 3 LISTEN rows, lports [5173,8000,18180]).
- `who_owns(snap_a,9)` -> owners [] — CLI `--who-owns 9` exit 2, stdout `{"owners":[]}`.
- sorted by lport then pid — test_sorted_by_lport_then_pid PASS (snap_b keys nondecreasing;
  18180 rows pid order [2101,2500]).
- `python -B -m unittest discover -s ports/tests -t .` exit 0:
  `Ran 21 tests in 1.045s` / `OK` (log: data/agent-handoff/pex-ports/green.log).
- `python -B ports/ports.py --help` exit 0.
- ports/README.md = 39 lines; ports/RESULT.json present.

## Decisions (documented in code + README)
- `who_owns` matches conns with `lport==port` in ANY state (a bound socket is owned);
  `state` field = "LISTEN" if any match listens, else first sorted state, else null.
- `ancestors` excludes the snapshot root (proc whose ppid is absent/0), matching the
  acceptance value `[pwsh.exe, explorer.exe]` exactly; orphan owners get [].
- null conn pid counts as owner 0 inside conflicts; same pid LISTEN on two laddrs is
  NOT a conflict (distinct pid required).
- `--from` omitted -> live `collect.collect(scope="dev")` via importlib when the collect
  lane exists; otherwise exit 1. `collect.load`/`validate` reused when present, local
  fallback otherwise.

## Commands run (cwd = proc-toolkit/pex)
- `python -B -m unittest discover -s ports/tests -t .` -> exit 0, 21 tests OK
- `python -B ports/ports.py --help` -> exit 0
- `python -B ports/ports.py --from _contract/fixtures/snap_a.json --who-owns 18180` -> exit 0
- `python -B ports/ports.py --from _contract/fixtures/snap_a.json --who-owns 9` -> exit 2
- `python -B ports/ports.py --from _contract/fixtures/snap_b.json --conflicts` -> exit 2, [18180]
- `python -B ports/ports.py --from _contract/fixtures/snap_a.json --conflicts` -> exit 0, []

NOT_RUN: live collect path end-to-end (no --from) — collect lane exists but live probe
not part of acceptance; fallback code is covered by _load_collect guard only.
