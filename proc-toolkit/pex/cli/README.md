# pex cli — agent-facing Process Explorer CLI

Thin dispatcher over the pex lanes. Lanes are loaded by file path from the
pex root (`importlib.util.spec_from_file_location`); `PEX_ROOT` env overrides
the root (used by tests with stub lanes).

Run: `python -B cli/pex.py <verb> ...` from `proc-toolkit/pex/`, or `cli/pex.cmd`.

Verbs (CONTRACT §CLI): `snapshot`, `tree`, `ports`, `who-owns`, `diff`,
`loops`, `inspect`, `commit-state`, `state-log`, `state-show`, `own`,
`kill`, `doctor`. All print ONE JSON document to stdout (`--format text|md`
uses a lane renderer where one exists); diagnostics never include raw
exceptions, commands or env values.

- `snapshot [--scope dev|all] [--out f]` — live snapshot JSON.
- `tree [--pid N] [--name X] [--depth D] [--from f]` — `--from` omitted = live.
- `ports [--listen] [--from f]`, `who-owns <port> [--from f]`.
- `diff <a.json|rev|live> <b.json|rev|live>` — revs via gitstate `show`.
- `loops [--dir d | --state [S]] [--window 600] [--min 3]`.
- `inspect <pid>` — modules lane (absent -> crash JSON, exit 1).
- `commit-state [--scope dev] [--repo R] [--store S] [-m msg]` — collect ->
  diff vs last state snapshot -> loops over last 20 snapshots ->
  `gitstate.commit_state` (diff summary in commit subject).
- `state-log [-n 20]`, `state-show <rev>`; `own add <pid> [--note x]` /
  `own list`; `kill <pid> [--execute] [--tree]` (dry-run default).
- `doctor` — psutil/git/store/lane availability.

Defaults: repo = `git rev-parse --show-toplevel` of cwd; store =
`PEX_STATE_DIR` or `<repo>/../../worktrees/pex-proc-state`.

Exit codes: 0 ok; 2 finding (loops found, port conflict, who-owns no owner,
kill refused); 3 timeout; 4 permission; 1 internal / missing lane /
bad input. Lane exceptions carrying `error_class` propagate; a missing lane
prints `{"ok":false,"error_class":"crash","detail":"lane <x> missing"}`.
