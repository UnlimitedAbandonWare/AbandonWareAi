# pex collect — live read-only process snapshotter (`pex.snapshot/1`)

## Public API (`collect/collector.py`)
- `collect(scope="dev"|"all", timeout_ms=5000, with_conns=True) -> snapshot dict`
- `load(path) -> dict` — read a snapshot file; malformed JSON returns a stub `validate` flags.
- `validate(snap) -> list[str]` — human schema errors, `[]` = valid; never raises.

## Pipeline (why)
Per-proc `as_dict`/getters cost ~50-150ms each here (~950 procs), so:
1. `psutil.process_iter()` — cheap pid enumeration, per-proc try/except
   (`AccessDenied` -> keep pid, ONE aggregated `errors[]` permission entry;
   `NoSuchProcess` -> skip).
2. Hydrate missing name/ppid/create_time/exe/cmdline/threads/handles/rss from ONE
   bulk `Get-CimInstance Win32_Process` query (~1s); per-proc `as_dict` fallback.
3. dev filter -> `psutil` enrich on kept procs only: username/status via getters,
   `cpu_pct` two-sample (`cpu_percent(None)`, one 0.3s sleep).
4. `conns` via `psutil.net_connections('inet')`; AccessDenied/failure -> `netstat -ano`.
`meta.collector` = `psutil` (psutil drove) or `cim` (no psutil: pure CIM path).
`timeout_ms` is a hard budget: overrun -> partial snapshot + `timeout` error.

## Scope/identity
`dev` = DEV_NAMES + descendants + ancestors (fixtures match); conns filtered to
kept pids. `uid`=`pid@int(create_time)`; `key`=`lower(name)|cmd_hash`;
`cmd_hash`=sha1 of `\x00`-joined **redacted** cmdline.
Redaction: sibling `redact/redact.py` by file path if present, else local masker
(`--token/--api-key/--password/-p<PW>`/secret key=val, Bearer, sk-/ghp_/xox/AKIA,
long blobs, URL user:pass@) -> `***`.
Error classes: `crash|zombie|timeout|permission|schema`.

## CLI
`python -B collect/collector.py [--scope dev|all] [--fixture f] [--timeout-ms N] [--no-conns] [--out snap.json]`
Exit: 0 ok, 2 schema findings, 3 timeout in snapshot, 1 internal. From `pex\`.
Tests: `python -B -m unittest discover -s collect/tests -t .`
