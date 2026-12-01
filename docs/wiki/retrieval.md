---
{
  "sources": [
    {
      "path": "main/java/com/abandonware/ai/agent/config/Bm25Props.java",
      "sha12": "3bbf9e9f80dc"
    },
    {
      "path": "main/java/com/example/lms/config/Bm25Config.java",
      "sha12": "a95cb2242324"
    },
    {
      "path": "main/java/com/example/lms/config/RetrieverChainConfig.java",
      "sha12": "fc7a37cf6f03"
    },
    {
      "path": "main/java/com/example/lms/service/rag/HybridRetriever.java",
      "sha12": "38e72fc2c037"
    },
    {
      "path": "main/java/com/example/lms/service/rag/LangChainRAGService.java",
      "sha12": "e15990fe1b2a"
    },
    {
      "path": "main/java/com/example/lms/service/rag/fusion/WeightedReciprocalRankFuser.java",
      "sha12": "777e34483c2c"
    },
    {
      "path": "main/java/com/example/lms/service/rag/handler/DynamicRetrievalHandlerChain.java",
      "sha12": "e466c925f177"
    },
    {
      "path": "main/java/com/example/lms/service/rag/orchestrator/UnifiedRagOrchestrator.java",
      "sha12": "3904f62122c6"
    },
    {
      "path": "main/java/com/example/lms/service/rag/retriever/LocalBm25Retriever.java",
      "sha12": "41b3ccac629a"
    },
    {
      "path": "main/java/com/example/lms/service/rag/kg/SeededGraphProperties.java",
      "sha12": "c4d4603c6937"
    },
    {
      "path": "main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java",
      "sha12": "ace6394d21db"
    }
  ],
  "verified_at": "2026-10-11T07:38:39.623043+00:00",
  "owner_session": "graphrag-seeded-hop-20261011-e00bd46a",
  "verified_commit": "43848544624907800827477d9ec9875b8b2fc217",
  "facts": {},
  "boundary_verification": {
    "checked_at": "2026-10-11T12:29:30.831048+00:00",
    "native_ticket": "cv-2ee5d1eeda6241ec",
    "predecessor_ticket": "cv-a2dc7d060ea04984",
    "run_id": "10b80bf3-f059-4ea8-baed-3c1d1695dead",
    "tests": 8,
    "graph_run_id": "dc3ef933-1f2d-42f4-89ac-546c7ca86e86",
    "graph_tests": 1,
    "scope": "current13 mock workflow authority plus actual11 Neo4jKG-RRF-PromptBuilder fixture",
    "latest_graph_source": "PASS_CURRENT_HASH_MATCH",
    "runtime": "NOT_OBSERVED",
    "quality": "SCOPED_HOLD_NOT_RUN"
  }
}
---
# Dense · BM25 · 융합 경로

2026-10-11 PUBLIC 수동 Neo4j 경로는 JPA mention 목록이 없다는 이유로 검색 전에 종료하지 않는다. 비어 있지 않은 질문으로 기존 클라이언트의 PUBLIC/manual bound query를 실행한 뒤 기존 KG 후보 콘텐츠를 반환한다(`main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java:315`). PRIVATE seeded-hop/source-authority 경계는 별개이며 이 수정으로 넓히지 않았다. cv-3969aff0b2d140f6의 입력 안정·compile/purity/hygiene+6클래스91테스트 PASS는 이 조회 변경 범위다. 실제 최종 prompt 승격은 새 요청 trace로 별도 확인한다. [현재 작업 증거](../../data/agent-handoff/codex-autonomy/neo4j-seed-evidence-267fec52/EVIDENCE.md).

1. RetrieverChainConfig는 retrieval.chain.mode=dynamic이며 해당 bean이 있을 때 dynamic을 선택한다(`main/java/com/example/lms/config/RetrieverChainConfig.java:61`). fixed는 SelfAsk → Analyze → AdaptiveWeb → CostGuard → Web → KG → Vector → EvidenceRepair 순서다(`main/java/com/example/lms/config/RetrieverChainConfig.java:75`).
2. Dense 검색은 LangChainRAGService.asContentRetriever에서 embedding을 얻어 EmbeddingSearchRequest로 embeddingStore.search를 호출한다(`main/java/com/example/lms/service/rag/LangChainRAGService.java:205`, `main/java/com/example/lms/service/rag/LangChainRAGService.java:345`, `main/java/com/example/lms/service/rag/LangChainRAGService.java:373`). 완화 검색 경계는 `main/java/com/example/lms/service/rag/LangChainRAGService.java:399`다.
3. Dynamic chain의 vector/KG 수집은 `main/java/com/example/lms/service/rag/handler/DynamicRetrievalHandlerChain.java:672`, `main/java/com/example/lms/service/rag/handler/DynamicRetrievalHandlerChain.java:688`이다. web/vector/KG 위치를 보존한 목록을 weighted fusion에 전달한다(`main/java/com/example/lms/service/rag/handler/DynamicRetrievalHandlerChain.java:704`, `main/java/com/example/lms/service/rag/handler/DynamicRetrievalHandlerChain.java:734`).
4. Weighted RRF 기여도는 weight/(k+rank)이며 동일 소스 중복 투표를 방지한다(`main/java/com/example/lms/service/rag/fusion/WeightedReciprocalRankFuser.java:99`, `main/java/com/example/lms/service/rag/fusion/WeightedReciprocalRankFuser.java:148`). HybridRetriever의 softmax/weighted/unweighted 선택은 `main/java/com/example/lms/service/rag/HybridRetriever.java:1978`이다.
5. BM25라는 이름만으로 main chat의 활성 소유자를 정하면 안 된다. Bm25Config는 retrieval.bm25.enabled가 main chat Lucene 스위치가 아니라고 명시한다(`main/java/com/example/lms/config/Bm25Config.java:7`). 실제 bm25.enabled 설정 소유자는 `main/java/com/abandonware/ai/agent/config/Bm25Props.java:9`다. 별도 UnifiedRagOrchestrator의 BM25 leg는 `main/java/com/example/lms/service/rag/orchestrator/UnifiedRagOrchestrator.java:2888`; LocalBm25Retriever는 작은 corpus/테스트용 scorer다(`main/java/com/example/lms/service/rag/retriever/LocalBm25Retriever.java:6`).

