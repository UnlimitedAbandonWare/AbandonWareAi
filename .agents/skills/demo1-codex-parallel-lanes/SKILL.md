---
name: demo1-codex-parallel-lanes
description: "Use when several Codex/Devin chats intentionally run at once on this checkout · 병렬 레인"
# Use when several Codex/Devin chats intentionally run at once on this checkout.
---

# Codex Parallel Lanes — 병렬 세션 운영 키트

Several chats on one shared tree are safe only when write scopes are
partitioned and shared resources are metered. This kit composes the existing
journal / scope-lease / coop-verify / checkpoint machinery — it is **not** a
new lock system and never a resident daemon.

## When

- The user pastes one directive into 2+ Codex chats, or asks for
  레인 분할 / 병렬 세션 / 인계 운영.
- Before the first edit when another chat may hold the same goal
  (`DUPLICATE_GOAL_LIVE` protection).

## Steps

1. Plan once: `python -B scripts/codex_lane_plan.py --brief <지시서>`
   (or `--wp "name=path1,path2"` repeated) →
   `data/agent-handoff/parallel-lanes/<planId>/` gets `plan.json`,
   `lane-<id>.txt`, `PLAN_KO.md`. Same-file WPs merge into one lane;
   unresolvable overlap answers `SERIAL_REQUIRED` (exit 5).
2. One chat per lane; paste `lane-<id>.txt` on top of that chat's directive.
3. Each chat's first action —
   `python -B scripts/codex_parallel_preflight.py --root . --goal-key <key>
   --lane <planId>/<laneId> --scope <paths> --agent <name> --json`:
   `CLEAR→OWNER` proceed · `DUPLICATE_GOAL_LIVE→VERIFIER` product-read-only ·
   `DUPLICATE_GOAL_QUIET|HANDOFF→TAKEOVER` baseline = peer checkpoint
   postimages · `FOREIGN_CLAIM_OVERLAP→WAIT` (`freeScope` only).
4. Then the existing gates: `agent_scope_lease.py claim` →
   `coop_verify.py writer-begin` → `codex_lane_quota.py acquire` for
   chat-smoke / gradle / ollama-gpu-load.
   For demo-1 restart there is no restart quota or restart mutex (user
   2026-10-22; `docs/agents-rules/DEMO1-RULE-SUPERSEDE-LEDGER.md`, restart
   supersession). This does not widen an explicit service-free task: respect
   that scope, stop only this root's proven PIDs, separate start and health
   commands, and retain required verification. GPU/Gradle limits still apply.
5. Handoff/close through `work_journal.py handoff` (`handoff.json` schema:
   `scripts/fixtures/parallel_lanes/handoff-packet-example.json`).
6. INTEGRATOR lane last:
   `python -B scripts/codex_lane_integrate.py check --plan <planId> --json` →
   `READY_FOR_INTEGRATION_TEST` prints the combined test command;
   `BLOCKED(reasons)` lists open journals / postimage drift / violations.

## Board (read-only)

`python -B scripts/codex_lane_board.py --plan <planId> --json` — per-lane
role, chat, last activity, claimed files, usage and journal status. Treat legacy
restart usage as informational, not a quota. From existing journal/runner evidence
record actual start, last activity, current phase, last/terminal exit and next
action; absent values stay UNKNOWN. Elapsed wall time is not internal thinking time.
Select the existing explicit latest revision/same-scope installation lineage,
never mtime or directory order alone; conflicts stay UNKNOWN and old FAIL survives.

## Forbidden

- Editing outside `write=` scope (violations surface as `LANE_VIOLATION`;
  `docs/PROJECT_STATUS.md` is INTEGRATOR-reserved).
- VERIFIER writes outside own assigned evidence and synthetic fixture paths:
  product files, other candidates, peer evidence and shared status stay read-only.
  Candidate/verifier lanes use `work_journal.py close ... --no-status-doc`;
  INTEGRATOR alone owns shared status. Reviewer and reviewed-file writer differ.
- Quota overuse (chat-smoke plan total default 2, GPU mutex, gradle ≤2 with unique
  buildHostId); demo-1 restarts have no quota or restart mutex.
- Reclaiming live foreign claims/leases — stale candidates are dry-run only;
  real reclaim stays with `agent_scope_lease.py reclaim`.
- Sending chat-to-chat messages without user approval; handoff evidence is
  `handoff.json`, not the message.

## Evidence / docs

- Incident reconstruction + anonymized fixtures:
  `docs/agent-tooling/parallel-session-incident-20261002.md`,
  `scripts/fixtures/parallel_lanes/`.
- Investigation (shared-tree vs worktree): `docs/agent-tooling/codex-parallel-sessions.md`.
- Korean quickstart: `docs/agent-tooling/codex-parallel-quickstart-ko.md`.
- Tests: `scripts/test_codex_parallel_preflight.py`, `test_codex_lane_plan.py`,
  `test_codex_lane_quota.py`, `test_codex_lane_integrate.py`
  (golden scenarios 1–12).

## 병합 노트 (2026-10-11)

`demo1-parallel-devin-no-collision`은 이 스킬로 redirect 병합 — Devin 세션 간 분담은 소유 표(ownership.json) 우선, 서브 조수는 `var\<task>\` 새 파일만 쓴다.

다음: agent-scope-lease, demo1-lease-conflict-autoflow
