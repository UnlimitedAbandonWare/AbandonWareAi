---
{
  "sources": [
    {
      "path": "main/java/com/example/lms/config/RerankerConfig.java",
      "sha12": "542d842e6a48"
    },
    {
      "path": "main/java/com/example/lms/service/ChatWorkflow.java",
      "sha12": "cda33a58fe3e"
    },
    {
      "path": "main/java/com/example/lms/service/rag/BiEncoderReranker.java",
      "sha12": "bc4449f18d93"
    },
    {
      "path": "main/java/com/example/lms/service/rag/HybridRetriever.java",
      "sha12": "38e72fc2c037"
    },
    {
      "path": "main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java",
      "sha12": "ace6394d21db"
    }
  ],
  "verified_at": "2026-10-12T18:44:35.540844+00:00",
  "owner_session": "codex-lens-current-recheck-20261013-140dd314",
  "verified_commit": "43848544624907800827477d9ec9875b8b2fc217",
  "facts": {
    "filedefault.rerank.api.enabled": false
  },
  "boundary_verification": {
    "checked_at": "2026-10-11T08:14:21.039764+00:00",
    "run_id": "945955e1-ae1f-4826-923e-fe493834e8ae",
    "tests": 8,
    "scope": "tested mock workflow/authorized-source boundary; current Workflow anchors rechecked",
    "latest_graph_source": "STALE_AFTER_FOREIGN_SOURCE_CHANGE",
    "runtime": "NOT_OBSERVED",
    "quality": "NOT_RUN"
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
# 기존 reranker와 API 경로

2026-10-11 PUBLIC 수동 그래프 mention fallback은 기존 KG 관계 콘텐츠 변환과 후속 후보 처리를 사용하며 reranker를 추가하거나 우회하지 않는다(`main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java:320`). cv-3969aff0b2d140f6의 compile/purity/hygiene+91 graph 테스트 PASS는 조회 변경의 경계 검증이다. 이 결과를 현재 API 품질이나 prompt 승격 성공으로 대체하지 않는다. [현재 작업 증거](../../data/agent-handoff/codex-autonomy/neo4j-seed-evidence-267fec52/EVIDENCE.md).

1. RerankerConfig의 crossEncoderReranker는 기존 BiEncoderReranker이고 legacy embeddingCrossEncoderReranker는 같은 객체의 alias다(`main/java/com/example/lms/config/RerankerConfig.java:30`, `main/java/com/example/lms/config/RerankerConfig.java:57`). 새 reranker 서비스나 의존성을 추가하지 않았다.
2. 체인은 API → 기존 embedding similarity → lexical heuristic → 원래 순서다(`main/java/com/example/lms/service/rag/BiEncoderReranker.java:101`, `main/java/com/example/lms/service/rag/BiEncoderReranker.java:221`). rerank.api.enabled 기본 false, model 기본 빈값은 유지한다(`main/java/com/example/lms/service/rag/BiEncoderReranker.java:57`).
3. 정확한 HTTPS Cohere 또는 AI Gateway /v2/rerank와 synthetic loopback만 허용하며 redirect/userinfo/query/fragment는 차단한다(`main/java/com/example/lms/service/rag/BiEncoderReranker.java:54`, `main/java/com/example/lms/service/rag/BiEncoderReranker.java:152`). Gateway key는 별도 Spring binding이고 direct-provider key로 대체하지 않는다(`main/java/com/example/lms/service/rag/BiEncoderReranker.java:58`, `main/java/com/example/lms/service/rag/BiEncoderReranker.java:161`).
4. timeout은 5000ms와 남은 budget으로 제한하고 bean당 API 전송 ceiling은 5000이다(`main/java/com/example/lms/service/rag/BiEncoderReranker.java:166`, `main/java/com/example/lms/service/rag/BiEncoderReranker.java:181`). 401/403/429는 latch 후 재전송하지 않는다(`main/java/com/example/lms/service/rag/BiEncoderReranker.java:188`).
5. results의 count·중복 없는 원문 integer index·finite [0,1] relevance_score를 검증하고 원래 Content 객체를 반환한다(`main/java/com/example/lms/service/rag/BiEncoderReranker.java:190`, `main/java/com/example/lms/service/rag/BiEncoderReranker.java:202`).
6. workflow의 후보 rerank와 needle second-pass는 별도 경계다(`main/java/com/example/lms/service/ChatWorkflow.java:2823`, `main/java/com/example/lms/service/ChatWorkflow.java:2956`). HybridRetriever.retrieveAll/finalizeResults를 같은 호출로 단정하지 않는다(`main/java/com/example/lms/service/rag/HybridRetriever.java:1603`, `main/java/com/example/lms/service/rag/HybridRetriever.java:2189`).

공식 규격 확인(2026-10-11, Java17/Boot3.3.4/LangChain4j1.0.1): [Cohere v2](https://docs.cohere.com/reference/rerank), [Vercel Cohere-compatible Rerank](https://vercel.com/docs/ai-gateway/sdks-and-apis/cohere-rerank)의 REST POST /v2/rerank와 results[index,relevance_score] 응답을 현재 HttpClient와 대조했다. SDK의 ranking/rerankedDocuments 예시를 REST 응답으로 이식하지 않았다. 공개 Gateway catalog에서415 models/7 rerank models를 확인했으며 model ID는 기본값에 고정하지 않았다.

Gateway RED11tests/1failure → focused compileJava+13tests(12PASS, explicit live opt-in1SKIP), receipt511e0ca8-a42f-4f40-89f2-68eea71e45f7. 실제 공개 합성2문서 canary는1request/HTTP200/API backend/1476ms/local embedding0으로 PASS, receipt3de29446-a932-4a55-b298-d056ecbef241. 이는 provider 응답 경로 증거이며 품질 비교나 운영 JVM 반영 증거가 아니다. [상세 증거](../../data/agent-handoff/codex-autonomy/codex-graphrag-rerank-followup-02/gateway-proof.json).

2026-10-11 후속: 변경된 ChatWorkflow의 인용 경계를 직접 확인해 PromptBuilder/buildInstructions/preferences/post-orchestration 줄을 갱신했다. 현재 작업 트리 hash 식별이며 served JVM/현재 통합테스트 PASS를 뜻하지 않는다. 원래186/graph-prompt1 receipt는 이후 source drift가 있어 historical PASS로 유지한다.

Seeded hop ON의 두 번째 weighted RRF는 원래 후보와 권한 검증된 그래프 원문을 합친 뒤 기존 Jev rerank로 전달한다(`main/java/com/example/lms/service/rag/HybridRetriever.java:2059`, `main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java:141`). 그래프 시간 초과·executor 포화에서는 원래 후보를 유지하며 취소를 전파한다.

2026-10-11 경계 확인: compileJava+기존8테스트 PASS(실패/오류/skip0), 실행 중13입력해시 안정. RAG-only Hybrid→단일 rerank→PromptBuilder 및 source권한/fallback mock 검증이다. 이후 KGhandler/client가 새livelease에서 변경돼 최신graph입력은STALE이다. 기존graph source hash/설명을 자동 재인증하지 않는다. 실제Neo4j·servedHTTP·관계40×4품질은 이 결과로 승격하지 않는다. 영수증: [945955e1-ae1f-4826-923e-fe493834e8ae](../../data/agent-handoff/codex-autonomy/codex-graphrag-rerank-followup-03-01a650e5/verify-current-graph-boundary/run.json).

Historical 431-test source binding: graph/rerank behavior and earlier verification were outside that lens/OAuth run.

2026-10-13 current source binding: the current workflow also builds one UserMessage from its ordered image list (`main/java/com/example/lms/service/ChatWorkflow.java:1036`); strict vision routing remains on the admitted requested route (`main/java/com/example/lms/service/ChatWorkflow.java:1071`, `main/java/com/example/lms/service/ChatWorkflow.java:1737`). This hash/citation refresh does not re-certify graph, rerank, private memory, or the served main JVM. Earlier test receipts retain their recorded dates and scopes.


2026-10-14 source reconciliation (camera-adaptive-doc-finalization-01a13981): SOURCE_READ_ONLY for main/java/com/example/lms/service/ChatWorkflow.java. Named current source ranges and diffs were read; hashes, citations and the applicable route/bound descriptions were reconciled. Existing owner/session metadata and all prior test/runtime/provider/device receipts retain their original dates and source scopes. This reconciliation adds no test, runtime, provider or device success claim.

2026-10-24 Focus native search prompt contract: ChatWorkflow carries explicit present+allowed+required native Google Search capability into the existing canonical PromptBuilder (main/java/com/example/lms/service/ChatWorkflow.java:3280). External RAG OFF no longer means native search OFF for that route; normal retrieval-OFF requests retain their prior rules. Search is requested before current/source-backed facts, with a brief URL-free answer instruction and no invented verification. Same synthetic native oracle5P6F becomes11P0F; existing fixed62 PASS. No provider/model/configuration/response-metadata changes; official build, live18180 Gemini grounding and actual phone/glasses URL-free output NOT_RUN. Evidence: data/agent-handoff/codex-autonomy/focus-gemini-grounding-r3-20261024-8d71b4e2/REPORT.md.


2026-10-26 routing scope note (interview-model-source-audit-20261026-0916): the only ChatWorkflow delta binds the explicitly chosen oauth_api policy at main/java/com/example/lms/service/ChatWorkflow.java:1438 and defers its OAuth availability failure to the bounded API-only policy. Ordinary strict selections, retrieval, prompts, graph, rerank and Focus-specific execution remain on their existing paths. This note adds no runtime/device/provider verification; historical receipts and any previously stale source hashes retain their scope. See [chat-request-flow](chat-request-flow.md) for the policy contract and fresh95 Java/3 UI synthetic evidence.
