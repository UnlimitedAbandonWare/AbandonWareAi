---
name: rag-evidence-tracer
description: 'Trace web search, GitHub URL reading, BM25+vector hybrid retrieval, GraphRAG hops, and citation persistence across AbandonWareAi /chat turns.'
---

# RAG & GraphRAG Evidence Tracer

Verify end-to-end evidence delivery from query routing (`SearchDecisionService`, `DynamicRagRoutePolicy`) through retrieval (`HybridRetriever`, `WeightedReciprocalRankFuser`, `KnowledgeGraphHandler`) to SSE `final` `AnswerExecutionTrace`, DOM citations, and `/api/chat/sessions/{id}?restoreProbe=true`.

## Key Checks

For a reproduced defect, send the first failed boundary and redacted trace with the original bundle to [codex-defect-handoff](../codex-defect-handoff/SKILL.md). Keep scenario and turn IDs for [the post-fix comparison](../conversation-regression/SKILL.md). A missing observation alone calls for evidence, not a Java patch.

Label each tool and turn required, unnecessary, forbidden or optional before testing. Compare plans, client attempts, provider receipts and final use separately. Report FP/(FP+TN) and FN/(TP+FN) only with observed denominators. Keep duplicates, missing measurements and forbidden calls separate. For mixed turns trace each claim through selection, prompt, promotion and final display. Keep independent answers within their source scope. Recheck after routing, attribution or trace schema changes.

- **BUG-01 (Web Search Unexecuted)**: `SCN-04` -> verify `prompt.webCount > 0` or explicit provider receipt.
- **BUG-02 (GitHub URL Unchecked)**: `SCN-08` Turn 2 -> verify repo details or honest access limitation.
- **BUG-03 (Over-search on Trivial Chat)** requires `DIRECT_ANSWER`, zero prompt web documents and observed zero attempts for a full pass. Missing attempt receipts are unobserved. A route, document count or cached result alone cannot establish provider execution.
- **BUG-04 (BM25/Vector Imbalance)**: `SCN-03` -> verify lexical exact token + vector semantic retrieval both contribute (`rag.bm25.count`, `rag.vector.count`).
- **BUG-05 (Evidence Drop Before Answer)**: compare `prompt.webCount`/`prompt.ragCount` vs `rag.evidence.promotion.promotedCount` vs `finalAnswer.publicEvidenceCount`.
- **BUG-06 (GraphRAG Unused)**: `SCN-08` Turn 1 -> verify `rag.dynamic.kgActivated == true`, `rag.dynamic.kgCalls > 0`, and graph chain reflected in answer.
- **BUG-11 & BUG-12 (Reload/Trace Loss)**: run `reload-verify` and inspect `scripts/chat_session_debug_export.py show <sessionId> --compact-json` + `scripts/dynamic_rag_benchmark.py`.
