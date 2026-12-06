# Group A-3: 2026-11..2026-12 정제 효과와 잔여 실행 공백

## 결론 (3줄 이내)
1. 11~12월의 진짜 정제는 실행 원장/SSE, 압축 롤백, lineage 진단, exact-subset 검증, plan self-latch 제거, BFF 취소, fleet false-DONE 경계다.
2. 그러나 `PROMOTION_EVIDENCE_GAP`, 턴 단위 `SEARCH_STARTED` 비단일성, `graphRetrievedCount`의 분리된 의미는 아직 남아 있다.
3. 현재 라이브 트리는 clean `d325a1e2`가 아니라 검증된 working-tree delta가 겹친 상태이므로, 과거 보고서보다 현재 file:line 기준으로 판정해야 한다.

## 검증 범위와 방법
- 읽기 전용: 제품/스크립트 수정 0, Gradle 0, 서버 재시작 0, 실외부 API 0, 비밀파일 0, git write 0.
- 커밋 범위: `fec34fa8..d325a1e2` 총 447개 중 `main/java`, `main/resources`, `src/test/java` 접촉 166개. 범위 토폴로지상 10월 커밋이 섞여 있어 기간 판정은 2026-11/12 날짜 157개로 좁혔다.
- 핵심 파일 접촉 26개 커밋: `ChatApiController`/`ChatWorkflow` 각 9회, `RagEvidenceAttributionService` 7회, `FactVerifierService` 6회.
- 명령 근거: `codex_git_inspect.py head-rev --json` exit 0, read-only `git log --name-status` exit 0, 6개 `-G` topic scan exit 0. 기계 산출물은 `data/agent-handoff/devin-sub/20261206-111321-group-a-3-analyze-2026-11-2026-1-a13d53/range-product-commits.json`, `gitlog-pickaxe-summary.json`, `key-commit-diff-term-scan.json`.
- 현재 작업트리 판정: `ChatApiController`, `AnswerExecutionTrace`, `ChatWorkflow`, `FactVerifierService`, `ChatRunExecutionContext`, `ChatRunRegistry`, `RagEvidenceAttributionService`, `ChatRelationEvidenceStep`, `chat-progress-view.js`, `chat.js`가 HEAD 대비 tracked modification이다(`diff-names.json`).

## 커밋에서 확인된 유효 정제
| 시기/커밋 | 정제 | 현재 판정 |
|---|---|---|
| 11월 `c330c775` | browser BFF cancellation/SSE recovery | KEEP. caller abort와 upstream timeout을 나누고 `user_abort`를 재시도 불가로 둔다(`frontend/src/lib/bff.js:149`,`:160`,`:322`). |
| 12/1 `ff0c9ea8`, `5c713118` | execution trace와 검색/계보 신호 연결 | KEEP/CONSOLIDATE. 실행 원장은 유효하나 검색 개시 producer는 아직 통합 중이다(`ChatRunExecutionContext.java:175`, `ChatApiController.java:5804`). |
| 12/1 `13c74d99`, `5c713118` | compression candidate와 원본 롤백 | 유효. locator 전멸·교차검증 붕괴·graph 소실 시 원본 유지(`ChatWorkflow.java:3543`-`3558`). |
| 12/1 `2023b008` | ordinary exact-subset verification | 부분 유효. per-span 경로는 있으나 legacy detach/postprocess 경계가 남는다(`ChatWorkflow.java:5788`,`:5877`,`:6298`). |
| 12/1 `e12c61e7` | canonical retrieval/fusion/KG context propagation | KEEP. seeded KG와 fusion receipt는 유지할 코어다(`HybridRetriever.java:2108`,`:2120`,`:2154`). |
| 12/1 `af74085f` | citation gate fallback 및 graph metadata 인식 정제 | 부분 유효. 그러나 promotion AND 구조는 그대로다(`RagEvidenceAttributionService.java:513`,`:553`). |
| 12/3 이후 mixed wave | firstBrokenStage/recoveryAction 및 relation provenance 보강 | 부분 유효. 현재 exact graph join과 direction metadata는 있으나 일부 older report gap는 live source에서 이미 개선됐다. |
| 12/6 `34c9f5ee` | distinct locator/conditional release 반례 닫기 | 방향은 맞지만 W2급 최종 공개 gap을 모두 제거했다고 볼 근거는 없다. |

## 최근 ops 보고서와 현재 라이브 소스의 차이
- `codex-chat-engine` 최종 보고는 JUnit 18/18, Node 69/69, Chromium 8/8, 증분 재연결·취소·foreign leak 0을 보고한다(`FINAL_CAMPAIGN_REPORT.md:107`-`117`). 이것은 실행 원장 정제가 실제로 효과 있었다는 가장 강한 근거다.
- 같은 보고의 Turn 2는 `SEARCH_STARTED` 2회, `retrieved=3/prompt=3/citable=0/final=0`, `firstBrokenStage=PROMOTION`이다(`live-w2-dev-receipt.json:51`-`85`). 즉 관측성은 좋아졌지만 답변 승격 결함은 남았다.
- W2-D12가 지적한 relation provenance mismatch는 현재 라이브 bytes에서 일부 이미 개선됐다. `relation_direction`, `graphPath`, `retrieval_source`가 들어가고(`ChatRelationEvidenceStep.java:249`-`252`), `graphPromotedMarkers` exact join이 있다(`ChatWorkflow.java:3812`-`3826`, `ChatApiController.java:7191`-`7207`). 그래도 같은 URL의 다른 passage는 merge의 URL+direction key에서 탈락할 수 있다(`ChatRelationEvidenceStep.java:256`-`277`).
- `agy5` 공정 배분은 실제 코드로 들어왔지만 opt-in 기본 OFF이며 라이브 3/4/5 수락은 NOT_RUN이다(`devin_fleet_supervisor_helper.py:1040`-`1042`, `devin_fleet_progress.py:1776`-`1814`, `docs/ops/agy5-parallel-20261206/REPORT.md:141`,`:193`).

