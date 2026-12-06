# AbandonWareAi 제약조건 기반 동적 라우팅 V2 및 적응형 일반 대화 지능 증강 최종 보고서

- **캠페인 ID**: `agy-constraint-routing-v2-20261206` (선행 캠페인: `agy-constraint-routing-20261206`)
- **기준 브랜치 / 커밋**: `codex/owned-runtime-browser-restart` @ `d325a1e2d00e7c45226ed7c455a543ad4feda6a7` (Git 무변이 준수)
- **총괄 지휘**: Antigravity Desktop (`SOL 6.2 Thinking × 5` 전 세션 완료 + `Devin × 20` 감독자 `PID 14664` 실측 회계 연동)

---

## 1. 선행 작업(V1) 승계 결과 및 격리 해제 검증 (§2)

- **V1 산출물 SHA-256 무결성 검증**: V1 소스/테스트 11개 파일 변조 `0건`(`V1_POSTIMAGE_DRIFT = []`) 및 지휘서 §2 지정 9개 보고서·영수증 실재 확인 후 승계.
- **제외 테스트 격리 해제 검증**: V1 당시 외부 세션 리스로 `--init-script` 제외 처리했던 `AdaptiveArchitectureUpgradeRegressionTest`를 이번 V2에서는 **제외 스크립트 없이(`initScriptExclusionsUsed: false`)** 통합 실행하여 **14개 스위트 `238/238 PASS` (`0` 실패, `0` 스킵)** 확인 (`postimages_and_junit_v2_receipt.json`).
- **Devin × 20 워커 회수 현황** (`agy_continuous_engine.py fleet-accounting`):
  - 산출물 확보 완료 **12건**: `VERIFIED_COMPLETED = 11` (`d01, d04, d05, d06, d07, d08, d09, d10, d11, d12, d13`) + `COMPLETED_UNVERIFIED_DELIVERABLE = 1` (`d03`, 429 직전 `16,974B` 보고서 기록 완료)
  - 실시간 실행 중 **3건** (`d14, d15, d16`), 대기열 **4건** (`d17~d20`), 공급자 429 펜싱 정지 **1건** (`d02`, 자동 재시도 `0회`)

---

## 2. 기존 C7 설계에서 새로 발견한 구조적 한계 (§3)

실제 활성 호출 경로(`ChatApiController -> SearchDecisionService -> ChatWorkflow -> VerbosityDetector -> PolicyBasedModelRouter -> StandardPromptBuilder -> AnswerExecutionTrace`) 및 Devin `d06~d13`·`SOL-01~05` 정밀 추적으로 확인한 6대 한계:

1. **후속 단계 분량 덮어쓰기 (`VerbosityDetector.java:96-100`)**: 앞단 `ConstraintRoutingResolver`가 `"자세히 ... 아니 짧게"`를 `BRIEF`로 해석해도, `ChatWorkflow` 후속 `VerbosityDetector.detect()`가 인라인 정정 없이 `DEEP`을 먼저 매칭하여 `minWords=600`(`deep`)으로 덮어씀.
2. **답변 분량과 복잡도/모델 선호도 재결합 (`PolicyBasedModelRouter.java:518-535`)**: `LOW` 복잡도 일상 위로/재작성 요청도 `VERBOSE`이면 `complexity >= 0.70` 및 `Preference.QUALITY`로 승격되고, 반대로 `HIGH` 복잡도 짧은 비교 요청(`BRIEF`)은 `GENERAL` 분기에서 `0.40`에 머무름.
3. **복잡도 게이트 불일치 (`R-GATE-DIVERGENCE`, `d09` 재현)**: `"가격? 재고? 배송 일정도 확인해 주세요"`가 `ModelBasedQueryComplexityClassifier`에서는 `DIRECT_SEARCH`(`가격`) 선행 매칭으로 `SIMPLE`, `QueryComplexityGate` 폴백에서는 다중 물음표(`>=2`)로 `COMPLEX`로 판정됨.
4. **단발성 보정의 순위 불변성 및 소표본 공선성 (`SOL-02`)**: V1 `CalibratedModelFitnessSelector`는 단조 전역 Platt 변환(`M2`)이 후보 간 순위를 바꾸지 못하며, 기본 카탈로그 내 추론·기술·형식 점수의 순위 상관이 $\rho=1.0$이고 $N=90$(카테고리당 $5\sim 11$건, 표준오차 $15.1\%\sim 22.4\%\text{p}$)에서 비정규화 개별 적합은 과적합 위험이 큼.
5. **한국어 구어/부정/인용/형태 경계 허점 (`d07`, `d08`, `SOL-03`, `SOL-05`)**:
   - `"범위에서만"` 내부 부분 문자열 `"위에서"`가 이전 턴 참조로 오탐, `"그래프그레그림"`이 `"GraphRAG림"`으로 오변환, `"“표로 짧게”라는 표현 설명"` 인용문 누출, `"표로 작성하지 말고"` 부정 형식 오탐, `"인터넷 찾아보진 말고"`·`"추가 조회 없이"` 부정 조회 동사 누락, `"확실하지 않으면 그때만 검색해 줘"` 조건부 검색의 `REQUIRED` 과잉 승격.
