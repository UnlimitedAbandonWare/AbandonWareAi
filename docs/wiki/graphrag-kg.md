---
{
  "sources": [
    {
      "path": "main/java/com/example/lms/api/ChatApiController.java",
      "sha12": "7e082fe3f9dd"
    },
    {
      "path": "main/java/com/example/lms/service/ChatWorkflow.java",
      "sha12": "cda33a58fe3e"
    },
    {
      "path": "main/java/com/example/lms/service/rag/graph/BrainStateChatWorkflowAspect.java",
      "sha12": "67ec29925f2d"
    },
    {
      "path": "main/java/com/example/lms/service/rag/graph/GeneralGraphSourceAuthority.java",
      "sha12": "bbce7e236a41"
    },
    {
      "path": "main/java/com/example/lms/service/rag/graph/GraphRagChunkingService.java",
      "sha12": "0fe66114b230"
    },
    {
      "path": "main/java/com/example/lms/service/rag/graph/Neo4jKgChunkWriter.java",
      "sha12": "dcb6913f6304"
    },
    {
      "path": "main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java",
      "sha12": "ace6394d21db"
    },
    {
      "path": "main/java/com/example/lms/service/rag/kg/Neo4jKnowledgeGraphClient.java",
      "sha12": "9a34b4dc26f0"
    },
    {
      "path": "main/java/com/example/lms/service/rag/kg/SeededGraphProperties.java",
      "sha12": "c4d4603c6937"
    },
    {
      "path": "main/java/com/example/lms/service/rag/HybridRetriever.java",
      "sha12": "38e72fc2c037"
    }
  ],
  "verified_at": "2026-10-12T18:44:35.530153+00:00",
  "owner_session": "codex-lens-current-recheck-20261013-140dd314",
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
  },
  "strict_vision_verification": {
    "checked_at": "2026-10-12T15:37:00Z",
    "task": "codex-lens-vision-proof-20261013-d802e777",
    "tests": 431,
    "main_runtime": "NOT_RESTARTED",
    "scope": "strict catalog model identity only; prior graph/rerank/runtime results remain historical"
  },
  "current_source_basis": "working-tree sha12; historical commit/test receipts retain their original scope",
  "oauth_api_policy_20261026": {
    "task": "interview-model-source-audit-20261026-0916",
    "scope": "Explicit new mode only; ordinary strict and historical verification retain their scope",
    "runtime": "NOT_RUN"
  }
}
---
# GraphRAG 쓰기 · 읽기 · 권한

2026-10-11 PUBLIC 수동 적재는 JPA 엔터티 목록이 비어도 기존 Neo4j 클라이언트에서 저장된 이름을 질문과 대조한다(`main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java:315`). 이름 목록 조회와 질문 대조 모두 양 endpoint/관계 PUBLIC 및 `graphdb_manual_learning` 출처 조건을 유지한다(`main/java/com/example/lms/service/rag/kg/Neo4jKnowledgeGraphClient.java:33`). 새 서비스나 PRIVATE fallback은 없다. 빈 JPA 회귀의 실제 assertion RED→GREEN, compile/purity/hygiene+6클래스91테스트 PASS와 소스 입력 안정은 cv-3969aff0b2d140f6 영수증으로 확인했다. 실제 Cypher 읽기 rows64/entities8/error0은 별도 구조 탐침이며 `/chat` prompt 포함 성공과 구분한다. [현재 작업 증거](../../data/agent-handoff/codex-autonomy/neo4j-seed-evidence-267fec52/EVIDENCE.md).

