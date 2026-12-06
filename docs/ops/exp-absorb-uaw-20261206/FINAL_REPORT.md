# AbandonWareAi 에이전트 경험 데이터 정제·기능 흡수 및 UAW 아키텍처 고도화 최종 종합 보고서 (`agy-exp-uaw-20261206`)

실호출(유료 외부 API) 0 · 비밀 열람/출력 0 · Git 쓰기/커밋/푸시 0 · 종료 시 보유 리스 0 · 외래 리스 침범 0

- **총괄 지휘**: Antigravity Desktop (`executionOwner="agy"`, 캠페인 ID `agy-exp-uaw-20261206`)
- **기준 저장소 / 브랜치 / 커밋**: `UnlimitedAbandonWare/AbandonWareAi` · `codex/owned-runtime-browser-restart` · 라이브 기준 `HEAD d325a1e2d00e7c45226ed7c455a543ad4feda6a7` (웹 지시서 기준 커밋 `fec34fa862a0dd3451d91be8acd33d43d9994488` 대비 `+456` 커밋)
- **수행 시간**: `2026-12-06 16:41 ~ 18:11 KST` (3웨이브 반복 정제 및 `SOL-5` 3라운드 독립 반례 검수 완주)
- **독립 최종 검수(`SOL-5`, `gpt-6.2-sol` high, `01a24a7e-0628-7e60-97e9-6b5aa3251c23`)**: 오프라인 후보 소스 **PASS** · 단위·어설션 무결성 **PASS** (`93` JUnit / `104` pytest `<testcase>`, `34` subtests) · 오프라인 JVM 4원 구성요소 비교 **PASS** (`Combined 12/12`, 신규 미학습 `6/6`) · `UAW.txt` 정합성 **PASS** (`781`행, `UAW_DRIFT` `62/62 MATCH`, 중복 태그 `0`, `PRIVATE_ENVELOPE 0`) · 외래 리스 비침범 **PASS** · 라이브 `18180` 운영 포트 반영 및 실브라우저 OAuth 생성 대조 **HOLD / NOT_RUN** (기존 `18180` JVM `PID 55012` 및 외래 활성 리스 보호).

---

## A. 세션 분석 결과

1. **조사 범위·규모·기간 (`var/exp-absorb-uaw-20261206/baseline/empirical_session_corpus_summary.json`)**:
   - **Git 이력 (`2025 ~ 2026-12-06`, 총 `905`커밋)**: `2025` 이전 `5`건, `2026-05~07` 초기 형성기 `16`건, `2026-08~10` 기능 확장·실험기 `509`건, `2026-11~12` 규율화·동적 RAG 정착기 `375`건. 구조화 경험 트레일러(`Pattern:`/`Failed-Approach:`)가 달린 초기 실험(`a42736ba`, `2fc0a09c`, `f8d89568`)에서 수락률은 `10/12 -> 12/12`로 상승했으나 비캐시 콜드 회상 시 지연이 `201ms -> 7,672ms`(38배)로 급증한 핵심 반례를 확보함.
   - **Codex Desktop / CLI (`2026-09 ~ 2026-12-06`)**: `~/.codex/sessions` 롤아웃 `2,159`개(`3,827.61 MB`, 최근 14일 표본 `60`세션 명령 `1,476`회 중 성공 `84.42%`, `rg` `684`회 중 비정상 종료 `146`회, 출력 잘림 `75`회 약 `2.41M` 추정 토큰, 문서 재읽기 `36`회) 및 `data/agent-handoff/codex-autonomy` `4,897`작업 디렉터리(`4,449` 저널 파싱: `verified=1,938`, `partial=1,951`, `blocked=122`, `superseded=82`, `abandoned=24`).
   - **Antigravity Desktop / CLI (`2026-10-06 ~ 2026-12-06`)**: `~/.gemini/antigravity/brain` 트랜스크립트 `638`개(`298.84 MB`, 등록된 demo-1 대화 `65`개). 30일/120일 구간 드리프트 실측에서 장기 대화 후반부 동일 도구 반복 호출률이 `1.37% -> 2.67%`(`repeatDriftRatio=1.95`)로 거의 2배 상승하고 시스템 메시지 비중이 `13.3% -> 19.8%`로 증가하는 컨텍스트 열화 패턴을 정량 확인함.
   - **Devin 함대 및 GrokBot (`2026-09 ~ 2026-12-06`)**: `data/agent-handoff/devin-fleet` 매니페스트 `931`개(`98` 진행 매니페스트 합산 `PASS=552`, `NO_RESULT=78`, `FAIL=68`), 로컬 디스패치 `297`폴더, `verified_trace_index.jsonl` `34`행, GrokBot 인덱스 `114`세션(`Abandon_X.txt` 대조 완료; 로컬 저장소에 `AbandonX_A.txt`는 존재하지 않음을 확인).
