# pex loops — restart/crash-loop detector over snapshot series

Stdlib-only lane. Process Explorer sees one instant; this sees history.

## Public API (`loops/loops.py`)
- `detect(snaps, window_s=600, min_restarts=3)` -> `[finding]` where finding =
  `{key,name,restarts,uids,first,last,period_s,score,error_class}` (+`detail`
  for non-crash classes). Sorted by -score, class, key.
- `load_series(dir)` -> `[snap]`: `*.json` sorted by `taken_at`, plus `*.ndjson`
  lines that are full snapshots. Malformed input -> pseudo-snap with a schema
  `errors[]` entry (never a traceback).

## Rules
- crash: one `key` with >= `min_restarts` DISTINCT uids whose first-seen event
  times (create_time, else snap taken_at) fit inside some `window_s` window.
  `restarts` = uid count in the widest window; `period_s` = mean gap of event
  times; `first`/`last` = min/max event epoch seconds (float, null if undated).
- `score` = min(1, restarts/(min_restarts*2)); x1.5 boost (cap 1.0) when
  `period_s` < 120. Undated uids always count toward the window.
- zombie: one finding per uid whose status is zombie/defunct in ANY snap
  (score 0.9, restarts=1).
- snapshot-level `errors[]` (incl. malformed files) -> findings with their
  recorded error_class (score 0.5, deduped).

## CLI
```
python -B loops/loops.py --dir D [--window 600] [--min 3] [--format json|text]
python -B loops/loops.py --state [STORE]   # via gitstate lane when present
```
Exit: 0 clean, 2 any finding (crash/zombie/schema), 1 unreadable dir or
unavailable state backend.

## Tests
`python -B -m unittest discover -s loops/tests -t .` from `pex\`
(fixture-only, 19 tests).
