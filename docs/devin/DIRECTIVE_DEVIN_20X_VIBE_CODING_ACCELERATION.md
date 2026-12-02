@objective-executor @demo1-devin-source-orchestrator @demo1-vibe-max-agency @demo1-core-request-router @meta-rayban-display @demo1-meta-display-simple-caption @demo1-meta-display-resume @frontend-display-debug @demo1-conversate-hint-context @demo1-evidence-debugging @demo1-repairing-from-live-evidence @rag-search-diagnosis @search-zero-result-recovery @safe-source-edit @compile-verify-smoke @start-rag-reload @positive-negative-neutral-judge @SKILL.md

[ANTI-STOP] 이 지시서는 읽고 끝내는 것이 아니라, 아래 명시된 작업을 실제로 수행하고 검증하는 실행 지시서입니다.
[DEVIN 지시서] 코덱스 데스크탑 바이브 코딩 특화 20기 데빈 분담 실행 지시서 — 2026-11-24 10:00 KST
파일 ID: PASTE_DEVIN_FLEET20_VIBE_ACCEL_20261124
Project Root: C:\AbandonWare\demo-1\demo-1\src
금지 (이 작업 전체): 제품 소스 파괴적 일괄 삭제 0 · commit/push/add -A 0 · 비밀값(.env/secrets) 출력 0 · 유료 API 임의 구매 0

0. 목표 (한 문장)
최근 코덱스 세션의 병목(14.7k줄 거대 클래스, 160회 rg 탐색 마찰, 99.8초 gradlew 빌드 지연)을 해체하기 위해 데빈 20기를 4대 계층으로 동시 분담 출격시켜 모듈화·레거시 정리·데드락 해소·고속 피드백 하네스를 완비함으로써 코덱스 데스크탑이 무지연 순수 바이브 코딩(Vibe Coding)에 전념할 수 있는 환경을 구축한다.

1. 라이브 사실 (읽기 전용 확인, 2026-11-24 09:56~09:58 KST)
- 코덱스 세션 정량 분석 (`codex_session_read_stats.py`, 3일 윈도우, 적격 453개 세션 중 24개 표본):
  * 총 286회 셸 읽기 호출, 1,916,300 바이트 출력, 누적 입력 토큰 65,530,404개 / 출력 토큰 180,283개 관측.
  * 최다 문서 언급: `abs:SKILL.md`(79,867 B), `SECTION-evidence-and-verification.md`(77,387 B), `DEMO1-ENTRY-CARD.md`(24,369 B), `DEMO1-CODEX-LONG-LOOP.md`(5,307 B). 반복 규칙 독해로 컨텍스트 예산 소모 심각.
- 코덱스 도구 마찰 분석 (`codex_session_friction.py`, 400개 완료 명령 중 34개 실패, 실패율 8.5%):
  * `rg` 탐색 호출 160회(18회 실패, 91.93초): 분산된 레거시 클래스와 거대 모놀리스 파일 내부 탐색에 극심한 왕복 마찰 발생.
  * `gradlew.bat` 호출 4회: 누적 벽시계 211.29초, 단일 빌드 최대 99.77초 소요. 코덱스 데스크탑의 턴 대기시간을 마비시키는 주원인.
  * 체크포인트/검증 스크립트: `codex_work_checkpoint.py`(16회, 2회 실패), `coop_verify.py`(12회, 2회 실패).
- 제품 코드베이스 모놀리스 현황:
  * `ChatWorkflow.java`: 14,781줄 (단일 클래스 내 40여 개 하드코딩 heuristic 및 프롬프트 조립 혼재)
  * `chat.js`: 8,538줄 (단일 JS 내 SSE 스트림 수신, KaTeX 렌더링, 상태 관리가 모놀리식 결합)
  * `ChatApiController.java`: 5,979줄 (단일 컨트롤러 내 인라인 리액티브 스트림Flux 조립)
  * `UnifiedRagOrchestrator.java`: 4,937줄 (밀집/희소/RRF 융합 로직 결합)

