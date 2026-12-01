# server_trace fixtures (synthetic)

Hand-written fake logs for `scripts/test_server_trace_digest.py`. Every line is
invented — **no real log content was copied** (run dirs, PIDs, timestamps,
secrets are all fake: a synthetic `sk-`-prefixed API-key canary and a
synthetic password canary are test secrets that must always appear redacted,
never verbatim. Canary strings are described here, not spelled out, so this
file itself trips no secret scanner).

Layout mirrors the repo: `repo/` is passed to the digest via `--root`.

- `20261005-010000-aaaa0001` — run A: completed run LATEST points at; its JVM
  (springPid 4242) was killed by run B (`exit -1` -> expected_restart).
- `20261005-020000-bbbb0002` — run B: newest dir, in-progress boot; its
  launcher.log holds the `RESTART` + `STOP pid=4242` lines.
