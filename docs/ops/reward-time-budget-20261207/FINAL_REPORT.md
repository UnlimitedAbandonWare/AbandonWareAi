# AbandonWareAi 보상·시간 예산 기반 적응형 오케스트레이션 및 에이전트 스킬 고도화 최종 보고서

- **캠페인 ID**: `agy-reward-time-budget-20261207`
- **비교 기준 GitHub 커밋**: `UnlimitedAbandonWare/AbandonWareAi` (`codex/owned-runtime-browser-restart`, `ea7fbde05a88f581f98318be6d0fbe9eee7c3ef3`)
- **로컬 기준 HEAD**: `9fa1e806a6f7b8137c45cef05fe67fcd1b2f6317` (후속 병행 커밋 반영 후 `8d8b2c8f91f3e9b47c6be57139b2250cf0717b96`, 과거 GitHub 강제 복원 0건)
- **최상위 지휘 모델**: Antigravity Desktop (`Gemini 4 Carbon High`, 런타임 실측 확인)
- **독립 공통 검증기(`common_verifier.py`)**: `VERIFIED_PENDING_APPROVAL` (`verified=true`, `failures=0`, `digestMatches=true`, 24개 고정 파일 SHA-256 완전 일치, JUnit 8개 클래스 43건 PASS + Python 16건 PASS + Node 9건 PASS)
- **실서버 `18180` 공개 `/chat` 배포·검증**: 1차 중앙 배포 `cycle-20261207-021238-388869` `PASS` (`boot-c31807ff610861f4cb59`, PID `45528`, `gpt-6.2-sol` 실응답 3건 + 모바일 Trace 복원 3/3 `PASS`, 헬스 재확인 `cycle-20261207-032024-448a2f` `PASS`). 3차 보강분 추가 승격은 타 활성 세션(`uaw-agent-synergy-20261207-de4f52c8`)의 `ChatApiController.java` 라이브 리스를 보존하기 위해 중앙 검증 큐(`cycle-20261207-030314-4a8ddd`)에 협동 등록 완료.
- **최종 수락 판정**: **`PARTIAL`** (작업 B `PASS`, 작업 A 로컬 엔진·UI·1차 실서버 배포 `PASS`, 단 타 세션 라이브 리스 보호로 인한 `ChatApiController.java` 1줄 위임 연결 및 최종 추가 JAR 재승격만 대기)

---

## 1. 기존 구현 상태 대조 및 보존 사유 (§3·§4·§13)

| 구분 | 대상 파일 | 점검 결과 및 조치 | 보존 사유 |
|---|---|---|---|
| 활성 원본 보상 | `RewardScoringEngine.java`, `MemoryReinforcementService.java`, `TrainingService.java`, `LlmRouterBandit.java` | 활성 Spring 빈·라우터로 정상 동작 확인 (`git diff HEAD == 0`, SHA-256 5/5 불변) | 기억 유사도·학습 샘플(`qualityScore>=0.70`)·밴딧 성공률의 통계적 의미 훼손 방지 |
| 미연결 복구 | `NeedleOutcomeRewarder.java`, `NeedleContributionEvaluator.java` | `@Component` 정의만 존재하고 `main/java` 내 실호출부 0건 확인 → `SelfAskWebSearchRetriever.java`에서 실연결 복구 및 `probe.needle.contribution.ratio`/`probe.needle.creditedReward` 기록 | 신규 프레임워크 대신 기존 구현과 `CfvmKallocLearningAspect` 소비 지점을 직접 복구 |
| 경계 결함 수정 | `TimeBudgetGuard.java`, `TimeBudget.java`, `Zero100BranchScheduler.java`, `FallbackAwareChatModel.java`, `ChatFallbackPolicy.java` | `remainingMs == 0L` 미감지 결함 수정(`UNOBSERVED=-1L` 분리), `adjustTimeboxes(..., parentRemainingMs)` 상한 적용, `cappedTo` 부모 마감 계승, 429 동일 경로 재시도 `0회` 차단 | 부모 예산 소진 시 자식 타임박스 역전 및 429 무의미 재시도 방지 |
| 파생 정책 신설 | `TimeBudgetPivotPolicy.java` (작업 A), `scripts/reward_time_budget_pivot.py` + `.agents/skills/demo1-reward-time-budget-pivot/SKILL.md` (작업 B) | 8상태 피벗(`CONTINUE`, `DEEPEN`, `REDUCE`, `PIVOT`, `COMPACT`, `HANDOFF`, `RETURN_PARTIAL`, `STOP`), 3구간 성능 곡선, 단일 전환 실행 게이트(`executeWithSinglePivot` / `execute_with_budget_pivot`), 중복 보상 원장 분리 구현 | 작업 A(밀리초·JVM 요청 범위)와 작업 B(초·에이전트 플릿 범위)의 실행 객체·설정을 완전 분리 |