확인할 테스트: DynamicRetrievalSourceWeightsTest, LangChainRAGServiceVectorDiagnosticsTest, UnifiedRagOrchestratorBm25Test, HybridDppFusionMembershipCharacterizationTest.

미확인: ChatWorkflow가 별도 UnifiedRagOrchestrator를 직접 호출하는 관계, 실제 corpus 검색 품질·현재 GPU·live vector 출력은 이 문서로 입증하지 않는다.

Seeded hop은 기존 retrieval/fusion 결과 뒤, Jev rerank 전에 기존 executor로 실행한다(`main/java/com/example/lms/service/rag/HybridRetriever.java:2059`). BM25는 선택적 기존 Bm25Index를 사용하며 현재 authority에 매핑되는 ID만 허용한다. bm25-weight 기본 0, graph-weight 기본 0.3이다(`main/java/com/example/lms/service/rag/kg/SeededGraphProperties.java:24`). 새 BM25 서비스나 doc ID를 사설 source ID로 추정하는 경로는 추가하지 않는다(`main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java:82`).

2026-10-11 현재 경계 확인: compileJava+보존8통합 PASS(실패/오류/skip0), 실제Neo4j→KG→RRF→PromptBuilder1 PASS 및 fixture cleanup2/2. 소스13+11 해시가 현재파일과 일치하고 native21입력은 실행 중 안정적이었다. 현재 core/graph-to-prompt의 PASS 근거는 [current-proof.json](../../data/agent-handoff/codex-autonomy/codex-graphrag-rerank-followup-06-0974f619/current-proof.json). 원래186은 과거PASS로 보존하며 전체186재실행은 하지 않았다. 운영 /chat은 NOT_OBSERVED, 관계40×4 품질은 owner라벨 scopedHOLD/NOT_RUN. Gateway paidcanary 추가호출0; 같은HOLD자동재개0.


2026-10-20 OCR identity boundary (rag-ocr-identity-20261020): weighted fusion now recognizes opaque `ocr_id` before the shared `source` label, preserves OCR ID case, and falls back to text when the OCR category has no ID (`main/java/com/example/lms/service/rag/fusion/WeightedReciprocalRankFuser.java:365`, `main/java/com/example/lms/service/rag/fusion/WeightedReciprocalRankFuser.java:371`, `main/java/com/example/lms/service/rag/fusion/WeightedReciprocalRankFuser.java:397`). URL/doc-ID precedence and configuration defaults are unchanged. Exact current source with JDK-only dependency-shape stubs: 13/13 PASS, compile/test exit0, run `current-yso84keo`; baseline 6 FAIL/7 PASS. This verifies the fusion boundary only; real-dependency JUnit, application build, OCR activation and main /chat runtime are NOT_RUN. Only this source hash was refreshed; other source timestamps and evidence remain unchanged. [Report](../../data/agent-handoff/codex-autonomy/rag-ocr-identity-20261020/REPORT.md).


## C15 scoped source integration — 2026-10-27

C14 R2 captures the originating request context and registers a unique vector execution binding before store attempts. Completion is written into the captured owner map. Only coherent attempted/responded counts can yield OK/ZERO/FILTER_ZERO; unresolved or contradictory observations remain UNKNOWN, and failures retain ERROR semantics. Canonical binding31, Java21 and B8 production35/RAG36 checks pass with extracted production methods and synthetic store/context. Whole production Java, real embeddings/store calls, late-worker HTTP lifecycle and loaded runtime identity are NOT_RUN.

- Current scoped source: [main/java/com/example/lms/service/rag/LangChainRAGService.java:203](../../main/java/com/example/lms/service/rag/LangChainRAGService.java); SHA256 `94fd5e24d45b743b8e3d84c97eeb7744c4e1350dabdf2a435dd37b488f681c22`. Frontmatter: preserved pre-existing stale metadata.

Only this addendum and explicitly matched owned preimage hashes are refreshed. Earlier page-wide verification dates, unrelated stale metadata and original failure records are retained. [Integration/recovery evidence](../../data/agent-handoff/codex-autonomy/c15-repairs-20261026/C15/final/REPORT.md).
