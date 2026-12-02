# portscan impl-2

Strategy: `netstat-ano+tasklist-csv` — normalize fixture `connections` (netstat-style
rows) joined against `processes` (+ `orphans`) for pid/name/uid, then flag
`leftover` when the owning pid is not in the live process set.

## CLI

```
python -B run.py --case <crash|zombie|timeout|permission|schema> \
  --fixture <path> --out <dir> --timeout-ms <int>
python -B run.py --live --out <dir> [--timeout-ms 800]
```

Writes `<out>/result.json` (UTF-8). Always exits 0 when a result was written.

## Error classes

- `crash` — null pid on a process/connection record (naive indexing would raise)
- `zombie` — connection pid absent from live `processes` (or listed in `orphans`); finding `leftover=true`
- `timeout` — fixture `hang_ms` > `--timeout-ms`; hang is reported, never slept
- `permission` — pid in `access_denied_pids`; finding still reported, uid/name withheld
- `schema` — non-object records, non-int pid/port, malformed `raw_errors`

`raw_errors` texts are also classified into the five classes (denied/deadline/
zombie/exception keywords, else schema).

## Files

- `run.py` — thin CLI wrapper; always writes result.json
- `lib.py` — normalization + classification + optional live scan
- `out/<case>/result.json` — per-case output (harness-written)
- `HARNESS.json` — last local scorer run
