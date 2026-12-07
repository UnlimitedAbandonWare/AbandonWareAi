# DEVIN_ALGORITHM_TOOLS_GUIDE

Use the existing local [tool finder](MULTI_AGENT_TOOLS_INDEX.md) to choose a bounded check for a managed Devin task. The live catalog owns the commands and agent-specific arguments.

```powershell
python -B scripts/agent_tool_find.py --list --for devin
python -B scripts/agent_tool_find.py "vector checkpoint receipt" --for devin
python -B scripts/agent_tool_find.py "router consistency" --for devin
```

| Check | Evidence to preserve |
|---|---|
| `vector-checkpoint` | Checkpoint, source scope and durable receipt identity. Advance only after the verifier confirms the receipt. |
| `router-consistency` | The requested path, directly observed routing decision, mismatches and the focused check that reproduced them. |
| `common-verifier` | Runnable command, exit status, failed assertion when present, and current file fingerprints. |
| `fleet-pulse` and `devin-runner` | Existing run ID, scope, admission state and first blocked boundary. A queued task has not started. |

Before delegation, record the smallest path scope and runnable acceptance. Check current admission and Free model entitlement through the [managed orchestration rules](../agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md). Path overlap waits for the owning run. Keep existing run IDs across context replacement and distinguish queued, started, returned and independently accepted results. Preserve 401, 403 and 429 evidence without retrying the provider request.

For review, bind the execution receipt, observed model, changed file hashes and acceptance to the original run. Retain the last verified checkpoint when a follow-up needs to run. See the [dispatch failure guide](../kb/2026-11-18-devin-dispatch-admission-provider-hold-guide.md) for how admission and launch failures differ.
