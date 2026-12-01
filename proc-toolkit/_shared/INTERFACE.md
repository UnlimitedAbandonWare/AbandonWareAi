# proc-toolkit CLI contract (read-only for all lanes)

Each implementation is `proc-toolkit/<tool>/impl-N/run.py`.

## Invocation (required)

```
python -B proc-toolkit/<tool>/impl-N/run.py --case <crash|zombie|timeout|permission|schema> --fixture <path> --out <dir> --timeout-ms <int>
```

- Default `--timeout-ms` 800.
- Must finish before `timeout-ms` (harness kills the process at ~3s and fails the case if you hang).
- If fixture `hang_ms` is larger than `--timeout-ms`, do **not** sleep `hang_ms`. Emit `timeout` and return.
- Write `<out>/result.json` (UTF-8). Exit 0 when the case was handled (including detected errors). Nonzero only if the implementation itself crashed without writing result.json.
- Never read `.env`, `.env.shared`, `.secrets`, `auth.json`. Never print secret values.
- Never kill, suspend, or change priority of other processes. Read-only against fixtures (and optional `--live`, not required).
- Never write outside this impl folder except the `--out` directory passed by the harness (which is inside the impl folder).
- Do not modify `proc-toolkit/_shared/**`.
- Do not call JEV API or any paid model/vision HTTP API.

Optional live read (NOT part of Acceptance):

```
python -B run.py --live --out <dir>
```

Live mode may use `Get-NetTCPConnection`, `Get-CimInstance Win32_Process`, `netstat -ano`, or already-installed `psutil`. Do not `pip install`. Do not kill processes.

## result.json

```json
{
  "tool": "portscan|proctree|textparse|errnorm",
  "impl": "impl-1",
  "case": "crash|zombie|timeout|permission|schema",
  "ok": true,
  "error_class": null,
  "message": "",
  "pid": null,
  "port": null,
  "uid": null,
  "findings": [],
  "errors": [
    {"error_class": "zombie", "message": "...", "pid": 9999, "port": 8080, "uid": "S-1-5-21-9999"}
  ],
  "meta": {"elapsed_ms": 12, "strategy": "short name"}
}
```

`ok` = the case was handled (error detected and normalized), not "the OS had no error".

Put every detected issue in `errors[]`. You may also set top-level `error_class` to the primary class. The harness passes a case when every class in fixture `expected.must_error_classes` appears in top-level `error_class` or `errors[].error_class`.

Allowed `error_class` values only: `crash`, `zombie`, `timeout`, `permission`, `schema`.

## Tool-specific findings

### portscan
Each finding: `proto, local_addr, local_port, remote_addr, remote_port, state, pid, process_name, uid, leftover`.
Sort by `(local_port, pid)`.
`leftover=true` when the owning PID is not in the live `processes` list (orphan / dead holder of a port).
Join UID/SID from the process record when present.
Fixture `orphans` are dead holders — treat them as not alive.

### proctree
Each finding: `pid, ppid, name, priority, thread_count, uid, residual_count, in_cycle`.
`in_cycle=true` when the pid sits on a parent-child loop (including PID-reuse loops described by the fixture).
`residual_count` = number of leftover/orphan processes that share the same `name`.
Include orphan pids from fixture `orphans` so residual counts are visible.

### textparse
- Write `<out>/snapshot.tsv` (TAB separated, notepad-friendly).
- Header exactly: `pid	ppid	name	port	uid	status	leftover`
- Parse the fixture (and/or the TSV you wrote). Support grep/sort via fixture `parse_query` (`grep`, `sort_by`).
- If you can see two snapshots (fixture may mention `snapshot_a` / `snapshot_b` under `_shared/fixtures`), write `<out>/diff.txt` with added/removed/changed pid lines.
- A leftover row (`leftover` 1/true) or a `zombie` error satisfies the zombie case.

### errnorm
Map fixture `raw_errors` (and any malformed records) into `errors[]` using the five classes.
Extract `pid`, `port`, `uid` when the text contains them.
impl-5 should import `proc-toolkit/_shared/vision_hook.py` and expose `--image-hook` that calls `describe_screenshot`. Do not print key values. The hook is a stub and must not call JEV.

## How to treat each case

- **crash**: a record would raise if you index it naively (null pid, missing keys). Catch it, emit `crash`, continue other records. The Python process itself must not die.
- **zombie**: PID holds a port (or appears as orphan) but is not alive. Emit `zombie`. portscan marks `leftover`. proctree marks `residual_count` / `in_cycle` as appropriate.
- **timeout**: fixture `hang_ms` > `--timeout-ms`. Emit `timeout` instead of sleeping `hang_ms`.
- **permission**: fixture `access_denied_pids`. Emit `permission` for those pids; still report allowed pids.
- **schema**: types/shape are wrong (string where object expected, port not an int). Emit `schema`. Do not invent fake valid rows from garbage.

You may `import` `_shared/schema.py` and `_shared/vision_hook.py` (read-only). Add `proc-toolkit/_shared` to `sys.path` from `src`.
