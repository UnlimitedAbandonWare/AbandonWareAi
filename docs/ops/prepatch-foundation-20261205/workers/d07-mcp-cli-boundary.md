# D07 MCP/CLI Boundary — Cycle-2 Division of Labor

Status: Cycle-2 boundary proposal, evidence-backed but not implemented in this worker. `scripts/agy_fleet_mcp.py` is `fixed_core` locked for this task, so this document and the paired JSON contract are the only outputs.

Companion machine contract: `data/agent-handoff/prepatch-foundation-20261205/workers/d07-mcp-cli-contract.json`.

## 1. Strict boundary

| Component | Sole responsibility | Must not do | Process boundary rule |
|---|---|---|---|
| `agy_fleet` MCP | FastMCP tool schema, validation, fleet/cockpit adaptation, final wire-byte fitting | Reimplement Eye snapshots, batch reads, coordinator state, or `devin_sub` queue logic | Calls leaf Python APIs in process; any subprocess needs a documented isolation reason and is never a convenience wrapper |
| `devin_sub` MCP | Devin subagent tool schema, mutation serialization, exact run-id status/wait/result/verify projection | Observe host processes, slice repo files, mutate central claims, or rebalance fleets | Never shells back into `devin_sub.py`; only `devin_sub.py` launches dispatcher leaf processes |
| `agent_obs_cli.py` | Thin argparse/stdout adapter over `scripts.orch.eye.query_eye` for humans/non-Python callers | Own snapshot collection, singleflight, server-guard logic, or MCP wire policy | Not spawned by either MCP server in Cycle-2 |
| `codex_batch_exec.py` | Leaf bounded repo slice/exists/hash reads and allowlisted read-only tool execution | Decide fleet admission or MCP presentation | Owns the only tool-fallback subprocess; callers use its library API directly |
| `central_exec_coordinator.py` | Leaf byte-range-locked state, edit claims, port authority, verify queue, owner evidence/reaping | Dispatch Devin workers, observe agent processes, or batch read source | Python callers import its command/library functions; CLI is for shell/manual recovery |

Evidence anchors: `agent_obs_cli.py` is only an adapter into `query_eye` (`scripts/agent_obs_cli.py:18-20,58-76`); `query_eye` already accepts MCP/CLI callers and caps bytes (`scripts/orch/eye/snapshot_bus.py:439-450`); central state locking and commands are library code with a thin CLI main (`scripts/central_exec_coordinator.py:236-319,1232-1255`).

## 2. Redundant CLI wrapper hops to bypass in Cycle-2

### H1 — observation: MCP -> `agent_obs_cli.py` -> `query_eye`

Current evidence shows the MCP already has the correct direct route: `_eye_dispatch_from_selector` imports and calls `query_eye` in process (`scripts/agy_fleet_mcp.py:170-201`). `agent_obs_cli.py` adds no business logic beyond argparse and JSON printing (`scripts/agent_obs_cli.py:28-76`).

Cycle-2 bypass: **do not spawn `python scripts/agent_obs_cli.py` from either MCP server**. Pass `view`, `target_id`, `ttl_ms`, `force_refresh`, and `cap_bytes` directly to `query_eye`. Keep the CLI for shell users and non-Python automation.

### H2 — batch reads: `agy_fleet` -> `codex_batch_exec.py` CLI -> batch library/tool runner

`agy_batch_slice` currently packs arguments and calls `_run_script("codex_batch_exec.py", ...)` (`scripts/agy_fleet_mcp.py:260-295`). `_run_script` is itself a Python subprocess wrapper (`scripts/agy_fleet_mcp.py:106-147`). Inside `codex_batch_exec.py`, the real implementation is already in-process library code (`read_slice_entry`, `cmd_exists`, `cmd_hashes`) and only the allowlisted tool runner has a subprocess fallback (`scripts/codex_batch_exec.py:85-114,253-323`).

Cycle-2 bypass: expose/use a `run_batch(...) -> dict` library entry point in `codex_batch_exec` and call it directly from the MCP worker. The only remaining subprocess is the leaf-owned fallback inside `codex_batch_exec` after in-process tool failure.

### H3 — cockpit: `agy_fleet` -> `codex_turn_start_cli.py` CLI

`agy_turn_cockpit` shells to `codex_turn_start_cli.py` through `_run_script` (`scripts/agy_fleet_mcp.py:219-235`) even though the MCP only needs a JSON/digest packet and already performs final wire fitting (`scripts/agy_fleet_mcp.py:237-257`).

Cycle-2 bypass: extract or reuse the pure cockpit builder behind `codex_turn_start_cli.py` and return the payload dict directly. Keep argparse/stdout rendering at the outermost CLI only. This removes one Python interpreter startup per cockpit turn without weakening the 1,400-byte cap (`scripts/agy_fleet_mcp.py:23,165-167,242-256`).

### H4 — central coordination: fleet orchestrator -> `central_exec_coordinator.py` CLI

`devin_fleet_orchestrate.py` imports central coordinator symbols (`scripts/devin_fleet_orchestrate.py:19-23`) but still constructs `python -B central_exec_coordinator.py ...` in `coord_argv` (`scripts/devin_fleet_orchestrate.py:123`) and executes it through `run_process`/`subprocess.run` for `claim-edit` (`scripts/devin_fleet_orchestrate.py:32-41,194`). The central command itself returns structured `(body, exitCode)` tuples before the CLI prints them (`scripts/central_exec_coordinator.py:429-491,1232-1246`).