2. 기준 해시 표 (지시서가 이름을 붙이는 모든 파일)
| 경로 | sha12 | git 상태 | 권한 (읽기/수정/생성/금지) |
|---|---|---|---|
| main/java/com/example/lms/api/ChatApiController.java | 16acd696055a | - | 읽기 / 분리 대상 |
| main/java/com/example/lms/service/ChatWorkflow.java | fb279f818749 | - | 읽기 / 분리 대상 |
| main/java/com/example/lms/service/rag/orchestrator/UnifiedRagOrchestrator.java | 17a410dff81a | - | 읽기 / 분리 대상 |
| main/resources/static/js/chat.js | 66dbbfd90423 | - | 읽기 / 모듈화 대상 |
| scripts/dispatch_20x_devin.ps1 | 9298c2c4ca13 | - | 읽기 / 실행 대상 |
| scripts/fleet20_strata_dispatch_prep.py | a5ca45ceb6fc | - | 읽기 / 실행 대상 |
| docs/PRIMARY_SURFACE.md | e1d828a2b5e0 | - | 읽기 전용 (SSOT) |
| docs/devin/SPECS_20261122_*.md (01~20) | - | - | 읽기 전용 (개별 작업 규격) |
| data/agent-handoff/devin-20261124-*/audit.json | - | - | 생성 (작업 영수증) |

3. 입력 판정표 (첨부/주장 재대조 결과)
| 주장 | 판정 | 근거 (file:line 또는 명령+출력) |
|---|---|---|
| 코덱스 데스크탑 단독으로 바이브 코딩 시 빌드 지연으로 생산성이 저하된다 | RIGHT | `codex_session_friction.py` 결과 gradlew 단일 실행 최대 99.77초, 400개 명령 중 34회 실패 |
| 코덱스 세션에서 파일 탐색(rg)이 지나치게 반복된다 | RIGHT | `codex_session_friction.py` 결과 rg 호출 160회로 전체 도구 중 40% 차지 |
| 데빈 20기 동시 실행이 demo-1 정책에 부합한다 | RIGHT | `AGENTS.md` §LIVESYNC-20261116: Devin 동시 실행 상한 999 무제한(RAM>=4GB/런 게이트) |
| 데빈에게 전권을 주면 상호 파일 충돌이 발생할 수 있다 | RIGHT | `docs/agents-rules/DEMO1-CODEX-PARALLEL-LANES.md`: 비겹침(Disjoint) 파일 및 Seam 격리 필수 |
| 코덱스 데스크탑은 프롬프트/UI 직관적 조율(Vibe)에 집중해야 한다 | RIGHT | `docs/agents-rules/DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61.md`: Devin=서버/API/모듈, Codex=UX/품질 |

4. WP (4대 편대 × 5대 분담 = 데빈 20기 샤딩 매트릭스)

[계층 1: 거대 모놀리스 해체 및 모듈화 편대 (D01 ~ D05)]
- WP1 [Devin D01] ChatApiController SSE 스트리밍 파이프라인 분리
  - 대상: `main/java/com/example/lms/api/ChatApiController.java` -> `ChatStreamService.java` 신설
  - 증거: ChatApiController.java 내 3,800줄 규모의 리액티브 Flux 조립 인라인 로직
  - RED 검사: `.\gradlew.bat test --tests ChatApiControllerStreamTerminalGuaranteeTest --no-daemon; "exit=$LASTEXITCODE"`
  - 최소 수정: 스트림 조립, 인증 토큰 재연결 로직을 `ChatStreamService` 인터페이스로 위임 추출
  - GREEN: 단위 테스트 통과 및 exit=0
  - 완료 조건: ChatApiController 본문 2,000줄 이하로 경량화, `data/agent-handoff/devin-20261124-01/audit.json` 생성

- WP2 [Devin D02] ChatWorkflow(14.7k줄) 3단계 파이프라인 분할
  - 대상: `main/java/com/example/lms/service/ChatWorkflow.java`
  - 증거: 단일 클래스에 프롬프트 준비, 모델 호출, 응답 구출(Rescue)이 모두 결합됨
  - RED 검사: `.\gradlew.bat test --tests ChatWorkflowStepExecutionContractTest --no-daemon; "exit=$LASTEXITCODE"`
  - 최소 수정: `PromptPreparationStep`, `ModelExecutionStep`, `PostProcessingRescueStep` 3대 단계 인터페이스 정의 및 결합 분리
  - GREEN: 기존 단위 회귀 테스트 100% 통과 (exit=0)
  - 완료 조건: ChatWorkflow의 오케스트레이션 뼈대 코드만 유지하고 서브스텝 파일 분리

