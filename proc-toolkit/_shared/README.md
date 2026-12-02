# proc-toolkit

Windows process/port debugging toolkit (demo-1, 2026-11-09).

Layout (each Devin lane writes ONLY its own `impl-N` folder):

```
proc-toolkit/
  README.md
  _shared/          # read-only for all 20 lanes
    INTERFACE.md
    schema.py
    vision_hook.py
    harness.py
    scorer.py
    fixtures/
  portscan/impl-1 .. impl-5
  proctree/impl-1 .. impl-5
  textparse/impl-1 .. impl-5
  errnorm/impl-1 .. impl-5
  scores/           # written by scorer.py only
```

Why here (not `tools\`): a cleanup lane already pins `tools\` as writable.
Src-relative so Devin dispatch scope stays proven.

## Score (local, no JEV / no paid API)

From `C:\AbandonWare\demo-1\demo-1\src`:

```
python -B proc-toolkit\_shared\scorer.py
```

Writes `proc-toolkit\scores\SCOREBOARD.md` and `proc-toolkit\scores\scores.json`.

## Test one implementation

```
python -B proc-toolkit\_shared\harness.py --tool portscan --impl impl-1
```

Five cases: crash, zombie, timeout, permission, schema.
Fixtures only (read-only; no process kill; no live port scan required).

## Vision hook

`_shared/vision_hook.py` is a stub. It reads the *name* of the env var from
`PROCTK_VISION_KEY_ENV` (default `PROCTK_VISION_API_KEY`) and never prints the
value. It does not call JEV or any paid network API.
