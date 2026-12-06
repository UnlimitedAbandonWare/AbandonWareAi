---
name: demo1-swe21-sol-orchestrator
description: Coordinate a managed Devin and SOL fleet, or resume a demo-1 development task between Antigravity and Codex using a manual Orchestra handoff.
---

# SWE-2.1 and Sol fleet recovery

Open `docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md` from the demo-1 project root for fleet allocation and recovery. Pin the outcome checks and reconcile exact run IDs before allocating work. Choose an available agent for each task based on scope, difficulty, prior evidence, and the cost of transferring context. For independent acceptance, assign a reviewer who did not implement the change.

Use one plan and manifest, and check host headroom before allocating independent work (`python -B scripts/agent_obs_cli.py admission` or MCP `agy_fleet_pulse(manifest_path="eye:summary")` — shared singleflight `(host, PID, FILETIME)` snapshot with hysteresis anti-thrashing and `eye:delta:<seq>` incremental diffs). Record queued, started, returned (`RETURNED`), verifying (`VERIFYING`), and accepted (`COMPLETED`) separately, and preserve explicit `gpt-6.2-sol` / `gpt-6.1-sol` model designations without silent mutation. Reconcile the original run ID, delivery evidence, and ownership before transferring work. When using another agent for delayed work, link the evidence to the original ID and preserve its observed native status. Resume from the last source-bound checkpoint after a stall.

Choose effort independently for each SOL assignment. Keep Medium for ordinary work, use Low for bounded routine checks, and use High for complex cause analysis, cross-module edits, or critical verification. Use Ultra for a documented hard blocker or material evidence conflict. Apply a change at the next turn or a verified handoff boundary. The native role files provide Medium defaults. The SOL CLI bridge's architect and verifier roles use the existing effort selector when `--effort` is omitted. Use the scoped review focus for routing and pass supporting evidence in the worker packet. Record selection, launch configuration, and native observation separately. Send implementation and focused tests back to eligible Devin workers after the difficult decision is verified. Keep one independent acceptance owner and batch result collection by the original run IDs.

Use the [promotion and provider isolation rules](../../../docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md#december-2026-promotion-and-command-ownership) for the temporary Antigravity lead, the managed SOL fallback options, and the evidence required to release a Devin assignment. Reuse the same manifest on the Codex supervisor. Read the current provider and host admission before expanding either lane.

## Resume from GPT Pro or Codex Git memory

Use the [Git memory procedure](../../../docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md#git-memory-between-gpt-pro-and-codex-desktop) when an instruction or checkpoint includes a repository, source branch, task ID, publication SHA and Orchestra signal ID. Run the pinned restore and retain its reference in the existing task journal. At a session restart, context compaction or worker transfer, restore that same reference and compare the current source scope before reusing an earlier check. Give a worker one verified evidence reference and one missing check for its scope. Keep the same work and run IDs in the local manifest and use the scoped lease before any edit.

## Resume development in the other client

Read [the manual handoff procedure](../../../docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md#manual-development-handoff) for the existing journal and signal commands. Use `orchestra_paste.py --continuation` for a development signal between `agy` and `codex`. The user opens the brief in the other client. From the brief or render receipt, take `signalStore` and validate the immediate parent there before registering a return for the same task. Recheck current HEAD, scope hashes, lease and prior test evidence. Carry the last valid evidence references and the next runnable check to the receiving session. Refresh the affected scopes when their inputs or membership change.

Honor the user's chosen native Orchestrator and use its own coordination features when useful. Read [adaptive routing and measurement](../../../docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md#adaptive-routing-and-measurement) when selecting a route or comparing outcomes. For an application patch or Spring verification, use the existing scoped patch preflight and `demo1-chat-deploy-verify` when the affected surface calls for them.

For an explicit native controller assignment use the [native controller roles](../../../docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md#native-controller-and-direct-work). Keep direct work and deterministic checks in the assigned official session where scope and evidence allow, and hand independent tasks to the existing queue. A desired model is a request. Bind the actual model and mode to the receiving turn and check a separate reviewer receipt. Use the [matched native comparison](../../../docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md#matched-native-comparison) before using observed speed, demand or rework to change preferences.

For a native controller model change after a usage limit, follow the same [adaptive routing and measurement](../../../docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md#adaptive-routing-and-measurement) handoff with the original task and run IDs. For long Desktop work, use the [existing continuation path](../../../docs/agents-rules/DEMO1-CODEX-LONG-LOOP.md#실행-경로-선택) appropriate to the client and the current owner.

## Scheduled self-correction

If a Desktop tick reports a READY or CLAIMED case, use the [self-correction procedure](../../../scripts/selfimprove/README.md#desktop-self-correction). Reconcile the exact case and fleet IDs before choosing a worker. For a new case, reproduce the first failing boundary and start with one eligible worker. In a managed Devin plan set `requireNativeDevin: true` and verify the actual native model before using the result as Devin evidence. A healthy tick needs no delegation. Keep product candidates isolated, and attach a distinct reviewer's current source-bound acceptance to the existing journal before closing the case.