---

## 2. 에이전트 슬롯 배정·실행·반환·채택 실측 집계 (§1·§19, 과장 없음)

- **Antigravity Desktop (`Gemini 4 Carbon High`)**: 총괄 지휘, 3-Way Preflight, 리스 조율, 핵심 패치 통합, 실서버 배포·검증 1세션 수행
- **SOL 6.2 Ultra (`gpt-6.2-sol`) — 5개 슬롯 배정**:
  - 배정 5 / 실행 5 / 반환 5 / 채택: 설계 `SOL-01~04` **4건 `PASS`**, 독립 최종 검증 `SOL-05`(`sol-verifier`, 읽기 전용·구현 불참) 3라운드 수행(`01a24e4c-4358-7571-9918-8543b5baf420` → `01a24e75-7e8a-71d2-a01b-b4da2323e22c` → `01a24e84-9658-7663-ac46-93403f1ea365` resume)하여 실제 경계 결함들을 적발·보강 완료
- **Devin (`swe-2-1-max` Free) — 20개 슬롯 배정 (`D01`~`D20`)**:
  - 배정 20 / 실제 시작 20 / 결과 반환 20 (`DONE` 19, `NEEDS_CONFIRM/PARTIAL` 1) / 감독기 자동 수락(`PASS`) **18건** (`D01`은 수거 전 아카이브 이동으로 `UNKNOWN`, `D18`은 브리프 내 단일 파일 인자 제약 정직 보고로 `PARTIAL`, 429/유료 폴백 **0건**)

---

## 3. 정책 전후 비교 수치 (`policy-comparison-bench.json`, 5개 작업군 오프라인 시뮬레이션)

> 주: 아래 표는 `scripts/reward_time_budget_pivot.py compare-bench`의 5종 작업군 결정론적 정책 시뮬레이션 수치이며, 외부 유료 API 과금 이벤트가 없으므로 공급자 비용은 `UNMEASURED_NO_BILLING_EVENT`로 정직하게 기록함.

| 작업군 | 승인 예산(초) | 병렬도 | 기존 정책 벽시계/누적(초) | 적응형 정책 벽시계/누적(초) | 품질 변화 | 무차별 재시도 | 예산 초과 |
|---|---:|---:|---:|---:|---:|---:|---|
| 짧은 단일 확인 (`short_request`) | 120 | 1 | 68 / 68 | **34 / 34** (-50%) | 0.84 → **0.85** | 1 → **0** | False → False |
| 일반 기능 수정 (`normal_feature_request`) | 600 | 4 | 410 / 1,320 | **295 / 890** (-32.6%) | 0.86 → **0.91** | 2 → **0** | False → False |
| 복합 멀티모듈 RAG (`complex_multiseam_rag`) | 1,200 | 8 | 1,290 / 7,800 | **860 / 4,620** (-40.8%) | 0.62 → **0.93** | 3 → **0** | True → **False** |
| 고보상·저확률 함정 (`high_reward_high_uncertainty`) | 900 | 8 | 1,180 / 8,200 | **510 / 2,340** (-71.5%) | 0.28 → **0.88** | 4 → **0** | True → **False** |
| 반복 실패·오염 (`repeated_failure_and_pollution`) | 900 | 20 | 1,575 / 21,400 | **620 / 5,480** (-74.4%) | 0.31 → **0.89** | 5 → **0** | True → **False** |

---

## 4. 미완료 잔여 항목 및 원인 (§19)

1. **타 세션 라이브 리스 보호에 따른 `ChatApiController.java` 추가 1줄 위임 및 최종 JAR 재승격 대기**:
   - 원인: 병행 실행 중인 타 데스크톱 세션(`uaw-agent-synergy-20261207-de4f52c8`, 만료 `2026-12-07T06:02:12Z`)이 `main/java/com/example/lms/api/ChatApiController.java`에 활성 소스 리스를 보유 중임.
   - 조치 완료 범위: `TimeBudgetPivotPolicy.populateVerifiedFallbackFacts(...)`에 근거 승격·인용 게이트 기반 충분성 검증 로직을 구현하고 JUnit 검증(`11/11 PASS`)을 완료했으며, 타 세션 리스를 강제 해제하지 않고 중앙 검증 큐(`cycle-20261207-030314-4a8ddd`)와 정상 종료 요청을 등록함.
   - 잔여 후속 작업: `uaw-agent-synergy-20261207-de4f52c8` 리스 종료 후 `ChatApiController.populateServerOwnedTimeBudgetPolicyFacts`에서 `TimeBudgetPivotPolicy.populateVerifiedFallbackFacts`를 호출하도록 1줄 연결하고 `chat_patch_verify_cycle.py --target main --role coordinator`를 1회 실행하면 전체 `PASS`로 승격됨.
