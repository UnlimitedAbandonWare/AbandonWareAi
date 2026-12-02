# [P0] Vercel AI Gateway · Parallel 웹 검색 Fast ($0 무료/ZDR) 소스 연동 및 RAG 파이프라인 구축 지휘서

@objective-executor @demo1-devin-source-orchestrator @demo1-vibe-max-agency @demo1-core-request-router @meta-rayban-display @demo1-meta-display-simple-caption @demo1-meta-display-resume @frontend-display-debug @demo1-conversate-hint-context @demo1-evidence-debugging @demo1-repairing-from-live-evidence @rag-search-diagnosis @search-zero-result-recovery @safe-source-edit @compile-verify-smoke @start-rag-reload @positive-negative-neutral-judge @SKILL.md

---

## 1. 지휘 개요 및 작전 목표
- **작전명**: Vercel AI Gateway 기반 Parallel Fast Web Search ($0 완전 무료 / ZDR) RAG 소스 전면 구축
- **적용 배경**:
  - 현재 RAG 파이프라인의 Tavily 검색 엔진은 호출 비용 및 쿼터 제한으로 인해 `tavily.enabled: false` 상태로 제한되는 병목 발생.
  - Vercel AI Gateway 공식 발표: 2027년 1월 31일까지 Parallel 웹 검색 `fast` 모드 도구 호출료가 **$0 (완전 무료)** 로 제공되며, **ZDR (Zero Data Retention, 데이터 보존 0)** 기본 적용.
  - 우리 프로젝트는 이미 `AI_GATEWAY_API_KEY` 및 Gateway 엔드포인트(`https://ai-gateway.vercel.sh/v1`) 환경을 확보하고 있으므로, 별도 Parallel 계정/키 없이 $0으로 무제한급 실시간 웹 검색 엔진 가동 가능.
- **편성 구조**:
  - **총괄 검수 및 아키텍처 판정관**: Codex Sol 6.2 × 2기 (Sol-1: 아키텍처/소스품질, Sol-2: RAG 전략/실측판정)
  - **병렬 구현 작업자**: Devin swe-2-max × 20기 (Lane 01 ~ Lane 20, 비겹침 파일 격리 구현)
- **핵심 참조 기준**: `UAW.txt` RAG 오케스트레이션 아키텍처 (RRF 융합, Fail-Soft, 타임박스, PromptBuilder 경계).

---

## 2. Sol 6.2 판정관 (2기) 역할 및 관제 레인

### [Sol-1] Architecture & Source Quality Gate Lead
1. **Spring Boot / LangChain4j 호환성 감독**:
   - `dev.langchain4j` 1.0.1 고정 핀 및 Java 21 규약 준수 확인.
   - WebClient 논블로킹 스케줄러(`Schedulers.boundedElastic()`) 적용으로 리액티브 이벤트 루프 블로킹 방지.
2. **Three-Way Preflight Gate 집행**:
   - POSITIVE_QUERY (실시간 최신 검색어 정상 수집), NEGATIVE_QUERY (키 부재/장애 시 Fail-Soft 감쇠), NEUTRAL_QUERY (일반 지식 질의 시 RRF 융합 무결성) 3가지 사전 검증 통과 여부 판정.
3. **소스 쓰기 최종 승인**:
   - Devin 20기의 PR/패치 변경 범위 중복 여부 및 Preimage SHA-256 일치 검수.

### [Sol-2] RAG Strategy & Live Evidence Verification Lead
1. **UAW.txt 정합성 및 RRF 융합 감독**:
   - `HybridRetriever` -> `WeightedReciprocalRankFuser` -> `ContextOrchestrator` -> `PromptBuilder` 흐름 보존.
   - Parallel Fast 결과가 기존 벡터 검색 및 네이버 검색과 상호 간섭 없이 RRF 가중치(Tavily 가중치 대체/상향)로 조화롭게 융합되는지 검증.
2. **라이브 18180 엔드포인트 실측 판정**:
   - `scripts/run-smoke.ps1` 및 프로브 엔드포인트 실측 로그 확인.
   - 검색 레이턴시(Fast 모드 기준 < 1500ms), ZDR 헤더, 0-Result 복구 동작 확인 후 최종 PASS 발행.

---

## 3. Devin 20기 병렬 작업 레인 및 소스 타점 (No-Overlap)

