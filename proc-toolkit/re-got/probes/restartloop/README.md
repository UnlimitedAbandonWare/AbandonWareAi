# restartloop probe

Run from the repository root (Python 3.11+, stdlib fixture mode):
```text
python -B proc-toolkit/re-got/probes/restartloop/probe.py --fixture proc-toolkit/_shared/fixtures/crash.json --overlay proc-toolkit/re-got/_contract/fixtures/crash.overlay.json --out proc-toolkit/re-got/probes/restartloop/example-out --timeout-ms 800
```
CLI: `(--fixture <file> [--overlay <file>] | --live) --out <dir> [--timeout-ms 800]`.
Output: `<out>/probe.json`, with exactly the probe CONTRACT's JSON keys.
Exit 0: handled, including detected crash/zombie/timeout/permission/schema.
Exit 1: internal failure or inability to write the requested output.

Detects parent cycles iteratively, including self-loops; only cycle members
become suspects. PID 0 is a root sentinel, not a cycle.
Each `restarts` row summarizes one parent and child-name bucket within its
positive `window_s`; at least three distinct child PIDs implicate that parent.
Separate buckets are not combined. The supplied window summary is authoritative;
the CONTRACT provides no per-child timestamps to reconstruct that window.
`restarting child` log lines and nonzero session/log exit codes signal crash.
Restart logs implicate a known restart parent, otherwise the named child.
Log evidence contains line numbers and reason codes, never raw log text.
Overlay keys replace base keys; `expected` objects merge.
Deadline checks never sleep to simulate `hang_ms`.

Reused: `_shared/fixtures/*.json`, `_contract/fixtures/*.overlay.json`, and the
read-only CONTRACT. `_shared/schema.py` validates a different result.json shape;
this probe validates its own interface without depending on parallel lanes.
Optional `--live` reads installed psutil; no installation or process control.
Live collection is NOT_RUN; fixture tests make no model/API calls.
Draft skill module was absent at intake; CONTRACT is the standalone fallback.
Goal tracking is unavailable in this headless thread (no persistent thread).

Verify: `python -B -m unittest discover -s proc-toolkit/re-got/probes/restartloop/tests -p "test_*.py"`.
Evidence: `tests/red.txt` (missing implementation), `tests/green.txt` (final run).
BLOCKED: none
