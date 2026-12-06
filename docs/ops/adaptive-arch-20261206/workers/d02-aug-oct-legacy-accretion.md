# Group A-2: 2026-08..2026-10 커밋 509건 레거시 누적 분석

- worker: `d02-aug-oct-legacy-accretion` · base: `d325a1e2d00e7c45226ed7c455a543ad4feda6a7` (`codex/owned-runtime-browser-restart`)
- 산출물: `var/adaptive-arch-20261206/workers/d02-aug-oct-legacy-accretion/summary.json` (machine-readable, 6-way 분류)

## 결론 (3줄 이내)
1. 누적의 근본 원인은 **ChatWorkflow 중심 절차적 오케스트레이션 + AOP 후처리 + TraceStore 플래그 공유** 구조에서 정책 경계가 침식된 것이다.
2. 10월 자동 스냅샷 커밋들은 원인 제거가 아니라 strict 모델 fallback·cheap retry·unknown release 같은 **증상 은폐 패치**를 반복 누적했다.
3. CitationGate 5종·HybridRetriever 2종·ExtremeZ/Overdrive 다중 구현과 미사용 dead branch가 공존하므로, 통합(CONSOLIDATE)/분리(DECOUPLE) 대상이 명확히 확인된다.

## 1. 커밋 인벤토리 (검증 근거)
- 기간 2026-08-01..2026-10-31 전체 **509커밋**, 대상 메커니즘 관련 **106커밋** — `var/adaptive-arch-20261206/workers/d02-aug-oct-legacy-accretion/commit_inventory.json:7`, `:8`
- 그룹 분포: citation_gate 32, cfvm 29, overdrive_extremez 29, adjacent_guard 20, chat_workflow 18, fact_verifier 8, hybrid_retriever 7, context_orchestration 7 — `commit_inventory.json:9-18`
- 월 분포: 8월 2(전체)/0(대상), 9월 406/90, 10월 101/16 — 인벤토리 스크립트 출력(`inventory_commits.py` 실행, exit 0)
- 9월은 2026-09-27 대량 스냅샷/삭제/마이그레이션 chunk가 주류이고, 10월은 `chore: 자동 올리기` 자동 스냅샷 + `433bd6f5` 대량 import(1,863 paths) + `0830b431` 기능 커밋 — `diff_summary.json:2487`, `:3430`
- **이력 한계**: 8월 대상 변경 0건 + 9/27 대량 게시로, 그 이전 설계 의도는 이 브랜치 이력만으로는 복원 불가(확인 필요 항목).

## 2. 6-way 분류 요약 (전체 앵커는 summary.json findings[])
| 분류 | 메커니즘 |
|---|---|
| DECOUPLE | ChatWorkflow 중앙 파이프라인(A2-01), RagCompressionAspect AOP seam(A2-14), ExtremeZBurstAspect AOP 확장(A2-17) |
| CONSOLIDATE | 검증 release 정책(A2-02), no-evidence fallback(A2-06), integrations HybridRetriever(A2-08), legacy/trivial CitationGate(A2-10), Overdrive narrowing 계열(A2-15), 병렬 CFVM 패키지(A2-20) |
| REFINE | FactVerifierService(A2-03), canonical HybridRetriever(A2-07), service CitationGate(A2-09), ContextOrchestrator(A2-12), canonical ExtremeZSystemHandler(A2-16), CFVM decision/evidence telemetry(A2-19) |
| REPLACE | strict/default 모델 fallback(A2-04), detour cheap retry(A2-05) |
| KEEP | DynamicContextCompressor(A2-13), Nova protocol CitationGate(A2-11) |
| RETIRE_CANDIDATE | trivial ExtremeZ/Overdrive 구현(A2-18), dead/shadow config branch(A2-21) |

## 3. 검증된 핵심 증거 (file:line)

### 유기적 과결합
- `ChatWorkflow` 19,448 lines / 449 methods / `@Value` 63개 / TraceStore 키 520종 — `static_audit.json:5`, `:6`, `:189`, `:972`
- DI가 검색·검증·가드·메모리를 한 클래스에 집결 — `main/java/com/example/lms/service/ChatWorkflow.java:562`, `:607`
- AOP 두 개가 `HybridRetriever.retrieve`를 가로채고 ContextOrchestrator도 같은 compressor를 재호출 — `main/java/ai/abandonware/nova/orch/aop/RagCompressionAspect.java:67`, `main/java/ai/abandonware/nova/orch/aop/ExtremeZBurstAspect.java:128`, `main/java/com/example/lms/service/rag/ContextOrchestrator.java:231`, autoconfig 기본 enabled `NovaOrchestrationAutoConfiguration.java:196`, `:208`

