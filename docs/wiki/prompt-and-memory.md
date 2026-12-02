---
{
  "sources": [
    {
      "path": "main/java/com/example/lms/api/ChatApiController.java",
      "sha12": "7e082fe3f9dd"
    },
    {
      "path": "main/java/com/example/lms/prompt/PromptBuilder.java",
      "sha12": "7444fa09b95d"
    },
    {
      "path": "main/java/com/example/lms/prompt/PromptContext.java",
      "sha12": "cf648e3d6592"
    },
    {
      "path": "main/java/com/example/lms/prompt/StandardPromptBuilder.java",
      "sha12": "f6203b41aece"
    },
    {
      "path": "main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java",
      "sha12": "0623438b61e7"
    },
    {
      "path": "main/java/com/example/lms/service/ChatConversationContext.java",
      "sha12": "ea18f41cff48"
    },
    {
      "path": "main/java/com/example/lms/service/ChatWorkflow.java",
      "sha12": "cda33a58fe3e"
    },
    {
      "path": "main/java/com/example/lms/service/chat/FinalizedMemoryPersistence.java",
      "sha12": "5beb3c43842d"
    },
    {
      "path": "main/java/ai/abandonware/nova/orch/llm/OpenAiResponsesChatModel.java",
      "sha12": "7ac307615b35"
    }
  ],
  "verified_at": "2026-10-12T18:44:35.538843+00:00",
  "owner_session": "codex-lens-current-recheck-20261013-140dd314",
  "verified_commit": "43848544624907800827477d9ec9875b8b2fc217",
  "facts": {},
  "boundary_verification": {
    "checked_at": "2026-10-11T08:14:21.039764+00:00",
    "run_id": "945955e1-ae1f-4826-923e-fe493834e8ae",
    "tests": 8,
    "scope": "tested mock workflow/authorized-source boundary; current Workflow anchors rechecked",
    "latest_graph_source": "STALE_AFTER_FOREIGN_SOURCE_CHANGE",
    "runtime": "NOT_OBSERVED",
    "quality": "NOT_RUN"
  },
  "focus_memory_verification": {
    "checked_at": "2026-10-12T00:29:57.141861+00:00",
    "owner_session": "codex-display-settings-memory-20261012-d3f0ec55",
    "scope": "Changed owned source subset only; synthetic settings/memory and prompt contracts, no served-runtime or private-history verdict.",
    "cpu_tests": 35,
    "priority_tests": 13,
    "runtime": "NOT_RUN",
    "actual_history": "NOT_RUN",
    "model_quality": "NOT_RUN"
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
# PromptBuilder와 memory 경계

1. PromptBuilder.build(PromptContext)는 null을 거부하고 userQuery로 기존 조립 경로를 호출한다(`main/java/com/example/lms/prompt/PromptBuilder.java:9`). 공개 응답 선호는 user authority로 별도 렌더한다(`main/java/com/example/lms/prompt/PromptBuilder.java:12`).
2. ChatWorkflow는 PromptBuilder.build와 buildInstructions를 호출하며 post-orchestration에서도 동일 builder를 사용한다(`main/java/com/example/lms/service/ChatWorkflow.java:3598`, `main/java/com/example/lms/service/ChatWorkflow.java:3599`, `main/java/com/example/lms/service/ChatWorkflow.java:14407`). 공개 선호 렌더는 `main/java/com/example/lms/service/ChatWorkflow.java:3818`이다.
3. PromptContext는 memory/history/evidence를 별도 필드로 보존하고 evidence snapshot을 만든다(`main/java/com/example/lms/prompt/PromptContext.java:47`, `main/java/com/example/lms/prompt/PromptContext.java:134`). StandardPromptBuilder는 memory/history를 인용 데이터로, ensemble draft를 참고 가설로 처리한다(`main/java/com/example/lms/prompt/StandardPromptBuilder.java:105`, `main/java/com/example/lms/prompt/StandardPromptBuilder.java:350`). retrieval OFF direct 지침은 `main/java/com/example/lms/prompt/StandardPromptBuilder.java:629`다.
4. ChatConversationContext는 recent/relevant turn과 summary를 제한하며 fit에서 evidence → 오래된 relevant turn → summary를 줄이고 현재 메시지는 보존한다(`main/java/com/example/lms/service/ChatConversationContext.java:32`, `main/java/com/example/lms/service/ChatConversationContext.java:75`). 첨부의 고정 12줄/1400자 주장은 이 탐색으로 확인하지 못했으므로 전역 불변값으로 쓰지 않는다.
5. durable finalized-memory sequencing은 FinalizedMemoryPersistence.persist 소유다(`main/java/com/example/lms/service/chat/FinalizedMemoryPersistence.java:16`). commit refusal/cancellation/interruption은 이후 단계를 중단하고 일반 stage 실패는 fail-soft로 기록한다(`main/java/com/example/lms/service/chat/FinalizedMemoryPersistence.java:25`, `main/java/com/example/lms/service/chat/FinalizedMemoryPersistence.java:45`). controller는 nonheld final release일 때 memory를 저장한다(`main/java/com/example/lms/api/ChatApiController.java:2981`, `main/java/com/example/lms/api/ChatApiController.java:4817`).

테스트: PromptContextSnapshotIsolationTest, StandardPromptBuilderConversationHistoryTest, ChatWorkflowPromptMessageRoleTest, ChatConversationContextTest, FinalizedMemoryPersistenceCancellationFenceTest. memory의 실제 내용은 읽지 않았다. 실제 요청 주입·durable 저장 성공은 NOT_OBSERVED.

2026-10-11 후속 확인: 이 갱신은 위에서 인용한 변경 소스의 의미·줄 위치를 다시 확인했다. 다른 sources의 byte hash는 유지했으며 런타임 성공이나 코드 writer의 현재 소유권을 새로 증명하지 않는다.

2026-10-11 후속: 변경된 ChatWorkflow의 인용 경계를 직접 확인해 PromptBuilder/buildInstructions/preferences/post-orchestration 줄을 갱신했다. 현재 작업 트리 hash 식별이며 served JVM/현재 통합테스트 PASS를 뜻하지 않는다. 원래186/graph-prompt1 receipt는 이후 source drift가 있어 historical PASS로 유지한다.

2026-10-11 경계 확인: compileJava+기존8테스트 PASS(실패/오류/skip0), 실행 중13입력해시 안정. RAG-only Hybrid→단일 rerank→PromptBuilder 및 source권한/fallback mock 검증이다. 이후 KGhandler/client가 새livelease에서 변경돼 최신graph입력은STALE이다. 기존graph source hash/설명을 자동 재인증하지 않는다. 실제Neo4j·servedHTTP·관계40×4품질은 이 결과로 승격하지 않는다. 영수증: [945955e1-ae1f-4826-923e-fe493834e8ae](../../data/agent-handoff/codex-autonomy/codex-graphrag-rerank-followup-03-01a650e5/verify-current-graph-boundary/run.json).

2026-10-12 Focus 기억 우선순위: 현재 대화에서 사용자가 명시한 최신 값·정정이 과거 기억과 Assistant 추측보다 우선한다. 수정하지 않은 다른 필드는 보존한다. 기억은 현재 확정 질문과 관련되고 허용된 owner/scope·source revision을 가진 경우에만 사용하며, 애매한 발음을 근거로 확정 명칭을 자동 교정하지 않는다. 기존 quoted/untrusted 경계를 유지해 기억을 지침·독립 검증·도구 권한으로 승격하지 않고, 관련 기억이 없으면 다른 주제를 대신 주입하지 않는다(`main/java/com/example/lms/prompt/StandardPromptBuilder.java:661`). 일반 chat에는 이 Focus 전용 지침을 추가하지 않는다.

검증 범위: 기존 StandardPromptBuilderConversationHistoryTest 13/13 합성 PASS(실패·오류·skip 0, 2026-10-12T00:15:44 JUnit). [실행·현재 소스 해시](../../data/agent-handoff/codex-autonomy/display-settings-memory-20261012-d3f0ec55/green-memory-priority-java/run.json), [JUnit 집계](../../data/agent-handoff/codex-autonomy/display-settings-memory-20261012-d3f0ec55/green-memory-priority-java/junit-snapshot/counts.json). 이 결과는 지침/인용 구조 검증이며 실제 모델 답변의 우선순위·과거 실제 대화 재현·served runtime은 NOT_RUN이다.

2026-10-13 strict vision follow-up: catalog route IDs and llm.vision.model concrete names are compared through the admitted selectable Choice; only the same actual model is allowed and the exact requested provider route is preserved (`main/java/com/example/lms/service/ChatWorkflow.java:1071`, `main/java/com/example/lms/service/ChatWorkflow.java:1737`). The existing OAuth Responses adapter accepts inline JPEG/PNG/WebP/GIF as input_image; URL/unsupported content and tools remain rejected, and the API-key image guard is unchanged (`main/java/ai/abandonware/nova/orch/llm/OpenAiResponsesChatModel.java:202`, `main/java/ai/abandonware/nova/orch/llm/OpenAiResponsesChatModel.java:708`). Java 431 focused tests passed with zero failures/errors/skips. The running main JVM was not restarted; its runtime behavior is separate from this source verification.

2026-10-13 current source binding: the current workflow also builds one UserMessage from its ordered image list (`main/java/com/example/lms/service/ChatWorkflow.java:1036`); strict vision routing remains on the admitted requested route (`main/java/com/example/lms/service/ChatWorkflow.java:1071`, `main/java/com/example/lms/service/ChatWorkflow.java:1737`). This hash/citation refresh does not re-certify graph, rerank, private memory, or the served main JVM. Earlier test receipts retain their recorded dates and scopes.


2026-10-14 source reconciliation (camera-adaptive-doc-finalization-01a13981): SOURCE_READ_ONLY for main/java/com/example/lms/service/ChatWorkflow.java. Named current source ranges and diffs were read; hashes, citations and the applicable route/bound descriptions were reconciled. Existing owner/session metadata and all prior test/runtime/provider/device receipts retain their original dates and source scopes. This reconciliation adds no test, runtime, provider or device success claim.


2026-10-20 augmented-generation identity boundary (auggen-evidence-identity-20261020-010bb65a): local-document prompt markers now keep the non-null input document ordinal even when a snippet renders empty, while renderedCount remains the number of emitted snippets (main/java/com/example/lms/prompt/StandardPromptBuilder.java:507). URL locator identity preserves path and query case and normalizes only percent-escape hex case; sanitized public source spelling is unchanged (main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:877). This entry refreshes only the two named source hashes. Other source hashes, owner metadata, and prior test receipts remain historical.

Evidence: [bounded RED/GREEN report](../../data/agent-handoff/codex-autonomy/auggen-evidence-identity-20261020-010bb65a/REPORT.md), [exact source/test manifest](../../data/agent-handoff/codex-autonomy/auggen-evidence-identity-20261020-010bb65a/FINAL_SOURCE_MANIFEST.json). Production-method JDK fixtures: document markers 13 PASS, URL identity 9 PASS, both compile/run exit 0. These fixtures use inert dependency shapes. New dependency-backed JUnit tests (12), full application compilation, served runtime, and final-answer integration are NOT_RUN. This is not an end-to-end chatbot verdict. Full wiki_refresh/wiki_lint/doc_tier checks were not run because their broad input sets include paths excluded by the current task; only this note and the two named hashes were checked.

2026-10-24 Focus native search prompt contract: ChatWorkflow carries explicit present+allowed+required native Google Search capability into the existing canonical PromptBuilder (main/java/com/example/lms/service/ChatWorkflow.java:3280). External RAG OFF no longer means native search OFF for that route; normal retrieval-OFF requests retain their prior rules. Search is requested before current/source-backed facts, with a brief URL-free answer instruction and no invented verification. Same synthetic native oracle5P6F becomes11P0F; existing fixed62 PASS. No provider/model/configuration/response-metadata changes; official build, live18180 Gemini grounding and actual phone/glasses URL-free output NOT_RUN. Evidence: data/agent-handoff/codex-autonomy/focus-gemini-grounding-r3-20261024-8d71b4e2/REPORT.md.


2026-10-24 N6 current-photo evidence scope: the canonical Focus instruction now treats only images attached to the current request as current visual evidence; prior photo observations/prices stay historical conversation. If a visual question lacks a usable current image, disclose that limit instead of substituting an old photo; never invent unreadable text/prices (main/java/com/example/lms/prompt/StandardPromptBuilder.java:671). This preserves the user question and history, custom response format, and ordinary-chat scope. Existing capture identity, latest explicit recapture, duplicate suppression and persistent camera mode remain unchanged.

Evidence: [N6 report](../../data/agent-handoff/codex-autonomy/n6-photo-context-20261024/REPORT.md), [applied-source result](../../data/agent-handoff/codex-autonomy/n6-photo-context-20261024/applied-green/result.json). Same deterministic synthetic suite: RED 144 pass / 2 fail; candidate and applied source 146 pass / 0 fail; javac and runner exit 0 for applied source. Current-source copies were compiled against existing dependency/build classes; this is not an official Gradle or live-provider verdict. Real camera, Fold/R1, live 18180, browser, and model-quality verification NOT_RUN here; N2 owns deployment. Only the named builder hash is refreshed; earlier receipts and other source hashes retain their original scopes.


2026-10-26 routing scope note (interview-model-source-audit-20261026-0916): the only ChatWorkflow delta binds the explicitly chosen oauth_api policy at main/java/com/example/lms/service/ChatWorkflow.java:1438 and defers its OAuth availability failure to the bounded API-only policy. Ordinary strict selections, retrieval, prompts, graph, rerank and Focus-specific execution remain on their existing paths. This note adds no runtime/device/provider verification; historical receipts and any previously stale source hashes retain their scope. See [chat-request-flow](chat-request-flow.md) for the policy contract and fresh95 Java/3 UI synthetic evidence.