## 6-way 분류 요약
- **KEEP**: ChatService 얇은 위임, SSE/execution ledger, PromptBuilder citable/background 분리, canonical HybridRetriever/RRF/seeded KG fence, relation bounded pair 실행, BFF cancellation, exact-ID acceptance gate.
- **REFINE**: terminal lineage/firstBrokenStage, promotion gate, exact-subset verification, graph route/telemetry, relation provenance, ExecutionPlan managed overrides, fair-share, fleet outcome→allocation boundary.
- **CONSOLIDATE**: SEARCH_STARTED producer, compression locator/passage identity, CitationGate 5종, dual HybridRetriever lane.
- **DECOUPLE**: ChatWorkflow 중앙 절차 오케스트레이션, distributed recovery escapes.
- **REPLACE**: promptCitableCount missing-metric fallback.
- **RETIRE_CANDIDATE**: graph heuristic fallbacks, legacy ContextOrchestrator/Overdrive branch, legacy Devin orchestrator launchers.

## 핵심 잔여 실행 공백
1. **PROMOTION_EVIDENCE_GAP**: coverage는 후보 집합 단위로 계산되고 승격은 전체 AND다. 독립 citation minimum이 별도 차단한다(`RagEvidenceAttributionService.java:386`-`437`,`:513`-`518`,`:553`-`568`). 상세 영수증은 candidate/locator/filter 통과 1에도 promoted 0, `evidence_gate_blocked`를 보인다(`live-rag-graphrag-18180-proof.json:60`-`72`).
2. **중복 SEARCH_STARTED**: rag-stage dedupe는 생겼지만(`ChatRunExecutionContext.java:141`-`171`) controller 변환과 graph direct event가 따로 있다(`ChatApiController.java:5804`-`5812`, `ChatRelationEvidenceStep.java:112`-`116`). 실제 재검색 횟수는 start/finish 짝이 없어 미확정이다.
3. **graphRetrievedCount=0 해석**: 이 값은 relation WEB 순증만 센다(`ChatWorkflow.java:3501`-`3502`). seeded KG는 `retrieval.kg.seeded.authorizedCount`/`status`로 따로 봐야 한다(`HybridRetriever.java:2154`-`2169`). 따라서 0은 미활성이 아니라 계측 분리 신호다.
4. **lineage 진단 미완성**: `silentDrop`에는 promotionGap이 들어왔지만 `firstBrokenStage`는 `RETRIEVAL`/`PROMPT_RENDER`를 만들지 못하고 공개 `promptCitableCount`는 fallback으로 부풀 수 있다(`ChatApiController.java:7212`-`7217`,`:7239`).

## 설계 비교
| 축 | 현재(정제 후) | 목표 적응형 설계 |
|---|---|---|
| 실행 원장 | seq/executionEvent/복원이 live 검증됨 | 유지하되 이벤트 producer ownership을 turnId/stage/attempt로 통일 |
| 승격 | 관측성은 좋아졌지만 집합 coverage + AND + citationMin 이중 차단 | 후보별 coverage, 독립 locator 수, 첫 거절 사유를 승격 계약으로 기록 |
| GraphRAG | relation/seeded 계측이 분리되고 provenance는 일부 개선 | passage ID 기반 exact join, seeded/relation 통합 해석, heuristic 폴백 퇴역 |
| 검증/공개 | exact-subset과 unattributed hold가 생김 | span-level postprocess compatibility와 release/freeze 분리 |
| 적응 제어 | self-latch/managed-key 정리는 진전 | recovery single-pass token과 stage-owner budget으로 분리 |
| 운영 fleet | exact-ID와 fair-share opt-in이 생김 | live 수락 후 기본값 결정, raw telemetry와 운영 strategy 소비 완전 분리 |

## NOT_RUN
- Gradle compile/test: **NOT_RUN** — analysis/evidence mode.
- 서버 재시작, live `/chat` 또는 브라우저 품질 측정: **NOT_RUN**.
- 외부 유료/무료 provider 호출: **NOT_RUN**.
- `.env`/`.secrets`/`auth.json` 열람: **NOT_RUN**.
- git write: **NOT_RUN**.
- 동일 질의 rank 회귀, 실제 재검색 횟수 pairing, fair-share live 3/4/5 수락: **NOT_RUN**.

기계 판독 요약과 전체 25개 finding은 `var/adaptive-arch-20261206/workers/d03-nov-dec-refinement-and-gaps/summary.json`에 있다.
