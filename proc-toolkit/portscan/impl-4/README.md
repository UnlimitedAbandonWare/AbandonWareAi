# portscan impl-4

Lists connection rows joined with owning process (PID, process name, UID/SID)
and flags `leftover` ports still bound by dead PIDs.

## Strategy

- Collect order: `Listen` first, `Established` next, other states last.
- Output order per shared contract: `(local_port, pid)`.
- Live set = `processes` with `alive != false`; `orphans` join name/uid only.
- `leftover=true` when the connection pid is not in the live set; a `zombie`
  error is emitted with pid/port/uid.
- `access_denied_pids` -> `permission` errors; owner fields left null there.
- `hang_ms > --timeout-ms` -> `timeout` error, no sleep.
- Malformed records (null pid, non-int port, non-dict rows) -> `crash`/`schema`
  errors; the process itself never dies.
- Optional `--live` uses installed psutil read-only (no kill, no install).

## Usage

```
python -B run.py --case <case> --fixture <json> --out <dir> --timeout-ms 800
python -B run.py --live --out <dir>
```

Writes `<out>/result.json` per `_shared/INTERFACE.md`.
