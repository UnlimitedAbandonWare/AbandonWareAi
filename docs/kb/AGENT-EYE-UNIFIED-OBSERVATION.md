# Unified Agent Observation & Command System (`Agent Eye`)

> Updated: 2026-12-03 KST · Schema: `awx.agent-eye.v1` / `awx.agent-eye.delta.v1` / `awx.agent-eye.admission.v1` / `awx.agent-eye.server-guard.v1`

## 1. Architecture Overview ("에이전트 공통의 눈")

`scripts/orch/eye/` extends existing demo-1 infrastructure (`proc-toolkit/pex`, `central_exec_coordinator.py`, `devin_fleet_progress.py`, `agy_fleet_mcp.py`, `safe_service_port_ctl.py`) into a shared, singleflight, wire-bounded observation and command layer:

```
OS Win32/psutil + TCP Table + Coordinator + Fleet Manifests + Provider Capacity
        │  (Double-Checked Singleflight Lock: thread lock + Win32 byte-0 lock)
        ▼
var/agent-eye/latest_snapshot.json  +  var/agent-eye/history/seq_NNNNNN.json
        │  (TTL=5000ms, ageMs/stale/degraded metadata, stateHash)
        ├──► Selective Views (<2.4KB): summary | admission | agent | task | port | delta | server-guard
        ├──► 13 Canonical States: RUNNING | IDLE | QUEUED | WAITING | BLOCKED | RATE_LIMITED |
        │                         UNRESPONSIVE | DELIVERY_UNKNOWN | RETURNED | VERIFYING |
        │                         COMPLETED | FAILED | UNKNOWN
        └──► Rolling-Window Hysteresis Governor & Read-Only/Mutating Server Guard
```

## 2. Module Ownership Map

| Module | Responsibility |
| --- | --- |
| `scripts/orch/eye/schema.py` | 13 canonical states, `pex`-backed command-line/token redaction, normalized `stateHash`, UTF-8 wire budget trimmer |
| `scripts/orch/eye/win32_identity.py` | `(hostHash, PID, FILETIME 100ns startTicks)` identity, `WaitForSingleObject(0)` zombie-handle rejection, `ERROR_ACCESS_DENIED (5)` live-process protection, recycled-PPID edge validation |
| `scripts/orch/eye/win32_native_collect.py` | Pure-stdlib Win32 `ctypes` collector (`CreateToolhelp32Snapshot`, `NtQueryInformationProcess`, `GlobalMemoryStatusEx`, `GetSystemTimes`, `GetExtendedTcpTable`) for stdlib-only `uv` Python |
| `scripts/orch/eye/tree_collapser.py` | Collapses multi-EXE process trees (`Antigravity.exe`, `ChatGPT.exe`, `Grok Bot.exe`, `codex.exe`, `devin.exe`, `java.exe`) into logical runtimes while keeping spawned `codex exec` / `devin` workers distinct; attributes agent vs OS background CPU/RAM |
| `scripts/orch/eye/port_server_guard.py` | Maps listening/established TCP ports (`443`, `18180`, `18190`, `19950`, `25000-25999`) to verified `(PID, startTicks)` owners; enforces `precheck_server_restart` (`caddy.exe` & foreign Java blocked, peer workload deferred) and `verify_post_restart` (old PID exit, new owned PID bind, HTTP health, JAR SHA-256 freshness) |
| `scripts/orch/eye/state_classifier.py` | Links OS trees with `central_exec_coordinator`, `.fleet-progress.json`, `devin-sub`, and `agy-codex` sessions; protects low-CPU silent remote compute; enforces `RETURNED -> VERIFYING -> COMPLETED/FAILED` separation |
| `scripts/orch/eye/hysteresis_governor.py` | 12-sample rolling-window hysteresis (`ENTER_STREAK=3`, `EXIT_STREAK=2`, deadband anti-chatter, `PAUSED_LOCAL` P0/VERIFYING slot reservation with `generalWorkerSlots=0`, gradual `+2` recovery ramp, `gpt-6.2-sol`/`gpt-6.1-sol` exact model preservation) |
| `scripts/orch/eye/snapshot_bus.py` | Singleflight shared store, fail-soft stale fallback, ring-buffer GC (`keep=16`), deterministic `compute_delta`, and `query_eye` |
| `scripts/agent_obs_cli.py` | Standalone `-B` CLI (`summary`, `admission`, `agent`, `task`, `port`, `delta`, `server-guard`, `verify-restart`) |

## 3. MCP & CLI Query Usage

A recent SOL artifact directory with a matching live Codex output path projects `RUNNING`. Collectors hash the output path before trimming the command line. With no matching process, a nonempty result projects `RETURNED`, and an unconfirmed result remains `DELIVERY_UNKNOWN`. Independent verification supplies acceptance for returned work.

For a Devin run awaiting late result publication, the rebalancer retains the original registration ID and returns `RECONCILE_DELIVERY`. Legacy completion holds the claim until the result is published and treats duplicate status rows for one ID as unobserved. Read that exact status again when a new result receipt appears. Use the [Desktop command map](../../UAW.txt) for the intervention and handoff sequence.

- **MCP (`agy_fleet`, 10-tool invariant preserved)**:
  - `agy_turn_cockpit(focus="eye:summary")`
  - `agy_turn_cockpit(focus="eye:server-guard:18180")`
  - `agy_fleet_pulse(manifest_path="eye:admission", compact=True)`
  - `agy_fleet_pulse(manifest_path="eye:delta:1", compact=True)`
  - `agy_fleet_pulse(manifest_path="eye:task:d04", compact=True)`
- **CLI**:
  - `python -B scripts/agent_obs_cli.py summary --compact`
  - `python -B scripts/agent_obs_cli.py delta --since-seq 1 --compact`
  - `python -B scripts/agent_obs_cli.py server-guard --port 18180 --role coordinator`
  - `python -B scripts/agent_obs_cli.py verify-restart --port 18180 --prior-pid <PID> --prior-ticks <TICKS> --expected-jar-sha256 <SHA256>`
