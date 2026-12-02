# proctree impl-5

Fixture-driven process-tree normalizer. CLI:

```
python -B run.py --case <crash|zombie|timeout|permission|schema> --fixture <path> --out <dir> --timeout-ms <int>
python -B run.py --live --out <dir>   # optional psutil snapshot, not part of Acceptance
```

Strategy (`meta.strategy = parent-walk+pid-reuse-cycle+residual-by-name`):

- Record triage per process/connection: non-dict -> `schema`; missing/null required
  keys (pid/ppid/name) -> `crash`; wrong field types -> `schema`. Bad records are
  skipped, valid records still become findings.
- `findings[]`: `pid, ppid, name, priority, thread_count, uid, residual_count, in_cycle`.
  Orphans from fixture `orphans` are included as findings so residuals are visible.
- `in_cycle`: parent-pointer walk per pid with a visited set; revisiting a pid marks the
  whole loop. Same pid seen with a different name (PID reuse) is also treated as a cycle.
- `residual_count`: number of leftover/orphan (dead) processes sharing the same `name`.
- Zombie detection: `alive=false` records, fixture `orphans`, and connection-holder pids
  absent from the live process map all emit `zombie`.
- `hang_ms > --timeout-ms` emits `timeout` without sleeping.
- `access_denied_pids` emit `permission` while still reporting their findings.
- `raw_errors` are keyword-classified into the five classes; malformed entries -> `schema`.
- Always writes `<out>/result.json` and exits 0 on handled cases.

Verify: `python -B proc-toolkit\_shared\harness.py --tool proctree --impl impl-5` -> passed 5/5
(see HARNESS.json / RESULTS.json).
