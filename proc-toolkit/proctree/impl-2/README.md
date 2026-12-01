# proctree impl-2

PID/PPID tree analyzer for the proc-toolkit harness.

## Strategy

- Parse fixture `processes` + `orphans` into validated records (bad shape -> `schema`, null pid -> `crash`).
- Cycle detection: iterative DFS over `pid -> ppid` edges with an explicit recursion stack (WHITE/GRAY/BLACK); every pid on a parent-child loop (incl. PID-reuse self-ancestor loops) gets `in_cycle=true`.
- `residual_count` = number of dead/orphan records sharing the same `name`.
- `access_denied_pids` -> `permission`; `hang_ms > --timeout-ms` -> `timeout` (never sleeps); dead pids still holding ports -> `zombie`; `raw_errors` texts are keyword-classified into the five classes.

## CLI

```
python -B run.py --case <crash|zombie|timeout|permission|schema> --fixture <path> --out <dir> --timeout-ms 800
python -B run.py --live --out <dir>   # optional psutil snapshot
```

Writes `<out>/result.json`; exits 0 whenever the case was handled (error detected and normalized).
