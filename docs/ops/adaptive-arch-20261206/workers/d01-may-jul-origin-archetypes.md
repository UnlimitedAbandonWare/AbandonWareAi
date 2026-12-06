# d01 May-Jul 원형 아키타입 분석

## 결론(3줄 이내)
1. 2026-05..07의 확인 가능한 원형은 6월 26일 정제 소스 스냅샷과 7월 설계 문서에 이미 성숙한 적응형 RAG로 존재했다.
2. 유지 가치가 큰 코어는 PromptBuilder 경계, hybrid retrieval/fusion, bounded expansion, compressor, breaker, time budget, evidence proof다.
3. 반면 ChatWorkflow 중심화, AOP/optional bean 결합, 중복 게이트·retriever, 고정 예산과 미검증 차원 축소는 분리·통합·교체 대상이다.

## 검증 범위와 한계
- 기준: `codex/owned-runtime-browser-restart @ d325a1e2d00e7c45226ed7c455a543ad4feda6a7`; 지시서 ref `fec34fa862a0dd3451d91be8acd33d43d9994488`.
- 분석은 read-only git/docs/static-source만 수행했다. 제품 파일·스크립트 수정 0건, Gradle/서버/유료 API 실행 0건이다.
- 5월 커밋은 0건이고 첫 커밋은 2026-06-26이다. 따라서 "원형"은 그린필드 최초 구현이 아니라 최초 공개 스냅샷과 UAW/7월 설계 문서로 복원한 상태다.
- 6월 26일 게시 커밋이 수천 파일 단위라 개별 기능의 실제 최초 작성 시점이나 순차적 리팩터링 의도는 직접 복원할 수 없다. 이 보고서는 "확인 가능한 최초 공개 원형"으로 한정한다.

## 커밋 인벤토리(검증됨)
- `git log --since=2026-05-01 --until=2026-07-31 ...` -> exit 0, 총 16건, 첫 커밋 `01122deb` 2026-06-26T16:42:18+09:00. 기계 인벤토리: `var/adaptive-arch-20261206/workers/d01-may-jul-origin-archetypes/commit_inventory.json:5`.
- 6/26: secret guard, `AbandonWare3` merge, 정제 소스 게시 3연속 커밋과 safe profile 게시. `c90a5d2c`는 2364 file 변경, `bb2424c`는 594 file 변경, `48fd281`은 33 file 변경이다.
- 7/12: artifact cost, counter-evidence harmony, warm-path audit convergence 문서. 7/18: goal-next identity. 7/23: conversation-first console. 7/29: STAPS/count-hash proof 및 scoped instructions.
- `git ls-tree -r --name-only 48cea6e...` -> exit 0, 6644 rows. 초기 스냅샷 metrics: `var/adaptive-arch-20261206/workers/d01-may-jul-origin-archetypes/origin_tree_metrics.json:2`.
- 초기 스냅샷에는 `main/java` 1913개 Java와 병행 `java/` 1872개, `app/src/main/java` 390개, `lms-core` 320개, `backup` 93개 Java가 함께 있었다. CitationGate는 전체 스냅샷 기준 32개, HybridRetriever 4개, SelfAskPlanner 23개였다.

## 원형 설계 의도 복원
1. **적응형 조합:** 질문 복잡도·위험·예산·플레이트 신호로 검색 대상/K/예산/재랭킹/게이트를 조정하려 했다. Plan 선택과 힌트 소비는 분리되어 있었다(`docs/archive/UAW-20261129-precompact.txt:2051`, `:2057`, `:2064`).
2. **질문 확장은 bounded:** SelfAsk/ExtremeZ도 정보 결핍·모순·고위험 꼬리에서만 lane, 질의 수, 시간 예산 제한 아래 확장했다(`docs/archive/UAW-20261129-precompact.txt:314`, `:324`, `:327`).
3. **근거 중심 조립:** 수집·선별 후 최종 프롬프트는 PromptBuilder 경계에서 조립했다(`docs/archive/UAW-20261129-precompact.txt:1108-1111`).
4. **압축은 anchor/budget 중심:** AnchorNarrower와 DynamicContextCompressor로 문서·토큰 예산과 앵커 압력을 다뤘다(`docs/archive/UAW-20261129-precompact.txt:81`, `:93`, `:1797`).
5. **실패를 숨기지 않음:** silent failure, 429, slow call, CFVM signature/JB-CB를 기록해 cooldown·K 배분·복구 정책에 연결하려 했다(`docs/archive/UAW-20261129-precompact.txt:967-982`, `:1026-1031`).
6. **증거는 count/hash-only:** 7/29 STAPS 문서는 raw text/secret 대신 요청 귀속 hash와 count 중심 영수증을 요구했다(`var/adaptive-arch-20261206/workers/d01-may-jul-origin-archetypes/original_docs/ba93b4ff__docs__superpowers__specs__2026-07-29-staps-latent-tail-request-proof-design.md:224`, `:278`, `:289`).

