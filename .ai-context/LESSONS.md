# Failed approaches and recovery

| Approach | Observed failure | Recovery |
| --- | --- | --- |
| Restore project context from the default branch alone. | The named work branch and default branch can point to different SHAs. | Read the requested branch tip, then compare it to CHECKPOINT. |
| Upload a full project bundle for each related question. | The workflow repeats context transfer. | Start with the entry and exact-commit delta, then expand the smallest relevant source set. |
| Treat a missing or failed test as success. | The next session inherits unsupported confidence. | Keep the previous published checkpoint and mark the newer source SHA as pending. |

For an additional lesson, record the source SHA, affected path, actual failing condition, and the smallest successful or still-pending verification. Keep removed legacy features and evidence for deprecation in the corresponding current project rule.
