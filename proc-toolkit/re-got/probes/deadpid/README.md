# deadpid probe

Read-only port-owner observations using re-got/_contract/CONTRACT.md.

Usage from the repository root (output stays inside this lane):
```powershell
python -B proc-toolkit/re-got/probes/deadpid/probe.py --fixture proc-toolkit/_shared/fixtures/zombie.json --overlay proc-toolkit/re-got/_contract/fixtures/zombie.overlay.json --out proc-toolkit/re-got/probes/deadpid/out
python -B proc-toolkit/re-got/probes/deadpid/probe.py --live --out proc-toolkit/re-got/probes/deadpid/out --timeout-ms 800
python -B -m unittest discover -s proc-toolkit/re-got/probes/deadpid/tests -p "test_*.py"
```

Output: `<out>/probe.json`; exact keys and suspect fields follow CONTRACT.md.
Exit 0: observation handled, including detected errors and malformed input.
Exit 1: probe internal failure or inability to write output.
`ok` means handled, not absence of an OS issue.

Missing owners, alive:false owners, and orphans score 0.90-0.98 as zombies.
Orphans without a connection retain a null port. Duplicate PID/port pairs merge.
Denied PIDs are permission suspects, never inferred dead just because hidden.
Permission takes precedence; independent zombie findings remain visible.
Invalid shapes/types yield schema without a traceback or invented valid rows.
Null PID records use the shared crash-fixture convention and are ignored safely.
Overlay keys replace base keys; expected dictionaries merge.
Fixture hangs exceeding the timeout are classified immediately without sleeping.
Live reads use optional installed psutil in a bounded daemon thread; no OS writes.
Live snapshots are not atomic; suspects require confirmation before any action.

Reused: shared fixtures and INTERFACE.md semantics; CONTRACT.md probe envelope.
Shared schema.py validates a different envelope and is intentionally not imported.
No dependency on unfinished sibling lanes; tests use Python stdlib only.
Named re-backtrack-got-sol61 draft skill was absent at intake; CONTRACT is SSOT.
Goal tracking NOT_RUN: get_goal rejected this headless nonpersistent thread.
Live OS verification: NOT_RUN (outside acceptance; fixture tests only).
BLOCKED: none
