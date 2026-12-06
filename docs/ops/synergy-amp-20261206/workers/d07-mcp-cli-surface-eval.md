# D07 custom MCP and CLI surface evaluation

Generated: `2026-12-05T16:03:26.890941+00:00` from read-only or validation-only probes at repository root `C:\AbandonWare\demo-1\demo-1\src`.

The scoring matrix is machine-readable in [`scores.json`](../../../../var/synergy-amp-poc/d07-mcp-cli-surface-eval/scores.json); raw probe timings, byte counts, exit codes, static reference counts, auto-trigger cases and guard evidence are embedded there and mirrored in [`raw_measurements.json`](../../../../var/synergy-amp-poc/d07-mcp-cli-surface-eval/raw_measurements.json).

## Score matrix

| Tool | Frequency /15 | Completion /20 | Synergy /20 | Auto-trigger /15 | Resilience /15 | Efficiency /10 | Maintainability /5 | Total /100 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `scripts/agy_fleet_mcp.py` | 9.0 | 15.8 | 17.0 | 15.0 | 15.0 | 6.25 | 4.0 | **82.05** |
| `scripts/codex_triage_cli.py` | 8.86 | 19.0 | 19.5 | 15.0 | 15.0 | 8.0 | 5.0 | **90.36** |
| `scripts/codex_batch_exec.py` | 7.29 | 20.0 | 17.19 | 15.0 | 15.0 | 8.5 | 5.0 | **87.98** |
| `scripts/agent_obs_cli.py` | 6.28 | 18.5 | 11.48 | 15.0 | 11.4 | 3.0 | 4.0 | **69.66** |
| `scripts/db_agent.py` | 9.0 | 8.2 | 19.0 | 4.5 | 15.0 | 6.5 | 4.5 | **66.7** |

Scores are comparative engineering judgments under the explicit formulas in `scores.json`, not universal quality percentages. Unexecuted mutation paths remain unverified rather than being credited.

## Measured probe highlights

| Tool | Positive probes | Completion credit | Verified surface coverage | Representative latency | Median stdout bytes | Negative probes |
|---|---:|---:|---:|---:|---:|---:|
| `scripts/agy_fleet_mcp.py` | 5/5 | 5 | 3/10 | 643.28 ms | 230.0 B | 2/2 |
| `scripts/codex_triage_cli.py` | 6/6 | 6 | 5/6 | 165.18 ms | 311.0 B | 2/2 |
| `scripts/codex_batch_exec.py` | 4/4 | 4 | 4/4 | 146.81 ms | 441.0 B | 2/2 |
| `scripts/agent_obs_cli.py` | 7/7 | 7 | 6/8 | 15001.14 ms | 755.0 B | 1/1 |
| `scripts/db_agent.py` | 3/6 | 3 | 2/10 | 1107.33 ms | 643.0 B | 1/1 |

## Per-tool findings

### `scripts/agy_fleet_mcp.py` — 82.05/100

- Surface: 10 MCP tools; 787 lines, 31 functions, SHA-256 `c6e8bd55843ad510...`.
- Frequency evidence: 0 structured calls in the 24-file Codex baseline; 80 external reference occurrences across docs/scripts/.agents/configs; registry signals `{'skillIntentIndex': False, 'skillDocs': True, 'autoTriggerEngine': True, 'machineConfigOrMcp': True}`.
- Completion evidence: 5/5 positive probes completed; verified surface units `agy_batch_slice, agy_fleet_validate, agy_turn_cockpit`.
- Timing range: fastest `mcp_call_batch_invalid_type` 3.48 ms exit 0; slowest `mcp_call_turn_cockpit` 3932.3 ms exit 0.
- Auto-trigger: 2/2 positive hits and 3/3 negative correct decisions.
- Resilience: 2/2 negative probes passed; guard features present 5/5.
- Synergy note: orchestrates cockpit, batch reads, validation, fleet pulse/rebalance/evidence/finalize Boundary note: multiple documented nested Python wrapper hops (H2-H5 in the Cycle-2 boundary review) Static wrapper call sites: 7.

### `scripts/codex_triage_cli.py` — 90.36/100

- Surface: 6 CLI command groups; 513 lines, 25 functions, SHA-256 `b9525bcb7edeb5e3...`.
- Frequency evidence: 0 structured calls in the 24-file Codex baseline; 72 external reference occurrences across docs/scripts/.agents/configs; registry signals `{'skillIntentIndex': True, 'skillDocs': True, 'autoTriggerEngine': True, 'machineConfigOrMcp': False}`.
- Completion evidence: 6/6 positive probes completed; verified surface units `ports, search, sieve, slice, spring`.
- Timing range: fastest `triage_unknown_command` 103.72 ms exit 2; slowest `triage_ports_bounded` 4371.75 ms exit 0.
- Auto-trigger: 3/3 positive hits and 2/2 negative correct decisions.
- Resilience: 2/2 negative probes passed; guard features present 5/5.
- Synergy note: single bounded facade for search, slice, sieve, ports, bat and Spring triage Boundary note: wrappering is the intended leaf facade; most delegates are bounded or in-process Static wrapper call sites: 6.

