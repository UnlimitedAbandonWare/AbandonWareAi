# errnorm impl-5

Normalizes fixture `raw_errors` (crash / zombie / timeout / permission /
schema) into one `result.json` error record per case.

## Strategy

- `lib.py`: weighted-evidence classifier. Each raw record earns a score per
  `error_class` (keyword hits, ctx `denied`/`dead` pid sets, null-pid shape);
  argmax wins with deterministic tie-break (`permission > timeout > zombie >
  crash > schema`). No evidence -> `schema`.
- `run.py`: structural validators over the fixture — `hang_ms` >
  `--timeout-ms` emits `timeout` without sleeping; `access_denied_pids` ->
  `permission`; non-object/wrong-typed process/connection/orphan rows ->
  `schema` or `crash`; dead pid holding a port -> `zombie`.
- `--image-hook <path>` calls `_shared/vision_hook.describe_screenshot`
  (stub; key values never printed; no JEV / paid HTTP calls).

## CLI

```
python -B proc-toolkit/errnorm/impl-5/run.py --case <case> --fixture <path> \
    --out <dir> --timeout-ms 800 [--image-hook <img>] [--live]
```

Writes `<out>/result.json`, exit 0. Verified via
`python -B proc-toolkit/_shared/harness.py --tool errnorm --impl impl-5`.