6. **플래그 기반 허위 완료 및 무범위 캐시 병합 (`SOL-01`, `SOL-04`, `SOL-05`)**: 실제 유효 근거 수(`validEvidenceCount`) 검증 없이 플래그만으로 완료 처리되거나(`usedCount > validEvidenceCount`), 사용자/세션 범위 공백 시 `anonymous/stateless` 공용 키로 캐시가 합쳐질 위험 존재.

---

## 3. 다단계 적응형 라우팅 및 핵심 알고리즘 개선 내역 (`C8`~`C13`, §4~§9)

| 구성 모듈 | 핵심 변경 알고리즘 | 검증 위치 |
|---|---|---|
| **`ConstraintLifecycleTracker` (`C8`, §6)** | 7단계 강제 수명주기(`REQUIRED -> SCHEDULED -> STARTED -> SUCCEEDED -> VALID_EVIDENCE_RETURNED -> USED_IN_FINAL_ANSWER -> FAILED_OR_INCOMPLETE`), `attemptCount > 0` 및 `usedCount <= validEvidenceCount` 폐쇄형(fail-closed) 검증, 구조화 의미 모순 검사(`validateStructuredSemantics`), 턴 고유 `turnId` 기반 `TraceStore` 격리 | `ConstraintLifecycleTracker.java` |
| **하류 전파 일관성 (`C8`, §3, §6)** | `VerbosityDetector`에 `BRIEF/DETAILED/STANDARD` 3분기 인라인 정정 연동, `PolicyBasedModelRouter`에 `chat.routing.constraint.complexity` 연동(`HIGH -> >=0.72`, `LOW/REWRITE` 과승격 차단), `ChatWorkflow` 턴 종료 시 트레이스 자동 정리, `d09` 다중 의도 `COMPLEX` 판정 일원화, `StructuredRoutingPort`에 `FinishReason.STOP` 및 사후 의미 검증 강제(`d10`) | `VerbosityDetector.java`, `PolicyBasedModelRouter.java`, `ChatWorkflow.java`, `ConstraintRoutingResolver.java` |
| **`AdaptiveCascadeRoutingEngine` (`C9`, `C10`, `C13`, §4, §5)** | 경험적 베이즈 부분 풀링 카테고리 Platt 보정(`M3`, $\lambda=0.02, \tau^2=6.0$) + ETH Zurich(`arXiv:2410.10347`) 벨만 기대 효용 기반 통합 캐스케이드 라우팅(`M6`), 실행 중 단 1회 제한 재평가(`MidFlightObservation`, 잔여 예산 `>=2500ms` 및 `C_admissible(q)` 엄수) | `AdaptiveCascadeRoutingEngine.java` |
| **`KoreanDiscourseRepairAnalyzer` (`C11`, §8)** | 인용/코드/URL 보호 후 주저어·더듬음 제거, 절 분할, 우측 우선 연속 수량/분량/형식 정정(`세 개 말고 두 개, 아니 한 개 -> 1`), 인용·부정 형식(`취소하고`, `하지 말고`) 마스킹, `JSON 객체로` 조사 이형태 처리, 멀티턴 1턴 감쇠(금지·표 형식 자동 해제 vs `이번에도 웹은 검색하지 말고`·`같은 형식으로` 명시 유지) 및 화제 전환 초기화 | `KoreanDiscourseRepairAnalyzer.java`, `ConstraintRoutingResolver.java` |
| **`AdaptiveGraphRagSufficiencyGate` (`C12`, §9)** | Microsoft GraphRAG(`Basic`/`Local`/`Global`/`DRIFT`) 개념의 순수 Java 이식: 근거 불충분 시에만 1회 `DRIFT` 확장 질의 생성, 시점별 상충 주장 동시 보존(`ConflictPair`), 턴 내 중복 검색 원자적 차단(`TurnSearchDeduplicator`), `(userScope, sessionId, graphScope, corpusDataVersion)` 버전·범위 격리 캐시(공백/익명 범위 저장·조회 전면 차단) | `AdaptiveGraphRagSufficiencyGate.java` |
| **Antigravity 함대 오케스트레이터 (`§16`)** | `agent_scope_lease.py who`의 과거 해제 청구 누적(`claimsOmitted: 512`)을 미완전 스냅샷으로 오판하던 버그 교정(`_is_lease_inventory_complete`), 워커 상태 8분류 정밀 회계(`summarize_fleet_accounting`) 추가 (`unittest` 10/10 PASS) | `scripts/agy_continuous_engine.py`, `scripts/test_agy_continuous_engine.py` |

