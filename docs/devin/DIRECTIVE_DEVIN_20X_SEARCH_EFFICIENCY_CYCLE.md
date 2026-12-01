@objective-executor @demo1-devin-source-orchestrator @demo1-vibe-max-agency @demo1-core-request-router @meta-rayban-display @demo1-meta-display-simple-caption @demo1-meta-display-resume @frontend-display-debug @demo1-conversate-hint-context @demo1-evidence-debugging @demo1-repairing-from-live-evidence @rag-search-diagnosis @search-zero-result-recovery @safe-source-edit @compile-verify-smoke @start-rag-reload @positive-negative-neutral-judge @SKILL.md

# [DIRECTIVE] Devin 20기 동시 출격 — 메인 /chat 검색 파이프라인 효율 사이클 패치 지시서

- **문서 ID**: `DIRECTIVE_DEVIN_20X_SEARCH_EFFICIENCY_CYCLE`
- **대상 정본 표면**: Primary Surface 메인 `/chat` (로컬 `http://127.0.0.1:18180/chat`, 공개 `https://abandonwareai.kro.kr/chat`)
- **기준 규칙**: `AGENTS.md`, `GEMINI.md`, `docs/PRIMARY_SURFACE.md`, `docs/agents-rules/DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61.md`
- **배정 규모**: Devin 20기 (Disjoint 4개 계층 × 5개 세부 샤드, 동시 병렬 배정)
- **작성 기준일**: 2026-11-24

---

## 1. 지시 배경 및 목표 (Mission Statement)

메인 채팅 UI(`https://abandonwareai.kro.kr/chat`)에서 사용자 질의가 들어왔을 때, 백엔드 검색/RAG 파이프라인은 답변 품질과 응답 속도(Latency)를 좌우하는 핵심 병목입니다.
현재 코드베이스 분석 결과:
1. `HybridWebSearchProvider.java`(4,358줄)와 `UnifiedRagOrchestrator.java`(4,937줄), `WebFailSoftSearchAspect.java`(5,532줄)가 거대 모놀리스(God Class)로 얽혀 있어 한 프로바이더의 지연이 전체 채팅 파이프라인의 블로킹으로 번집니다.
2. 20기의 Devin을 무작정 투입할 경우 파일 수정 충돌(Lease Collision)과 빌드 파탄이 발생하므로, **"Wide & Shallow(독립된 얕은 작업 단위)"** 원칙과 **"5단계 효율 사이클(Efficiency Cycle)"**을 철저히 준수하여 20개 작업이 완전히 격리된 Seam을 패치하도록 통제합니다.
3. 최종 목표: 검색 레이턴시 대폭 단축, 검색 실패 시 정직한 페일소프트(Honest Fail-Soft), 검색 출처(Grounding Citations)의 투명한 실시간 SSE 렌더링 확립.

---

## 2. 5단계 효율 사이클 (Efficiency Cycle) 운영 규약

모든 Devin 워커(D01 ~ D20)는 반드시 아래 5단계를 순차적으로 통과해야 하며, 임의로 단계를 건너뛰거나 다른 워커의 파일 영역을 침범할 수 없습니다.

```
[Cycle 1: Intake & Lease] ──> [Cycle 2: Red/Green Mock] ──> [Cycle 3: Minimal Edit] ──> [Cycle 4: Focused Verify] ──> [Cycle 5: SOL 6.2 Gate]
  - Target lease 획득            - 격리 단위 테스트 작성        - 최소 라인 패치             - gradlew 집중 검증          - audit.json 영속화
  - Preimage SHA-256 기록         - 실패(RED) 재현             - LangChain4j 1.0.1 준수      - Exit code 0 증거 확보       - 최종 판정 및 종료
```

1. **Cycle 1: Intake & Lease Lock (작업 인수 및 경계 고정)**
   - 배정받은 `Target File`에 대해서만 독점 Lease를 획득하고 수정 전 `preimage SHA-256` 해시를 기록한다.
   - 선언된 경계 외부의 공통 설정 파일(`build.gradle`, `application.yml` 등)이나 他 샤드 파일 수정은 즉시 거부된다.
2. **Cycle 2: Red/Green Unit Mock Test (격리 실패 재현)**
   - 실제 네트워크/외부 유료 API를 직접 호출하지 않고, `MockProvider` 또는 단위 모의 객체 기반의 회귀 테스트를 작성하여 기존 결함(타임아웃 블로킹, N+1 파싱, 널 처리 미흡 등)을 RED로 재현한다.