1. controller는 현재 session/user/owner로 GeneralGraphSourceAuthority를 만들고 memory policy에 바인딩한다(`main/java/com/example/lms/api/ChatApiController.java:5091`, `main/java/com/example/lms/service/rag/graph/GeneralGraphSourceAuthority.java:51`).
2. finalized 대화 capture는 기존 BrainStateChatWorkflowAspect에서 처리한다(`main/java/com/example/lms/service/rag/graph/BrainStateChatWorkflowAspect.java:63`). memory 승인/authority가 없으면 명시적 skip이며 기존 executor로 예약한다(`main/java/com/example/lms/service/rag/graph/BrainStateChatWorkflowAspect.java:72`, `main/java/com/example/lms/service/rag/graph/BrainStateChatWorkflowAspect.java:87`).
3. GraphRagChunkingService는 source-bound user와 final assistant를 ingest한다(`main/java/com/example/lms/service/rag/graph/GraphRagChunkingService.java:116`). attachment ingestion은 별도 bounded 경로(`main/java/com/example/lms/service/rag/graph/GraphRagChunkingService.java:54`), chunk persistence 소유자는 `main/java/com/example/lms/service/rag/graph/Neo4jKgChunkWriter.java:41`다.
4. KnowledgeGraphHandler의 scoped legacy 경로는 Neo4j/BrainState source reference를 현재 권한에 맞는 원문으로 rehydrate한다(`main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java:199`). 현재 source revision과 owner/session/consent/revision fence를 검사한다(`main/java/com/example/lms/service/rag/graph/GeneralGraphSourceAuthority.java:79`, `main/java/com/example/lms/service/rag/graph/GeneralGraphSourceAuthority.java:231`). seeded hop ON 경로의 endpoint/관계 출처도 동일 authority를 사용한다(`main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java:108`).
5. scoped 경로에서 legacy unscoped relation은 fallback에서 제외한다(`main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java:229`). public 경로는 published/manual 경계(`main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java:235`). web OFF RAG-only 요청은 rag-only-hybrid-enabled=true이고 hybridRetriever가 있을 때 같은 scoped KG/vector chain을 쓴다(`main/java/com/example/lms/service/ChatWorkflow.java:2728`, `main/java/com/example/lms/service/ChatWorkflow.java:2743`). Neo4j scoped legacy query/one-hop traversal은 `main/java/com/example/lms/service/rag/kg/Neo4jKnowledgeGraphClient.java:54`다.

기존 조사 링크: [GraphRAG/rerank 지도](../../data/agent-handoff/codex-graphrag-rerank-20261011/MAP.md). 이름이 같은 별도 서비스로 우회하지 않는다.

동시 편집 관찰: codex-graphrag-rerank; 작성 시점 anchor를 재확인했지만 이후 변경은 자동 hash drift 대상이다. 테스트 후보: ChatWorkflowGraphRagOnlyEvidenceTest, GeneralGraphSourceAuthorityConcurrencyTest, GraphRagChunkingServiceTest, KnowledgeGraphHandlerNeo4jTest. Neo4j node/relation 수·runtime 반영·검색 품질 향상은 NOT_OBSERVED.

2026-10-11 후속 확인: 이 갱신은 위에서 인용한 변경 소스의 의미·줄 위치를 다시 확인했다. 다른 sources의 byte hash는 유지했으며 런타임 성공이나 코드 writer의 현재 소유권을 새로 증명하지 않는다.

2026-10-11 후속: 변경된 ChatWorkflow의 인용 경계를 직접 확인해 PromptBuilder/buildInstructions/preferences/post-orchestration 줄을 갱신했다. 현재 작업 트리 hash 식별이며 served JVM/현재 통합테스트 PASS를 뜻하지 않는다. 원래186/graph-prompt1 receipt는 이후 source drift가 있어 historical PASS로 유지한다.