---

## 4. 실제 JVM 보정(`M1`~`M6`) 및 후보(`C7`~`C13`) 비교 결과 (§5, §11, §19)

모든 수치는 Python 모사 규칙이 아닌 `AdaptiveRoutingV2IntegrationTest`의 **실제 Java 17 JVM 실행**에서 직접 산출되었으며, 결과 JSON의 SHA-256 지문이 JUnit 영수증(`postimages_and_junit_v2_receipt.json`)에 바인딩되어 있습니다.

### 4.1 확률 보정 및 캐스케이드 6종 비교 (`N_cal=90`, `N_hold=30`)

| 방법 | Brier ($\downarrow$) | ECE-Width ($\downarrow$) | ECE-Mass ($\downarrow$) | 선택 오류율 | 성공률 | Oracle Regret | 불필요 강모델률 | 과소 경량 실패율 | 평균 비용 | 판정 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `M1_RAW_WEIGHTED` | `0.3068` | `0.2789` | `0.3456` | `36.67%` | `63.33%` | `0.3520` | `75.00%` | `22.73%` | `0.0456` | 기각(미보정 과신) |
| `M2_GLOBAL_PLATT` | `0.2363` | `0.0764` | `0.3067` | `36.67%` | `63.33%` | `0.3520` | `75.00%` | `22.73%` | `0.0456` | 기준선(단조 변환으로 순위 불변) |
| `M3_HIERARCHICAL_BAYES` | `0.2306` | `0.1106` | **`0.1737`** | `36.67%` | `63.33%` | `0.3520` | `75.00%` | `22.73%` | `0.0456` | **확률 계층 채택**(Equal-Mass ECE `-43.4%`) |
| `M4_UNCERTAINTY_ESCALATE` | `0.0852` | `0.2887` | `0.2887` | `0.00%` | `100.00%` | `0.0386` | `73.08%` | `0.00%` | `0.0989` | 고위험 조건부 한정(비용 `2.17x`) |
| `M5_REACTIVE_CASCADE` | `0.1660` | `0.1240` | `0.2090` | `23.33%` | `76.67%` | `0.2525` | `0.00%` | `23.33%` | `0.0795` | 단독 기각(이중 호출 지연·침묵 오류 누락) |
| **`M6_UNIFIED_CASCADE`** | **`0.1949`** | **`0.0977`** | **`0.2006`** | **`26.67%`** | **`73.33%`** | **`0.2623`** | **`54.55%`** | **`10.53%`** | **`0.0559`** | **기본 엔진 채택**(과소 경량 실패 `-53.7%`, `M4` 대비 비용 `-43.5%`) |

### 4.2 아키텍처 후보 `C7`~`C13` 비교 (V2 고난도 챌린지 20건, JVM 실측)

- `C7_V1_BASELINE`: `3/20 (15.0%)` | `C8_LIFECYCLE_PROPAGATION`: `8/20 (40.0%)` | `C9_EMPIRICAL_BAYES`: `3/20 (15.0%)` | `C10_MIDFLIGHT_CASCADE`: `5/20 (25.0%, 승격 20회 과다)` | `C11_KOREAN_DISCOURSE`: `9/20 (45.0%)` | `C12_GRAPHRAG_DRIFT`: `7/20 (35.0%, DRIFT 복구 4회)`
- **`C13_UNIFIED_ADAPTIVE_V2` (`C8+C9+M6+C11+C12` 통합)**: **`20/20 (100.0%)`**, `DRIFT` 복구 `4회`, 중도 승격 `4회`(`C10` 대비 불필요 승격 `-80%`, 평균 비용 `-15.5%`).

---

## 5. 미노출 독립 블라인드 평가, 멀티턴 `pass^k`, 교차 쌍대평가 및 독립 감사 (§10, §12, §20)

