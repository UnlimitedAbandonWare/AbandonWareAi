BREADCRUMB: pex diff devin 20261109

# pex diff lane — RESULT

Status: DONE. Lane `diff` of pex implemented per `_contract/CONTRACT.md` §5.

## Files
- `proc-toolkit/pex/diff/diff.py` — public API `diff()`, `render_md()`, `validate()` + CLI
- `proc-toolkit/pex/diff/tests/test_diff.py` — 17 unittest cases (fixtures + synthetic)
- `proc-toolkit/pex/diff/README.md` — 37 lines (cap 40)
- `proc-toolkit/pex/diff/__init__.py`, `diff/tests/__init__.py` — package markers for unittest discover

## Acceptance evidence (cwd `proc-toolkit/pex`)
- `diff(snap_a, snap_b)` started pids {2101,2400,2500} / exited {2100,2300} — CLI run:
  `python -B diff/diff.py _contract/fixtures/snap_a.json _contract/fixtures/snap_b.json` exit 0;
  uids `['2101@1762681860','2400@1762681890','2500@1762681900']`, `['2100@1762680600','2300@1762681200']`.
- `changed` = 1 entry: `('2200@1762680900','rss_mb',300.0,700.0)` (delta 400 > 200).
- `ports_opened` (pid,lport): (2101,18180),(2400,8080),(2500,18180); `ports_closed`: (2100,18180),(2300,8000). LISTEN-only default; `--all-conns` also reports the dropped ESTABLISHED row.
- `summary == '+3 -2 ~1 ports +3 -2'` (printed by CLI, asserted in tests).
- `diff(a,a)` -> all lists empty, `'+0 -0 ~0 ports +0 -0'` (test_self_diff_empty).
- `python -B -m unittest discover -s diff/tests -t .` -> `Ran 17 tests in 0.738s` / `OK`, exit 0.
- `python -B diff/diff.py --help` -> exit 0.
- `diff/README.md` 37 lines; `diff/RESULT.json` present.

## Notes
- Changed predicates: `cpu_pct`/`rss_mb` absolute delta; `threads`/`handles` ±50% band; `status` any change. One-sided null metric counts as change (diff.py:79-96).
- Ports keyed `(pid,proto,lport,raddr,rport,state)`; LISTEN filter default (diff.py:100-111).
- Malformed input -> `schema` error class, exit 2, no traceback; unreadable file -> exit 1 (diff.py:209-228).
- RED evidence (before implementation): `data/agent-handoff/pex-diff_20261109/red.log` (unittest discover exit 1, ImportError). GREEN: `green.log` (exit 0).
- No secrets touched; no git writes; no processes spawned besides unittest/CLI subprocesses.
- rulecheck NOT_RUN (`scripts/rulecheck/run.py` does not exist in this checkout).
