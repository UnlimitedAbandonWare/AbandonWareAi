# D17 homepage /chat core SHA audit

## 결론 (3줄)
1. 정적 비교는 PASS: `9fa1e806...`와 `ea7fbde0...`의 tree가 모두 `b2a25e56e959675696e68b5730e55164521c14d6`이고 scoped 17/17 파일 object가 동일, diff 0건이다.
2. `/chat` 핵심 capability와 답변별 execution trace 구조는 보존됐다: facade/Workflow 위임, strict citation, fail-soft web evidence, 취소, 6채널 bounded receipt, 복원 UI, 5종 device surface가 현행 파일에 있다.
3. Gradle/live `/chat`/browser/device API 실행은 브리프 제한으로 NOT_RUN이다. 따라서 이 보고서의 완료 범위는 정적 SHA/capability 감사이며 runtime 회귀 판정은 후속 검증이다.

## 검증된 증거

### SHA/트리 비교
| 항목 | 결과 | 근거 |
|---|---:|---|
| HEAD | `9fa1e806a6f7b8137c45cef05fe67fcd1b2f6317` | `python -B scripts/codex_git_inspect.py head-rev` -> exit 0 |
| scoped diff | 0건 | `git diff --name-only ea7... 9fa1... -- <scoped paths>` -> exit 0 |
| 전체 tree | 동일 | `git diff --quiet ea7... 9fa1... --` -> exit 0, tree `b2a25e56e959675696e68b5730e55164521c14d6` |
| 작업트리/HEAD | scoped 변경 0 | `codex_git_inspect.py diff-names --path <6 scopes> --compact` -> 각 exit 0, count=0 |
| 이력 주의 | ancestor 아님 | `merge-base --is-ancestor` -> exit 1, `rev-list --left-right --count` -> 322/454, 그러나 최종 tree 동일 |

### 유지된 /chat capability
- `ChatService`는 thin facade로 `continueChat`/`ask`/`cancelSession`을 `ChatWorkflow`에 위임하고, STRICT 모드에서 strict citation을 요구한다: `main/java/com/example/lms/service/ChatService.java:60-80`, `main/java/com/example/lms/service/ChatService.java:183-190`.
- 외부 web evidence provider는 null/예외/빈 결과를 빈 컨텍스트로 fail-soft 처리하고 cancellation은 그대로 전파한다: `main/java/com/example/lms/service/ChatService.java:90-180`.
- 캐시 키는 owner/message/model/mode/search/RAG/attachment 등을 포함하고 stateful/context-dependent 요청은 캐시하지 않는다: `main/java/com/example/lms/service/ChatService.java:197-260`, `main/java/com/example/lms/service/ChatService.java:266-300`.
- `ChatWorkflow`는 OAuth route exact model selection을 강제하고, session key/trace envelope 초기화 및 취소 경로를 유지한다: `main/java/com/example/lms/service/ChatWorkflow.java:1533-1568`, `main/java/com/example/lms/service/ChatWorkflow.java:1611-1665`, `main/java/com/example/lms/service/ChatWorkflow.java:15326-15354`.
- 관계 그래프 evidence와 내부 검증이 실행 이벤트로 보고된다: `main/java/com/example/lms/service/ChatWorkflow.java:3656-3663`, `main/java/com/example/lms/service/ChatWorkflow.java:12392-12437`.

### 답변별 execution trace
- `AnswerExecutionTrace`는 answer-scoped 6채널(`facts`, `stages`, `searches`, `tools`, `modelAttempts`, `executionEvents`) record다: `main/java/com/example/lms/dto/AnswerExecutionTrace.java:18-30`.
- capture는 live/persist 공용 bounded receipt를 만들고 8,192바이트 JSON budget 안으로 축소한다; encode/decode 경계도 있다: `main/java/com/example/lms/dto/AnswerExecutionTrace.java:403-470`, `main/java/com/example/lms/dto/AnswerExecutionTrace.java:1011-1037`.
- 검색 receipt는 9개 source key를 모아 request/retrieval/search binding으로 정리한다: `main/java/com/example/lms/dto/AnswerExecutionTrace.java:563-644`.
- `safe()`는 typed boolean/count, allowlist label, hash 형식만 남기고 임의 문자열은 redactor/정규식 통과분만 허용한다: `main/java/com/example/lms/dto/AnswerExecutionTrace.java:872-1008`.
- SSE final path는 `persistenceTraceMeta`에 trace를 넣고 `withObservation`으로 final event에 포함한다: `main/java/com/example/lms/api/ChatApiController.java:4408-4413`, `main/java/com/example/lms/api/ChatApiController.java:4525-4536`, `main/java/com/example/lms/dto/ChatStreamEvent.java:128-132`.
- durable pointer의 `publicExecution` 복원과 assistant-only projection이 유지된다: `main/java/com/example/lms/api/ChatTraceSnapshotPointerPersister.java:183-196`, `main/java/com/example/lms/api/ChatTraceMetaMessageRestorer.java:231-240`, `main/java/com/example/lms/api/ChatApiController.java:8213-8249`.