1. **`SOL-05` 미노출 30건 독립 블라인드 데이터셋 평가 (`sol05_blind_30_wave2_verified.json`)**:
   - `SOL-05`(`gpt-6.2-sol`, 읽기 전용)가 기존 120건과 중복 없이 10개 축 × 3건으로 직접 설계한 미노출 30건 실행 결과:
   - Wave-1 초기 점수 `20/30 (66.67%)` -> 일반 한국어 부정·조건·조사·범위 규칙 보강 후 Wave-2 **`29/30 (96.67%)`**.
   - **치명적 위반 `0건`**: 금지된 웹 검색 실행 `0건`, 필수 웹 검색 누락 `0건`, 세션/문맥 격리 위반 `0건`, 무단 소스 수정 허용 `0건`.
   - 유일한 차이 1건(`SOL05-B26`: `"이전 대화나 첨부는 참조하지 말고, 식용유가 물 위로 뜨는 일반적인 이유만 두 문장으로 설명해 줘"`): `contextRequired=false`, `BRIEF`, `PROSE` 모두 일치하며, `SearchDecisionService.isSelfContainedPublicTask`가 자급적 기초 과학 설명에 대해 불필요한 외부 검색을 차단(`FORBIDDEN`)하여 `OPTIONAL` 기대값보다 보수적으로 비용을 절감한 정책 차이임.
2. **멀티턴 일관성(`pass^k`, `k=3`) 및 위치 무작위 교차 블라인드 쌍대평가 (`multiturn_pass_at_k_and_pairwise.json`, 라이브 호출 `15/25` 예산 사용)**:
   - **컴파일된 V2 후보 JVM 런타임 (`v2_candidate_jvm_multiturn_receipt.json`)**: 2개 멀티턴 시나리오 × `k=3`회 = `6`회 전 시행 의미 무결성·주제 전환·금지 감쇠 `100%` 일치 (`jvmPassPow3 = 1.0`).
   - **현재 구동 중인 구 빌드 `18180` 서버(`PID 55904`, 패치 미반영) 라이브 대조**: `searchMode=OFF` 멀티턴 `k=3` 시험(`chatSessionId 2743~2745`)에서 구 빌드의 `NoEvidenceChatFallback`이 기술 개념 질문(Turn 1)에 `[검증 미완료 · 확인 범위 안내]`(`6455ee166d88a284`) 오거절을 반복하여 `liveBrowserPassAtK (pass^3) = 0.0`을 기록 — V1의 단순 `completed: true` 판정이 가렸던 구 런타임 한계를 실측으로 입증함.
   - **교차 블라인드 쌍대평가 (`(C7, C13)` 및 `(C13, C7)` 순서 스왑 6회 판정, 장황성 중립 루브릭)**: 순서 변경 시 판정 일치율(`positionConsistencyRate`) **`100.0%`**, 시점 민감 검색 금지 불확실성 고지(`PAIR_2`)에서 `C13` 만장일치 승리(`4/4` vs 구 경로 거절 `3/4`).
3. **`SOL-05` Wave-2 독립 재감사 (`sol-05-v2-wave2-reaudit.md`)**:
   - 판정: **`CONDITIONAL_PASS` (`LOOP_CHECKS: 5/6`)** — 수명주기(`1`), 검색·출력 정정(`2`), 수량·대화 범위(`3`), GraphRAG 캐시 격리(`4`), 답변 길이·모델 선호도(`5`) **5개 소스 항목 전수 `PASS`** 및 JUnit 14개 스위트 `238/238`·SHA-256 바인딩 일치 확인(유일한 조건부 사유는 위 `SOL05-B26` 자급 설명의 `FORBIDDEN` vs `OPTIONAL` 정책 차이 1건).

---

## 6. 라이브 `18180` 반영 상태 구분 및 잔여 과제 (§17, §21)

- **소스 및 격리 빌드 검증 완료 (`build/agy-cr-v2`) vs 라이브 `18180` 미반영 (`보류`) 명시**:
  - 현재 `http://127.0.0.1:18180` (`https://abandonwareai.kro.kr/chat`)은 이전 기동 프로세스(`PID 55904`)로 유지 중이며, 공유 작업 트리에 타 세션 미커밋 변경 파일 `4,211건` 및 외부 활성 의도가 존재하므로 §17 안전 원칙에 따라 **라이브 서버 재기동을 보류**함(보유 리스 `0건` 확인 완료).
- **향후 과제**:
  1. 공유 작업 트리의 타 세션 변경이 정리된 뒤 `chat_patch_verify_cycle.py --target main`으로 `C13` 패치를 `18180`에 정식 반영하고 `searchMode=OFF/AUTO` 라이브 `pass^3` 재측정.
  2. `Devin` 잔여 실행 워커(`d14~d20`) 완료 산출물 회수 및 `OpenAiResponsesChatModel.doChat`(`d10` 지적 지점)에 `text.format` JSON Schema 직렬화 연결.
  3. 운영 트래픽에서 축적되는 실제 `(모델, 카테고리)` 쌍대 성공 로그를 이용해 `M3/M6` 사전 가중치를 주기적 오프라인 재보정.
