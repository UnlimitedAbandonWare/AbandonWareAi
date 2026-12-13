# AbandonWareAi 아키텍처 & UAW 핵심 추출 요약본 (Grok Advisor 첨부·참조용)

- **기준 일시 / 로컬 HEAD**: `2026-12-07 KST` · 브랜치 `codex/owned-runtime-browser-restart` · 커밋 `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`
- **적용 원칙**: 본 문서는 `UAW.txt` 전체를 무분별하게 이식하지 않고, Grok(`abandonware-ai-advisor`)이 **AbandonWareAi 홈페이지(`/chat`) 분석·기술 실익 평가·독립 반례 제시**에 꼭 필요한 설계 원칙과 **현재 로컬 소스 검증 사실**만 정제한 참조팩이다. 설계 문서와 실제 소스가 다를 때는 **현재 활성 소스와 실제 실행 검증 결과**가 항상 우선한다. 비밀값·토큰은 일절 포함하지 않는다.

---

## 1. 서비스 정본 표면 및 기술 스택 불변 경계 (Fixed Core)

1. **정본 주 표면 (Primary Surface — 제품 우선순위 P0)**:
   - 공개 URL: `https://abandonwareai.kro.kr/chat` (로컬 Caddy HTTPS → 로컬 Spring Boot `http://127.0.0.1:18180/chat`)
   - 모든 "채팅 정상 동작 / RAG 품질 / 스트리밍 / 모델 라우팅" 판단은 이 `/chat` 표면을 기준으로 한다.
   - 보조 디버그 표면(`/interview`, `18190`)은 로컬 디버깅 전용이며 메인 `/chat` 판정을 대체하지 못한다.
2. **고정 스택 및 의존성 핀**:
   - Java 17 · Spring Boot `3.3.4` · Gradle `8.7` (활성 sourceSets: `main/java`, `main/resources`, `src/test/java`; `app/src/main/java_clean` 등은 비활성 참조본)
   - `dev.langchain4j` 전 모듈 **`1.0.1` 고정 핀** (별도 호환성 검증 없는 업그레이드 금지)
   - 영속 저장소: 로컬 H2 파일 DB (`./var/meta-display-db/lmsdb.mv.db`, graceful shutdown 20s 보존)
   - **단순성 원칙 (Anti-Sophistication / Stack-Fit)**: Kestra, 별도 언어 마이크로서비스, 불필요한 상시 데몬, 외부 메시지 큐 재작성을 지양하고 검증된 단일 Spring 코어 + 경량 스크립트 체계를 유지한다.

---

## 2. 홈페이지(`/chat`) ↔ LLM·RAG 서버 실제 연결 구조 (라이브 소스 확인본)

