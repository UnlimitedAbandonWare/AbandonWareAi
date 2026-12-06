# D12 - Port ownership, watchdog, and partial MCP/tool failure recovery

Date: 2026-12-06 KST. Base named by the brief: `codex/owned-runtime-browser-restart @ 8d3e5bb3464ca6bf7237166754e1649aded02156` (not re-verified). Scope was analysis plus an isolated simulated harness. No production source, scheduled task, live process, port, git object, secret file, or foreign process was mutated. A broad read-only inventory hit a few unrelated access-denied fixture directories under `var/codex-loop/`; they were skipped and were not inputs.

## Verdict

**PASS for design + isolated validation.** The harness exits 0 with **18/18 PASS**. `evidence.json:17-23` records `failCount=0`, `passCount=18`, `python=3.11.15`; `verify_resilience.py:529-531` records the harness contract `liveProcessMutation=false`, `networkAccess=false`, and `gitWrites=false`. Reproduce from the project root:

```powershell
python -B var\synergy-amp-poc\d12-port-watchdog-resilience\verify_resilience.py
# observed exit 0: passCount=18 failCount=0 testCount=18
```

Artifacts: harness `var/synergy-amp-poc/d12-port-watchdog-resilience/verify_resilience.py:469-488`, evidence `var/synergy-amp-poc/d12-port-watchdog-resilience/evidence.json`, read-only scheduler snapshot `var/synergy-amp-poc/d12-port-watchdog-resilience/scheduled-watchdogs.json`, and zombie config summary `var/synergy-amp-poc/d12-port-watchdog-resilience/zombie-config-summary.json`.

## Current ownership and recovery facts

| component | verified fact | resilience consequence |
|---|---|---|
| `scripts/orch/eye/port_server_guard.py` | Active dynamic leases are read only for `reserved/starting/running/unhealthy`; expired leases are ignored unless their recorded PID is still live and start-tick matched (`:111-155`). `collect_port_table` joins monitored TCP rows, process identity, manifests and leases (`:282-441`). A listener is repo-owned only when repo markers, manifest, or lease match and owners are not mixed (`:361-387`). | Ownership resolution already has strong quarantine inputs: mixed owner, foreign/unproven owner, protected image, peer lease, peer authority, and active workload are distinguishable before any restart decision. |
| `port_server_guard.precheck_server_restart` | It is read-only by contract (`:454`). It refuses non-coordinators, protected surfaces, foreign/unproven listeners, peer port authority, peer leases, and active peer workload, returning structured decisions (`:456-554`). | This is the correct single decision gate for automatic resolution. Watchdogs should consume its decision; they should not invent independent kill authority. |
| `scripts/orch/eye/snapshot_bus.py` | Shared snapshot collection is singleflight and fail-soft: collector failure returns an explicitly stale/degraded cache when available, otherwise `snapshot_unavailable` (`:307-367`). `server-guard` returns `DEFER_OBSERVATION_UNAVAILABLE` whenever the snapshot is stale/degraded or port observation is unavailable (`:484-501`). | The MCP-facing path already fails closed. Recovery may use stale observation for diagnostics, but never for restart authorization. |
| `scripts/safe_service_port_ctl.py` | Ownership requires a Java launcher plus root/service evidence from command line, argfile, or bound manifest (`:608-633`); inspection calls every non-owned listener `foreign` (`:636-649`). Dynamic-port control refuses a foreign lease owner and requires matching owner authorization (`:656-673`). Stop re-inspects identity under the central lock and refuses identity changes or foreign listeners (`:824-921`). | This is a strong final actuator guard, not a general conflict resolver. It should run only after the coordinator gate selects an owned, idle target. |
| `scripts/vibe_bat_watchdog.py` | `_run_traced` logs subprocess failures but re-raises them (`:90-101`). BAT gap classification is pure and explicit (`:166-225`), while `--fix` directly runs `dot_bat_run.py --auto` (`:273-286`). | A missing/broken helper can crash the fix path before a structured hold is emitted. The recovery design below wraps this launch failure into degraded evidence without retrying it blindly. |
| `scripts/stale_proc_reaper.ps1` | Listener ports and lease PIDs become protected process subtrees/ancestors (`:157-195`, `:237-245`). The termination path is owner-, creation-tick-, network-, GUI-, and helper-identity-gated (`:428-471`). | The reaper is a stop-only stale-process actor. It must remain outside server restart authority and its network-unknown skip behavior is the right partial-observation posture. |
| `DevinDispatchWatch` | Live readback: Ready, one `-Watch` action, `IgnoreNew`, last result 0 (`var/synergy-amp-poc/d12-port-watchdog-resilience/scheduled-watchdogs.json:3-17`). Dispatcher admission returns `cpu_wait`/`admission_unconfirmed` rather than launching when CIM data is absent or invalid (`devin_dispatch.ps1:1963-1976`). Its singleton lock is reclaimed only for dead or proven recycled PID/file states (`:1980-2029`). Exit/lock release requires bound process, descendant, and owned-port cleanup evidence (`:2369-2492`). | The dispatcher coordinates queue admission and worker lifecycle. It is not a port-owning server restart authority and already uses bounded, evidence-first recovery. |
| `Demo1-StaleProcReaper` | Live readback: Ready, one `-Tick -ReapTracked` action, `IgnoreNew`, last result 0 (`scheduled-watchdogs.json:19-33`). | Keep as stop-only. Its protections complement, but must not bypass, the server-guard decision gate. |
| `GrokBot-ZombieWatch-Watchdog` | Live readback: Ready, one hidden `zw_hidden.vbs watchdog` action, `IgnoreNew`, last result 0 (`scheduled-watchdogs.json:35-49`). Implementation is report-only by default and protects session-0, protected names/commands, port listeners, descendants, and ancestors (`zw_watchdog.ps1:1-6`, `:35-61`); kill path exists only when `autoKill:true` (`:114-119`). Current summarized config has `autoKill=false` and protects 18180/443/11434 (`zombie-config-summary.json:1-10`). | Zombie Watch is currently non-mutating for this concern. It should supply candidate evidence, never automatic port-owner resolution. |