## 원형 대비 현재 상태
- 진입 구조는 유지된다. `ChatService.continueChat`가 ChatWorkflow로 위임한다(`main/java/com/example/lms/service/ChatService.java:60-73`).
- 그러나 ChatWorkflow는 19,465 lines, `required=false` 34건까지 비대해졌다(`var/adaptive-arch-20261206/workers/d01-may-jul-origin-archetypes/static_audit.json:7`, `main/java/com/example/lms/service/ChatWorkflow.java:211`, `:577`, `:607`, `:613`).
- HybridRetriever는 코어로 살아 있지만 SelfAsk/fusion/fallback/telemetry가 한 클래스에 집적돼 있다(`main/java/com/example/lms/service/rag/HybridRetriever.java:532`, `:1652`, `:2739-2763`).
- compressor 코어는 유지되나 공개 /chat direct compression과 legacy ContextOrchestrator Overdrive 경로는 분리해야 한다(`main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java:233`, `:328`, `main/java/com/example/lms/service/rag/ContextOrchestrator.java:224-243`, `:344-360`).
- active `main/java`에도 CitationGate 5종, HybridRetriever 2종, ExtremeZSystemHandler 2종, RawMatrixBuffer 2종, DynamicRetrievalHandlerChain 2종이 남아 있다(`var/adaptive-arch-20261206/workers/d01-may-jul-origin-archetypes/static_audit_brief.txt:88-92`).
- AOP 43개가 존재하고 RagCompression/ExtremeZ는 HybridRetriever 결과나 호출을 가로채 행동을 바꾼다(`var/adaptive-arch-20261206/workers/d01-may-jul-origin-archetypes/static_audit_brief.txt:97`, `main/java/ai/abandonware/nova/orch/aop/RagCompressionAspect.java:67-69`, `main/java/ai/abandonware/nova/orch/aop/ExtremeZBurstAspect.java:128-149`).

## 6-way 분류
| ID | 메커니즘 | 분류 | 근거 요약 |
|---|---|---|---|
| D01-01 | ChatService -> ChatWorkflow 얇은 진입 위임 | KEEP | `ChatService.java:60-73` |
| D01-02 | ChatWorkflow 중앙 절차 오케스트레이션 | DECOUPLE | 19,465 lines, 34 optional, `ChatWorkflow.java:211` |
| D01-03 | PromptBuilder 최종 조립 경계 | KEEP | UAW `:1108-1111`, `ChatWorkflow.java:4096-4097` |
| D01-04 | HybridRetriever + RRF/weighted fusion 코어 | KEEP | `HybridRetriever.java:532`, `:1652`, `:2761` |
| D01-05 | SelfAsk/QueryBurst/ExtremeZ bounded expansion | REFINE | `SelfAskPlanner.java:141`, `:180-205`; `ExtremeZBurstAspect.java:128` |
| D01-06 | DynamicContextCompressor/AnchorProbe | KEEP | `DynamicContextCompressor.java:233`, `:328`, fail-soft `:373` |
| D01-07 | legacy ContextOrchestrator Overdrive 경로 | DECOUPLE | `ContextOrchestrator.java:57-67`, `:224-243`, `:344-360` |
| D01-08 | Plan hints와 요청별 K/예산/검색 순서 | REFINE | `PlanHintApplier.java:154-174`, `:482-515` |
| D01-09 | YAML Plan DSL 전체 pipeline 실행 환상 | RETIRE_CANDIDATE | unwired keys 추적 `PlanHintApplier.java:715`, `:785`, `:803` |
| D01-10 | CFVM/Failure Pattern/JB-CB/Boltzmann | REFINE | `RawMatrixBuffer.java:20-24`, `CfvmFailureRecorder.java:81-97` |
| D01-11 | NightmareBreaker silent-failure/429 회로 | KEEP | `NightmareBreaker.java:33-38`, `:94`, `:358-360` |
| D01-12 | 요청 TimeBudget/cancellation/concurrency | KEEP | `PublicRequestBudgetGuard.java:247-280` |
| D01-13 | LlmRouterBandit UCB1/cooldown/Retry-After | REFINE | `LlmRouterBandit.java:30-36`, `:52`, `:161`, `:226` |
| D01-14 | CitationGate 다중 구현 | CONSOLIDATE | active 5종 `static_audit_brief.txt:88` |
| D01-15 | FactVerifier/release/partial release | REFINE | `FactVerifierService.java:56`, `:346`, `:489`, `:562`, `:663` |
| D01-16 | 다중 패키지/다중 루트 구현 복제 | CONSOLIDATE | 초기 4-5개 병행 루트, active duplicate `static_audit_brief.txt:88-92` |
| D01-17 | AOP 기반 숨은 오케스트레이션 확장 | DECOUPLE | 43 aspects, `RagCompressionAspect.java:67-69` |
| D01-18 | optional bean/required=false silent fail-soft | REPLACE | `ChatWorkflow.java:381`, `ContextOrchestrator.java:57`, `HybridRetriever.java:92` |
| D01-19 | 고정 라인/TopK/플레이트 예산 | REPLACE | UAW `:202`, `:1779-1780`; caps `PlanHintApplier.java:27` |
| D01-20 | Matryoshka unmeasured dimension slicing | REPLACE | shape!=recall `...staps...md:183`, `:204`; live wrapper `:21`, `:64` |
| D01-21 | AutoLearn idle closed-loop | REFINE | `UawAutolearnOrchestrator.java:73-130`, `:216` |
| D01-22 | 요청 귀속 redacted trace/count-hash proof | KEEP | `ChatWorkflowRequestTraceEnvelope.java:11`, `:98-101`, `:270` |
| D01-23 | SUPPORT/FALSIFY/NEUTRAL 비다수결 심사 | KEEP | counter doc `:52`, `:86`, `:110`; STAPS `:206-218` |