2. **발견된 고가치 성공 패턴 vs 반복 실패 패턴**:
   - **고가치 성공 패턴**: ① 초기 공개 근거에 관계 공백(`hasPublicEvidenceGap`)이 있을 때 복수 독립 URL이 교차 지지하는 공식 호스트·토픽을 우선 탐색하는 전략(`EXP-CHAT-REL-001`), ② 멀티턴 주제 정정 시 구 웹 근거 병합 차단 + 비사용자 요약 헤더 배제(`EXP-CHAT-CTX-002`), ③ `401/403/429` 종단 영수증과 `200 OK` 빈 결과를 분리해 무의미한 폴백을 차단하는 원인 분리 복구(`EXP-CHAT-WEB-003`), ④ 단발 증분(`--tool-summary --incremental`) 마찰 감사 및 원본 커밋 계보 중복 제거(`EXP-TOOL-AUDIT-004`).
   - **격리된 실패·오염 반례**: ① 실시간 요청마다 콜드 프로세스/Git 스캔을 호출해 38배 지연을 유발한 경로(`CEX-COLD-RECALL-001`), ② `429` 이후 2차 검색 연쇄 호출(`CEX-429-CASCADE-002`), ③ 사용자 명시 정정을 과거 습관·구 근거로 덮어쓰는 전이 오류(`CEX-STALE-CARRY-003`), ④ 퇴역 공급자(`Groq API`, `DuckDuckGo`) 유산(`QRN-RETIRED-PROVIDER-001`), ⑤ 검증 영수증 없는 자체 완료 주장(`partial` 저널 `1,951`건 및 `"fixture not passed"` 긍정 오탐, `QRN-SELF-CLAIM-002`).

---

## B. 실제 기능 개선 결과