```
[Lane 01 ~ 05: 코어 RAG 및 설정 인프라]
- Lane 01: 설정 프로퍼티 (YAML/Properties) 정의
- Lane 02: 자격증명 리졸버 (ProviderCredentialResolver)
- Lane 03: 코어 ContentRetriever 구현 (ParallelWebSearchRetriever)
- Lane 04: 에이전트 통합 어댑터 (Integrations Retriever)
- Lane 05: HybridRetriever 1순위 검색 파이프라인 배선

[Lane 06 ~ 10: 융합, 에이전트 도구 및 페일소프트]
- Lane 06: RRF 가중치 튜닝 및 Hyperparameter 연동
- Lane 07: GPT Search ProviderId 및 병렬 프로바이더 등록
- Lane 08: WebSearchTool 에이전트 도구 연동
- Lane 09: AOP WebFailSoftSearchAspect 보호망 연결
- Lane 10: Zero100 타임박스 및 백오프 코디네이터 등록

[Lane 11 ~ 15: 관측성, 진단 및 프라이버시]
- Lane 11: TraceStore 및 EvidenceList 트레이스 메트릭 주입
- Lane 12: SearchProbeController 진단 엔드포인트 구축
- Lane 13: SearchDebugController 및 HTML 시각화
- Lane 14: SearchQueryConstraints & ZDR 프라이버시 가드
- Lane 15: ContextOrchestrator 및 PromptBuilder 맥락 전달

[Lane 16 ~ 20: 테스트, 문서, 셸 및 운영 원장]
- Lane 16: ParallelWebSearchRetriever 단위 테스트 하네스
- Lane 17: HybridRetriever 융합 통합 테스트
- Lane 18: Provider Limits 명세 문서 갱신
- Lane 19: PowerShell 라이브 프로브 스크립트 작성
- Lane 20: memsync 및 작업대장/PROJECT_STATUS 동기화
```

### 상세 작업 명세서

#### Lane 01: Configuration Properties Setup
- **담당 파일**:
  - `main/resources/application.properties`
  - `main/resources/application-llm.yaml`
  - `main/resources/application-ultra.properties`
- **구현 상세**:
  ```yaml
  # application-llm.yaml
  parallel:
    search:
      enabled: ${PARALLEL_SEARCH_ENABLED:true}
      mode: ${PARALLEL_SEARCH_MODE:fast} # fast: $0 프로모션 모드
      endpoint: ${PARALLEL_SEARCH_ENDPOINT:https://ai-gateway.vercel.sh/v1}
      timeout-ms: ${PARALLEL_SEARCH_TIMEOUT_MS:3000}
      max-results: ${PARALLEL_SEARCH_MAX_RESULTS:6}
      zero-data-retention: ${PARALLEL_SEARCH_ZDR:true}
  ```
- **주의**: `tavily.enabled`는 기본 `false`를 유지하되, Parallel Search를 웹 검색 1순위로 활성화.

#### Lane 02: Provider Credential Resolver Extension
- **담당 파일**: `main/java/com/example/lms/guard/ProviderCredentialResolver.java`
- **구현 상세**:
  - Provider enum에 `PARALLEL_SEARCH` 추가.
  - `AI_GATEWAY_API_KEY` 환경변수 또는 기존 Vercel Gateway 자격증명 매핑.
  - 키 누락 시 `missing_parallel_api_key`로 fail-soft 리턴하여 예외 전파 차단.

#### Lane 03: Core ParallelWebSearchRetriever Implementation
- **담당 파일**: `main/java/com/example/lms/service/rag/ParallelWebSearchRetriever.java` (신규)
- **구현 상세**:
  - LangChain4j `ContentRetriever` 인터페이스 구현.
  - Spring Bean: `@Component("parallelWebSearchRetriever")`, `@ConditionalOnProperty(prefix = "parallel.search", name = "enabled", havingValue = "true", matchIfMissing = true)`.
  - Vercel AI Gateway 엔드포인트로 JSON RPC 또는 REST 도구 호출 규격(`tools: [{ type: "parallel_search", mode: "fast" }]`) 전송.
  - Bearer 토큰 인증 (`Authorization: Bearer ${AI_GATEWAY_API_KEY}`).
  - `WebClient` 논블로킹 호출 (`Schedulers.boundedElastic()`), SafeRedactor를 통한 쿼리 해싱, TraceStore 연동.