3. **Cycle 3: Minimal Seam Patch (최소 라인 안전 패치)**
   - Spring Boot 및 LangChain4j `1.0.1` 핀을 절대 훼손하지 않고, 최소한의 파일과 라인으로 안전하게 패치한다.
   - 절대 금지: 임의 문자열 덧셈(Ad-hoc concatenation), 비밀값 하드코딩, 보안 필터 무력화.
4. **Cycle 4: Focused Local Verification (집중 로컬 검증)**
   - 전체 빌드를 돌리지 않고, 배정된 단위 테스트만 집중 실행한다:
     `.\gradlew.bat test --tests <해당테스트클래스> -Dorg.gradle.parallel=true`
   - PASS 증거(XML 리포트 경로, Exit Code 0)를 확보한다.
5. **Cycle 5: Handoff & SOL 6.2 Adjudication Gate (감사 기록 및 판정 인계)**
   - 변경 파일 목록, SHA-256 해시, 검증 로그를 `data/agent-handoff/devin-20261124-<ID>/audit.json`에 기록하고 종료한다.
   - 최종 병합 및 상위 무결성 검증은 상위 Codex SOL 6.2 검수 레인에서 인계받아 수행한다.

---

## 3. 데빈 20기 샤딩 매트릭스 (20-Worker Task Sharding Matrix)

상호 간섭 0%를 보장하기 위해 4대 계층(Strata A~D)에 각 5기씩 배치합니다.

| 워커 ID | Seam 계층 | 슬러그 (Task Slug) | 담당 대상 파일 (Target Boundary) | 핵심 임무 및 효율화 목표 |
|---|---|---|---|---|
| **D01** | Strata A (Query) | `query-smart-planner-lite` | `com/example/lms/search/SmartQueryPlanner.java` | 불필요한 서브쿼리 남발 차단 및 쿼리 플랜 수립 시간 단축 (최대 3개 쿼리로 제한) |
| **D02** | Strata A (Query) | `query-noise-clipper-kr` | `com/example/lms/search/NoiseClipper.java`, `LlmKeywordSanitizer.java` | 한국어 조사/특수문자/무의미 질의 토큰을 O(1) 정규식으로 초고속 제거 |
| **D03** | Strata A (Query) | `search-spend-governor-guard` | `com/example/lms/agent/search/GeminiSearchSpendGovernor.java` | 과도한 웹 검색 호출 방지, 세션당 일일/분당 쿼터 초과 시 안전 폴백 전환 |
| **D04** | Strata A (Query) | `search-need-selfask-decision` | `com/example/lms/gptsearch/decision/SearchDecisionService.java` | 단순 대화·인사말·코드 작성 시 불필요한 웹 검색을 사전에 차단(Zero Search Fast-Pass) |
| **D05** | Strata A (Query) | `query-entity-normalizer` | `com/example/lms/search/TypoNormalizer.java`, `CompanyNormalizer.java` | 주요 IT/기술/기업 고유명사 사전 캐싱으로 오탈자 교정 오버헤드 최소화 |
| **D06** | Strata B (Provider) | `provider-brave-failfast` | `com/acme/aicore/adapters/search/BraveSearchProvider.java` | Brave API 호출에 800ms 엄격한 타임아웃 및 서킷브레이커 적용(지연 전파 차단) |
| **D07** | Strata B (Provider) | `provider-naver-clean-parse` | `com/acme/aicore/adapters/search/NaverSearchProvider.java` | 네이버 블로그/뉴스 HTML 태그(`<b>`, `&quot;`) 정제 및 본문 스니펫 150자 클리핑 |
| **D08** | Strata B (Provider) | `provider-tavily-rag-snippet` | `com/abandonware/ai/agent/integrations/TavilyWebSearchRetriever.java` | Tavily 검색 결과에서 RAG 프롬프트에 불필요한 노이즈 URL/보일러플레이트 제외 |
| **D09** | Strata B (Provider) | `search-cache-caffeine-lru` | `com/acme/aicore/adapters/search/CachedWebSearch.java` | 동일/유사 쿼리에 대한 10분 TTL 인메모리 캐시 히트율 개선(반복 검색 비용 0화) |
| **D10** | Strata B (Provider) | `hybrid-provider-router-decouple`| `com/example/lms/search/provider/HybridWebSearchProvider.java` | 4,358줄의 모놀리스에서 개별 Provider 실행부를 전략 패턴(Strategy)으로 디커플링 |
| **D11** | Strata C (RAG/AOP) | `rag-rrf-fusion-isolator` | `com/example/lms/service/rag/orchestrator/UnifiedRagOrchestrator.java` | 4,937줄에서 RRF(Reciprocal Rank Fusion, k=60) 알고리즘을 독립 유틸로 분리 |
| **D12** | Strata C (RAG/AOP) | `rag-minscore-dynamic-filter` | `com/example/lms/search/provider/HybridSearchResultPolicy.java` | 유사도 0.6 미만 저품질 웹 스니펫의 프롬프트 유입 차단(환각 및 토큰 낭비 방지) |
| **D13** | Strata C (RAG/AOP) | `web-failsoft-aspect-slimming` | `ai/abandonware/nova/orch/aop/WebFailSoftSearchAspect.java` | 5,532줄 AOP의 불필요한 리플렉션/중복 로깅 제거, 401/403/429/Timeout 정규 상태화 |
| **D14** | Strata C (RAG/AOP) | `search-backoff-reactive-policy`| `ai/abandonware/nova/orch/aop/SearchAwaitBackoffPolicy.java` | 블로킹 Thread.sleep 제거, 리액티브 비차단 지수 백오프 스케줄러로 전환 |
| **D15** | Strata C (RAG/AOP) | `rag-degraded-honest-storage` | `ai/abandonware/nova/orch/storage/FileDegradedStorage.java` | 검색 실패 시 가짜 결과 생성 금지, 정직한 `degraded_honest` 상태 플래그 영속화 |
| **D16** | Strata D (Surface) | `chat-api-search-event-stream` | `com/example/lms/api/ChatApiController.java` | SSE 스트림에 검색 진행 이벤트(`search_start`, `search_hit`, `search_done`) 발행 |
| **D17** | Strata D (Surface) | `chat-ui-search-badge-render` | `static/assets/chat/chat.js` (또는 해당 UI JS) | `/chat` 화면에 '웹 검색 중...', '검색 완료(N건)' 상태 뱃지 및 지연 없는 표시 |
| **D18** | Strata D (Surface) | `search-citation-clean-anchor` | `com/example/lms/search/RequestTrace.java`, `TraceHtmlBuilder.java` | 검색된 본문 출처 인용(`[1]`, `[2]`) 링크를 안전한 새 탭 클릭 가능 앵커로 정규화 |
| **D19** | Strata D (Surface) | `search-probe-endpoint-sync` | `com/example/lms/api/SearchDebugController.java`, `SearchProbeService.java` | `/api/search/probe`를 통해 18180 운영 중 검색 상태를 무중단 진단 가능하게 정비 |
| **D20** | Strata D (Surface) | `chat-search-e2e-bench-harness` | `scripts/test_chat_search_benchmark.py` (신규) | `/chat` 메인 표면을 향한 검색 합성 질의 10종 E2E 레이턴시 및 결과 검증 하네스 |