1. **적용 파일·클래스·메서드 및 활성 호출 연결 (`var/exp-absorb-uaw-20261206/eval/postimage_manifest.json`)**:
   - `main/resources/uaw/distilled-execution-experiences.json` & `main/java/com/example/lms/uaw/experience/ExecutionExperienceEvaluator.java`: 8단계 구조화 정제 번들, 런타임 심볼 바인딩 검증(`verifyRuntimeSourceBindings`), REM 사전 게이트(`DIRECT_ANSWER`·경량 보험·`no-search`·정정 턴 조회 `0`회), 8요소 동적 점수(`85.07` 적격 vs 고빈도 저효율 `69.11` 차단), 원자 시퀀스 단발 토큰(`sel-issued-*`) + 65,536-LRU 멱등 폐루프 재평가·자동 격리 구현.
   - `main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java` (`decideForPublicChatSurfaceWithBase`): 공개 `/chat` 경량 보험(`default_public_auto_light_search`) 적용 전 `baseRoute`를 보존·기록(`chat.search.baseRoute`).
   - `main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java` (`expand`, `queries`, `PATH_SECTIONS`): `hasTerminalProviderReceipt()` 선행 차단(`terminal_provider_receipt`), 상위 문서 섹션(`javase`, `current`, `en`, `tutorial` 등) 제외 토픽 정밀화, `PREFER_CORROBORATED_RELATION_ANCHOR` 시 다중 공개 locator 교차 지지 공식 앵커 우선 선택.
   - `main/java/com/example/lms/service/ChatWorkflow.java` (`L3095`, `L3482`, `L6546`, `L12028`, `L13270`) & `main/java/com/example/lms/service/ChatInitialEvidencePipeline.java` (`run`): `reusePriorWebEvidence=false`일 때 구 웹 근거 병합 이중 차단, 비고위험 `QueryDomain.STUDY` 관계 추론 전달 정렬, 최종 공개 경계에서 `hasReleasedGraphCitation`(`W<n>` 마커 + 정규화 공개 URL 정확 일치) 통과 시에만 실측 효율 기반 `PASS` 적립.
   - `main/java/com/example/lms/service/FollowUpTopicCarryoverHelper.java` (`userContentFromHistoryLine`), `main/java/com/example/lms/util/QueryTypeHeuristics.java` (`explicitSubjectCorrection`, `LOCAL_CORRECTION_TERMS`), `main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java` (`compressMemoryForPrompt`, `dedupKey`): 비사용자 요약 헤더(`Quoted prior summary:` 등) 발화 오인 차단, 기술·버전 정정(`"아니 A 말고 B..."`, `"정정: Java 11이 아니라 Java 17..."`) 일반화, 출력 형식 지시(`"표/코드/불릿 말고 목록/마크다운으로"`) 주제 오분류 방어 일원화, 동일 URL 양방향(`SUPPORT`/`REFUTE`) 중복 제거 보존.
   - `main/java/com/example/lms/service/ChatWebRetrievalStep.java` (`applyFallback`): `401/403/429` 종단 영수증 선행·중간 차단(`terminalProviderReceipt`) 및 `CancellationException` 즉시 재전파.
   - `scripts/orch/experience_policy.py`, `scripts/git_experience_recall.py`, `scripts/dot_tool_pick.py`: 원본 계보 중복 제거(`--dedupe-provenance`), 부정 판정 문구(`"fixture not passed"`) 검증 오탐 차단, `codex_session_friction.py --tool-summary --incremental` 폴백 인자 표준화.
2. **수정 전·후 검증 및 4원 통제 비교 (`var/exp-absorb-uaw-20261206/eval/four_way_java_observed_comparison.json`)**:
   - **단위·회귀 검증**: 격리 Gradle JUnit 7개 스위트 **`93 tests, 0 failures, 0 skipped`** · Python pytest **`104 passed, 34 subtests passed`** (`0` 어설션 삭제/약화, `0` `@Disabled` 추가).
   - **오프라인 JVM 4원 구성요소 비교 (신규 미학습 6건 `HO2-01..06` 포함 총 12시나리오)**:
     - `Baseline`: 전체 `2/12` (`16.67%`), 신규 미학습 `2/6` (`33.33%`), 문맥 오염 `6`건, 금지된 `429` 폴백 호출 `2`회
     - `Context-Refinement-Only`: 전체 `9/12` (`75.00%`), 신규 미학습 `5/6` (`83.33%`), 문맥 오염 `0`건, 금지된 호출 `0`회
     - `Experience-Guided-Only`: 전체 `2/12` (`16.67%`), 신규 미학습 `1/6` (`16.67%`), 문맥 오염 `6`건, 금지된 호출 `2`회, 직접 답변 경험 조회 `1`회
     - **`Combined` (최종 통합 후보)**: **전체 `12/12` (`100.00%`), 신규 미학습 `6/6` (`100.00%`), 문맥 오염 `0`건, 금지된 `429` 호출 `0`회, `DIRECT_ANSWER` 경험 조회 `0`회**.
