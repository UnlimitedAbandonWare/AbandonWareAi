# Failed approaches and recovery

| Approach | Observed failure | Recovery |
| --- | --- | --- |
| Restore project context from the default branch alone. | The named work branch and default branch can point to different SHAs. | Read the requested branch tip, then compare it to CHECKPOINT. |
| Upload a full project bundle for each related question. | The workflow repeats context transfer. | Start with the entry and exact-commit delta, then expand the smallest relevant source set. |
| Treat a missing or failed test as success. | The next session inherits unsupported confidence. | Keep the previous published checkpoint and mark the newer source SHA as pending. |
| Load historical records via cold per-turn `git log` or bulk-upsert 60 KB sections into shared Pinecone. | Cold Git latency jumped 38x (`201->7,672ms`), and bulk upsert dropped regression Jaccard to `0.0833` (top-1 kept `3/60`). | Query `scripts/dev_knowledge_catalog.py` (0 Git subprocesses, UTF-8 capped) and gate commits with `evaluate_publication_materiality`. |
| Drop `--agent` or omit commit/report links in auto-commit wrappers (`14/2,046` verified journals linked). | Verified engineering work becomes invisible to GitHub history and subsequent sessions. | Propagate `--agent`, `Decision:`, `Report-Ref:`, and `Metric-Delta:` trailers through `git_auto_commit_orchestrator.py`. |
| Leave BM25/CDR decisions in gitignored `var/` or lowercase paths (`docs/rag_sparse_status.md`), call `git_experience_recall` ahead of the zero-Git catalog in `build_codex_context_pack`, or catch `"Codex Desktop memory handoff"` with a generic `handoff` trigger. | Linux/Codex Web clones drop lowercase bindings, cold Git recalls stall up to `3,804ms`, and misrouted handoffs hide the Codex memory continuation pack. | Enforce exact disk case parity in `dev_knowledge_catalog.py`, bind tracked `docs/RAG_SPARSE_STATUS.md`, run 2-stage `conditional-recall`, place `codex-memory-handoff` above generic triggers, and load catalog hints before Git in `CONTEXT_PACK`. |

For an additional lesson, record the source SHA, affected path, actual failing condition, and the smallest successful or still-pending verification. Keep removed legacy features and evidence for deprecation in the corresponding current project rule.