### UI/device surface
- `chat-ui.html`은 trace UI를 로드하고 관리자 진단 토글/도크/Trace 상태 pill을 제공한다: `main/resources/templates/chat-ui.html:17-35`, `main/resources/templates/chat-ui.html:225-228`, `main/resources/templates/chat-ui.html:407-424`.
- `chat-trace-ui.js`는 답변별 panel, provider 상태, 근거 계보, 실행 이벤트 수를 병합하고 snapshot/session identity 변경 시 이전 관측을 지운다: `main/resources/static/js/chat-trace-ui.js:51-80`, `main/resources/static/js/chat-trace-ui.js:187-235`, `main/resources/static/js/chat-trace-ui.js:540-593`, `main/resources/static/js/chat-trace-ui.js:1136-1207`.
- device registry는 5종 surface를 우선순위로 관리하고 catalog/hubLinks를 공개한다: `main/java/com/example/lms/device/DeviceSurfaceRegistry.java:20-49`, `main/java/com/example/lms/device/DeviceSurfaceGatewayService.java:45-58`, `main/java/com/example/lms/device/DeviceSurfaceGatewayService.java:64-100`.
- web-chat은 streaming-sse/RAG/memory/tools/web-search/artifacts를 선언하고, MRBD/G2 등 compact surface는 zero-url bounded formatting을 사용한다: `main/java/com/example/lms/device/WebChatSurfaceAdapter.java:9-29`, `main/java/com/example/lms/device/MetaRaybanDisplaySurfaceAdapter.java:13-29`, `main/java/com/example/lms/device/EvenG2SurfaceAdapter.java:13-29`, `main/java/com/example/lms/device/DeviceSurfaceSupport.java:44-62`.

## Negative / counterexample
- 이력은 갈라진다(322 vs 454 commits, ancestor 아님)지만 tree hash와 diff가 같으므로 commit count만으로 regression을 주장할 수 없다.
- execution trace는 무제한 로그가 아니라 bounded public receipt다. budget 초과 시 optional facts/rows가 축소되고 `execution.events.omittedCount`로 남을 수 있다: `main/java/com/example/lms/dto/AnswerExecutionTrace.java:417-468`, `main/java/com/example/lms/dto/AnswerExecutionTrace.java:517-523`.
- `dispatchViaCoreChat`는 선언 1건만 보이고 main/java 직접 호출자는 없다. 그러나 native sync는 registry/profile을 사용하고 Even connection endpoint는 존재한다: `main/java/com/example/lms/device/DeviceSurfaceGatewayService.java:149-167`, `main/java/com/example/lms/api/NativeSyncChatRepresentation.java:265-273`, `main/java/com/example/lms/api/EvenAgentConnectionController.java:25-28`.

## NOT_RUN
- Gradle compile/focused tests: 브리프가 Gradle 실행을 금지.
- live `18180` 또는 public `/chat` SSE/browser 검증: 서버/Caddy restart 금지, live traffic 미승인.
- device endpoint 실제 HTTP 응답 및 paid/provider 동작: 브리프 범위 밖/유료 API 금지.

## 권고
1. 이번 SHA delta만으로는 제품 소스 패치를 만들지 않는다. 동일 tree이므로 rollback/backport 패치는 무의미하다.
2. 실행 창이 열리면 focused test만 실행한다: `DeviceSurfaceRegistryAndAdapterTest`, `ChatStreamExecutionReceiptTest`, `AnswerExecutionTraceDynamicRouteTest`, `DirectiveApiSseRestoreT08T11T12Test`.
3. live 검증에서는 SSE final `executionTrace`와 restored session detail의 per-answer `executionTrace`를 대조하고 `execution.events.totalCount`/`omittedCount`를 함께 확인한다.
4. `dispatchViaCoreChat`는 실제 호출 endpoint를 만들 때만 계약 테스트와 함께 연결한다. 현재는 catalog/Even/native sync 경로를 우선 검증한다.