3. **보류(미적용) 후보 및 사유**:
   - `QueryRiskClassifier.java` `"옵션"`/`"선물"` 과잉 고위험 분류 교정 및 `chat-ui.html` 프론트엔드 배지 확장: 동시 실행 외래 세션(`agy-home-hub-synergy-20261206`) 활성 리스 보호를 위해 침범 없이 보류.
   - 런타임 서브프로세스 기반 동적 경험 검색 및 복구 공급자 자동 변경: 38배 지연 반례(`CEX-COLD-RECALL-001`) 및 과금·권한 안전 경계 보존을 위해 배제.
   - 라이브 `18180` 운영 JVM 교체 및 실브라우저 OAuth 생성 대조: 외래 작업 트리 변경 혼입 방지를 위해 `HOLD / NOT_RUN`으로 분리하고 중앙 검증 절차를 명시함.

---

## C. `UAW.txt` 개선 결과

- 500줄 이상의 빈 줄 패딩 구간을 제거하고 총 **`781`행**의 실질적 아키텍처 지도로 재구성함(`doc_tier_check ERROR=0 WARN=0`, `rulecheck catalog` 위반 `0`건, `PRIVATE_ENVELOPE 0`건, `[uaw:...]` 28개 절 중복 `0`건).
- 신규 절 통합: `[uaw:mechanism-decision-matrix]`(8대 서브시스템별 8문 의사결정 지도), `[uaw:experience-lifecycle-20261206]`(8단계 경험 정제·동적 가중치·REM 게이트·폐루프 감쇠 규약), `[uaw:active-vs-legacy-classification-table]`(활성·조건부·레거시·영구 퇴역 모듈 정본 표), `[uaw:era-evolution-ledger]`(2026-05~12 시기별 채택·폐기 원장), `[uaw:runtime-trace-and-failure-taxonomy]`(트레이스 키 및 실패 복구 분류표).
- `[uaw:drift-review]`의 누락 심볼(`scripts/devin_orch_router.py` `def resolve_tool_route(`) 복구 및 신규 경험·문맥 격리 8개 행을 포함한 **전 `62/62`개 행 `MATCH`** 달성.

---

## D. 에이전트 지휘 결과

- **SOL 6.2 Thinking (`gpt-6.2-sol`, `effort="high"`) 5개 세션**: `5/5` 전원 완주 및 `campaign.json` 바인딩 완료
  - `sol-1` (`01a24a50-e7d1-7903-afc7-91a3b09257c3`): Codex 계열 다중 시대 패턴·마찰 분석 (`PASS`)
  - `sol-2` (`01a24a50-daac-7750-be9e-22c9bdfabd2c`): Antigravity·Devin 전이성 및 비사용자 헤더 오인 결함 발굴 (`PASS`)
  - `sol-3` (`01a24a50-deef-7d93-b7d7-3c367d22fe07`): 8요소 동적 가중치·REM 사전 게이트·다중 locator 앵커 설계 (`PASS`)
  - `sol-4` (`01a24a50-e39b-7980-8ca6-21ab43bebd60`): `/chat` `applyFallback` `429`/취소 결함, `STUDY` 관계 추론 누락, `UAW_DRIFT` 감사 (`PASS`)
  - `sol-5` (`01a24a7e-0628-7e60-97e9-6b5aa3251c23`, `sol-verifier` 구현 불참): Round 1~3 독립 반례 검수 끝에 오프라인 후보 전 축 **`PASS`** 확정 (`HOLD / NOT_RUN`: 라이브 `18180` 교체).
- **Devin (`swe-2-1-max` Free) 20개 역할 함대 (`agy-exp-uaw-20261206.fleet-progress.json`)**:
  - `planned=20` · 네이티브 큐 `registered/queued=4`(`d01..d04`, 초기 `account_cooldown_wait` 종료 후 `canonical_ramp` `effectiveModelCap=4` 회복) · `SOL` 폴백 투입 `4`건 중 반환·검증 채택 `accepted=3`(`d09-experience-schema-dedupe`, `d10-dynamic-weighting-model`, `d14-chat-graphrag-and-promotion`), 전달 대기 만료 보류 `1`건(`d13`) · 관리형 감독기(`pid=50184`) 대기 `ready=12` · `failed=0` · `blocked4xx=0`.
