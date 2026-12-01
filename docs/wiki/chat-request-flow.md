---
{
  "sources": [
    {
      "path": "docs/security/VIBE_OPEN.md",
      "sha12": "5f6f6fc0b456"
    },
    {
      "path": "main/java/com/example/lms/api/ChatApiController.java",
      "sha12": "7e082fe3f9dd"
    },
    {
      "path": "main/java/com/example/lms/config/CustomSecurityConfig.java",
      "sha12": "6cbea726352e"
    },
    {
      "path": "main/java/com/example/lms/config/VectorAdminSecurityConfig.java",
      "sha12": "2b6c1abc3afe"
    },
    {
      "path": "main/java/com/example/lms/orchestration/control/RagControlPresentationBoundary.java",
      "sha12": "a53f51454519"
    },
    {
      "path": "main/java/com/example/lms/security/AdminTokenGuardFilter.java",
      "sha12": "4ac3655e9cfb"
    },
    {
      "path": "main/java/com/example/lms/security/AdminTokenGuardInterceptor.java",
      "sha12": "1a5ac2b17439"
    },
    {
      "path": "main/java/com/example/lms/security/ChatOpenSecurityConfig.java",
      "sha12": "82cd5b8d7fc9"
    },
    {
      "path": "main/java/com/example/lms/security/VectorAdminTokenFilter.java",
      "sha12": "aa7771837db4"
    },
    {
      "path": "main/java/com/example/lms/service/ChatService.java",
      "sha12": "a75901725845"
    },
    {
      "path": "main/java/com/example/lms/service/ChatWorkflow.java",
      "sha12": "cda33a58fe3e"
    },
    {
      "path": "main/java/com/example/lms/web/PageController.java",
      "sha12": "4f7de7940ba5"
    },
    {
      "path": "main/resources/static/js/chat.js",
      "sha12": "c94a572edcbc"
    },
    {
      "path": "scripts/chat_ui_stream_reader_cleanup_tests.cjs",
      "sha12": "46925926ddd3"
    },
    {
      "path": "scripts/agent_isolated_auth_verify.py",
      "sha12": "be0ad5af3445"
    },
    {
      "path": "src/test/java/com/example/lms/config/AdminTokenForceHttpsSecurityIntegrationTest.java",
      "sha12": "ed973c547a76"
    },
    {
      "path": "main/java/ai/abandonware/nova/orch/llm/OpenAiResponsesChatModel.java",
      "sha12": "7ac307615b35"
    },
    {
      "path": "src/test/java/ai/abandonware/nova/orch/llm/OpenAiResponsesChatModelTest.java",
      "sha12": "e83278f892f8"
    },
    {
      "path": "main/resources/static/js/chat-trace-ui.js",
      "sha12": "54eb09b9c39f"
    },
    {
      "path": "main/java/com/example/lms/service/rag/langgraph/RagGraphExecutor.java",
      "sha12": "622837308d86"
    },
    {
      "path": "main/java/ai/abandonware/nova/orch/aop/LlmRouterAspect.java",
      "sha12": "455285e5555b"
    },
    {
      "path": "main/java/com/example/lms/llm/gateway/FallbackAwareChatModel.java",
      "sha12": "b1ea9fd58fa3"
    },
    {
      "path": "main/java/com/example/lms/api/ChatRequestSettingsMerger.java",
      "sha12": "50ff7b91112b"
    }
  ],
  "verified_at": "2026-10-12T18:44:35.519151+00:00",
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
  "strict_vision_verification": {
    "checked_at": "2026-10-12T15:37:00Z",
    "task": "codex-lens-vision-proof-20261013-d802e777",
    "tests": 431,
    "main_runtime": "NOT_RESTARTED",
    "scope": "strict catalog model identity only; prior graph/rerank/runtime results remain historical"
  },
  "current_source_basis": "working-tree sha12; historical commit/test receipts retain their original scope",
  "camera_image_continuation_verification": {
    "task": "camera-image-continuation-20261013-ffa0d657",
    "checkedAt": "2026-10-13",
    "focusedTests": 3,
    "relatedTests": 68,
    "failures": 0,
    "errors": 0,
    "skipped": 0,
    "proof": "synthetic received HTTP bodies only",
    "goalComplete": false
  },
  "rag_llm_integration_attempt_20261025": {
    "task": "rag-llm-integrate-20261025-61f0b8",
    "state": "ROLLED_BACK_EXACT_PREIMAGES",
    "sourceFilesRestored": 7,
    "focusedPassed": 76,
    "focusedRequired": 78,
    "failedJointTests": 2,
    "runtime": "UNCHANGED_NOT_DEPLOYED",
    "scope": "Evidence of attempted integration only; no accepted product change"
  },
  "rag_llm_revision2_integration_20261025": {
    "task": "rag-llm-integrate-r2-20261025-61f0b8",
    "revision": 2,
    "sourceFiles": 7,
    "focusedFreshPass": 81,
    "focusedReuse": 0,
    "focusedFail": 0,
    "springFreshJvms": 3,
    "springTests": 5,
    "springAssertions": 83,
    "fixtureUuidWarmup": false,
    "runtime": "NOT_RUN_UNCHANGED",
    "prior78": "UNCHANGED_76P2F"
  },
  "oauth_api_policy_20261026": {
    "task": "interview-model-source-audit-20261026-0916",
    "scope": "Explicit new mode only; ordinary strict and historical verification retain their scope",
    "runtime": "NOT_RUN",
    "state": "SOURCE_ACCESS_DENIAL_PRECEDENCE_VERIFIED_NOT_DEPLOYED",
    "provider_code_followup": {
      "old": "85 PASS/1 FAIL",
      "current": "86 PASS/0 FAIL",
      "sameTestBytes": true,
      "runtime": "NOT_RUN"
    },
    "access_denial_followup": {
      "sameReviewer3": "2/1 RED -> 3/0 GREEN",
      "mixed10": "5/5 RED -> 10/0 GREEN",
      "sameImpact86": "86 PASS",
      "runtime": "NOT_RUN"
    }
  }
}
---
# 메인 chat 요청 흐름