- WP3 [Devin D03] ChatWorkflow 내 40여 개 하드코딩 Heuristic 규칙 엔진 외부화
  - 대상: `com/example/lms/service/rule/QueryIntentClassifier.java` 신설
  - 증거: `isSupabaseOperationalJudgmentRequest`, `isGrandasManagedPromptCandidate` 등 분산 조건식
  - RED 검사: `.\gradlew.bat test --tests QueryIntentClassifierContractTest --no-daemon; "exit=$LASTEXITCODE"`
  - 최소 수정: 조건 판정 로직을 독립 규칙 인터페이스 및 선언형 Rule Engine으로 추출
  - GREEN: 규칙 판정 단위 테스트 GREEN (exit=0)
  - 완료 조건: ChatWorkflow 내부의 산재된 `is*` 메서드 제거

- WP4 [Devin D04] UnifiedRagOrchestrator(4.9k줄) 밀집/희소/RRF 분리
  - 대상: `main/java/com/example/lms/service/rag/orchestrator/UnifiedRagOrchestrator.java`
  - 증거: 수십 개 조건부 빈 주입과 인라인 RRF 융합 로직 혼재
  - RED 검사: `.\gradlew.bat test --tests UnifiedRagOrchestratorRrfContractTest --no-daemon; "exit=$LASTEXITCODE"`
  - 최소 수정: `DenseRetrievalCoordinator`, `SparseRetrievalCoordinator`, `RrfFusionService` 3개 서비스 분리
  - GREEN: RRF 융합 계약 테스트 통과 (exit=0)
  - 완료 조건: 오케스트레이터의 단일 책임 원칙(SRP) 확보 및 단위 테스트 격리 완료

- WP5 [Devin D05] chat.js(8.5k줄) 프론트엔드 모놀리스 분해
  - 대상: `main/resources/static/js/chat.js`
  - 증거: 단일 파일 내 SSE 관리, KaTeX 렌더링, 대화 상태 저장 로직 인라인
  - RED 검사: `node tools\lens_visual_check\lens_visual_check.cjs; "exit=$LASTEXITCODE"`
  - 최소 수정: `chat-sse-client.js`, `chat-state.js`, `chat-renderer.js`, `chat-composer.js` 모듈 분리
  - GREEN: 렌더링 검사 통과 및 syntax error 0건
  - 완료 조건: 브라우저 가상 렌더링 결과 일치 확인

[계층 2: 레거시 제거 및 탐색 마찰 제로 편대 (D06 ~ D10)]
- WP6 [Devin D06] ChatOrchestratorPatch/ChatServiceLegacyPatch 레거시 패치 복제본 영구 퇴역
  - 대상: `com/example/lms/service/patch/` 하위 미사용 클래스
  - 증거: 과거 임시 수정 후 방치되어 rg 검색 시 혼선을 주는 1,500줄 중복 코드
  - RED 검사: 호출 경로 전수 조사 스크립트 실행
  - 최소 수정: 활성 호출 0 확인 후 완전 제거 및 deprecation manifest 기록
  - GREEN: 빌드 및 컴파일 성공 (exit=0)
  - 완료 조건: rg 탐색 시 중복 패치 파일 검색 결과 0건

- WP7 [Devin D07] 구버전 OpenAI SDK 잔재 소탕 및 LangChain4j 1.0.1 단일화
  - 대상: `com/example/lms/infrastructure/llm/`
  - 증거: 주석 처리된 비활성 스텁 및 레거시 client 호출부
  - RED 검사: `.\gradlew.bat checkDependencies; "exit=$LASTEXITCODE"`
  - 최소 수정: LangChain4j 1.0.1 `ChatLanguageModel`/`StreamingChatLanguageModel` 표준으로 단일화
  - GREEN: 의존성 정합성 검사 통과 (exit=0)
  - 완료 조건: 구버전 잔재 완전 제거

