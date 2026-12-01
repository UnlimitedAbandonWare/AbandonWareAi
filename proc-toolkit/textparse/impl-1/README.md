# textparse impl-1

DB-less notepad TSV snapshot tool. Reads the case fixture, normalizes
process/connection rows, writes `snapshot.tsv` (header
`pid	ppid	name	port	uid	status	leftover`), applies the fixture
`parse_query` (`grep`, `sort_by`) to `findings`, and writes `diff.txt`
(added/removed/changed pid lines) when the fixture names `snapshot_a` /
`snapshot_b` under `_shared/fixtures`.

Error mapping: null/absent pid -> `crash`; orphan/dead port holder ->
`zombie` (+ `leftover=1` row); `hang_ms > --timeout-ms` -> `timeout` (no
real sleep); `access_denied_pids` -> `permission`; non-int port/pid or
non-object records -> `schema` (no fabricated rows). Malformed extra TSV
lines are skipped, not fatal.

Usage:

    python -B run.py --case <case> --fixture <path> --out <dir> --timeout-ms 800
    python -B run.py --live --out <dir>

Verify:

    python -B proc-toolkit\_shared\harness.py --tool textparse --impl impl-1
