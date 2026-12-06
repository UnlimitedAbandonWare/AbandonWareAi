# D-4 원인별 복구와 공개 추적 UI 경계

## 결론

- 검색 rescue는 empty/무근거, 401/403, 429, timeout을 구분해 대체 제공자와 쿨다운을 고른다. FactVerifier는 empty와 insufficient를 구분하지만 timeout·401/403/429이 일부 복구 사유에서 `unavailable`/`hydration_unavailable`로 합쳐진다.
- 공개 인용·UI로 UAW 내부 경험 식별자가 새는 경로는 확인되지 않았다. 서버는 allowlist·타입 검증·8,192B cap으로 trace를 자르고, UI는 관리자 게이트·DOMPurify·`textContent` 중심 렌더링을 사용한다.
- 우선 수정 설계는 FactVerifier stopReason의 timeout/Auth/Quota 세분화와 공개 trace denylist 회귀다. Gradle/JUnit·live `/chat`·provider 호출은 NOT_RUN이다.

## 검증 범위와 실행 근거

- 정적 추적 전용: 제품/스크립트 수정 0, Gradle 0, 서버 재시작 0, live paid API 0, secret/git write 0. 입력 헤더의 `AWX resource-operation-rejected` 메모는 이 파일 분석을 막지 않았다.
- `node --test src/test/js/chat-trace-ui-citation-semantics.test.cjs` -> exit 0, 6/6 pass. 공개 출처 0과 미관측, 하위상태와 최종 인용, fallback 복구 배지, `http_429` 관측 표시를 구분했다.
- 정적 스캔(`python -B -` stdin) -> exit 0: AnswerExecutionTrace 사실 문자열 294개, 검색 projection 필드 54개, `MAX_BYTES=8192`, 검색 row 12, 실행 event row 16, router outcome 12개, FactVerifier test 66개, UI test 6개, 대상 4개 파일의 `uaw.experience`/`executionExperience` occurrence 0.
- Java/JUnit은 컴파일 금지 규칙 때문에 실행하지 않았고, 테스트 파일은 계약 근거로만 읽었다.

## 원인별 복구 판정

| 원인 | 현재 동작 | 판정과 근거 |
|---|---|---|
| empty / 무근거 | rescue의 `usable()`은 `ACCEPTED && searchObserved && sources > 0`만 성공으로 본다. 검색 관측이 없거나 source 0이면 `INVALID_RESPONSE`, 늦게 끝나면 `TIMEOUT`이다. FactVerifier는 빈 최종 답변을 fail-soft+releaseBlocked로 막고, 빈 교정 응답은 `source_recheck_correction_empty`로 구분한다. | 구분됨 — `ChatSearchRescueRouter.java:47-49`, `180-185`; `FactVerifierService.java:561-568`, `1659-1668`, `3241-3253`; 테스트 계약 `FactVerifierFollowUpRecoveryTest.java:716-720`, `1053-1064`. |
| 401/403/429 | rescue는 Gemini receipt의 401/403/MISSING_CREDENTIAL을 `AUTH_FAILED`, 429/QUOTA/RATE_LIMIT를 `QUOTA_EXCEEDED`로 매핑한다. Grok는 auth/subscription이면 사실상 영구 차단, quota는 retryAt/60초, timeout/outage/invalid는 15초로 다르게 막는다. FactVerifier의 원문 hydration은 401/403/429을 access failure로 멈추지만 세 상태를 하나로 합친다. | rescue에서는 구분됨, FactVerifier에서는 부분 합산 — `ChatSearchRescueRouter.java:221-243`, `254-271`; `FactVerifierService.java:1811-1817`, `1950-1957`. |
| timeout / budget | FactVerifier는 hard timeout을 `timeout`으로 기록하고 budget exhausted를 별도로 기록한다. 그러나 attributed repair stopReason은 budget만 `source_recheck_budget_insufficient`로 세분화하고 timeout은 `source_recheck_correction_unavailable`로 떨어진다. | 원인 신호는 있으나 stopReason 손실 — `FactVerifierService.java:2234-2237`, `2294-2305`, `2325-2332`, `1659-1668`; `ChatSearchRescueRouter.java:232`. |
| insufficient verification | meta `INSUFFICIENT`는 retained-topic repair, ordinary exact subset, local attachment 순으로 복구를 시도하고 실패하면 `insufficient`를 유지한다. attributed correction의 `INSUFFICIENT`는 `source_recheck_correction_insufficient`다. 최종 게이트는 insufficient와 unknown/rejected/blank를 다른 release decision으로 처리한다. | 구분됨 — `FactVerifierService.java:1127-1141`, `1572-1590`; `ChatWorkflow.java:12884-12968`; 테스트 계약 `FactVerifierFollowUpRecoveryTest.java:279-298`, `824-827`. |
| cancellation / policy | rescue는 `CANCELLED`와 `POLICY_BLOCKED`만 검색 중단으로 취급해 두 번째 backend를 열지 않는다. | 구분됨 — `ChatSearchRescueRouter.java:33-35`, `123-138`; 테스트 계약 `ChatSearchRescueRouterTest.java:90-99`, `178-205`. |

## 공개 인용·UI 경계

