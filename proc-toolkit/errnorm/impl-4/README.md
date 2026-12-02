# errnorm impl-4

Normalizes crash / zombie / timeout / permission / schema into one JSON error
record (`<out>/result.json`).

## Strategy

Small normalizer stages chained into a pipeline (`lib.py`):

`stage_shape -> stage_denied -> stage_timeout -> stage_zombie -> stage_crash`

The first stage that claims a raw error record wins; a record no stage claims
falls through to `schema` (matching failure -> schema). Before the `raw_errors`
pipeline, structural scans run over the fixture and emit the same normalized
record shape:

- `hang_ms > --timeout-ms` -> `timeout` (emitted without sleeping)
- `access_denied_pids` -> `permission` per pid
- malformed process rows: non-dict or wrong field types -> `schema`;
  null/missing pid (naive indexing raises) -> `crash`
- connection held by a pid not in the live process set -> `zombie`;
  wrong-typed pid/local_port -> `schema`
- `orphans` (dead holders) -> `zombie`

pid/port/uid are extracted from record fields first, then from free text
(`pid 9999`, `port 8080`, `S-1-5-...`).

## CLI

```
python -B run.py --case <crash|zombie|timeout|permission|schema> --fixture <path> --out <dir> --timeout-ms <int>
python -B run.py --live --out <dir>   # optional read-only psutil probe
```

Exit 0 whenever the case was handled; result.json is always written unless the
process itself dies before it can write.

## Constraints honored

No `.env`/`.secrets`/`auth.json` reads, no secret values in output, no process
kill/priority changes, no JEV API, no paid model/vision HTTP, no writes outside
the impl folder + `--out` dir.
