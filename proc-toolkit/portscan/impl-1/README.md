# portscan impl-1

Sorts listening/connected port rows by `(local_port, pid)` joined with
PID/process-name/UID from the process table, and marks `leftover=true`
when the owning PID is absent from the live process list (dead holder).

## Usage

```
python -B run.py --case <crash|zombie|timeout|permission|schema> \
    --fixture <path> --out <dir> --timeout-ms <int>
python -B run.py --live --out <dir> [--timeout-ms 800]
```

- Writes `<out>/result.json` (UTF-8), exit 0 for every handled case.
- `hang_ms > --timeout-ms` -> `timeout` error, never sleeps.
- Fixture `orphans` join name/uid but are never counted alive.
- `access_denied_pids` -> `permission` errors; owner fields masked.
- Live mode: psutil first, then `Get-NetTCPConnection` + `Win32_Process`
  via PowerShell. Read-only; no kills, no secrets.

Strategy: `psutil|Get-NetTCPConnection+Win32_Process`.