---

## 4. 데빈 실행 및 디스패치 절차 (Execution & Dispatch Instructions)

본 지시서를 통해 관리형 대기열에 등록하거나 `scripts/dispatch_20x_devin.ps1`을 호출할 때의 표준 절차:

1. **사전 점검 (Preflight)**:
   - 시스템 가용 RAM >= 4GB/run 확인 (20기 순차/동시 스케줄링 시 메모리 고갈 방지).
   - Git 무단 수정 금지: `git commit`, `git push`, `git add -A` 절대 금지.
2. **배치 디스패치 명령**:
   ```powershell
   # 20개 작업 프리뷰 (Dry-run 검증)
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\dispatch_20x_devin.ps1 -Preview

   # 20기 순차/병렬 자동 접수 실행
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\dispatch_20x_devin.ps1
   ```
3. **완료 조건 (Definition of Done)**:
   - 20개 샤드 각각의 단위 테스트 PASS (`BUILD SUCCESSFUL`).
   - 메인 표면 `http://127.0.0.1:18180/chat` 부팅 후 검색 질의(예: "오늘의 주요 기술 뉴스 요약해줘") 시 3초 이내 응답 및 출처 인용 정상 노출.
   - `data/agent-handoff/devin-20261124-*/audit.json` 20건 생성 확인.

---

## 5. 비상 대응 및 가드레일 (Safety Guardrails)

- **AUTH/API 우선순위 준수**: `/chat` 검색 연동 시 1순위 OAuth(`chatgpt-oauth:*`), 2순위 Paid API, 3순위 Gemini를 엄수하며, Groq이나 로컬은 최후 폴백으로만 사용한다.
- **포트 18180 재기동 자유**: 검증 과정에서 18180 포트 재기동(`Start-RAG.bat`)은 100% 무료이며 자유롭게 수행한다. 단, 타 프로세스 kill은 금지.
- **비밀값 보호**: `.env`, `auth.json`의 원문 값을 읽거나 출력창에 노출하지 않으며, 환경 변수 명칭(NAMES)만 참조한다.
