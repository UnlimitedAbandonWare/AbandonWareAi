# textparse impl-2

DB-less notepad TSV snapshot tool, competing implementation **impl-2**.
Strategy: **manual `split("\t")` + dict** — every line is parsed by a plain
string split into a dict keyed by the fixed header (impl-1 uses the `csv`
module; this lane deliberately does not). Written output stays
notepad-readable: one header line plus one TAB-joined line per row, sorted
by pid.

Header: `pid	ppid	name	port	uid	status	leftover`

Reads the case fixture (processes + connections + orphans), normalizes rows,
writes `snapshot.tsv`, applies fixture `parse_query` (`grep`, `sort_by`) to
`findings`, and writes `diff.txt` (added/removed/changed pid lines) when the
fixture names `snapshot_a` / `snapshot_b` under `_shared/fixtures`.

Error mapping: null/absent pid -> `crash`; orphan/dead port holder ->
`zombie` (+ `leftover=1` row); `hang_ms > --timeout-ms` -> `timeout` (no
real sleep); `access_denied_pids` -> `permission`; non-int port/pid or
non-object records -> `schema` (no fabricated rows). Malformed extra TSV
lines are skipped, not fatal.

Usage:

    python -B run.py --case <case> --fixture <path> --out <dir> --timeout-ms 800
    python -B run.py --live --out <dir>

Verify:

    python -B proc-toolkit\_shared\harness.py --tool textparse --impl impl-2
