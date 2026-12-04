---
name: rag-evidence-tracer
description: 'Trace web search, GitHub URL reading, BM25+vector hybrid retrieval, GraphRAG hops, and citation persistence across AbandonWareAi /chat turns.'
---

# RAG & GraphRAG Evidence Tracer

Verify end-to-end evidence delivery from query routing (`SearchDecisionService`, `DynamicRagRoutePolicy`) through retrieval (`HybridRetriever`, `WeightedReciprocalRankFuser`, `KnowledgeGraphHandler`) to SSE `final` `AnswerExecutionTrace`, DOM citations, and `/api/chat/sessions/{id}?restoreProbe=true`.

## Key Checks

- **BUG-01 (Web Search Unexecuted)**: `SCN-04` -> verify `prompt.webCount > 0` or explicit provider receipt.
- **BUG-02 (GitHub URL Unchecked)**: `SCN-08` Turn 2 -> verify repo details or honest access limitation.
- **BUG-03 (Over-search on Trivial Chat)**: `SCN-01` -> verify `DIRECT_ANSWER` and `prompt.webCount == 0`.
- **BUG-04 (BM25/Vector Imbalance)**: `SCN-03` -> verify lexical exact token + vector semantic retrieval both contribute (`rag.bm25.count`, `rag.vector.count`).
- **BUG-05 (Evidence Drop Before Answer)**: compare `prompt.webCount`/`prompt.ragCount` vs `rag.evidence.promotion.promotedCount` vs `finalAnswer.publicEvidenceCount`.
- **BUG-06 (GraphRAG Unused)**: `SCN-08` Turn 1 -> verify `rag.dynamic.kgActivated == true`, `rag.dynamic.kgCalls > 0`, and graph chain reflected in answer.
- **BUG-11 & BUG-12 (Reload/Trace Loss)**: run `reload-verify` and inspect `scripts/chat_session_debug_export.py show <sessionId> --compact-json` + `scripts/dynamic_rag_benchmark.py`.