소스 검증 상태: SOURCE_INSPECTED. 이 문서의 해시는 현재 작업 트리의 근거를 식별한다. 실행 중 JVM과 같은 소스라는 뜻은 아니다.

1. 주력 화면은 `main/java/com/example/lms/web/PageController.java:328`의 /chat 계열이며 일반·sync·SSE 진입점은 `main/java/com/example/lms/api/ChatApiController.java:1523`, `main/java/com/example/lms/api/ChatApiController.java:1465`, `main/java/com/example/lms/api/ChatApiController.java:1676`에 있다. sync와 stream은 세션 접근을 검사한다(`main/java/com/example/lms/api/ChatApiController.java:1481`, `main/java/com/example/lms/api/ChatApiController.java:1752`).
2. Graph 권한 범위를 먼저 바인딩한 뒤 continueChat을 호출한다(`main/java/com/example/lms/api/ChatApiController.java:2584`). ChatService는 기존 ChatWorkflow로 전달한다(`main/java/com/example/lms/service/ChatService.java:30`).
3. ChatWorkflow는 요청 시작·검색·프롬프트·최종 표시 입력을 각각 처리한다(`main/java/com/example/lms/service/ChatWorkflow.java:1360`, `main/java/com/example/lms/service/ChatWorkflow.java:2662`, `main/java/com/example/lms/service/ChatWorkflow.java:3598`, `main/java/com/example/lms/service/ChatWorkflow.java:5038`). 프롬프트는 PromptBuilder에 맡긴다.
4. 표시/저장 전에 controller가 한 번 투영한다(`main/java/com/example/lms/api/ChatApiController.java:2628`, `main/java/com/example/lms/api/ChatApiController.java:4783`). RagControlPresentationBoundary는 finding/plan으로 표시 결과를 판단한다(`main/java/com/example/lms/orchestration/control/RagControlPresentationBoundary.java:59`). 제어 실패의 held notice와 성공의 semantic text를 구분한다(`main/java/com/example/lms/orchestration/control/RagControlPresentationBoundary.java:150`, `main/java/com/example/lms/orchestration/control/RagControlPresentationBoundary.java:174`).
5. 실제 chat.js는 /api/chat/stream으로 보내고 예산 헤더를 넣는다(`main/resources/static/js/chat.js:7325`, `main/resources/static/js/chat.js:7213`). 표시된 근거 수를 계산하는 경계는 `main/resources/static/js/chat.js:6356`이다.

