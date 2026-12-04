---
name: chat-session-recovery
description: 'Checkpoint interrupted virtual-chat runs, skip completed cases, re-run only failures, handle 401/403/429 stops, and verify session isolation.'
---

# Chat Session Recovery & Interruption Handling

Use when a virtual conversation suite is interrupted by rate limits, local timeouts, server restarts, browser drops, or parallel agent contention.

## Recovery Rules

1. Never retry HTTP `401`, `403`, or `429` (`PROVIDER_LIMIT_NO_RETRY` halts the run cleanly in `checkpoint.json`).
2. Distinguish `PROVIDER_LIMIT_NO_RETRY` vs `LOCAL_TIMEOUT` vs `TRANSPORT_DROP` vs `CLEAN_COMPLETE`.
3. Resume without re-running already passed scenarios, or re-run failed cases only:
```powershell
python -B scripts/virtual_chat_cli.py resume --run-id <runId> --base http://127.0.0.1:18180 --driver browser
python -B scripts/virtual_chat_cli.py resume --run-id <runId> --only-failed --base http://127.0.0.1:18180
```
4. Preserve all unrelated active leases (`agent_scope_lease.py who`) and dirty working-tree files; never restart production `18180` or `caddy.exe` during test preparation.