Cycle-2 bypass: call a narrow in-process facade such as `claim_edit(store, request) -> (body, code)` or invoke the existing command function with a typed request object. Do not parse stdout JSON from a child Python process. Preserve `Store.mutex`, generation/run-id fences, and exact exit semantics (`scripts/central_exec_coordinator.py:236-319,429-491`).

### H5 — Devin bridge: fleet orchestrator -> `devin_offload_cli.run_devin_sub` -> `devin_sub.py` CLI -> dispatcher

The fleet path can currently stack Python wrappers: `agy_fleet` shells to `devin_fleet_orchestrate.py` (`scripts/agy_fleet_mcp.py:307,391,417,763,771`); the orchestrator calls `run_devin_sub` (`scripts/devin_fleet_orchestrate.py:30-31,202,271`); `run_devin_sub` shells to `python -B devin_sub.py` (`scripts/devin_offload_cli.py:308-318`); only then does `devin_sub.py` launch the real dispatcher leaf (`C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:1023`).

Cycle-2 bypass: fleet orchestration should import a controlled `devin_sub` bridge module or receive an injected bridge object for `delegate`, `batch_status`, and `result`. Preserve `devin_sub.py` as the sole owner of the actual `.ps1` dispatcher launch. This removes duplicate Python interpreters while keeping admission, recursion guards, ledger locking, exact run IDs, and auth no-retry behavior in the bridge.

### H6 — verification launch: no bypass

`devin_sub_mcp.py` already imports `devin_sub` in process (`C:/Users/nninn/grokbot-tools/devin-sub/devin_sub_mcp.py:14-31`) and does not shell into the `devin_sub.py` CLI for ordinary calls. Its verifier path writes a brief and launches `codex_dispatch.ps1` through `run_ps1` (`C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:203-214,3698-3802`). That PowerShell launch is the real leaf execution boundary, not a redundant CLI wrapper, and must remain owned by `devin_sub.py`.

## 3. Payload invariants that wrappers may not change

1. **Wire bytes are final-form UTF-8 bytes.** `agy_fleet` currently measures `json.dumps(..., ensure_ascii=False, indent=2).encode("utf-8")` (`scripts/agy_fleet_mcp.py:165-167`); Agent Eye uses the same formatted-byte concept in `fit_utf8_budget` (`scripts/orch/eye/schema.py:203-226`). Character caps are compatibility input limits, not final wire proof.
2. **Hard observed budgets:** cockpit 1,400 bytes (`scripts/agy_fleet_mcp.py:23`), Agent Eye query default 2,400 bytes (`scripts/orch/eye/snapshot_bus.py:439-443`), `agent_obs_cli` default 3,200 bytes (`scripts/agent_obs_cli.py:38-45`), `agy_batch_slice` 400..12,000 (`scripts/agy_fleet_mcp.py:281-295`), batch leaf 512..32,768 (`scripts/codex_batch_exec.py:34-35,511`), evidence single 800..3,072 and batch 800..12,000 (`scripts/agy_fleet_mcp.py:576-583,698-744`).
3. **Singleflight cache TTL belongs to Agent Eye only.** Default is 5,000 ms with roles `fast_reader`, `follower_reused`, `leader_collected`, and `fail_soft_stale` (`scripts/orch/eye/snapshot_bus.py:30-32,307-366`). Central `ttl_sec` is ownership fallback evidence, not an observation cache TTL (`scripts/central_exec_coordinator.py:8-12,230-233`).
4. **Reload semantics are component-specific.** `agy_fleet` uses nanosecond `st_mtime` comparison plus `importlib.reload` for four worker modules (`scripts/agy_fleet_mcp.py:70-99`). `devin_sub_mcp` uses a stronger whole-source SHA-256 stamp and complete module replacement, not mtime (`C:/Users/nninn/grokbot-tools/devin-sub/devin_sub_mcp.py:43-70`).
5. **Exact IDs and evidence survive projection.** Compact replies may drop detail, but never `run_id`, `state`, `accepted`, `acceptanceStatus`, snapshot cursors (`snapshotSeq`, `stateHash`), or truncation metadata.

## 4. Cycle-2 implementation order

1. **C2-OBS-1:** codify direct `query_eye` use in both MCP servers; add a regression test that no MCP tool argv contains `agent_obs_cli.py`.
2. **C2-BATCH-1:** expose `codex_batch_exec.run_batch` and move `agy_batch_slice` to it; test that byte clamps and secret-path errors are unchanged.
3. **C2-COORD-1:** add typed in-process central command invocation for fleet claim/bind/release/status; test lock contention, generation mismatch, and conflict exit mapping.
4. **C2-DEVSUB-1:** inject/import the `devin_sub` bridge in fleet orchestration; test recursion guard, dedupe, exact run-id status, and dispatcher receipt preservation.
5. **C2-WIRE-1:** share one final-form UTF-8 byte meter/fitter across MCP servers; test multibyte truncation, `truncated`, `omittedCount`, and compact projections.
6. **C2-REG-1:** add a static boundary test that forbids the five `forbiddenCycle2Hops` listed in the JSON contract while allowing documented leaf spawns.

## 5. Non-goals and safety rails

- Do not delete the standalone CLIs. They remain compatibility and recovery surfaces.
- Do not merge `agy_fleet` and `devin_sub`; their mutation domains and read parallelism differ.
- Do not call MCP-to-MCP as a workaround. Python library ownership stays below the MCP protocol layer.
- Do not relax fixed-core, secret-path, no-git-write, or 401/403/429 no-retry constraints.
- Do not treat a long-running isolation subprocess as automatically wrong; require an explicit owner/timeout/cancellation/byte-cap rationale instead.