확인할 테스트: ChatApiControllerRagControlPresentationContractTest, ChatWorkflowRagControlPresentationContractTest, RagControlPresentationBoundaryTest, ChatApiControllerUtf8StreamContractTest.

동시 편집: ChatWorkflow는 codex-graphrag-rerank 세션의 대상으로 관찰됐다. 이 페이지는 작성 시점 관찰이며 새 변경 후 refresh/lint와 의미 재검증이 필요하다. HOLD 없는 응답·provider 성공·현재 served asset 일치는 별도 요청의 증거로 확인한다.

인증 검증은 다음 소유 경계를 구분한다.

- `main/java/com/example/lms/config/CustomSecurityConfig.java:39`의 force-https 조건이 활성화되면 admin chain은 관리자 경로를 매칭하고 ADMIN 역할을 요구한다(`main/java/com/example/lms/config/CustomSecurityConfig.java:68`, `main/java/com/example/lms/config/CustomSecurityConfig.java:87`). guard filter를 먼저 설치하는 경계는 `main/java/com/example/lms/config/CustomSecurityConfig.java:100`이다.
- runtime PROTO_OPEN은 `main/java/com/example/lms/security/AdminTokenGuardInterceptor.java:87`의 설정과 `main/java/com/example/lms/security/AdminTokenGuardFilter.java:29`의 요청 경계를 통해 매 요청에 proto-open ADMIN principal을 부여한다(`main/java/com/example/lms/security/AdminTokenGuardFilter.java:87`). public chat chain도 이 모드에서 guard를 설치한다(`main/java/com/example/lms/security/ChatOpenSecurityConfig.java:244`). 따라서 로그아웃 다음 요청이 다시 ADMIN이 되는 것을 로그인 성공으로 판단하지 않는다. VIBE_OPEN은 별도의 agent 판정 정책이며 Spring authentication 구현 자체가 아니다(`docs/security/VIBE_OPEN.md:11`).
- `/api/admin/vector/**`는 별도의 chain/filter 소유다(`main/java/com/example/lms/config/VectorAdminSecurityConfig.java:55`, `main/java/com/example/lms/security/VectorAdminTokenFilter.java:54`). 이 filter에는 PROTO_OPEN 우회 분기가 없고 설정 부재/잘못된 제시를 각각 거부하는 경계가 있다(`main/java/com/example/lms/security/VectorAdminTokenFilter.java:78`). dashboard 접근을 모든 관리자 API의 접근 권한으로 확대하지 않는다.
- 기존 격리 인증 검증 도구는 기본 서버 포트를 보호하고 임시 인메모리 DB·PROTO_OPEN=false로 검증한다(`scripts/agent_isolated_auth_verify.py:37`, `scripts/agent_isolated_auth_verify.py:314`, `scripts/agent_isolated_auth_verify.py:368`). 실제 계정이나 저장된 인증 상태를 읽지 않고, browser/HTTP 실행 선택도 구분한다(`scripts/agent_isolated_auth_verify.py:430`). 보호 모드 테스트의 성공은 현재 prototype 모드의 차단 성공을 뜻하지 않는다(`src/test/java/com/example/lms/config/AdminTokenForceHttpsSecurityIntegrationTest.java:35`).

2026-10-11 후속 확인: 이 갱신은 위에서 인용한 변경 소스의 의미·줄 위치를 다시 확인했다. 다른 sources의 byte hash는 유지했으며 런타임 성공이나 코드 writer의 현재 소유권을 새로 증명하지 않는다.

2026-10-11 후속: 변경된 ChatWorkflow의 인용 경계를 직접 확인해 PromptBuilder/buildInstructions/preferences/post-orchestration 줄을 갱신했다. 현재 작업 트리 hash 식별이며 served JVM/현재 통합테스트 PASS를 뜻하지 않는다. 원래186/graph-prompt1 receipt는 이후 source drift가 있어 historical PASS로 유지한다.

