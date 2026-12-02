# proctree impl-4

PID/PPID tree analysis over fixture snapshots (read-only; never kills,
suspends, or reprioritizes processes).

## Strategy

`groupby-name-residuals + parent-walk-cycle`

- **residual_count**: Counter keyed on `name` across every record with
  `alive=false` (fixture `processes` + `orphans`), applied to each finding
  sharing that name.
- **in_cycle**: walk each pid's parent chain; a revisit marks the whole loop
  segment — covers direct mutual-parent loops and PID-reuse loops. Orphan rows
  stay visible as their own findings.
- **crash**: null/missing pid records and `raw_errors` exception text are
  caught per-record; the process never dies and continues with valid rows.
- **timeout**: `hang_ms > --timeout-ms` emits `timeout` immediately — no real
  sleep. Harness kills at ~3s; this impl returns in <300ms.
- **permission**: `access_denied_pids` emit `permission` errors; allowed pids
  still appear in findings.
- **schema**: non-dict records, non-int pid/ppid/port/name-type violations emit
  `schema`; no fake rows are fabricated from garbage.

## CLI

```
python -B run.py --case <crash|zombie|timeout|permission|schema> \
    --fixture <path> --out <dir> --timeout-ms 800
python -B run.py --live --out <dir>   # optional psutil snapshot (read-only)
```

Writes `<out>/result.json` per `proc-toolkit/_shared/INTERFACE.md`; exit 0
when the case was handled, including detected errors.

## Verification

`python -B proc-toolkit\_shared\harness.py --tool proctree --impl impl-4`
-> HARNESS.json `passed==5` (see RESULTS.json).