| 단계 | 실제 활성 클래스·파일 (`file:line`) | 핵심 역할 및 검증된 계약 |
|---|---|---|
| **뷰 & 프론트엔드** | `main/java/com/example/lms/web/PageController.java:362-378` (`chatUi`)<br>`main/resources/templates/chat-ui.html`<br>`main/resources/static/js/chat.js:9370,9474`<br>`chat-model-picker.js:579,627` · `chat-trace-ui.js:1282` | `/chat` UI 렌더링, 모델 선택기(자동·선호·고정 3모드), SSE 스트림 수신·동일 실행 재연결, `retrieval_completed_ready`('참고자료 확보') 상태 표시, 답변별 실행 지표(`AnswerExecutionTrace`) 펼치기/접기 및 이력 복원. (`UAW.txt` 구 주석의 `controller/`가 아닌 `web/PageController.java`가 실제 위치이며 `/api/chat/ui-heartbeat`는 `web/ChatUiHeartbeatController.java:104`가 소유) |
| **API 진입 & OAuth 바인딩** | `main/java/com/example/lms/api/ChatApiController.java:2680` (`/api/chat/sync`), `:2941` (`/api/chat/stream`), `:3515-3524`, `:6486-6492` | 공개 스트림·동기 진입, `X-Accel-Buffering: no`, UTF-16 서로게이트 안전 청킹, 공개 채팅 요청 귀속 OAuth(`runContext.requireChatOAuth`) 바인딩 후 `ChatService.continueChat`(`:4083`, `:6821`) 호출. |
| **5계층 동적 라우팅** | `main/java/com/example/lms/service/ChatService.java:60-74`<br>`main/java/com/example/lms/service/ChatWorkflow.java:877,1522,1793`<br>`gptsearch/decision/SearchDecisionService.java:528-537`<br>`DynamicRagRoutePolicy.java:12-17` | 질문 의도·최신성 변동성·관계 복잡도·`no-search` 제약을 평가해 **`DIRECT_ANSWER` / `LITE_RAG` / `WEB_SEARCH_RAG` / `GRAPH_RAG` / `HYBRID_AGENTIC_RAG`** 5계층 경로를 선택. 개념 설명·번역·산술은 검색/인용 강제 없이 직답 허용, 한국어 고유명사·신조어는 `LITE_RAG`, 초기 LITE 근거 부족 시에만 `escalateLiteEvidence`(`:3555,10145`)로 승격. |
| **웹 검색 & 종단 영수증 방어** | `search/provider/HybridWebSearchProvider.java:486,1108`<br>`service/ChatWebRetrievalStep.java`<br>`service/rag/WebSearchRetriever.java` | 승인된 구조화 검색 공급자(Brave, Naver, 무료 한도 내 Exa Lite, ChatGPT OAuth 요청 시 격리 홈 기반 `CodexWebSearchService` live 검색, 조건부 `GeminiFlashSearchAugmenter`) 조합. **`401/403/429` 종단 영수증 관측 시 재시도 0회 즉시 중단(`terminalProviderReceipt`)** 과 단순 `200 OK` 결과 0건(1회 보완 허용)을 엄격히 구분. |
| **하이브리드 RAG & 관계 그래프** | `HybridRetriever.java` · `ChatInitialEvidencePipeline.java`<br>`ChatRerankStep.java` · `ChatRelationEvidenceStep.java` | BM25+벡터 융합 및 `GRAPH_RAG`/`HYBRID_AGENTIC_RAG` 시 KG 병렬 탐색. 복합 비교·인과 질문에서 공개 근거 갭이 있을 때 공식 호스트 범위 내 지지(`SUPPORT`)·반례(`REFUTE`) 구절 쌍을 보강. |
| **멀티턴 정정 & 단일 패스 압축** | `FollowUpTopicCarryoverHelper.java`<br>`ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:233`<br>(`ChatWorkflow.java:3696,3734`) | 사용자가 주제를 정정(`"A 말고 B"`)하면 이전 웹 근거(`reusePriorEvidence=false`) 병합과 비사용자 요약 헤더 오인을 차단하고, 출력 형식만의 교정(`"표 말고 목록"`)은 주제를 유지. 동일 출처의 `SUPPORT`/`REFUTE` 구절이 중복 제거로 합쳐지지 않게 보존. |
| **모델 라우팅 & 프롬프트 조립** | `service/routing/PolicyBasedModelRouter.java:47-49,274,283` (`@Primary`, `ChatWorkflow.java:3790`)<br>`StandardPromptBuilder.build(ctx)` (`ChatWorkflow.java:4246`) | 공개 `/chat`은 ChatGPT OAuth 우선(표준 역할 모델 `SOL 6.2` 등 승인 경로) 및 정책 기반 폴백을 수행. 프롬프트는 `ChatService` 내 임의 문자열 이어붙이기 없이 반드시 `PromptBuilder.build(PromptContext)`(`DATA_ONLY`)로 조립. |
| **주장 검증 & 공개 실행 트레이스** | `FactVerifierService.java:350` (`ChatWorkflow.java:5897`)<br>`service/guard/CitationGate.java:25`<br>`dto/AnswerExecutionTrace.java:439` (`ChatApiController.java:7347`) | 개별 주장·수치와 승인 원문 일치를 검증(고위험·공식 출처 간 직접 충돌 시 부분 복구 없이 안전 보류). 공개 답변마다 8,192B 상한 `AnswerExecutionTrace`에 관측 모델·7종 서브시스템 상태·단계별 지연만 기록(비밀값·원문 민감 쿼리·타 세션 자료 제외). |
| **외부 기기 어댑터 (제품 우선순위 P2)** | `device/DeviceSurfaceRegistry.java:19-25`<br>`device/DeviceSurfaceGatewayService.java:140` (`/api/public/devices/surfaces`) | 기기별 백엔드를 복제하지 않고 `web-chat`, `meta-rayban-display`(600×600, ≤280자·0 URL), `even-g2`(576×288, ≤250자·0 URL), `smartphone-dabark`, `wearable-generic`을 어댑터로 코어 `ChatService`에 연결. **기기 제약은 일반 `/chat` 홈페이지에 전파하지 않는다.** |

---

## 3. Grok에 적용할 UAW 핵심 설계 원칙 (추출본)

1. **Fixed Core / Fluid Adaptive / Experimental Sandbox 3분법 (`UAW.txt:9-13`)**:
   - **Fixed Core (절대 보존)**: 소유권·인증·비밀 마스킹·주장-출처 실제 일치·취소 즉시 전파(`CancellationException` 포획 금지)·임베딩 차원/모델 fingerprint 호환·기기 어댑터 경계.
   - **Fluid Adaptive (상황 비례 조정)**: 질문 복잡도·최신성 요구에 맞춘 검색·검증 강도, 부분 답변 vs 보류 경계, 제한된 보완 검색 예산.
   - **Experimental Sandbox (조건부 실험)**: 동일 입력의 기준선(Baseline)·후보(Candidate)·롤백 경로가 확보된 상태에서 측정으로만 승격.
2. **일반 설명 직답 vs 사실 주장 인용 분리 (`UAW.txt:10-11, 25-29`)**:
   - 일반 지식으로 충분한 질문에 불필요한 웹 검색 지연이나 억지 출처 개수를 강제하지 않는다.
   - 가격·버전·공식 정책·정확한 수치는 실제 확인한 출처·시점만 제시하고, 검색 빈 결과(`200 OK` 0건)와 공급자 차단(`401/403/429`), 검증기 미응답과 실제 반증을 서로 혼동하지 않는다.