2026-10-11 경계 확인: compileJava+기존8테스트 PASS(실패/오류/skip0), 실행 중13입력해시 안정. RAG-only Hybrid→단일 rerank→PromptBuilder 및 source권한/fallback mock 검증이다. 이후 KGhandler/client가 새livelease에서 변경돼 최신graph입력은STALE이다. 기존graph source hash/설명을 자동 재인증하지 않는다. 실제Neo4j·servedHTTP·관계40×4품질은 이 결과로 승격하지 않는다. 영수증: [945955e1-ae1f-4826-923e-fe493834e8ae](../../data/agent-handoff/codex-autonomy/codex-graphrag-rerank-followup-03-01a650e5/verify-current-graph-boundary/run.json).

2026-10-13 strict vision follow-up: catalog route IDs and llm.vision.model concrete names are compared through the admitted selectable Choice; only the same actual model is allowed and the exact requested provider route is preserved (`main/java/com/example/lms/service/ChatWorkflow.java:1071`, `main/java/com/example/lms/service/ChatWorkflow.java:1737`). The existing OAuth Responses adapter accepts inline JPEG/PNG/WebP/GIF as input_image; URL/unsupported content and tools remain rejected, and the API-key image guard is unchanged (`main/java/ai/abandonware/nova/orch/llm/OpenAiResponsesChatModel.java:202`, `main/java/ai/abandonware/nova/orch/llm/OpenAiResponsesChatModel.java:708`). Java 431 focused tests passed with zero failures/errors/skips. The running main JVM was not restarted; its runtime behavior is separate from this source verification.

2026-10-13 current source binding: the current workflow also builds one UserMessage from its ordered image list (`main/java/com/example/lms/service/ChatWorkflow.java:1036`); strict vision routing remains on the admitted requested route (`main/java/com/example/lms/service/ChatWorkflow.java:1071`, `main/java/com/example/lms/service/ChatWorkflow.java:1737`). This hash/citation refresh does not re-certify graph, rerank, private memory, or the served main JVM. Earlier test receipts retain their recorded dates and scopes.