- `AnswerExecutionTrace`는 “answer-scoped operational facts”만 허용한다고 선언하고, `FACTS` allowlist와 typed boolean/long/label 검증을 거쳐 `publicFacts`를 만든다. `SafeRedactor`와 정규식을 통과하지 못하는 문자열, raw query/url/authorization/providerBody 같은 비허용 필드는 projection에 없다. [선언](../../../main/java/com/example/lms/dto/AnswerExecutionTrace.java#L18) · [allowlist](../../../main/java/com/example/lms/dto/AnswerExecutionTrace.java#L169-L294) · [projection](../../../main/java/com/example/lms/dto/AnswerExecutionTrace.java#L813-L816) · [safe](../../../main/java/com/example/lms/dto/AnswerExecutionTrace.java#L872-L1008)
- 직렬화는 JSON byte 길이가 8,192를 넘으면 `null`을 반환하고, capture는 선택 metric→stage→execution event→search/tool/model row→끝 fact 순으로 줄여 encode 가능한 receipt만 남긴다. decode도 길이와 문자 classes를 다시 검사하고 `publicFacts`로 재투영한다. [cap](../../../main/java/com/example/lms/dto/AnswerExecutionTrace.java#L86) · [축소 루프](../../../main/java/com/example/lms/dto/AnswerExecutionTrace.java#L429-L469) · [encode/decode](../../../main/java/com/example/lms/dto/AnswerExecutionTrace.java#L1011-L1032)
- 공개 evidence는 본문/표현이 어긋나거나 복원 불가면 비워지고, 복원 가능할 때만 public snapshot에 남는다. trace는 최종 public evidence 수와 retrieval/prompt/final/graph 계보를 분리해 기록한다. [freeze](../../../main/java/com/example/lms/api/ChatApiController.java#L7140-L7153) · [capture](../../../main/java/com/example/lms/api/ChatApiController.java#L7156-L7293)
- `chat-trace-ui.js`의 상세 패널은 admin diagnostics 요소와 toggle이 함께 있을 때만 활성화된다. 상세 HTML는 60,000자 제한, DOMPurify tag/attr allowlist, `href/src` 금지, class 재검증, DOM-node budget을 거치고, 요약·복원 필드는 `textContent`로 쓴다. 정적 스캔에서 `.innerHTML =` 대입 0건, `textContent` 계열 33건이었다. [게이트](../../../main/resources/static/js/chat-trace-ui.js#L20-L35) · [sanitize](../../../main/resources/static/js/chat-trace-ui.js#L618-L671) · [복원 필드](../../../main/resources/static/js/chat-trace-ui.js#L1136-L1183)
- UI는 snapshot 조회 오류를 404, 401/403, 5xx, timeout, network로 나누어 표시하며, 실패를 성공 trace로 위장하지 않는다. [조회 분기](../../../main/resources/static/js/chat-trace-ui.js#L1210-L1293)
- UAW 경험 평가는 release 결정과 graph 인용 확인 뒤 outcome receipt를 내부 evaluator에 기록한다. 해당 `uaw.experience.*` key는 AnswerExecutionTrace allowlist에 없고, 대상 UI 파일에도 occurrence가 0이다. [내부 집계](../../../main/java/com/example/lms/service/ChatWorkflow.java#L6686-L6711)

## 재사용 경험과 격리 경험

- **재사용.** rescue의 provider outcome/cooldown matrix, correction empty-invalid-unavailable 구분, exact citation subset 재검증, 공개 evidence freeze, trace allowlist/cap/decode 재검증, UI admin gate와 DOMPurify boundary는 그대로 유지한다.
- **격리.** UAW experience id/selection id/score와 raw query·URL·provider body·credential·내부 panic/debug 문자열은 공개 citation과 UI에 넣지 않는다. timeout·401/403/429를 단순 `unknown`으로 재시도하는 경험도 재사용하지 않는다.

## 패치/설계 착수점

1. `FactVerifierService`에 `source_recheck_timeout`, `source_recheck_auth_or_forbidden`, `source_recheck_quota_limited` 또는 동등한 안정 라벨을 추가한다. `verifierCallFailure`의 `timeout`/`http_401`/`http_403`/`http_429`를 잃지 않고 `factVerifier.attributedRepair.stopReason`·`auxiliaryVerifierStatus`에 매핑한다. 같은 요청에서 401/403/429 재시도는 0회를 유지한다.
2. 원문 hydration의 `access_failure`를 401·403·429와 network/timeout으로 분리해 내부 진단에만 기록한다. 공개 문구는 “출처 접근 불가” 수준으로 유지하고 URL·응답 본문·credential을 넣지 않는다.
3. `upsertSummary`가 admin gate 이전에 `summary.executionTrace` 전체를 public progress projection에 넘기므로, 서버 allowlist를 전제로 하더라도 클라이언트에서 필요한 필드만 복사하는 defense-in-depth를 권장한다. [현재 연결](../../../main/resources/static/js/chat-trace-ui.js#L562-L581)
4. 회귀 계약에는 `uaw.experience`, `experienceId`, `selectionId`, raw query, provider body, authorization 문자열이 encoded trace·SSE evidence·복원 UI에 0건인지 확인하는 정적/단위 검사를 추가한다.

## NOT_RUN

- Gradle compile/test 및 Java JUnit: **NOT_RUN** — brief의 analysis/evidence mode가 Gradle을 금지했다.
- live `/chat`, SSE/browser, 서버 재시작, 실제 provider/API 호출: **NOT_RUN**.
- `.env`/`.secrets`/`auth.json` 읽기, git write: **NOT_RUN**.
- 입력의 AWX project resources 오류는 추가 AWX 호출 없이 기록만 했다. 런타임 수신/복원 검증은 **NOT_RUN**이다.