#### Lane 04: Agent Integration Layer Adapter
- **담당 파일**: `main/java/com/abandonware/ai/agent/integrations/ParallelWebSearchRetriever.java` (신규)
- **구현 상세**:
  - 에이전트 인프라 패키지 내 중복/폴백용 어댑터 빈 등록.
  - `WebSearchGateway` 인터페이스 규격 지원.

#### Lane 05: HybridRetriever Pipeline Promotion
- **담당 파일**: `main/java/com/example/lms/service/rag/HybridRetriever.java`
- **구현 상세**:
  - `@Autowired(required = false) @Qualifier("parallelWebSearchRetriever") private ContentRetriever parallelWebSearchRetriever;` 주입.
  - 검색 수집 파이프라인에서 Parallel Search를 1순위 웹 검색기로 실행:
    ```java
    if (parallelWebSearchRetriever != null) {
        addCapped(mergedContents, parallelWebSearchRetriever.retrieve(query), maxCandidates);
    }
    ```
  - Tavily는 `parallelWebSearchRetriever == null || mergedContents.isEmpty()` 조건에서만 3차 보조 폴백으로 유지.

#### Lane 06: Weighted RRF Fuser Calibration
- **담당 파일**:
  - `main/java/com/example/lms/service/rag/fusion/WeightedReciprocalRankFuser.java`
  - `main/resources/application-ultra.properties`
- **구현 상세**:
  - RRF 가중치 추가: `fusion.rrf.weight.ParallelSearch=1.2` (기존 Tavily 1.0 대비 최신/신뢰도 가중치 부여).
  - HyperparameterService에 동적 튜닝 파라미터 등록.

#### Lane 07: GPT Search Provider Registration
- **담당 파일**:
  - `main/java/com/example/lms/gptsearch/web/ProviderId.java`
  - `main/java/com/example/lms/gptsearch/web/impl/ParallelProvider.java` (신규)
- **구현 상세**:
  - `ProviderId.PARALLEL` 추가.
  - `WebSearchProvider` 인터페이스 구현 및 Fast 모드 검색 실행기 연결.

#### Lane 08: Agent WebSearchTool Wiring
- **담당 파일**: `main/java/com/abandonware/ai/agent/tool/impl/WebSearchTool.java`
- **구현 상세**:
  - 도구 실행 시 공급자 우선순위: Parallel Fast -> Naver -> Tavily 순으로 라우팅.

#### Lane 09: AOP WebFailSoftSearchAspect Integration
- **담당 파일**: `main/java/ai/abandonware/nova/orch/aop/WebFailSoftSearchAspect.java`
- **구현 상세**:
  - `ParallelWebSearchRetriever.retrieve(..)` 포인트컷 추가.
  - HTTP 401/403/429/5xx 발생 시 `EMPTY_CONTENT_LIST` 반환 및 페일소프트 알림 기록.

#### Lane 10: Zero100 Web Timebox & Backoff
- **담당 파일**:
  - `main/java/ai/abandonware/nova/orch/aop/Zero100WebTimeboxAspect.java`
  - `main/java/ai/abandonware/nova/orch/web/RateLimitBackoffCoordinator.java`
- **구현 상세**:
  - Fast 모드 전용 타임박스 3000ms 설정.
  - 일시적 rate-limit 발생 시 지수 백오프 등록.

#### Lane 11: TraceStore & Observability
- **담당 파일**:
  - `main/java/com/example/lms/search/TraceStore.java`
  - `main/java/com/example/lms/search/WebProviderTraceReasons.java`
  - `main/java/ai/abandonware/nova/orch/aop/EvidenceListTraceInjectionAspect.java`
- **구현 상세**:
  - `providerAttemptId: parallel-search` 트레이스 컨텍스트 생성.
  - 결과 건수(`returnedCount`, `afterFilterCount`), 소요 시간(ms), HTTP 상태코드 기록.

#### Lane 12: Search Probe Controller & Service
- **담당 파일**:
  - `main/java/com/example/lms/probe/SearchProbeController.java`
  - `main/java/com/example/lms/probe/SearchProbeService.java`
- **구현 상세**:
  - `GET /api/probe/search/parallel?q={query}` 엔드포인트 추가.
  - 인증된 관리자/로컬 하네스에서 Fast 검색 품질 단독 실측 지원.