### `scripts/codex_batch_exec.py` — 87.98/100

- Surface: 4 batch operation families; 578 lines, 24 functions, SHA-256 `277fca23f7c0a3cd...`.
- Frequency evidence: 0 structured calls in the 24-file Codex baseline; 47 external reference occurrences across docs/scripts/.agents/configs; registry signals `{'skillIntentIndex': False, 'skillDocs': True, 'autoTriggerEngine': True, 'machineConfigOrMcp': False}`.
- Completion evidence: 4/4 positive probes completed; verified surface units `exists, hashes, run-tool, slice`.
- Timing range: fastest `batch_exists` 134.88 ms exit 0; slowest `batch_no_operations` 169.89 ms exit 2.
- Auto-trigger: 1/1 positive hits and 4/4 negative correct decisions.
- Resilience: 2/2 negative probes passed; guard features present 5/5.
- Synergy note: replaces N sequential reads/hashes/tool calls with one bounded batch call Boundary note: library-like in-process leaf with one documented subprocess fallback Static wrapper call sites: 4.

### `scripts/agent_obs_cli.py` — 69.66/100

- Surface: 8 observation views; 80 lines, 1 functions, SHA-256 `2e39b3b2a9409c6a...`.
- Frequency evidence: 0 structured calls in the 24-file Codex baseline; 22 external reference occurrences across docs/scripts/.agents/configs; registry signals `{'skillIntentIndex': False, 'skillDocs': True, 'autoTriggerEngine': False, 'machineConfigOrMcp': True}`.
- Completion evidence: 7/7 positive probes completed; verified surface units `admission, agent, delta, port, server-guard, summary`.
- Timing range: fastest `obs_unknown_view` 188.57 ms exit 2; slowest `obs_summary_cold` 15001.14 ms exit 0.
- Auto-trigger: 1/1 positive hits and 2/2 negative correct decisions.
- Resilience: 1/1 negative probes passed; guard features present 2/5.
- Synergy note: thin non-Python/human adapter over the shared singleflight Agent Eye Boundary note: programmatic callers should use query_eye directly; the CLI is a compatibility adapter Static wrapper call sites: 0.
- Cache evidence: cold refresh 15001.14 ms (`cacheHit=n/a` in probe detail), warm read 208.2 ms with completion credit `True`.

### `scripts/db_agent.py` — 66.7/100

- Surface: 10 DB CLI subcommands; 1692 lines, 59 functions, SHA-256 `3d2f4e0029da2458...`.
- Frequency evidence: 0 structured calls in the 24-file Codex baseline; 122 external reference occurrences across docs/scripts/.agents/configs; registry signals `{'skillIntentIndex': True, 'skillDocs': True, 'autoTriggerEngine': False, 'machineConfigOrMcp': True}`.
- Completion evidence: 3/6 positive probes completed; verified surface units `status, upsert-admin`.
- Timing range: fastest `db_query_missing_sql` 167.03 ms exit 2; slowest `db_query_select1_file` 1139.6 ms exit 3.
- Auto-trigger: 0/2 positive hits and 3/3 negative correct decisions.
- Resilience: 1/1 negative probes passed; guard features present 5/5.
- Synergy note: single SSOT for local lmsdb status, reads, guarded writes and presets Boundary note: Java/PowerShell subprocesses are leaf execution boundaries, not redundant Python CLI wrappers Static wrapper call sites: 2.
- Environment note: the file-H2 lane was locked by the running server. Lock-aware probes returned structured lock payloads; read completion credit was not given for locked `tables`, `query`, or `preset` reads. The exact live-auto probe that previously observed HTTP 403 was not repeated.

## Cross-cutting auto-trigger finding

`awx_auto_trigger_engine.py` calls `resolve_ask`, while the loaded `demo1_vibe_skill_router` module exposes no such attribute in this checkout (`engineHasResolveAsk=False`). The engine catches that exception, so scenario hard-coding still routes port/server/multi-file cases, but skill-index-backed DB routing is absent in the measured engine path. Direct router probes in `scores.json` show the registrations themselves are present.

The Codex session baseline used for frequency covers 24 selected rollout files and 18859860 bytes; it recorded 545 tool outcomes, 0 MCP tool families, and no structured direct calls to these five target surfaces.

## Reproduction

```powershell
python -B var\synergy-amp-poc\d07-mcp-cli-surface-eval\bench_surface.py
```

The harness writes only under `var/synergy-amp-poc/d07-mcp-cli-surface-eval/` plus this allowed report. It does not read secrets, perform git writes, launch fleet workers, mutate the database, or repeat the observed HTTP 403 live DB call. Agent Eye cache writes are redirected to the task-local `agent-eye-store`.