2026-10-13 camera image continuation: extend the existing output-limit fixture with one OAuth valid 32x32 PNG case while retaining both text variants (`src/test/java/ai/abandonware/nova/orch/llm/OpenAiResponsesChatModelTest.java:51`). The real local Responses receiver observes exactly two POSTs; both original user messages retain ordered text/image parts, byte-identical decoded PNG and exactly one image. Fresh focused3 and related68 tests passed without failures/errors/skips. This proves adapter serialization across one continuation, not real provider acceptance, Focus selected routing, physical pixels or latency. Official OpenAI [image input format](https://developers.openai.com/api/docs/guides/images-vision) checked 2026-10-13; Java17/Boot3.3.4/LangChain4j1.0.1 unchanged. [Bound evidence](../../data/agent-handoff/codex-autonomy/camera-image-continuation-20261013-ffa0d657/REPORT.md).


2026-10-14 source reconciliation (camera-adaptive-doc-finalization-01a13981): SOURCE_READ_ONLY for main/java/com/example/lms/service/ChatWorkflow.java. Named current source ranges and diffs were read; hashes, citations and the applicable route/bound descriptions were reconciled. Existing owner/session metadata and all prior test/runtime/provider/device receipts retain their original dates and source scopes. This reconciliation adds no test, runtime, provider or device success claim.

2026-10-24 Focus native search prompt contract: ChatWorkflow carries explicit present+allowed+required native Google Search capability into the existing canonical PromptBuilder (main/java/com/example/lms/service/ChatWorkflow.java:3280). External RAG OFF no longer means native search OFF for that route; normal retrieval-OFF requests retain their prior rules. Search is requested before current/source-backed facts, with a brief URL-free answer instruction and no invented verification. Same synthetic native oracle5P6F becomes11P0F; existing fixed62 PASS. No provider/model/configuration/response-metadata changes; official build, live18180 Gemini grounding and actual phone/glasses URL-free output NOT_RUN. Evidence: data/agent-handoff/codex-autonomy/focus-gemini-grounding-r3-20261024-8d71b4e2/REPORT.md.

2026-10-25 general chat response-reader lifetime (R4): the active frontend submits through `main/resources/static/js/chat.js:7295` into `main/resources/static/js/chat.js:7432`. A terminal SSE frame can precede HTTP EOF. The reader acquired at `main/resources/static/js/chat.js:7593` is now cancelled without awaiting a stalled cancellation, then its lock is released in the stream finally block (`main/resources/static/js/chat.js:7698`). Production stream/parser functions with synthetic HTTP/DOM and real Web Streams reproduce RED 0/9 and GREEN 9/9 (`scripts/chat_ui_stream_reader_cleanup_tests.cjs:97`); focused recovery/wait/reason regressions add 18 passes. This is source/mock verification only. At 00:45 UTC, live 18180 still served the prior frontend hash; browser conversation and restart integration remain NOT_RUN. The frontend/test hashes above identify the reviewed delta; prior backend/Focus/provider receipts retain their original scopes. [Bound report](../../data/agent-handoff/codex-autonomy/r4-chat-reader-20261025/REPORT.md).


2026-10-25 RAG/LLM integration attempt: the seven independently reviewed candidates were applied under exact source leases/preimages, and five changed Java files compiled once with real existing dependencies and verified class origins. The fixed focused gate produced 76 PASS /2 FAIL. Both failed cases are unchanged fresh-store OTel joint fixtures: retrieval did not enter within their3-second bound while first UUID entropy initialization was waiting; cleanup then interrupted the seed generator. An identical retry and the original N3 standalone classpath control both retained the failures. No assertion, fixture, provider or security setting was changed. Because required78 did not all pass, the guarded checkpoint restored all seven exact original source hashes. Candidate bytes, compilation, passing76 and failing2 receipts remain in the task evidence. The original META_TAG failure and actual final SSE identity gap remain open. Existing85PASS deployment, runtime classes/assets and server were unchanged. This is PARTIAL/ROLLED_BACK, not integrated or deployed. Only the listed current source hash is refreshed here; earlier receipts and unrelated stale entries keep their original scope. [Attempt evidence](../../data/agent-handoff/codex-autonomy/rag-llm-integrate-20261025-61f0b8/REPORT.md).


2026-10-25 revision2 source integration (F3): seven reviewed product files are now integrated, with81/81 focused cases freshly executed and no reused test verdicts. The actual eager Spring lifecycle initializes checkpoint UUIDs before the first request (`main/java/com/example/lms/service/rag/langgraph/RagGraphExecutor.java:135`); this run observed startup8254.0245ms including UUID8017ms, then first request224.4619ms within the unchanged4000ms budget. Initialization failure remains graph-local (`main/java/com/example/lms/service/rag/langgraph/RagGraphExecutor.java:661`), preserving ordinary fallback and configured mode. Original parent/cancellation joint bodies passed inside the real Spring-started JVM; OFF and failure ran in separate fresh JVMs. No fixture-owned UUID warmup was used. Optional overview failure is isolated while explicit provider receipts reach the overview (`main/resources/static/js/chat.js:6398`); absence and multiple attempts remain explicit (`main/resources/static/js/chat-trace-ui.js:103`). Source integration is verified; live18180, finalSSE identity, full Boot/readiness and lazy/OFF-to-PRIMARY transitions remain NOT_RUN. Earlier78=76P2F rollback history above is immutable. No runtime/deployment/configuration/provider/model changes occurred. [Revision2 integration evidence](../../data/agent-handoff/codex-autonomy/rag-llm-integrate-r2-20261025-61f0b8/REPORT.md).


2026-10-26 explicit OAuth/API-only policy: the new oauth_api mode preserves the selected OAuth primary and authorizes exactly one eligible external API after a typed, output-free rejection. Existing strict selections still stop on failure; stored local/API choices are not migrated. The request carries the explicit mode (main/resources/static/js/chat.js:7239), the merger retains exact selection (main/java/com/example/lms/api/ChatRequestSettingsMerger.java:54), and request-local authorization is bound at main/java/com/example/lms/service/ChatWorkflow.java:1438. The existing aspect selects API candidates only (main/java/ai/abandonware/nova/orch/aop/LlmRouterAspect.java:160); local providers and loopback endpoints are excluded. The opt-in rejection gate keeps partial output, output-token observations, cancellation, scope/owner mismatch and uncertain execution terminal (main/java/com/example/lms/llm/gateway/FallbackAwareChatModel.java:635). The fixed10-case oracle changed from4 PASS/6 FAIL to10 PASS, and fresh focused Java95 and UI3 passed. Existing UI24 retains the same baseline22 PASS/2 FAIL. Source only: no model call, credential operation, restart or deployment; parent-confirmed revision12 remains OAuth strict. [Evidence](../../data/agent-handoff/codex-autonomy/interview-model-source-audit-20261026-0916/REPORT.md).


2026-10-26 policy follow-up: the additional provider-code test is RED (85 PASS/1 FAIL in the86-case composition). An HTTP403 with invalid_authorization_context currently permits API fallback in the opt-in mode; filter owner/scope provider codes in FallbackAwareChatModel before enabling or deploying oauth_api. Ordinary strict and the parent-confirmed live revision12 are unchanged. Earlier95 PASS describes its narrower test set, not completion of this new fence.


2026-10-26 provider-code follow-up: the previous86-case RED is retained above as historical evidence. Five lines in main/java/com/example/lms/llm/gateway/FallbackAwareChatModel.java:643 now keep account/scope/capability and unknown non-null provider codes terminal in the opt-in policy. The identical86 test identities and unchanged test/runner bytes pass86/86. The fresh compiled module and source hashes, backup and released lease are in the linked task REPORT.md and PROVIDER-FENCE-FINAL.json. The prior10/95/UI3 receipts retain their original source scope; actual provider/device/runtime activation remains NOT_RUN and the parent-confirmed OAuth strict revision12 is unchanged by this lane.


2026-10-26 access-denial review follow-up: the opt-in policy no longer uses the shared quota set as its authorization allowlist because that set includes blocked_api_access. Explicit typed denial codes now take precedence across the bounded cause chain in main/java/com/example/lms/llm/gateway/FallbackAwareChatModel.java:638. The identical reviewer3 changed2/1 RED to3/0 GREEN, mixed denial/quota10 changed5/5 to10/0, and unchanged impact86 passed86/86. Normal quota/rate admission remains; denial plus quota is fail-closed. Prior failure/GREEN receipts remain historical and immutable. Actual model/auth/runtime activation is NOT_RUN. Current proof is in the task ACCESS-DENIAL-FINAL.json linked from REPORT.md.


## C15 scoped source integration — 2026-10-27

C14 R2 carries typed vector observations through the existing stream adapter and trace UI. Only registered owner/execution bindings with coherent store counts promote a known result; missing, foreign or contradictory observations remain UNKNOWN. C4 R2 keeps recent safe receipts from all four search providers within the existing cap32. Canonical checks: binding31, Java21, UI45 and combined provider37, with synthetic context/DOM. Whole Spring/SSE and live main /chat behavior are NOT_RUN.

- Current scoped source: [main/resources/static/js/chat-trace-ui.js:154](../../main/resources/static/js/chat-trace-ui.js); SHA256 `b12c40d9a849e55f54929561ef575fee1600168020b9a64abf278eb42f9004f4`. Frontmatter: preserved pre-existing stale metadata.
- Current scoped source: [main/resources/static/js/chat.js:6437](../../main/resources/static/js/chat.js); SHA256 `71a30d9f130d1e23db4e4ac12d5fcd674cee4eb58a6bd10d38aa8a3a3820bfb1`. Frontmatter: preserved pre-existing stale metadata.

Only this addendum and explicitly matched owned preimage hashes are refreshed. Earlier page-wide verification dates, unrelated stale metadata and original failure records are retained. [Integration/recovery evidence](../../data/agent-handoff/codex-autonomy/c15-repairs-20261026/C15/final/REPORT.md).