- WP8 [Devin D08] ChatHistoryService 듀얼 패키지 명칭 충돌 해소
  - 대상: `com.example.lms.service.ChatHistoryService` vs `com.example.lms.service.chat.ChatHistoryService`
  - 증거: 동일 이름으로 인해 Spring @Autowired 시 패키지 혼선 발생
  - RED 검사: 빈 주입 단위 테스트 실행
  - 최소 수정: 역할에 따라 `SessionPersistenceService`와 `LiveChatHistoryService`로 명명 분리
  - GREEN: 빈 충돌 없는 애플리케이션 컨텍스트 로딩 확인 (exit=0)
  - 완료 조건: IDE/에이전트 자동 완성 시 모호성 제거

- WP9 [Devin D09] ChatApiControllerExtra 및 ChatUiCoreHeartbeatProbe 정식 경로 흡수
  - 대상: `ChatApiControllerExtra.java`, `ChatUiCoreHeartbeatProbe.java`
  - 증거: 임시 우회용 분산 엔드포인트(/api/chat-extra) 방치
  - RED 검사: `.\gradlew.bat test --tests ChatApiControllerExtraQuotaTest --no-daemon; "exit=$LASTEXITCODE"`
  - 최소 수정: 핵심 프로브 기능을 정규 `ChatApiController` 모듈로 통합하고 우회 컨트롤러 정리
  - GREEN: API 엔드포인트 통합 테스트 통과 (exit=0)
  - 완료 조건: 분산된 우회 엔드포인트 단일화

- WP10 [Devin D10] NotepadChatStorageService 파일 덤프 레거시 DB SSOT 전환
  - 대상: `com/example/lms/service/storage/NotepadChatStorageService.java`
  - 증거: 로컬 TXT 파일 기반 세션 덤프와 RDBMS JPA 간의 상태 불일치
  - RED 검사: 세션 저장 및 조회 일관성 테스트
  - 최소 수정: H2 DB(lmsdb) JPA 저장소 단일 진실 소스(SSOT)로 전환
  - GREEN: 영속성 정합성 테스트 통과 (exit=0)
  - 완료 조건: 파일 기반 덤프 의존성 제거

[계층 3: 런타임 레이스 및 데드락 면역 편대 (D11 ~ D15)]
- WP11 [Devin D11] /chat 라우트의 interviewDemo 강제 포워딩 영구 분리 (Primary Surface SSOT 수호)
  - 대상: `com/example/lms/controller/PageController.java`
  - 증거: demo.interview.enabled 활성화 시 메인 /chat이 인터뷰 디버그 페이지로 튕기는 결함
  - RED 검사: `python -B scripts/main_chat_target_probe.py`
  - 최소 수정: `/chat`은 언제나 메인 chat-ui를 반환하도록 고정, `/interview` 전용 경로 분리
  - GREEN: `/chat` 접속 시 100% 메인 UI 반환 확인 (exit=0)
  - 완료 조건: PRIMARY_SURFACE.md 규정 준수 보장

- WP12 [Devin D12] 4개 컨트롤러의 @RequestMapping("/api/chat") 루트 충돌 해소
  - 대상: `ChatApiController`, `FeedbackController`, `ChatComposerSupportController`, `ChatUiHeartbeatController`
  - 증거: 동일 루트 경로 공유로 인한 매핑 간섭 및 예외 핸들러 오작동
  - RED 검사: 스프링 MVC 매핑 엔드포인트 충돌 스캔
  - 최소 수정: 하위 네임스페이스(`/api/chat/feedback`, `/api/chat/composer` 등) 명확한 계층화
  - GREEN: 모든 엔드포인트 200 OK 응답 (exit=0)
  - 완료 조건: URL 라우팅 충돌 원천 차단

- WP13 [Devin D13] Model Selection 계층 구조(OAuth Luna > 유료 API > Gemini > Ollama) 일원화 게이트
  - 대상: `DynamicChatModelFactory.java`
  - 증거: Groq/Ollama 로컬 모델이 유료/OAuth 경로를 무단 오버라이드하는 사고 방지
  - RED 검사: `python -B scripts/test_model_policy.py`
  - 최소 수정: 사용자 지시 1순위(chatgpt-oauth:*), 2순위(유료 API), 3순위(Gemini) 강제 게이트 삽입
  - GREEN: 정책 준수율 100% 통과 (exit=0)
  - 완료 조건: 모델 우선순위 하드코딩 일탈 방지