#### Lane 13: Debug Controller & HTML Builder
- **담당 파일**:
  - `main/java/com/example/lms/api/SearchDebugController.java`
  - `main/java/com/example/lms/service/trace/TraceHtmlBuilder.java`
- **구현 상세**:
  - `/chat` 디버그 패널 및 HTML 보고서에 Parallel Fast 검색 결과(출처, 스니펫, 지연시간) 렌더링.

#### Lane 14: Privacy Boundary & ZDR Assurance
- **담당 파일**: `main/java/com/example/lms/search/SearchQueryConstraints.java`
- **구현 상세**:
  - ZDR(Zero Data Retention) 헤더 검증.
  - 개인정보 및 민감 쿼리 격리 보장 확인.

#### Lane 15: Context Orchestrator & PromptBuilder Alignment
- **담당 파일**:
  - `main/java/com/example/lms/service/rag/ContextOrchestrator.java`
  - `main/java/com/example/lms/service/ChatWorkflow.java`
- **구현 상세**:
  - 수집된 Parallel 웹 스니펫이 `AnchorNarrower` 및 `PromptBuilder.build(ctx)` 경계로 깨짐 없이 유입되도록 연결.

#### Lane 16: Unit Test Fixture (MockWebServer)
- **담당 파일**: `src/test/java/com/example/lms/service/rag/ParallelWebSearchRetrieverTest.java` (신규)
- **구현 상세**:
  - OkHttp MockWebServer를 사용한 $0 Fast 응답 모의 테스트.
  - 200 OK 정상 파싱, 401 자격증명 오류 페일소프트, 타임아웃 격리 테스트.

#### Lane 17: Hybrid Retriever Integration Test
- **담당 파일**: `src/test/java/com/example/lms/service/rag/HybridRetrieverParallelTest.java` (신규)
- **구현 상세**:
  - 벡터 검색 + Parallel 웹 검색 RRF 융합 검증 테스트.

#### Lane 18: Provider Limits & Routing Spec Update
- **담당 파일**:
  - `docs/provider-limits/vercel-ai-gateway-limits.md`
  - `docs/API_ROUTING_SPEC.md`
- **구현 상세**:
  - Parallel Fast $0 프로모션 유효기간(2027-01-31까지), ZDR 기본 적용, 엔드포인트 스펙 명문화.

#### Lane 19: PowerShell Smoke Probe Harness
- **담당 파일**: `scripts/probe_parallel_search.ps1` (신규)
- **구현 상세**:
  - 18180 로컬 포트 대상 REST 프로브 및 게이트웨이 직접 호출 테스트 스크립트 작성.

#### Lane 20: Handoff & Ledger Synchronization
- **담당 파일**:
  - `data/agent-handoff/DOT_OUTBOX.md`
  - `docs/PROJECT_STATUS.md`
- **구현 상세**:
  - 변경 작업 영수증 및 완료 보고 자동 갱신.

---

## 4. Acceptance Criteria & 검증 관문 (DoD)
1. **빌드 및 컴파일 무결성**:
   - `gradlew.bat compileJava` 에러 0건.
   - 신규 단위 테스트 `ParallelWebSearchRetrieverTest` 100% PASS.
2. **라이브 18180 엔드포인트 실측 검증**:
   - `powershell -ExecutionPolicy Bypass -File scripts/probe_parallel_search.ps1` 실행 시 200 OK 및 실시간 검색 결과 수집 확인.
   - 검색 응답 시간 < 2000ms 달성.
3. **Fail-Soft 검증**:
   - `AI_GATEWAY_API_KEY` 부재 또는 잘못된 키 인입 시 앱 크래시 없이 빈 리스트 반환 및 기존 벡터 검색 유지.
4. **ZDR 확인**:
   - 전송 데이터 로그에 원문 쿼리 노출 없음 (`SafeRedactor.hashValue` 적용).

---

## 5. 작업 안전 수칙 (Guardrails)
- **절대 금지**: `git commit`, `git push`, `git add -A`, `git checkout` 등 VCS 상태 변경 금지.
- **비밀값 노출 금지**: 환경변수 이름(`AI_GATEWAY_API_KEY`)만 참조하며 키 원문 로깅 금지.
- **포트 재기동 자율성**: `Start-RAG.bat` 및 18180 포트 재기동은 작업 필요 시 자유롭게 수행.
- **보고 체계**: 작업 완료 후 60분 이내 Sol 6.2 #1, #2 검수 레인에 산출물 영수증 제출.
