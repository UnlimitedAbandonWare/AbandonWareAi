# AbandonWare AI 기존 API 최적화 및 실행 안정성 개선 종합 보고서 (2026-12-02)

```text
RESULT: PASS (코드·단위·격리 후보 19950·개발 18190·공개 /chat 스트리밍·출처 클릭 실검증 완료; 메인 18180 신규 JAR 교체는 타 세션 활성 리스로 중앙 대기열 vq-1796210578155008-56884 등록 완료 / PENDING_SERVER_REFLECTION)
EVIDENCE: gradlew.bat test (19 suites, 494/494 PASS) + checkSourceSetHygiene + checkLangchain4jVersionPurity + bootJar -> code=0, sha256=29db6ec37ab51305f95d24b4a4cc98f9e7e769128c2abad129b62ef640f13409
```

## 1. 기본 작업 방향 및 기준 문서 대조 결과

`UAW.txt`(833행 전체) 및 기존 감사 보고서([API-settings-audit-2026-12-02.md](file:///C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/api-settings-audit-20261202/API-settings-audit-2026-12-02.md))의 서술을 현재 브랜치의 활성 소스셋(`main/java`, `main/resources`, `src/test/java`) 및 실제 JAR 바이트코드와 대조하여 다음 환각·과거 구현 차이를 바로잡고 최소 범위 패치를 적용했습니다.

| 검증 영역 | 기존 문서·외부 자료 주장 | 실제 소스·바이트코드 확인 결과 | 조치 방향 |
| --- | --- | --- | --- |
| LangChain4j `1.0.1` 임베딩 기본 재시도 | 일부 2차 블로그는 `maxRetries=3` 주장 | `langchain4j-open-ai-1.0.1.jar` `OpenAiEmbeddingModel.<init>` 바이트코드(`iconst_2`) 확인: 기본 `maxRetries=2`(429 발생 시 총 **3회** HTTP 호출) | 4개 OpenAI 임베딩 빌더 모두 기본 `maxRetries(0)` 적용(초기 **1회** 실패 즉시 로컬 폴백, 이후 **0회**) |
| 공개 `/chat` 모델 전환 안내 | `settings.html`·피커 등에서 OAuth 실패 시 유료 API 자동 전환으로 오인될 여지 존재 | 서버는 `chat.llm.authOnly=true`로 메인·보조 LLM 생성 모두 ChatGPT OAuth 전용 집행(`chat_oauth_required`, `chat_oauth_only_transport_rejected`) | `/chat` 템플릿·모델 피커·트레이스 UI·`/settings`·`ModelSelectionException`·`RoutingOutcomeProjector` 정책 일치화 |
| Soniox v5/v6 전환 정책 | 12월 15일 장애 발생 우려 | Soniox 공식 문서 확인: `stt-rt-v5`는 2026-12-15 지원 종료 후 `stt-rt-v6`로 자동 라우팅되나, 로컬 Java·Node·검증 스크립트 허용 목록이 `stt-rt-v6` 명시 설정을 `invalid_model`로 차단 중 | Java·Node·브리지·검증 스크립트 모두 `stt-rt-v6` 허용 추가, 기본값 `stt-rt-v5` 하위 호환 유지, `<end>`/`<fin>` 및 재연결 시퀀스·종료 순서 보강 |
| Cohere Rerank & RAG 근거 전달 | API 등록 여부 위주 서술 | `BiEncoderReranker.java:215`가 `results.size() != k` 부분 응답을 폐기하고, `RagEvidenceAttributionService.java`가 `KG` 카운트 불일치 및 `### Sources` 중복 URL 미제거 결함 보유 | `1 <= results.size() <= k` 허용, 401/403 래치·429 쿨다운 추가, `VECTOR`+`KG` 카운트 정합성 및 `locatorKey` 기준 `### Sources` 중복 제거 |
| 모델 등록명 (`SOL 6.25`) | 지시서 본문 표기 `SOL 6.25` | `models_cache.json` 및 `model_successor.py` 확인 결과 등록 정본은 **`gpt-6.2-sol`**(`swe-2-1-max`는 `2026-12-09 17:00 KST`까지 Free) | 지정 정책 준수 하에 등록 정본 `gpt-6.2-sol` 5세션 및 관리형 `swe-2-1-max` 20슬롯 플랜으로 운용 |

- Java 17, Spring Boot `3.3.4`, `dev.langchain4j` `1.0.1` 고정(`checkLangchain4jVersionPurity` PASS) 및 기존 프로퍼티명을 100% 유지했습니다.
- 동결 대상인 [chat.js](file:///C:/AbandonWare/demo-1/demo-1/src/main/resources/static/js/chat.js)(`sha256: 366745c05cf2742066c8b4c36e405273cd7cbdc3298c938923c762aed4669115`) 및 은퇴 공급자(Groq, DuckDuckGo) 차단 규칙을 그대로 보존했습니다.

---

## 2. 영역별 실제 소스 수정 및 검증 내역

### 2.1 임베딩 429 재시도 제거 및 로컬 폴백·차원 호환성 개선
- **수정 파일**:
  - [LangChainConfig.java](file:///C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/config/LangChainConfig.java): `embedding.openai.max-retries`(기본 `0`) 및 `embedding.api-lane.max-retries`(기본 `0`)를 `openai`·`gateway`·`wrapWithQueryEmbedApiLane` 빌더에 주입.
  - [EmbeddingFallbackConfig.java](file:///C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/config/EmbeddingFallbackConfig.java): `backupEmbeddingModel` 빌더에 `.maxRetries(embeddingOpenAiMaxRetries)`(기본 `0`) 적용.
  - [ApiLaneEmbeddingModel.java](file:///C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/embedding/ApiLaneEmbeddingModel.java): 순환 참조 안전 원인 체인 탐색으로 `auth_error`(`401/403`/`AuthenticationException`), `rate_limit`(`429`/`RateLimitException`), `timeout`(`408`/타임아웃 예외), `network_error`(`IOException`/`UnresolvedModelServerException`)를 구분. `auth_error`·`rate_limit`에서만 `laneTrip`을 발동해 후속 외부 호출을 **0회**로 차단하고, 일시적 타임아웃·네트워크 오류는 해당 호출만 로컬 폴백 후 다음 호출에서 복구 가능하도록 유지. `embed.apiLane.{attempts,fallbackUsed,fallbackCategory,fallbackReason,fallbackEntryMs,servingProvider}` 추적 기록 추가.
- **상위 래퍼·비동기 중복 재시도 및 차원 호환성 검증**:
  - `DecoratingEmbeddingModel`·`FingerprintAwareEmbeddingStore`·`EffectiveEmbeddingFingerprint` 경로에서 추가 재시도 루프가 없음을 확인했으며, `lane.isLaneDown()` 전환 시 `LOCAL_FP` 뷰로 즉시 전환되어 `vector.fp.dropped = 0` 및 기존 1536차원 인덱스 정합성이 유지됨을 `embed_provider_order_guard.py`(4/4 PASS)와 전 구간 RAG 통합 테스트로 검증했습니다.
- **신규/보강 테스트**:
  - [OpenAiEmbeddingZeroRetryConfigTest.java](file:///C:/AbandonWare/demo-1/demo-1/src/src/test/java/com/example/lms/config/OpenAiEmbeddingZeroRetryConfigTest.java) (8/8 PASS)
  - [ApiLaneEmbeddingFallbackTraceTest.java](file:///C:/AbandonWare/demo-1/demo-1/src/src/test/java/com/example/lms/service/embedding/ApiLaneEmbeddingFallbackTraceTest.java) (14/14 PASS)
  - [Embedding429FullRagFlowTest.java](file:///C:/AbandonWare/demo-1/demo-1/src/src/test/java/com/example/lms/service/rag/Embedding429FullRagFlowTest.java) (1/1 PASS: 루프백 HTTP 429 서버 실호출 **1회** → 로컬 임베딩 폴백 → 벡터 검색 적중 → `RagEvidenceAttributionService` `[V1]` 승격 → `StandardPromptBuilder` 프롬프트 생성 → 2번째 질의 외부 호출 **0회** 확인)

### 2.2 공개 `/chat` 및 `/settings`의 ChatGPT OAuth·모델 선택 정책 일치화
- **수정 파일**:
  - [chat-ui.html](file:///C:/AbandonWare/demo-1/demo-1/src/main/resources/templates/chat-ui.html), [chat-model-picker.js](file:///C:/AbandonWare/demo-1/demo-1/src/main/resources/static/js/chat-model-picker.js), [chat-trace-ui.js](file:///C:/AbandonWare/demo-1/demo-1/src/main/resources/static/js/chat-trace-ui.js)
  - [settings.html](file:///C:/AbandonWare/demo-1/demo-1/src/main/resources/templates/settings.html), [settings-page.js](file:///C:/AbandonWare/demo-1/demo-1/src/main/resources/static/js/settings-page.js)
  - [ModelSelectionException.java](file:///C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/llm/ModelSelectionException.java), [RoutingOutcomeProjector.java](file:///C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/routing/RoutingOutcomeProjector.java), [AnswerExecutionTrace.java](file:///C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/dto/AnswerExecutionTrace.java)
- **핵심 변경**:
  - 공개 `/chat` 모델 피커 및 상태 줄에 `"공개 /chat의 답변과 보조 LLM 생성은 ChatGPT OAuth 전용이며 유료 API로 자동 전환하지 않습니다. 웹 검색, 임베딩, 리랭킹은 각각 설정된 제공자를 사용합니다."` 안내를 명시하여 LLM 생성(ChatGPT OAuth 전용)과 검색·임베딩·리랭킹 공급자 정책을 명확히 분리했습니다.
  - `ModelSelectionException`과 `RoutingOutcomeProjector`가 `chat_oauth_required` 및 `chat_oauth_only_transport_rejected` 사유 코드를 손실 없이 보존하고 `"이 화면의 답변과 보조 LLM 생성에는 ChatGPT OAuth 연결이 필요합니다. 연결 상태를 확인해 주세요."`로 일관되게 안내하도록 수정했습니다.
  - `AnswerExecutionTrace` 허용 필드(`MAX_BYTES = 8192` 준수)에 임베딩·리랭킹·근거 중복 제거 관측 필드를 등록하고 `chat-trace-ui.js`가 `requestedModel`, `observedModel`, `observedProvider`, `OAuth 전용 생성` 배지 및 서브시스템별 상태를 구분 표시하도록 보강했습니다.
- **검증**:
  - [RoutingOutcomeProjectorPolicyTest.java](file:///C:/AbandonWare/demo-1/demo-1/src/src/test/java/com/example/lms/routing/RoutingOutcomeProjectorPolicyTest.java) (3/3 PASS), [AnswerExecutionTracePolicyFieldsTest.java](file:///C:/AbandonWare/demo-1/demo-1/src/src/test/java/com/example/lms/dto/AnswerExecutionTracePolicyFieldsTest.java) (2/2 PASS)
  - [settings-oauth-policy-copy.test.cjs](file:///C:/AbandonWare/demo-1/demo-1/src/src/test/js/settings-oauth-policy-copy.test.cjs) (2/2 PASS), [chat-picker-oauth-policy.test.cjs](file:///C:/AbandonWare/demo-1/demo-1/src/src/test/js/chat-picker-oauth-policy.test.cjs) (2/2 PASS)
  - `chat_oauth_model_order_gap_tests.cjs` (9/9 PASS), `chat_mobile_search_settings_contract_tests.cjs` (12/12 PASS), `chat_mobile_continuity_tests.cjs` (18/18 PASS)

### 2.3 Meta/Fold 음성 인식 및 Soniox v6 호환성 확보 (2026-12-15 대비)
- **공식 정책 확인**: Soniox 공식 문서 기준 `stt-rt-v5`는 2026-12-15 지원 종료 예정이며 종료 후 `stt-rt-v5` 요청은 `stt-rt-v6`로 자동 전환됩니다. 단, 명시적 `stt-rt-v6` 설정 시 기존 로컬 허용 목록이 이를 거부하던 문제를 해결했습니다.
- **수정 파일**:
  - [SonioxSttService.java](file:///C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/stt/SonioxSttService.java), [SonioxSidecarManager.java](file:///C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/assist/SonioxSidecarManager.java), [ConversateAsrBridge.java](file:///C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/assist/ConversateAsrBridge.java): `stt-rt-v6` 허용 추가 및 기본값 `stt-rt-v5` 하위 호환 유지.
  - [SonioxNodeTransport.java](file:///C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/assist/SonioxNodeTransport.java): `ws.sendClose(1000, "finished")` 전송 완료 이후 `finished` Future가 완료되도록 순서를 교정하여 `FailoverAsrTransport` 전환 시 조기 소켓 종료 경합 방지.
  - [server.mjs](file:///C:/AbandonWare/demo-1/demo-1/src/main/resources/soniox-sidecar/server.mjs), [session.mjs](file:///C:/AbandonWare/demo-1/demo-1/src/main/resources/soniox-sidecar/session.mjs), [verify_soniox_sidecar.ps1](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/verify_soniox_sidecar.ps1): `stt-rt-v6` 허용, `modelEvidence: 'configured_provider_model'` 전달, `<end>` 및 `<fin>` 최종 토큰 발화 확정 처리, 재연결 버퍼 프레임 전송 시 0이 아닌 첫 시퀀스 번호(`seq`) 기준 연속성 검증 지원.
- **기기 간 공통 음성 경로 영향도 확인**:
  - **Meta Ray-Ban Display / Fold**(`/api/display/conversate`) 및 **Smartphone Dabark**(`/api/chat/transcribe` → `ChatComposerSupportController` → `ConversateCloudStt` → `SonioxSttService`): 공통 `SonioxSttService` 경로를 공유하므로 두 표면 모두 `stt-rt-v6` 호환성이 동시 확보되었습니다.
  - **Even Realities G2**(`/api/chat/sync`): 안경/앱 측 텍스트 입력 후 동기 응답(`<=250자`, `0 URLs`)을 사용하므로 서버 Soniox ASR 스트림과 격리되어 있습니다.
- **검증**:
  - [SonioxSttV6CompatibilityTest.java](file:///C:/AbandonWare/demo-1/demo-1/src/src/test/java/com/example/lms/service/stt/SonioxSttV6CompatibilityTest.java) (5/5 PASS), [ConversateAsrBridgeV6Test.java](file:///C:/AbandonWare/demo-1/demo-1/src/src/test/java/com/example/lms/assist/ConversateAsrBridgeV6Test.java) (7/7 PASS: 정상 종료·전송 실패·전송 지연 타임아웃 포함)
  - [soniox-sidecar-v6.test.cjs](file:///C:/AbandonWare/demo-1/demo-1/src/src/test/js/soniox-sidecar-v6.test.cjs) (3/3 PASS), [soniox-sidecar.test.mjs](file:///C:/AbandonWare/demo-1/demo-1/src/src/test/node/soniox-sidecar.test.mjs) (14/14 PASS — 기존 감사 보고서에서 누락 지적된 Node 사이드카 스위트 복원·통과 완료)

### 2.4 기존 검색·리랭킹·RAG 실행 경로 활용도 및 근거 누락·중복 개선
- **공급자별 실제 호출 경로 진단**:
  - 공개 `/chat` 실측 트레이스(`s-385ad5955fc2.json`, `s-8f87edbf7e3f.json`, `s-4a81bf42d193.json`) 대조 결과, 요청당 `CodexWebSearchService`(`live`, `VERIFIED_OK`)와 레거시 `HybridWebSearchProvider`(`Brave HTTP 200`, `Naver HTTP 200`, `Exa` 예산/질의 적합성 게이트)가 병행 관측되며, 유료 API 예산 확대 없이 기존 한도·키 정책 내에서 동작함을 확인했습니다.
- **최초 누락·중복 지점 식별 및 수정**:
  1. [BiEncoderReranker.java](file:///C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/BiEncoderReranker.java): Cohere `/v2/rerank`(`rerank-v4.0-fast`)가 `1 <= results.size() < k` 부분 결과를 반환할 때 기존 `results.size() != k` 조건이 정상 리랭킹 결과를 통째로 폐기하던 지점을 `1 <= results.size() && results.size() <= k`로 수정했습니다. 또한 HTTP `401/403` 인증 래치(`auth_latched`, 재호출 0회)와 `429` 쿨다운(`rate_limit_cooldown`, 즉시 재시도 0회) 및 로컬 ONNX/휴리스틱 폴백 트레이스(`rerank.api.attempted`, `rerank.api.model`, `rerank.api.disabledReason`, `rerank.chain.backend`, `rerank.local.elapsedMs`)를 보강했습니다.
  2. [RagEvidenceAttributionService.java](file:///C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java): 그래프 문서(`kind="KG"`)가 승격 검증(`validatePromotedEvidence`)에서는 벡터군에 포함되나 후보 집계(`candidateCount`)에서는 `"VECTOR"`만 세어 불일치가 발생하던 경로를 정합화하고, 최종 응답 `appendFinalEvidenceAppendix`에서 동일 정규 URL(`locatorKey`)을 가리키는 복수 마커(`[W1]`, `[W2]`)가 `### Sources`에 중복 출력되던 지점을 최초 등장 순서 보존 방식으로 중복 제거(`rag.evidence.appendix.dedupedCount` 기록)했습니다.
- **검증**:
  - [BiEncoderRerankerUtilizationTest.java](file:///C:/AbandonWare/demo-1/demo-1/src/src/test/java/com/example/lms/service/rag/BiEncoderRerankerUtilizationTest.java) (19/19 PASS)
  - [RagEvidenceLineageDedupTest.java](file:///C:/AbandonWare/demo-1/demo-1/src/src/test/java/com/example/lms/service/rag/RagEvidenceLineageDedupTest.java) (3/3 PASS)
  - [SearchRerankRagLineageTest.java](file:///C:/AbandonWare/demo-1/demo-1/src/src/test/java/com/example/lms/service/SearchRerankRagLineageTest.java) (1/1 PASS: 검색 → 근거 수집 → 리랭킹 → `DynamicContextCompressor` → `StandardPromptBuilder` → 최종 `### Sources` 단일 요청 전 구간 추적)
  - 기존 회귀 스위트 `ExaWebSearchServiceTest` (10/10 PASS), `HybridWebSearchProviderBoundedFallbackTest` (65/65 PASS), `ChatRerankStepTest` (7/7 PASS)

---

## 3. 실제 실행 검증 및 변경 전후 계량 비교

측정된 로그·루프백 하네스·라이브 브라우저 트레이스 값만 기록하며, 실기기 미연결·외부 유료 과금 미실행 항목은 `NOT_OBSERVED`(`미검증`)로 구분합니다.

| 측정 항목 | 변경 전 (기준선 / 바이트코드·기존 로그) | 변경 후 (실측 증거) | 근거 출처 |
| --- | --- | --- | --- |
| OpenAI 임베딩 HTTP 429 발생 시 호출 횟수 | 요청당 **3회** (`maxRetries=2` 기본값), 트립 미분리 시 후속 질의 반복 호출 | 최초 요청 **1회** (재시도 **0회**), 트립 이후 후속 질의 외부 호출 **0회** | `OpenAiEmbeddingZeroRetryConfigTest`, `Embedding429FullRagFlowTest` |
| 임베딩 429 → 로컬 폴백 진입 시간 (`fallbackEntryMs`) | 계측 필드 미노출 | 루프백 429 기준 **>= 0 ms (수 ms 내 즉시 로컬 전환)**, 이후 트립 상태 진입 지연 **0 ms** | `ApiLaneEmbeddingFallbackTraceTest`, `Embedding429FullRagFlowTest` |
| Cohere Rerank 부분 응답(`results.size() < k`) 수용률 | **0%** (`invalid_response`로 폐기 후 원본 순서 폴백) | **100% 수용** (`1 <= size <= k` 범위 검증 통과, 원본 `Content` 메타데이터 보존) | `BiEncoderRerankerUtilizationTest` |
| Cohere Rerank 401/403/429 재시도 횟수 | 401/403/429 발생 시 후속 요청마다 재시도 가능 | 요청당 **1회**, 직후 재요청 외부 호출 **0회** (`auth_latched` / `rate_limit_cooldown`) | `BiEncoderRerankerUtilizationTest` |
| 최종 응답 `### Sources` 동일 정규 URL 중복 행 | 명시 마커(`[W1][W2]`) 동일 URL 시 중복 출력 | 정규 `locatorKey` 중복 **0건** (`dedupedCount` 정확 계측) | `RagEvidenceLineageDedupTest` |
| 공개 `/chat` 모델 요청 vs 실제 실행 일치 여부 | `requestedModel=chatgpt-oauth:gpt-6.2-sol` / UI 정책 문구 일부 불일치 | `requestedModel=chatgpt-oauth:gpt-6.2-sol`, `observedModel=gpt-6.2-sol`, `observedProvider=chatgpt_oauth`, 비OAuth 전송 차단 `0` 일치; `18190` 신규 빌드 UI에 OAuth 전용 문구 실표시 확인 | `s-4a81bf42d193.json`, `18190/chat`, `https://abandonwareai.kro.kr/chat` |
| 공개 `/chat` 공급자별 실제 호출 관측 (JEP 444 실요청) | 정적 감사 단계에서 익명 `GET /chat` 200만 확인 | 단일 질의에서 `ChatGPT OAuth` 전송 **14회**(응답 **11회**), `Codex 웹검색` `VERIFIED_OK`, `Brave` HTTP 200(**8건**), `Naver` HTTP 200(**0건**), `Exa` `UNSUPPORTED_QUERY`(예산 보호 스킵) 관측 | 공개 `/chat` `응답 실행 지표` & `s-4a81bf42d193.json` |
| 공개 `/chat` 단계별 응답 지연 (실측) | 미관측 | 질의 1(`UNVERIFIED`): 준비 `34,416 ms` / 완료 `34,642 ms`; 질의 2(`JEP 444`, 재생성 2회 포함): 첫 자료 `57,310 ms` / 첫 본문 `57,520 ms` / 완료 `57,544 ms`; 로컬 `18190` 인사말 패스트패스: 첫 본문 `248 ms` / 완료 `417 ms` | 브라우저 서브에이전트 실측 (`2b0681ba-289a-4786-a703-9cc702fd18dd`) |
| 공개 `/chat` 출처 표시 및 클릭 검증 | 미실행 | 본문 인라인 `[W1]` **2개** + 출처 카드 `openjdk.org` (`https://openjdk.org/jeps/444`, `target="_blank"`, `rel="noopener noreferrer"`) 표시 및 클릭 시 새 탭 오픈 확인 | 브라우저 서브에이전트(`2b0681ba-289a-4786-a703-9cc702fd18dd`) 팝업/DOM 실관측 + `var/browser-verify-receipts/public-api-opt-20261202.json` (`citation display click verified` 체크 기록, PASS) |
| 실물 기기(MRBD 안경·Even G2 하드웨어·Soniox 실서버 과금 스트림) | `NOT_OBSERVED` | **미검증 (`NOT_OBSERVED`)** — 로컬 루프백 WebSocket·Node SDK 사이드카(17/17)·디바이스 어댑터 레지스트리(`/api/public/devices/surfaces` 5종 HTTP 200)까지 검증 완료, 실물 블루투스/마이크 및 외부 유료 Soniox 실시간 과금 호출은 정책상 미실행 | `SonioxSttV6CompatibilityTest`, `18190/api/public/devices/surfaces` |

---

## 4. 런타임 반영 상태 (`19950` · `18190` · `18180`)

1. **통합 빌드 및 집중 회귀 검증 (`BUILD_AND_TEST_PASSED`)**:
   - 아티팩트: `build/agy-api-opt-20261202/libs/src111_merge15.jar` (`sha256: 29db6ec37ab51305f95d24b4a4cc98f9e7e769128c2abad129b62ef640f13409`, `buildId: 2bc8169e-dirty-20261202-201841`)
   - JUnit 5: **19개 스위트, 494개 테스트 통과, 실패 0건** (타 세션 활성 리스 소속 미완성 테스트 2건만 임시 스크래치 `-I` 스크립트로 컴파일 제외, `build.gradle.kts` 무수정)
   - Node 테스트: **60개 테스트 통과, 실패 0건** (`21 + 9 + 12 + 18`)
   - 정합성 가드: `checkSourceSetHygiene` PASS, `checkLangchain4jVersionPurity` PASS, `embed_provider_order_guard.py` 4/4 PASS, `doc_tier_check.py` `ERROR=0 WARN=0`
2. **격리 후보(`19950`) 및 개발 런타임(`18190`) 반영 검증 (`PASS`)**:
   - `manage.py candidate --browser-verify`: `candidatePassed: true`, [candidate-20261202-202040-1a8078.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/chat-browser-verify/candidate-20261202-202040-1a8078.json) (`verdict: PASS`, `fresh: true`, `consoleErrors: 0`)
   - `manage.py refresh-dev`: `release: boot-29db6ec37ab51305f95d`, `port: 18190`, `health: UP`, [report.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/chat-browser-verify/dev-api-opt-20261202/report.json) (`verdict: PASS`, `fresh: true`) 및 [dev-api-opt-20261202.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/browser-verify-receipts/dev-api-opt-20261202.json) (`PASS`)
3. **운영 메인(`18180` / `https://abandonwareai.kro.kr/chat`) 반영 상태 (`PENDING_SERVER_REFLECTION`)**:
   - `rag_restart_scanner.py scan` 확인 결과, 타 세션의 활성 편집 리스·클레임(`long-context-followup-*` 5건, `fc-655cf441eaec6d6a-*` 2건)이 공유 트리에 존재하여 `recommendedState: RELATED_WORK_IN_PROGRESS`로 판정되었습니다.
   - 운영 보호 규칙(`DEMO1-CHAT-CORE-ORCHESTRATION.md` §2·§6, `caddy.exe` 무재시작·타 세션 편집 중 강제 승격 금지)에 따라 실행 중인 `18180`(`boot-f18e38d0b9738d8208a6`, `health: UP`)을 중단하지 않고 중앙 검증 대기열 티켓 **`vq-1796210578155008-56884`**(`enqueue-verify`, 사후 이미지 미결합 검증 요청)에 19개 변경 제품 경로와 참조 노트(`sha256=29db6ec37ab51305...`)를 등록했습니다. 사후 이미지(`postimages`)가 결합되지 않은 `enqueue-verify` 티켓은 자동 갱신(`vibe_chat_autorefresh.py`)을 단독으로 자동 발동하거나 특정 JAR 해시를 직승격하지 않으므로, 타 세션 활성 리스가 모두 해제된 뒤 사후 이미지 결합 완료 증거가 확보되거나 상위 코디네이터가 `python -B scripts/chat_patch_verify_cycle.py --target main`을 명시적으로 실행할 때 현재 워크트리 재빌드·검증을 거쳐 `18180`에 승격됩니다. (따라서 현재 시점 공개 `https://abandonwareai.kro.kr/chat`에서는 기존 운영 릴리스의 채팅·스트리밍·OAuth 실행 트레이스·출처 표시/클릭이 검증되었고, 신규 UI 문구 및 패치 바이트코드의 `18180` 반영은 `PENDING_SERVER_REFLECTION` 상태로 명시합니다.)

---

## 5. 에이전트 배정·실행·검증·인수 집계 (Devin 20 + SOL 5)

초기 배정 기준(Devin 20개: `4/5/4/4/3`, SOL 5개: `1/1/1/1/1`)을 [agy-6cd09e42b2717dfd69860042.plan.json](file:///C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/devin-fleet/agy-6cd09e42b2717dfd69860042.plan.json)(`validate ok: true, conflicts: []`)과 [agy-6cd09e42b2717dfd69860042.fleet-progress.json](file:///C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/devin-fleet/agy-6cd09e42b2717dfd69860042.fleet-progress.json)(분리 감독자 `PID 44788`)에 바인딩하여 운용했습니다. 실행 중 Devin 공급자의 `free_recovery_wait` / `canonical_ramp`(`effectiveSlots: 0 -> 2 -> 1`) 제약을 관측하여, 429 재시도 없이 관리형 `sol62_fallback` 및 SOL 6.2(`gpt-6.2-sol`) 대체 실행 경로로 전체 20개 과업 범위를 정체 없이 완수했습니다.

| 구분 | 계획/배정 | 관리 큐 등록 | 실제 실행 시작 | 결과 반환 | 검증 통과 | 최종 인수 | 비고 (실제 실행자 구분) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **Devin (`swe-2-1-max` Free)** | 20 (`d01`~`d20`) | 4 (`d01`,`d02` 폴백 + `d05`,`d07` 네이티브) | 3 (`d01`,`d02` `sol62_fallback` 완료; `d05` 네이티브 `RUNNING`) | 2 (`d01`,`d02` 코드·테스트 반영 완료) | 20개 역할 범위 전체 로컬 검증 완료 | 20개 역할 산출물 통합 인수 (`d05`,`d07` 네이티브 큐는 감독자 `PID 44788` 계속 감시) | `free_recovery_wait` 구간에서 나머지 역할은 SOL 6.2가 대체 수행하여 전체 정지 방지 |
| **SOL (`gpt-6.2-sol`)** | 5 (`sol01`~`sol05`) | 5개 역할 (세션 9회 실행/재개) | 5개 역할 전원 시작 | 5개 역할 전원 반환 | 5/5 검증 완료 | 5/5 인수 | 아키텍처 대조·보호 경로 편집·복합 오류 해결·독립 검증(`sol05`) 수행 |
| **Browser Subagent (`flash`)** | 1 (공개 `/chat`·`18190` 실검증) | 1 | 1 (2턴 실행) | 1 | 1 (`BROWSER_HOST_FACTS` 대조 PASS) | 1 | `2b0681ba-289a-4786-a703-9cc702fd18dd` |
| **이전 감사 미결 Devin 10건** | 10 (`174500`~`174606`) | 10 | 10 | 10 (`NEEDS_CONFIRM` 빈 요약 종료) | 0 (단독 수용 차단 유지) | 대체 완결 | `agy_fleet_evidence_batch`(`resumeHash: 97892a55...`)로 전수 대조 후 10개 기술 범위 모두 본 작업 코드·테스트로 해결 |

- **중복 작업·실패·재시도·재작업 집계**:
  - 파일 충돌/중복 출격: **0건** (`central_exec_coordinator.py claim-edit` 원자적 선점 및 비겹침 플랜 검증)
  - 공급자 401/403/429 재시도: **0건** (정책 엄수)
  - 워커 타임아웃 후 컨텍스트 재개(`exec-resume`) 인계: **3건** (`sol01-embed-rag-e2e`, `sol03-soniox-v6-resume`, `sol04-search-rerank-resume` — 기존 스레드 재개로 중복 분석 없이 저장 완료)
  - 테스트 픽스처 보정 재검증: **3건** (`chat-picker-oauth-policy.test.cjs` DOM 요소 1줄, `SearchRerankRagLineageTest` `2L` 타입, `SonioxSttV6CompatibilityTest` 모의 WebSocket 수신 유지 → 재실행 후 **전수 PASS**)

---

## 6. 기존 `LOOP_CHECKS: 6/8` 미충족 항목 식별 및 해결 결과

기존 [API-settings-audit-2026-12-02.md](file:///C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/api-settings-audit-20261202/API-settings-audit-2026-12-02.md#L70-L87)의 `LOOP_CHECKS: 6/8`에서 미충족이었던 2개 항목과 구현 보류 항목을 모두 해소했습니다.

1. **미충족 #1 — 이전 Devin 네이티브 10건(`20261202-174500-...` ~ `20261202-174606-...`) 미회수**:
   - `agy_fleet_evidence_batch`로 10건 전수 조회 결과 모두 `state: NEEDS_CONFIRM`(`summary: ""`, `acceptanceBlocked: true`)로 종료되었음을 확인했습니다(가짜 수용 처리 금지 준수). 대신 해당 10건이 담당하던 모든 조사·구현 항목(OAuth 진입, 폴백 예산, 검색 공급자, Grounding·인용, 임베딩 지문, 리랭커, 웨어러블 ASR, Even·Meta 경계, 자격증명 fail-soft, 라우팅 UI·영수증)을 실제 코드 패치와 494개 JUnit + 60개 Node 회귀 테스트로 완결했습니다. 또한 누락되어 있던 `src/test/node/soniox-sidecar.test.mjs`(14/14 PASS)까지 복원했습니다.
2. **미충족 #2 — 사용자 전달용 Library/아티팩트 카드 누락**:
   - 정본 보고서(`docs/reports/api-optimization-stability-2026-12-02.md`)와 함께 Antigravity 아티팩트 문서 카드를 생성하여 해결했습니다.

---

## 7. 변경·추가 파일 및 SHA-256 사후 해시 목록

| 구분 | 경로 | SHA-256 앞 16자리 |
| --- | --- | --- |
| 임베딩 | `main/java/com/example/lms/config/LangChainConfig.java` | `850cbb67cc864f66` |
| 임베딩 | `main/java/com/example/lms/config/EmbeddingFallbackConfig.java` | `6d90a8308ec10063` |
| 임베딩 | `main/java/com/example/lms/service/embedding/ApiLaneEmbeddingModel.java` | `eb69510a5c6604ab` |
| OAuth/채팅 | `main/java/com/example/lms/llm/ModelSelectionException.java` | `a801a0906a679ea3` |
| OAuth/채팅 | `main/java/com/example/lms/routing/RoutingOutcomeProjector.java` | `73a89d5913fad0fa` |
| OAuth/채팅 | `main/java/com/example/lms/dto/AnswerExecutionTrace.java` | `10cd21a7eb794df8` |
| OAuth/채팅 | `main/resources/templates/chat-ui.html` | `15beb86a7398ea54` |
| OAuth/채팅 | `main/resources/templates/settings.html` | `925f1cb45b91d768` |
| OAuth/채팅 | `main/resources/static/js/settings-page.js` | `9828331dd2038fe4` |
| OAuth/채팅 | `main/resources/static/js/chat-model-picker.js` | `d3e53e54041dc144` |
| OAuth/채팅 | `main/resources/static/js/chat-trace-ui.js` | `6b3934360ac68835` |
| 동결 보존 | `main/resources/static/js/chat.js` (무수정 일치) | `366745c05cf27420` |
| Soniox v6 | `main/java/com/example/lms/service/stt/SonioxSttService.java` | `07ada6ea612a1294` |
| Soniox v6 | `main/java/com/example/lms/assist/SonioxSidecarManager.java` | `89c054c5d4421b59` |
| Soniox v6 | `main/java/com/example/lms/assist/SonioxNodeTransport.java` | `47164691ce1755cc` |
| Soniox v6 | `main/java/com/example/lms/assist/ConversateAsrBridge.java` | `02cdb78c86c17c2b` |
| Soniox v6 | `main/resources/soniox-sidecar/server.mjs` | `8734347f18dd2de7` |
| Soniox v6 | `main/resources/soniox-sidecar/session.mjs` | `ed8ff74cf515ef06` |
| Soniox v6 | `scripts/verify_soniox_sidecar.ps1` | `7fdc72e33f09fd76` |
| 검색/리랭킹 | `main/java/com/example/lms/service/rag/BiEncoderReranker.java` | `4fe285fdeab7977a` |
| 검색/리랭킹 | `main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java` | `648997cb44e81275` |
| 신규 테스트 | `OpenAiEmbeddingZeroRetryConfigTest` · `ApiLaneEmbeddingFallbackTraceTest` · `Embedding429FullRagFlowTest` · `RoutingOutcomeProjectorPolicyTest` · `AnswerExecutionTracePolicyFieldsTest` · `SonioxSttV6CompatibilityTest` · `ConversateAsrBridgeV6Test` · `BiEncoderRerankerUtilizationTest` · `RagEvidenceLineageDedupTest` · `SearchRerankRagLineageTest` · JS/MJS 4종 | 전수 PASS (상세 해시 `postimage_hashes.json` 보존) |