3. **정제 경험 조회(REM)의 상수 시간 경계 (`UAW.txt:172-180, 212-214`)**:
   - 과거 커밋(`f8d89568`)에서 콜드 디스크/Git 스캔 경험 회상이 응답 지연을 `201ms → 7,672ms`로 폭증시킨 실측 반례(`CEX-COLD-RECALL-001`)가 있다. `/chat` 런타임 핫패스에는 외부 서브프로세스·디스크 전수 스캔·콜드 네트워크 조회를 넣지 않고 기동 시 적재된 불변 메모리 스냅샷(`<2ms`)만 허용한다.
4. **지표 계수 분리 및 공정 성능 비교 규칙 (`UAW.txt:64, 77, 105, 226`)**:
   - **건수 분리**: `원시 검색 결과 수` ≠ `프롬프트 투입 문서 수` ≠ `인용 적격 승격 수` ≠ `답변에 최종 공개된 출처 수` ≠ `실제 OAuth 응답 수`를 서로 대체하지 않는다 (`webCount > 0`이어도 승격·인용이 `0`건인 불연속 구간을 구분 진단).
   - **지연·ROI 비교**: 서버 누락 필드는 `0`이 아니라 `미관측(NOT_OBSERVED)`으로 두며, 성능·지연 비교는 반드시 **동일 표면·동일 관측 모델·동일 전략·동일 캐시 상태**에서 첫 바이트·첫 토큰·완료 시간을 분리해 판단한다.

---

## 4. 주의할 드리프트·레거시·영구 퇴역 목록 (GPT Pro / 구 문서 반례 근거)

Grok이 신규 제안이나 GPT Pro 웹 초안을 검토할 때 아래 항목이 활성 경로처럼 인용되면 **`STALE_REF`(구 스냅샷 오인) 반례**로 즉시 지적해야 한다:

- **영구 퇴역 공급자 (재도입 절대 금지)**: `Groq API` (LLM/음성/폴백 전 경로 퇴역), `DuckDuckGo` (직접·메타검색·폴백 전 경로 퇴역). *(참고: xAI Grok CLI의 제품 내 자동 검색 브리지 `GrokCliSunsetPolicy.java:20,36`도 `2026-12-13 00:00 KST`부터 자동 라우팅 비활성화 예정이며, Grok을 제품 유료 API로 새로 추가하지 않는다.)*
- **비활성·레거시 모듈 (메인 `/chat` 미사용)**:
  - `ModelRouterCore.java:11` (`ModelRouter` 미구현·호출자 0건; 비빈 `ModelRouterAdapter.java:18` 주석이 `@Primary`로 잘못 적고 있으나 실제 `@Primary`는 `PolicyBasedModelRouter.java:48`).
  - `ModelRouterLegacy2.java:25` (`@Profile("legacy-router")` 격리).
  - `ContextOrchestrator.java:34-42` 구형 `Overdrive` / `AnchorNarrower` / `OverdriveGuard.java:21` (메인 `/chat`은 `DynamicContextCompressor` 직접 호출 + 단일 압축 가드 사용).
  - `OnnxRuntimeService.java:22-25,75-81` (`available()`/`active()`가 기본 스냅샷에서 `false`를 반환하는 조건부 비활성 상태이므로, 라이브 준비 증명 없이 "ONNX가 현재 상시 재랭킹 중"이라고 가정하면 오판).
  - 구형 `com.example.lms.guard.CitationGate` (`guard/CitationGate.java:13`, `@Component("legacyCitationGate")` — 실제 활성 정성 게이트는 `service/guard/CitationGate.java:25`).
- **현재 알려진 실제 소스 주의점 (`2026-12-06/07` 감사 확인)**:
  - `ModelBasedQueryComplexityClassifier.java:15,52,84-94`: `@Component`로 `QueryComplexityGate`에 주입되지만 내부 모델 추론은 `inference_not_implemented` 상태의 별도 휴리스틱이며, 다절 질문(`"가격? 재고? 배송 일정도 확인해 주세요"`)에서 `QueryComplexityGate.java:70` 기본 폴백(`COMPLEX`)과 달리 `SIMPLE`로 축소 판정하는 발산(divergence)이 확인되어 있다.
  - `UAW.txt`의 `[uaw:drift-review]` 62행 중 6행(`ChatApiController`, `ChatWorkflow` 2건, `SearchDecisionService`, `chat.js`, `devin_fleet_rebalancer.py`)은 최신 패치 이후 해시 갱신 전(`MODIFIED_SINCE_UAW`)이므로, 줄 번호·세부 분기는 항상 최신 소스를 우선한다.
- **이 요약본에서 의도적으로 제외한 UAW 항목**:
  - 내부 Codex/Devin/Antigravity 함대 디스패처·리스 잠금 명령, 역사적 벤치마크 원시 로그(`docs/archive/UAW-20261129-precompact.txt`), 웨어러블 전용 픽셀·줄수 게이트 상세는 홈페이지 기술 자문 초점을 흐리므로 이식하지 않는다.
