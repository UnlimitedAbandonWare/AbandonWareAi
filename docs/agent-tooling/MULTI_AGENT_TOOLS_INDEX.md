# Multi-agent tools index

Use the tool finder from the project root. Its live registry supplies tool IDs, supported agent-specific commands and path verification.

```powershell
python -B scripts/agent_tool_find.py --list
python -B scripts/agent_tool_find.py --list --for devin
python -B scripts/agent_tool_find.py "vector checkpoint receipt" --for codex
python -B scripts/agent_tool_find.py --verify
```

Use `--for` to select `codex`, `devin`, `grok` or `agy`. Add `--text` when only the suggested command is needed. JSON lookup returns the tool ID, command, syntax and missing paths. When the tool finder has no suitable match, it points to the general [task router](../../scripts/dot_tool_pick.py). Suggestions still require scope and ownership checks before execution.

| Situation | Tool IDs to inspect in the live registry |
|---|---|
| Start a bounded task or investigate a blocked task | `preflight`, `work-pipeline`, `recovery-status` |
| Confirm process ownership or examine authenticated product behavior | `proc-inspect`, `isolated-auth` |
| Inspect database state without writing | `db-inspect`, `db-agent` |
| Validate retrieval integrity and routing | `vector-checkpoint`, `router-consistency`, `common-verifier` |
| Monitor a managed fleet | `fleet-pulse`, `devin-runner`, `worker-registry` |
| Find handoff and recall tooling | `memory-primer`, `skill-catalog`, `memsync`, `tick-digest` |
| Verify documentation or display behavior | `doc-tier`, `mrbd-gate` |

`--verify` checks that the live registry's tool paths and this index exist. A missing path produces exit 3. Verify a selected tool's execution separately and retain evidence that matches the current source and task.

The [Devin tool guide](DEVIN_ALGORITHM_TOOLS_GUIDE.md) covers scoped discovery, validation and result recovery. Use the [managed orchestration rules](../agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md) for admission, model and ownership decisions.
