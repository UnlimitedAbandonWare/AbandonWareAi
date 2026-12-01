---
name: agy-workflow-runner
description: Use when replacing Antigravity run_workflow, native_swarm, or schedule automation in Grok — orchestrate explicit Python/PowerShell steps, grok -p headless sessions, ACP stdio, task subagents, agy_fleet DAGs, and Windows Task Scheduler with file-backed state.
---

# Grok workflow runner alternative

Grok CLI can replace the orchestration, scripting, MCP, subagent, and headless
portions of Antigravity workflows, but it does not provide Antigravity's
in-conversation Python workflow artifact host, native swarm board, worker
fork/workspace control plane, automation dashboard, or MCP Apps UI runtime.
Port workflows into explicit external orchestrators and file-backed artifacts.

## Choose the replacement lane

| Antigravity feature | Grok replacement | Do not use for |
|---|---|---|
| read/research `invoke_subagent` | narrow `.grok/agents/*.md` profile + Grok task subagent; parent collects outputs | overlapping implementation edits |
| `native_swarm` implementation fleet | file-disjoint Devin/`agy_fleet` DAG manifest, pulse/rebalance/evidence/finalize | hidden shared-board semantics |
| `run_workflow` dynamic orchestration | Python/PowerShell orchestrator invoking `grok -p`, repo CLIs, MCP tools | in-chat ad hoc retries |
| schedule/automation | Windows Task Scheduler/schtasks or existing repo watchdog calling bounded `grok -p` | natural-language cadence negotiation in unattended runs |
| artifacts/generative UI | standalone HTML/MD/JSON/PNG/PDF files + browser verification gates | assuming a terminal artifact pane exists |
| rich operator UI | separate local web/desktop host using ACP stdio | expecting Grok TUI to render `ui://` MCP apps |

## Headless Grok step pattern

Use one bounded prompt per step, a stable session id, and machine-readable output:

```powershell
grok -p "<bounded self-contained prompt>" --cwd C:\AbandonWare\demo-1\demo-1\src --output-format json -s <stable-session-id>
```

Rules:

- Prompts must carry goal, allowed paths, exact validation command, output
  contract, and stop conditions. Unattended jobs emit structured `NEEDS_INPUT`
  or `BLOCKED`; they never call `ask_question` or wait on stdin.
- The outer Python/PowerShell orchestrator owns dependency order, timeouts,
  cancellation, retry policy, and artifact validation. Grok is a step executor,
  not the workflow database.
- No retry on 401/403/429. Record the boundary and stop that branch.
- Keep raw secrets out of prompts, logs, environment dumps, and artifacts.

## Implementation fleet pattern

For edit-producing multi-worker work, do not create ad hoc parallel chats.
Use the managed fleet lane:

```text
agy_fleet_validate(plan_path=<plan>, auto_route=true)
agy_fleet_launch(plan_path=<plan>, manifest_path=<manifest>)
agy_fleet_pulse(manifest_path=<manifest>)
agy_fleet_rebalance(manifest_path=<manifest>, apply=false)
agy_fleet_evidence_batch(run_ids=[...])
agy_fleet_finalize(manifest_path=<manifest>)
```

CLI backbone when MCP is unavailable:

```powershell
python -B scripts/devin_fleet_orchestrate.py validate --plan plan.json --auto-route
python -B scripts/devin_fleet_orchestrate.py launch --plan plan.json --auto-route
python -B scripts/devin_fleet_orchestrate.py status --manifest <manifest> --watch
python -B scripts/devin_fleet_orchestrate.py finalize --manifest <manifest> --rollup
```

A pinned DAG uses `devin-fleet-progress/v1` (`<name>.plan.json` +
`<name>.fleet-progress.json`) and `advance` for continuation. Workers return
machine-readable result packets; the parent remains judge. There is no hidden
swarm board.

## Scheduled automation pattern

Use Windows Task Scheduler or an existing repo watchdog as the wall-clock
trigger. Each trigger invokes one bounded command, writes a redacted receipt,
and exits:

```text
trigger: schtasks/Task Scheduler or repo watchdog
action:  powershell -NoProfile -ExecutionPolicy Bypass -File <runner.ps1>
runner:  grok -p "<bounded prompt>" --cwd <repo> --output-format json -s <stable-id>
state:   data/agent-handoff/<lane>/runs/<timestamp>.json (+ bounded log)
policy:  timeout, no auth/quota retry, no secret output, no overlapping write scopes
```

Use Grok hooks only for event-driven validation/logging inside an active Grok
session; hooks are not a cron service.

## ACP stdio pattern

Use ACP only when a custom host needs streaming thoughts/tool calls/plans or a
rich operator console. The host owns the UI and process lifecycle; Grok remains
the agent runtime. Do not expect inline Antigravity artifact panes or MCP Apps
`ui://` rendering. For ordinary automation, JSON files plus browser verification
are simpler and more durable.

## Artifact pattern

Workflow outputs should be files with stable paths:

- `plan.json` / `manifest.json` / `result.json` for machine state
- `REPORT.md` or bounded digest for humans
- PNG + `results.json` for visual/browser evidence
- JSONL event log for append-only step history

Every step records command, exit code, artifact path, and whether its output is
final evidence or merely an intermediate. Missing evidence is `NOT_RUN` or
`확인 필요`, never PASS.