Seeded hop (2026-10-11): `rag.graph.seeded-hop.enabled=false`가 기본값이다(`main/java/com/example/lms/service/rag/kg/SeededGraphProperties.java:12`). ON이면 기존 fusion 직후의 순위·현재 권한을 seed로 사용하고(`main/java/com/example/lms/service/rag/HybridRetriever.java:2059`), full-text 및 최대 2홉·degree 50·경로 수 제한을 적용한다(`main/java/com/example/lms/service/rag/kg/Neo4jKnowledgeGraphClient.java:162`). 각 관계 source와 결과 source의 현재 revision/consent를 재검증한 뒤 원문을 복원하고 DATA_ONLY 경로를 덧붙인다(`main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java:108`). 첨부 문단의 identity는 sourceId·revision·locator를 포함한다(`main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java:148`). 기존 writer가 플래그 ON에서만 full-text index를 준비한다(`main/java/com/example/lms/service/rag/graph/Neo4jKgChunkWriter.java:62`). 품질 비교/운영 ON은 검증하지 않았고 기본 OFF를 유지한다.

2026-10-11 현재 경계 확인: compileJava+보존8통합 PASS(실패/오류/skip0), 실제Neo4j→KG→RRF→PromptBuilder1 PASS 및 fixture cleanup2/2. 소스13+11 해시가 현재파일과 일치하고 native21입력은 실행 중 안정적이었다. 현재 core/graph-to-prompt의 PASS 근거는 [current-proof.json](../../data/agent-handoff/codex-autonomy/codex-graphrag-rerank-followup-06-0974f619/current-proof.json). 원래186은 과거PASS로 보존하며 전체186재실행은 하지 않았다. 운영 /chat은 NOT_OBSERVED, 관계40×4 품질은 owner라벨 scopedHOLD/NOT_RUN. Gateway paidcanary 추가호출0; 같은HOLD자동재개0.

Historical 431-test source binding: graph/rerank behavior and earlier verification were outside that lens/OAuth run.

2026-10-13 current source binding: the current workflow also builds one UserMessage from its ordered image list (`main/java/com/example/lms/service/ChatWorkflow.java:1036`); strict vision routing remains on the admitted requested route (`main/java/com/example/lms/service/ChatWorkflow.java:1071`, `main/java/com/example/lms/service/ChatWorkflow.java:1737`). This hash/citation refresh does not re-certify graph, rerank, private memory, or the served main JVM. Earlier test receipts retain their recorded dates and scopes.


2026-10-14 source reconciliation (camera-adaptive-doc-finalization-01a13981): SOURCE_READ_ONLY for main/java/com/example/lms/service/ChatWorkflow.java. Named current source ranges and diffs were read; hashes, citations and the applicable route/bound descriptions were reconciled. Existing owner/session metadata and all prior test/runtime/provider/device receipts retain their original dates and source scopes. This reconciliation adds no test, runtime, provider or device success claim.

2026-10-24 Focus native search prompt contract: ChatWorkflow carries explicit present+allowed+required native Google Search capability into the existing canonical PromptBuilder (main/java/com/example/lms/service/ChatWorkflow.java:3280). External RAG OFF no longer means native search OFF for that route; normal retrieval-OFF requests retain their prior rules. Search is requested before current/source-backed facts, with a brief URL-free answer instruction and no invented verification. Same synthetic native oracle5P6F becomes11P0F; existing fixed62 PASS. No provider/model/configuration/response-metadata changes; official build, live18180 Gemini grounding and actual phone/glasses URL-free output NOT_RUN. Evidence: data/agent-handoff/codex-autonomy/focus-gemini-grounding-r3-20261024-8d71b4e2/REPORT.md.


2026-10-26 routing scope note (interview-model-source-audit-20261026-0916): the only ChatWorkflow delta binds the explicitly chosen oauth_api policy at main/java/com/example/lms/service/ChatWorkflow.java:1438 and defers its OAuth availability failure to the bounded API-only policy. Ordinary strict selections, retrieval, prompts, graph, rerank and Focus-specific execution remain on their existing paths. This note adds no runtime/device/provider verification; historical receipts and any previously stale source hashes retain their scope. See [chat-request-flow](chat-request-flow.md) for the policy contract and fresh95 Java/3 UI synthetic evidence.
