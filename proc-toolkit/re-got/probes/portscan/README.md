# re-got portscan probe

From the repository root:
```powershell
python -B proc-toolkit/re-got/probes/portscan/probe.py --fixture proc-toolkit/_shared/fixtures/zombie.json --overlay proc-toolkit/re-got/_contract/fixtures/zombie.overlay.json --out proc-toolkit/re-got/probes/portscan/out --timeout-ms 800
python -B -m unittest discover -s proc-toolkit/re-got/probes/portscan/tests -p "test_*.py"
```
CLI: `(--fixture <path> [--overlay <path>] | --live) --out <dir> [--timeout-ms 800]`.
Writes `<out>/probe.json` with exactly the contract's probe result keys.
Exit 0: handled, including crash/zombie/timeout/permission/schema detections.
Exit 1: probe failure, missing output destination, or failed output write.
`ok=true` means handled; `ok=false` identifies an internal probe failure.
Connections and suspects sort by `(local_port, pid)`; a null PID sorts first.
Evidence flags LISTEN/LISTENING; only listeners with dead/missing owners are suspects.
Explicit orphans override an alive process record. Missing names remain null.
Invalid typed records produce schema without fabricating valid rows.
Null/missing PIDs produce crash while other valid connections remain visible.
Overlay keys replace base keys; `expected` object keys merge separately.
`hang_ms > timeout-ms` returns timeout immediately; no sleep or retry.
Reused: shared base fixtures, contract overlays, merge and CLI semantics.
The shared result validator targets another schema, so it is not imported.
Own scan logic is always used; `meta.source=fixture` or `live`.
Winner execution is optional and omitted; no sibling module is required.
`--live` optionally imports installed psutil for read-only TCP/process snapshots.
Live collection uses a deadline-bounded daemon reader; it never kills a process.
Tests use stdlib only and perform no live OS scans or model/API calls.
Goal tracking unavailable in this headless session (requires a persistent thread).
The named draft skill was absent; `_contract/CONTRACT.md` supplies the interface.
BLOCKED: none