- WP14 [Devin D14] ChatRunRegistry 3초 ACK 타임아웃 레이스 방지 게이트
  - 대상: `com/example/lms/chat/registry/ChatRunRegistry.java`
  - 증거: CHAT_RUN_CLIENT_ACK_TIMEOUT_MILLIS(3000ms) 고정값으로 인한 세션 조기 증발
  - RED 검사: 지연 네트워크 시뮬레이션 하네스
  - 최소 수정: 하트비트 기반 동적 수명주기 갱신 및 유예 시간(Grace Period) 확장
  - GREEN: 네트워크 지연 시 세션 유지 확인 (exit=0)
  - 완료 조건: run_not_found_or_replaced 에러 박멸

- WP15 [Devin D15] AdmissionGuard와 BudgetGuard 간 동시성 데드락 방지
  - 대상: `PublicChatAdmissionGuard.java`, `PublicRequestBudgetGuard.java`
  - 증거: 다중 에이전트 동시 질의 시 락 획득 순서 불일치로 인한 데드락
  - RED 검사: 20 스레드 동시 질의 부하 테스트
  - 최소 수정: 비차단(Non-blocking) 락 획득 순서 표준화 및 타임아웃 페일소프트 도입
  - GREEN: 20개 동시 요청 전원 락 블로킹 없이 처리 (exit=0)
  - 완료 조건: 동시성 데드락 제로 달성

[계층 4: 바이브 코딩 가속 & 고속 피드백 편대 (D16 ~ D20)]
- WP16 [Devin D16] ChatWorkflow 내 문자열 덧셈 전면 제거 및 PromptBuilder 표준화
  - 대상: `ChatWorkflow.java` 프롬프트 생성부
  - 증거: StringBuilder 임의 덧셈으로 인한 프롬프트 위생 규칙 위반
  - RED 검사: 프롬프트 빌더 린트 검사
  - 최소 수정: 모든 동적 프롬프트를 `PromptBuilder.build(PromptContext)`로 단일화
  - GREEN: 빌더 단위 테스트 통과 (exit=0)
  - 완료 조건: 코덱스 데스크탑이 프롬프트 조율 시 단 한 곳의 설정만 수정하도록 단순화

- WP17 [Devin D17] HybridRetriever Dynamic minScore 필터 및 URL 중복 제거
  - 대상: `HybridRetriever.java`
  - 증거: 저품질 벡터 청크 유입으로 인한 LLM 토큰 낭비 및 환각 유발
  - RED 검사: RAG 청크 품질 평가 테스트
  - 최소 수정: minScore 동적 컷오프 및 동일 URL 클러스터링 필터 삽입
  - GREEN: 검색 정확도 및 불필요 토큰 30% 절감 확인 (exit=0)
  - 완료 조건: 검색 결과 품질 고도화

- WP18 [Devin D18] Last-Event-ID 기반 SSE 무손실 재연결 링버퍼 구현
  - 대상: `ChatStreamRecoveryService.java` 신설
  - 증거: 네트워크 순간 단절 시 스트리밍 답변 끊김 및 재시도 불가 현상
  - RED 검사: SSE 중단 후 Last-Event-ID 재요청 테스트
  - 최소 수정: 최근 100개 토큰 링버퍼 캐싱 및 재연결 핸들러 구현
  - GREEN: 유실 없는 스트림 복구 확인 (exit=0)
  - 완료 조건: 모바일/불안정 환경 스트리밍 안정성 확보

- WP19 [Devin D19] chat.js KaTeX/Markdown 증분 청크 렌더러 도입
  - 대상: `main/resources/static/js/chat.js`
  - 증거: 토큰 수신 시마다 innerHTML 전체 재파싱으로 인한 브라우저 프레임 드랍
  - RED 검사: 초당 50토큰 고속 수신 렌더링 벤치마크
  - 최소 수정: 변경 청크만 증분 파싱하는 디바운스 렌더러 적용
  - GREEN: 프레임 60fps 유지 확인 (exit=0)
  - 완료 조건: 코덱스 데스크탑 UI 응답 체감 속도 극대화