### 중복 가드
- CitationGate 5종: service(soft-pass, count+validateAndFix+entity 정렬) `service/guard/CitationGate.java:11`, legacy(`DiverseSamplingOrchestrator`가 직접 new) `lms/guard/CitationGate.java:13` + `ensemble/DiverseSamplingOrchestrator.java:104`, protocol 전용 `nova/protocol/guard/CitationGate.java:11`, 미참조 소형 2종 `com/abandonware/ai/gates/CitationGate.java:6`, `agent/integrations/guard/CitationGate.java:4`
- HybridRetriever 2종: canonical `service/rag/HybridRetriever.java:57` vs integrations `agent/integrations/HybridRetriever.java:24`(tool lane `RagRetrieveTool.java:31`에서 사용)
- ExtremeZ 다중 구현: canonical `service/rag/burst/ExtremeZSystemHandler.java:122` vs trivial `agent/integrations/service/rag/overdrive/ExtremeZHandler.java:4`, `com/abandonware/ai/modes/ExtremeZSystemHandler.java:6`
- UnifiedRagOrchestrator가 canonical HybridRetriever의 web/SelfAsk 부수효과를 명시적으로 회피 — `orchestrator/UnifiedRagOrchestrator.java:231`, `:2621` (부수효과의 실재를 교차 확인)

### 증상 은폐 패치
- strict 모델 선택 실패를 내부 fallback으로 완화 — `ChatWorkflow.java:1619`, `:1626`, 구현 `:14045`, `:14082`; 추가 커밋 `0830b431` — `diff_summary.json:3466`, `:3474`
- 인용 부족 시 site-hint 재검색·강제 재생성·evidence-only 복원 — `ChatWorkflow.java:6738`, `:6822`, `:6880`, `:6896`; 10-06 재배치 `diff_summary.json:2944`
- verification release 분기 다층화(partial/unknown/unavailable/grounded) — `ChatWorkflow.java:5901`, `:5979`, `:5997`, 게이트 `:12476`, `:12528`, `:12548`

### dead branch
- `debug.hybrid.bypass`는 선언만 존재하고 동일 파일 내 유일 매치 — `ChatWorkflow.java:693`
- softmax fusion 기본 `calibration:none`으로 사실상 비활성·RRF fallback — `HybridRetriever.java:227`, `:234`
- trivial ExtremeZ/Overdrive 구현은 참조 탐색에서 canonical bean(`RagChainConfig.java:105`) 외 매치 없음 (grep exit 0)

## 4. 설계 비교 (current vs target)
- **현재(organic)**: ChatWorkflow 절차적 조립 + AOP 사후 개입 + TraceStore 플래그로 서로를 회피하는 구조. 실패 후 fallback/retry/regeneration이 분산되어 원인·복구 추적이 어렵고, 같은 이름의 guard/retriever/burst가 패키지별로 공존한다.
- **목표(adaptive)**: ExecutionPlan·budget이 retrieval/verification/recovery를 명시적으로 소유하고, citation/evidence promotion은 lineage-aware 단일 파이프라인, CFVM은 관측·학습 신호만 제공, AOP는 관측 전용, tool/strict-local retrieval은 별도 port로 분리한다.
- 근거 수용도: H2(중복 CitationGate/HybridRetriever·압축 소유권 중첩)는 **strong support**. H3(FactVerifier 과차단)은 partial/unknown release가 이미 추가되어 **부분적 — over-blocking보다 release 정책 분산이 더 정확한 진단**. H1(promotion→공개 단절)·H4(dynamic-control oscillation/duplicate SEARCH_STARTED)·H5(GraphRAG lineage)는 이번 정적 감사만으로는 미검증 — **확인 필요**.

## 5. NOT_RUN (explicit)
- Gradle 빌드/테스트: analysis/evidence mode에서 금지 — **NOT_RUN**
- 서버 재시작·18180 검증·live 유료 API·브라우저 확인: 범위 외 — **NOT_RUN**
- product source mutation: 0건 (쓰기는 허용된 worker 경로와 handoff 결과 파일뿐)

## 6. 잡음 기록
- 10월 자동 스냅샷 제목 다수가 인코딩 깨짐(mojibake)이나 내용 분석에는 영향 없음. 트리 내 비정상 파일은 발견하지 못했으나 전체 트리 검사는 범위 외.