분류 집계와 각 항목의 original/live evidence는 `var/adaptive-arch-20261206/workers/d01-may-jul-origin-archetypes/summary.json`에 기계 판독 가능 형태로 있다. JSON parse와 225개 file:line 참조 존재 검증은 `validate_summary_refs.py` exit 0이다.

## 목표 아키텍처로의 해석
- KEEP 코어는 제거 대상이 아니라 포트·계약을 명확히 해야 하는 자산이다.
- DECOUPLE 대상은 기능 자체보다 소유권이 문제다. ChatWorkflow와 AOP가 행동 선택을 숨기지 않고 ExecutionPlan/adapter가 명시적으로 소유해야 한다.
- CONSOLIDATE 대상은 이름뿐 아니라 정책·테스트·호출자 기준 canonical 하나를 정해야 한다.
- REPLACE/RETIRE_CANDIDATE는 아이디어 폐기가 아니라 "암묵적 fail-soft", "고정 예산 일반화", "선언=실행"이라는 검증되지 않은 가정을 폐기한다는 뜻이다.

## Campaign 가설에의 입력
- H1(근거 승격 간극): 부분 지지. PromptBuilder는 KEEP이나 retrieved/prompt/citable/public를 분리해야 한다.
- H2(중복 게이트/retriever): 강하게 지지. 초기 스냅샷부터 복제, 현재 active main/java에도 다중 구현이 남아 있다.
- H3(FactVerifier 과차단): 부분 지지. 현재는 단순 차단기가 아니라 복구·partial release 결합체이므로 verifier-public release 책임 분리가 더 정확하다.
- H4(동적 제어 진동/중복 검색): 정적 구조상 위험 후보. SelfAsk/ExtremeZ/AOP/recovery가 같은 호출을 중복 확장할 수 있으나 실제 중복 SEARCH_STARTED count는 NOT_RUN.
- H5(GraphRAG lineage): 확인 필요. 본 작업에서는 GraphRAG live lineage 계수를 검증하지 않았다.

## NOT_RUN
- Gradle build/test: analysis/evidence mode에서 금지되어 실행하지 않음.
- 서버 restart, 18180 또는 공개 /chat 검증, live paid/free provider 호출: 실행하지 않음.
- 런타임 promotion evidence count, duplicate SEARCH_STARTED count, GraphRAG lineage precision/coverage: 실행하지 않음.
- `.env/.secrets/auth.json` 열람: 실행하지 않음.
- git write: 실행하지 않음.
- rulecheck NOT_RUN: 58개 산출물 전체 검사는 `UnicodeDecodeError`로 exit 2(`var/adaptive-arch-20261206/workers/d01-may-jul-origin-archetypes/rulecheck/run_meta.json:4-5`). 대신 두 acceptance 산출물 focused 검사는 exit 0, BLOCK=0(`var/adaptive-arch-20261206/workers/d01-may-jul-origin-archetypes/rulecheck-focused/REPORT.md`).

## 남은 위험/후속 권장
1. H1/H4는 정적 분석만으로 확정 불가하므로 Group B/C에서 동일 빌드의 실제 요청 trace로 계수해야 한다.
2. CONSOLIDATE는 파일 수가 아니라 active sourceSet과 실제 bean 선택 기준으로 진행해야 한다.
3. CFVM/AutoLearn은 유망한 적응 신호지만 production 자동 변경이 아니라 staged candidate와 승인된 release contract로 제한해야 한다.
