# errnorm impl-1

Normalize crash/zombie/timeout/permission/schema raw records into one JSON
error record (`result.json`).

## Strategy

Keyword-dictionary scoring (`lib.py`): every raw error `text` is matched
against one keyword list per `error_class`; the class with the most
word-boundary hits wins, ties resolve by a fixed precedence order
(permission > timeout > zombie > crash). Records with no keyword hit fall
back to shape rules: explicit `pid: null` -> `crash`, missing/non-string
`text` -> `schema`.

Structural scans of the fixture (`run.py`) add normalized errors:

- `hang_ms > --timeout-ms` -> `timeout` (never sleeps `hang_ms`)
- `access_denied_pids` -> `permission`
- non-dict records, wrong-typed `pid`/`local_port`/`name` -> `schema`
- null `pid` in process/connection records -> `crash`
- connection pid not among alive processes, and `orphans[]` -> `zombie`

## CLI

```
python -B proc-toolkit/errnorm/impl-1/run.py --case <case> --fixture <path> --out <dir> --timeout-ms <int>
```

Writes `<out>/result.json`, exit 0 even when the fixture is hostile (the
impl converts internal failures into a `crash` record).

## Verify

```
python -B proc-toolkit\_shared\harness.py --tool errnorm --impl impl-1
```

Expected: `passed == 5` (crash, zombie, timeout, permission, schema).
No JEV API, no paid model/vision calls, no process kills, no secret reads.