## Automatic port-conflict owner-resolution design

The prototype policy is encoded at `verify_resilience.py:101-127` and exercised through synthetic rows at `:215-260`. It produces these deterministic outcomes:

| observation / guard decision | automatic resolution | mutation boundary |
|---|---|---|
| `REFUSE_FOREIGN_OR_UNPROVEN_OWNER` | `quarantine_foreign_or_unproven_owner`; keep observing and surface owner evidence | **none** - never signal, kill, or restart the foreign process |
| `REFUSE_PROTECTED_PROCESS` | `protect_never_restart_surface` | **none** - Caddy/protected TLS surfaces remain excluded |
| `DEFER_PORT_AUTH_HELD_BY_PEER` | `defer_to_port_authority_holder` | **none** - no lock stealing |
| `DEFER_LEASED_BY_OTHER_SESSION` | `defer_to_lease_holder` | **none** - no lease release or owner override |
| `DEFER_ACTIVE_PEER_WORKLOAD` | `backoff_until_peer_workload_drains` | **none** - retry observation later, not process mutation |
| `DEFER_OBSERVATION_UNAVAILABLE` | `repair_observation_then_recheck` | **none** - no restart decision from degraded data |
| `ALLOW_RESTART` | `enqueue_canonical_runtime_owner` | mutation is delegated only to the canonical owner; the watchdog itself still has `directSignal:none` |

The evidence confirms each outcome: foreign `:50`, protected `:64`, port authority `:79`, lease `:94`, active workload `:109`, owned enqueue `:128`, and the no-direct-kill policy `:298` in `evidence.json`. The safe-service foreign lease guard also passed (`evidence.json:137`).

## Partial MCP/tool failure recovery design

1. **TCP observation failure.** Current `collect_port_table` uses the Win32 native table only when `psutil` is absent; if a present `psutil.net_connections()` raises, it records `net_connections:<type>` and does not attempt the native fallback (`port_server_guard.py:294-307`). The harness proves both facts: native fallback works when psutil is absent (`evidence.json:146`) and a simulated present-but-broken psutil surfaces an explicit error with no fallback (`evidence.json:163-179`, especially `:168`). Recommended production behavior is the tested wrapper at `verify_resilience.py:185-196`: preserve the primary error, try native fallback, mark observation unavailable only if both fail.
2. **Snapshot/MCP collector failure.** The existing fail-soft stale-cache path passed (`evidence.json:216` records `fail_soft_stale` at `:213`), and total failure returns clean `snapshot_unavailable` (`evidence.json:225`). The server-guard MCP view correctly refuses to authorize from degraded observation (`evidence.json:193`).
3. **Watchdog helper failure.** The BAT watchdog correctly identifies a missing Start/Verify-RAG pair (`evidence.json:236`), but the current `_run_traced` behavior re-raises a simulated missing helper (`currentRunTracedRaises=true`, `evidence.json:241`). The tested recovery wrapper converts that into `degraded/tool_unavailable/retryable=false/mutation=none` (`evidence.json:239-252`; design `verify_resilience.py:199-211`).
4. **Scheduler overlap failure.** All three selected watchdog tasks are `Ready`, `IgnoreNew`, and last result 0 in the captured task metadata (`scheduled-watchdogs.json:3-48`; summarized PASS at `evidence.json:280`). Treat `IgnoreNew` as overlap prevention only, not proof of correctness; correctness still comes from identity, lease, port, and ownership evidence.

## Recommended implementation order

1. Add the small native-fallback retry inside TCP observation collection, preserving the primary error in diagnostics. This is a resilience improvement; fail-closed behavior is already correct.
2. Wrap `vibe_bat_watchdog --fix` helper launch in the fail-soft result shape tested here. Do not retry 401/403/429-class failures; record and hold.
3. Route every automatic server restart through `precheck_server_restart` plus the canonical runtime owner. Do not grant `DevinDispatchWatch`, `Demo1-StaleProcReaper`, or `GrokBot-ZombieWatch-Watchdog` independent server restart authority.
4. Keep foreign/unproven/mixed-owner listeners in quarantine. Automatic recovery may redact/record evidence, notify the coordinator, and choose an alternate leased free port, but must not signal the occupant.
5. When the active lease system is involved, carry forward the stricter generation/PID binding gaps already documented by D06; this run did not modify or independently re-test `scripts/agent_port_lease.py` because it is leased read-only context.

## Acceptance mapping

- **Simulated port-conflict & partial-MCP failure harness:** PASS - `var/synergy-amp-poc/d12-port-watchdog-resilience/verify_resilience.py:469-488`; run command `python -B var\synergy-amp-poc\d12-port-watchdog-resilience\verify_resilience.py` -> exit 0; evidence `evidence.json:17-23`, `:37`, `:50-302`.
- **Report:** PASS - this file, `docs/ops/synergy-amp-20261206/workers/d12-port-watchdog-resilience.md`.