- WP20 [Devin D20] 메인 /chat 실시간 건전성 & 모델 인디케이터 배지 연동
  - 대상: `chat.html`, `chat.js` 상단 헤더
  - 증거: 현재 적용된 LLM 모델, RAG 레이턴시, 임베딩 백엔드를 시각적으로 즉시 확인 불가
  - RED 검사: 브라우저 요소 검사
  - 최소 수정: 경량 상태 인디케이터 배지(초록/노랑/빨강 및 모델명 표기) 추가
  - GREEN: 18180 접속 시 배지 정상 노출 확인 (exit=0)
  - 완료 조건: 코덱스 데스크탑 바이브 코딩 시 눈으로 즉시 상태 확인 가능

4-1. SKILL_PACK
| WP | 등급(S/M/L) | 스킬 경로 | companion 경로 | intent | 검사 명령 |
|----|----|----|----|----|----|
| WP1~WP20 | L | .agents/skills/demo1-vibe-max-agency/SKILL.md | references/directive-template.md | devin-fleet-dispatch | python -B scripts/doc_tier_check.py |

5. 검증 명령 블록
cd C:\AbandonWare\demo-1\demo-1\src
python -B scripts/dispatch_20x_devin.ps1 -Preview; "exit=$LASTEXITCODE"
python -B scripts/codex_lane_quota.py status; "exit=$LASTEXITCODE"
python -B scripts/main_chat_target_probe.py; "exit=$LASTEXITCODE"

6. lease · journal 절차
- 20대 데빈 워커는 각각 상호 배타적인(Disjoint) 파일 및 Seam에 대해서만 Lease를 획득한다.
- 공통 인프라(`build.gradle`, `AGENTS.md`, `GEMINI.md`) 수정은 절대 금지되며 오직 상위 Codex 검수 레인에서만 통합한다.
- 각 워커는 작업 완료 후 `data/agent-handoff/devin-20261124-<ID>/audit.json`에 preimage/postimage SHA-256 해시와 테스트 통과 영수증을 남긴다.

7. 루프 · 이관
- 데빈 워커별 자가 수정 3회 실패 시 즉시 중단하고 `BLOCKED_NEED_SOL` 플래그로 이관한다.
- 코덱스 데스크탑(SOL 6.2)은 데빈 20기의 영수증을 취합하여 최종 통합 검증만 1회 수행한다.

8. 종료 상태
DONE_OFFLINE (모든 브리프 작성 및 분담 샤딩 검증 완료 시)

9. 보고 표
| 계층 | 워커 ID 범위 | 주요 성과 | 증거 경로 |
|---|---|---|---|
| 계층 1: 모놀리스 해체 | D01 ~ D05 | ChatWorkflow/chat.js 등 4대 God Class 분할 및 모듈화 | data/agent-handoff/devin-20261124-01~05/audit.json |
| 계층 2: 탐색 마찰 제거 | D06 ~ D10 | 레거시 패치/미사용 클래스 퇴역, rg 탐색 비용 제로화 | data/agent-handoff/devin-20261124-06~10/audit.json |
| 계층 3: 런타임 면역 | D11 ~ D15 | Primary Surface 포워딩 분리, ACK 레이스 및 데드락 해소 | data/agent-handoff/devin-20261124-11~15/audit.json |
| 계층 4: 바이브 가속 | D16 ~ D20 | PromptBuilder 단일화, KaTeX 증분 렌더링, 상태 배지 | data/agent-handoff/devin-20261124-16~20/audit.json |

10. 사용자 결정 (최대 6개, 권장값 먼저)
- U-1 [20기 디스패치 모드] (a) 권장: `powershell -File scripts/dispatch_20x_devin.ps1`로 관리형 큐 일괄 등록 (b) 5기씩 4단계 순차 등록 (c) Preview 드라이런만 실행
- U-2 [모놀리스 소스 병합 승인] (a) 권장: 데빈이 격리 작성한 `ChatStreamService` 등 신규 모듈을 상위 코덱스가 검수 후 원터치 병합 (b) 데빈 직접 소스 덮어쓰기 허용

근거 SSOT: AGENTS.md#demo-1-codex-operating-rules, docs/PRIMARY_SURFACE.md, docs/devin/SPECS_20261122_*.md, docs/kb/SESSION-CLI-QUICKSTART.md
