---
name: demo1-shared-vision-orchestrator
description: 'Use when coordinating multi-agent demo-1 edits, conflict prevention, compaction handoffs, or RAG server restarts via SharedVisionHub, arbiter, and T1-T7 triggers.'
---

# Shared Vision Orchestrator (`demo-1`)

Coordinate parallel agents across an 8-dimension shared vision store (`var/shared-vision/`) without creating a second lock authority. Existing coordinator/lease stores (`var/central-coord/state.json`, `__patch_drop__/source-edit-locks`, `data/agent-handoff/coop-verify`, `var/agent-port-lease`, `data/agent-intents`) stay authoritative.

Operational guide SSOT: [DEMO1-SHARED-VISION-ORCHESTRATION.md](../../../docs/agents-rules/DEMO1-SHARED-VISION-ORCHESTRATION.md).

## 1. Before Starting Work
1. Refresh and read the compact digest (`<= 900` UTF-8 bytes):
   ```powershell
   python -B scripts/shared_vision_hub.py snapshot --json
   python -B scripts/shared_vision_hub.py digest --for carbon --max-bytes 900 --json
   ```
2. Register your 8 dimensions (`task/role`, `paths/symbols/domains`, `plannedChanges/dependsOn`, `pid/hostHash`, `build/test/restart` flags, `failure/help`, `verificationReceipt`, `baseCommit/preimages`):
   ```powershell
   python -B scripts/shared_vision_hub.py register --agent <agent> --task-id <task> --goal "<goal>" --path <file> --symbol "<file::symbol>" --base-commit <head> --json
   ```
3. Run pre-edit conflict arbitration before acquiring an edit lease:
   ```powershell
   python -B scripts/shared_vision_arbiter.py decide --store var/shared-vision/snapshot.json --agent <agent> --task-id <task> --goal "<goal>" --path <file> --symbol "<file::symbol>" --base-commit <head> --json
   ```
   - `PARALLEL_OK` / `COORDINATE_NOTIFY`: proceed to acquire existing coordinator lease (`central_exec_coordinator.py claim-edit`) and keep disjoint edits parallel.
   - `CONDITIONAL_WAIT` / `REASSIGN_OR_COLLABORATE` (with file/symbol/config/import overlap) / `BLOCK_DUPLICATE` / `BLOCK_STALE_BASE`: defer, reuse existing work, or coordinate with owner. Cross-domain notices without concrete overlap attach as advisory context rather than hard-blocking parallel work.

### demo1-agent-change-plane
For a parallel ChangeIntent, match task ID, owner, paths and existing receipts in `scripts/agent_change_plane.py` first. Registration, status refresh and planning can write state. Never auto-register a read-only request. Reuse an existing intent, request release once on a collision and verify release, lease and preimages before editing. An intent grants no write authority.

## 2. Conditional Triggers (`T1`–`T7`) & Inbox
Evaluate cooperative triggers and drain redacted `awx.shared-vision.event.v1` notifications:
```powershell
python -B scripts/shared_vision_triggers.py evaluate --json
python -B scripts/shared_vision_triggers.py drain-inbox --agent <agent> --json
```
Never paste raw secrets, `.env` values, or full session logs into events or digests.

## 3. Compaction & Pre-Integration Continuity
Save bounded checkpoints (`resumeHash`, `taskBinding`, verified checks) before context compaction or handoff, and verify `baseCommit` + preimages before integration:
```powershell
python -B scripts/shared_vision_hub.py checkpoint --agent <agent> --task-id <task> --status in_progress --note "<next-action>" --json
python -B scripts/shared_vision_hub.py resume-packet --task-id <task> --json
python -B scripts/shared_vision_arbiter.py pre-integrate-check --task-id <task> --base-commit <head> --json
```

## 4. Coordinated RAG Server Control (`18180`)
Verify running build vs live source digests (`CONCURRENT_MUTATION_COLLISION`, `STALE_BUILD_DRIFT`, `RUNTIME_UNHEALTHY_SOURCE_DEFECT`, `HEALTHY_SOURCE_MATCHED`) and queue/coalesce restarts without disrupting unrelated live edits or `caddy.exe`:
```powershell
python -B scripts/rag_server_coord.py verify-source-match --json
python -B scripts/rag_server_coord.py preflight-stop --json
python -B scripts/rag_server_coord.py request-restart --json
```

## 5. Symmetric Commander Protocol (Codex 3 + Antigravity 3–5, Decoupled Candidate Pool)
Consolidates multi-commander visibility and global admission across `codex-01..03` and `agy-01..05` ([demo1-symmetric-vision](../demo1-symmetric-vision/SKILL.md), [DEMO1-DESKTOP-COORDINATION.md](../../../docs/agents-rules/DEMO1-DESKTOP-COORDINATION.md)):
```powershell
python -B scripts/shared_vision_hub.py commander protocol-status
python -B scripts/agent_obs_cli.py summary --cap-bytes 1360
```
- Authoritative protocol state lives in `var/shared-vision/commanders/protocol.sqlite3` (`journal_mode=DELETE`, `BEGIN IMMEDIATE`, 13 canonical signals); `D:\auto\abandonware-agent-coordination\` holds derived TXT/MD views only.
- Per-commander candidate queues (`<= 20` open candidates per commander; `120` across the 6-slot baseline, up to `160` when `agy-04..05` are active) stay strictly separated from the single global live Devin execution ceiling (`<= 20`, provider ramp `<= 16`, `passive_capacity.py`), never block peer verification, and enforce `UNKNOWN` reconciliation before relaunch.
