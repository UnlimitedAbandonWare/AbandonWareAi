# Failed approaches and recovery

| Approach | Observed failure | Recovery |
| --- | --- | --- |
| Restore project context from the default branch alone. | The named work branch and default branch can point to different SHAs. | Read the requested branch tip, then compare it to CHECKPOINT. |
| Upload a full project bundle for each related question. | The workflow repeats context transfer. | Start with the entry and exact-commit delta, then expand the smallest relevant source set. |
| Treat a missing or failed test as success. | The next session inherits unsupported confidence. | Keep the previous published checkpoint and mark the newer source SHA as pending. |
| Load historical records via cold per-turn `git log` or bulk-upsert 60 KB sections into shared Pinecone. | Cold Git latency jumped 38x (`201->7,672ms`), and bulk upsert dropped regression Jaccard to `0.0833` (top-1 kept `3/60`). | Query `scripts/dev_knowledge_catalog.py` (0 Git subprocesses, UTF-8 capped) and gate commits with `evaluate_publication_materiality`. |
| Drop `--agent` or omit commit/report links in auto-commit wrappers (`14/2,046` verified journals linked). | Verified engineering work becomes invisible to GitHub history and subsequent sessions. | Propagate `--agent`, `Decision:`, `Report-Ref:`, and `Metric-Delta:` trailers through `git_auto_commit_orchestrator.py`. |
| Leave BM25/CDR decisions only in gitignored `var/` or unindexed `CDR` files and omit catalog federation in `know.py`/`dot_memory_thinking_boost.py`. | `dev_knowledge_catalog.py` returned 0 BM25 hits, `dot_memory_thinking_boost` returned stale `2026-10-04` session titles, and Codex Web clones without `var/` dropped `CDR-01`. | Federate catalog+CDR across all recall CLIs, anchor tracked `docs/rag_sparse_status.md` + Java sources, and surface Tier-1 hub/synergy feed via `ai-context`. |

For an additional lesson, record the source SHA, affected path, actual failing condition, and the smallest successful or still-pending verification. Keep removed legacy features and evidence for deprecation in the corresponding current project rule.
