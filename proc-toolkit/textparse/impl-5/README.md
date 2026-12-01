# textparse impl-5

Notepad-style TSV session/process snapshot tool. No DB.

## Strategy

- **Atomic write**: every output (`snapshot.tsv`, `diff.txt`, `result.json`)
  is written to a sibling `*.tmp` file first, then `os.replace`d into place so
  a reader never sees a partial snapshot.
- **Pid-keyed diff**: when the fixture names `snapshot_a` / `snapshot_b` under
  `_shared/fixtures`, both are parsed and diffed by `pid` into `<out>/diff.txt`
  (`+` added, `-` removed, `~` changed lines).
- Rows are dicts keyed by the fixed header
  `pid ppid name port uid status leftover`; parsing is `split("\t")` with a
  malformed-line skip counter, so `tsv_extra_lines` garbage cannot crash it.

## CLI

```
python -B run.py --case <crash|zombie|timeout|permission|schema> \
    --fixture <path> --out <dir> --timeout-ms <int>
python -B run.py --live --out <dir>
```

Writes `<out>/result.json` + `<out>/snapshot.tsv` (+ `diff.txt` when two
snapshots exist). Exit 0 for handled cases. If fixture `hang_ms` exceeds
`--timeout-ms` it emits a `timeout` error immediately — it never sleeps.

## Error classes

- `crash`: null pid / missing keys — caught, other records continue.
- `zombie`: pid holds a port or appears as orphan while not alive
  (`leftover=1` row + error).
- `timeout`: `hang_ms` > `--timeout-ms`.
- `permission`: `access_denied_pids` — denied pids get `AccessDenied` status,
  allowed pids still reported.
- `schema`: wrong types/shape — no fake rows invented.
