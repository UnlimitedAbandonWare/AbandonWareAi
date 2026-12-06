---
name: demo1-symmetric-vision
description: 'SSOT symmetric visibility, 80-candidate global admission control, dynamic alternate routing, and anti-pollution handoff protocol shared across Codex Desktop and Antigravity Desktop commanders.'
---

# Symmetric Multi-Commander Orchestration & Routing (`demo-1`)

Unifies multi-commander situational awareness across **Codex Desktop (`codex-01`, `codex-02`, `codex-03`)** and **Antigravity Desktop (`agy-01` Infra/Env, `agy-02` Source/Command, `agy-03` Verify/Harmony; expandable to `agy-04` Trace/Knowledge, `agy-05` Runtime/Canary under 5-session operation)** without creating competing admission authorities, double-counting parent/subagent units, or propagating polluted context.

## 1. Consolidated Scope & External Skill Mapping

- **External skill disposition**: `route-coding-agents` and `adapt-web-prompt-effort` do not exist in the local workspace or installed plugin catalog; their routing and effort-scaling rules are consolidated directly into this skill (`demo1-symmetric-vision`), `scripts/subagent_router.py`, and `scripts/demo1_vibe_skill_router.py`.
- **Superseded overlapping local guidance**: Personal skills `continuous-devin-supervision`, `codex-local-session-ops`, `devin-research-delegation`, `status-refresh` (Codex) and `agy-auto-devin`, `agy-devin-runner`, `demo1-session-patrol`, `demo1-devin-dispatch-executor`, `demo1-memhub-ram-channel` (Antigravity) MUST read state and enforce admission through this single protocol rather than maintaining local caps or ad-hoc statuses.

## 2. Candidate Pool (6 × 20 = 120) vs. Live Execution Caps (Devin 20 · SOL 5 · Ultra 28)

- Each commander (`agy-01..03`, `codex-01..03`) owns up to **20 open Devin assignment candidates** (`120` total global candidate pool across all 6 commanders).
- **Strictly decoupled from live execution**: `120` candidates are queued assignments, NEVER concurrent spawns. Global live Devin execution is capped at **20** (`passive_capacity.py::read_unified_devin_capacity()`, `devin_dispatch.ps1`), SOL 6.2 target is **5** sessions (`#1..#5`), and Antigravity Ultra enforces a **28-unit non-double-counted pool** (`ultraPool` in `commander_state.py`: `3` active `agy-*` commanders + `5` SOL + `20` Devin = `28`, never double-charging parent + child subagent, and blocking cross-commander duplicate `taskKey` dispatch).
- **Recursive subagent fence**: Child subagents spawned inside a task (`devin_sub.py` `DEVIN_SUB_DEPTH <= 2` when explicitly permitted) charge the **same `rootCommander`** candidate slot and obey the same global admission cap.

## 3. Symmetric 11-Field Fact Contract & Anti-Pollution

Inspect peer state symmetrically via `python -B scripts/shared_vision_hub.py commander protocol-status`:
1. Current goal & assigned task ID (`goal`, `taskId`)
2. Task ID, live session ID (`instance`, `sessionId`), and subagent IDs (`subagentIds`)
3. Owned/editing source paths, `ownershipEpoch`, `baseCommit`, `worktreeId`, `leaseRef`
4. Running & queued candidate counts (`perRoot` vs `activeExecutions`)
5. Predecessor & successor DAG dependencies (`dependsOn`, `blocks`) with cycle rejection
6. Requested / selected / observed model & provider (`allowModelSwitch=False` enforces pinned models)
7. Provable provider execution limits (never fabricated)
8. Rate-limit & retry eligibility (`THROTTLED`, `retryAtUtc`, zero retry on `401/403/429`)
9. Pending handoffs & matching `ACK` receipts
10. Independent verification (`VERIFIED` by `verifier != owner` -> `ACCEPTED`) & `openIssues`
11. Last updated timestamp (`updatedAtUtc`)

Use the [UAW Desktop command map](../../../UAW.txt) to choose an intervention. For a recent SOL session, require session-bound live process evidence before recording execution. Reconcile a Devin late-publication hold by its original registration ID before assigning an independent verifier or another executor. Keep a returned result and its independent acceptance as separate evidence.

- **Facts only, never blind trust**: Peer conclusions carry `peerConclusionAdvisoryOnly: true`. On disagreement or context pollution, isolate via `scripts/orch/dyn/continuity_handoff.py::isolate_polluted_attempt(...)` (preserving `taskId`, acceptance contract, `deps`, and verified file SHA-256 hashes only), verify directly against live source/tests, or assign SOL 6.2 Session #2 (`sol-verifier`).

## 4. Storage, 13 Signals, Worktrees & Alternate Routing

- **Authoritative state**: `var/shared-vision/commanders/protocol.sqlite3` using **SQLite rollback journal (`journal_mode=DELETE`, `synchronous=EXTRA`, short `BEGIN IMMEDIATE`)** — explicitly avoiding WAL on Python `3.11.15` / SQLite `3.50.4` (prior to the SQLite `3.51.3`/`3.50.7` concurrent multi-connection WAL-reset fix). Optional non-blocking Win32 Named Pipe (`\\.\pipe\awx-orchestra-<repo>-<slot>`) sends `{revision, seq}` hints only; `D:\auto\abandonware-agent-coordination\*.txt`/`.md` are revision-fenced **derived human views only**.
- **13 Canonical Signals**: `REQUEST`, `RESERVED`, `ACK`, `RUNNING`, `HEARTBEAT`, `THROTTLED`, `UNKNOWN`, `HANDOFF`, `COMPLETED`, `VERIFIED`, `ACCEPTED`, `FAILED`, `CANCELLED`. Local timeout / pipe disconnect transitions to `UNKNOWN` (never relaunched until remote termination is confirmed).
- **Dynamic Alternate Routing** (`scripts/subagent_router.py`): When Devin is throttled/unconfirmed/exhausted, route safely by task fit to SOL 6.2 (`gpt-6.2-sol`), JetBrains Junie CLI (`junie-lite` free, `JUNIE_API_KEY` stripped), Grok CLI (`grok-4.7`), or Rule Breaker / local Ollama analyzers. Antigravity CLI (`Start-Agy-CLI.bat`) remains **operator-manual handoff only**. Never rotate credentials/accounts or auto-fallback to paid APIs (`*-lightning`, `--cloud`).
- **Workspace Isolation**: Isolate concurrent file edits in `D:\auto\공사\worktrees` (`scripts/agent_worktree.py --pool gongsa`) while preserving dirty changes/staging and enforcing `agent_scope_lease.py` + `commander_ownership_guard.py`.
