---
name: codex-defect-handoff
description: 'Convert reproduced virtual-chat failures into 15-field redacted Codex defect handoff packs and optional Orchestra signals.'
---

# Codex Defect Handoff

Use after `virtual_chat_cli.py run` or `repro` captures a failure bundle (`var/virtual-chat-runs/<runId>/<scenarioId>.json`) to hand off actionable diagnostics to Codex Desktop without exposing secrets or raw PII.

## Workflow

```powershell
# 1. Generate 15-field JSON + Markdown handoff pack (checks active scope lease collisions automatically)
python -B scripts/virtual_chat_cli.py handoff --bundle var/virtual-chat-runs/<runId>/<scenarioId>.json

# 2. Optionally register an Orchestra signal for Codex Desktop intake
python -B scripts/virtual_chat_cli.py handoff --bundle var/virtual-chat-runs/<runId>/<scenarioId>.json --register-signal

# 3. Reproduce before/after Codex patch under identical parameters
python -B scripts/virtual_chat_cli.py repro --bundle var/virtual-chat-handoffs/handoff_<defectId>.json --base http://127.0.0.1:18180
```

## Required Invariants

- Never state an unconfirmed hypothesis as verified root cause (`confirmedRootCause: false`).
- Check `conflictRisk` (`agent_scope_lease.py` + `central_exec_coordinator.py`) before Codex acquires a write lease on suspected Java/JS files.
- Never include tokens, cookies, API keys, or real user PII in handoff artifacts.
