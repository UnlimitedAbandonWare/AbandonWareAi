---
name: codex-defect-handoff
description: 'Convert reproduced virtual-chat failures into 15-field redacted Codex defect handoff packs and optional Orchestra signals.'
---

# Codex Defect Handoff

Start with a reproduced failure from [virtual-chat-user](../virtual-chat-user/SKILL.md). Reuse its bundle and any existing handoff. Match the scenario, build, session and turn to the visible answer, SSE terminal event and saved state. Skip successful turns. For missing evidence follow [rag-evidence-tracer](../rag-evidence-tracer/SKILL.md) to the first broken boundary. For Stop or EOF use [chat-session-recovery](../chat-session-recovery/SKILL.md) on the original ID without resending or repeating ACK. Stop the affected lane on 401/403/429.

## Workflow

```powershell
# Generate once. Add --register-signal only for an authorized registration.
python -B scripts/virtual_chat_cli.py handoff --bundle var/virtual-chat-runs/<runId>/<scenarioId>.json
```

Give one Java/JS owner the RED, first failed boundary and affected [regression](../conversation-regression/SKILL.md). Preserve the original bundle’s `visitorDefault` and `selectedModel` separately from wire `requestedModel` and observed model/provider. `repro --bundle <path>` can force a model and lose visitor mode. Its `FIXED` alone cannot accept a visitor defect.

For an authorized isolated loopback candidate with a verified build, use a fresh browser context and a candidate-specific run ID. Keep the three-send cap with `--public` on the loopback URL. For a permitted resume use `resume` with the same candidate ID and flags. Never reset a budget or transfer a public run to another target.

```powershell
python -B scripts/virtual_chat_cli.py run --base <loopback-url> --public --run-id <candidate-run-id> --driver browser --visitor-default --scenarios <scenarioId>
```

Compare the affected answer, evidence and persistence. Missing mode or candidate identity leaves acceptance open.

## Required Invariants

- Never state an unconfirmed hypothesis as verified root cause (`confirmedRootCause: false`).
- Check `conflictRisk` (`agent_scope_lease.py` + `central_exec_coordinator.py`) before Codex acquires a write lease on suspected Java/JS files.
- Never include tokens, cookies, API keys, or real user PII in handoff artifacts.
