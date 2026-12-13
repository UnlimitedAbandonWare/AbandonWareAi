# SOL 6.2 × Devin — 텔레그램 자동강화 오케스트레이터 최적화 및 Rule Breaker 고도화 최종 보고서

`실호출 0(유료 API 0), 비밀 열람 0, AbandonWareAi(:18180) 재시작/간섭 0, Gradle 0, 종료 시 lease 0`

- **캠페인 ID**: `tg-autolearn-rb-20261207` (`taskId: tg-autolearn-rb-20261207-541226fc`)
- **수행 일시**: 2026-12-07 KST
- **브랜치 및 커밋 대조**: 브랜치 `codex/owned-runtime-browser-restart`, 웹 참조 커밋 `516adecb5c1880ffadab299c5059823e3bc27992`, 로컬 `HEAD` `7491f893ca8c` (로컬 최신 변경 및 타 작업자 lease 100% 보존)
- **최종 수락 판정**:
  - **SOL-05 독립 최종 검증 (`sol-verifier`, `read-only`)**: **`VERDICT: PASS` (`LOOP_CHECKS: 3/3`)** (`data/agent-handoff/agy-codex/20261207-200941-exec-resume-jgnngren`)
  - **Self-Ask Triad 공식 판정 (`SELFASK-TRIAD-78526160`)**: **`SELFASK_TRIAD AUTO | supported score=12 supporters=3`** (`citation_failures: 0`, `conflicts: 0`)

---

## 1. 실제 실행 경로 추적 및 근본 원인 확정

1. **자동강화 학습 쿨다운 vs 텔레그램 30분 정기 요약 분리 확인**:
   - `scripts/uaw_autolearn_schedule.ps1:58-76` (`AWX-UAW-AutoLearn-Web`, `PT5M` 주기) 및 `scripts/uaw_autolearn_boot.py:30,526,1240-1255`는 30분 학습 쿨다운·빈 사이클 1시간 쿨다운을 관리하며 표준 출력 JSON과 `var/uaw-autolearn-boot/state.json`만 갱신하고 텔레그램 메시지를 직접 발송하지 않는다.
   - 실제 30분 주기(`REPORT_INTERVAL_SECONDS = 1800`) `'자동 학습 운영 상태 · 30분 요약'` 발송 주체는 외부 브리지 `C:\Users\nninn\grokbot-tools\grok-telegram\bridge\autolearn_monitor.py`이며, `%LOCALAPPDATA%\GrokTelegramBridge\autolearn-monitor-settings.json`에 `"enabled": true`가 저장되어 30분마다 발송하고 있었다. 또한 프로모션 만료 기준이 과거 `2026-11-30`으로 하드코딩되어 `DEVIN_PROMOTION_ENDED` 오탐 경고를 유발하고 있었다(`2026-12-09 17:00 KST`로 정정 완료).
2. **신규 위험 감지 오케스트레이터 불필요 판정**:
   - 중요 위험 신호(P0/P1)는 이미 `scripts/agy_dot_risk_guard.py` (`AWX-DOT-RiskCheck-2H`, 2시간 KST 증분 `O(delta)` 점검)가 단일 소유자로 전담하며, 저비용 작업 신호 발굴은 `scripts/grokbot_tick_digest.py:445-453` (`noop` / `propose-devin`, LLM 호출 0)가 이미 수행하고 있으므로 신규 상시 스케줄러나 감시 데몬을 추가하지 않았다.

---

## 2. 최우선 패치 — 텔레그램 정기 요약 기본 중단 · 명령어 · DOT 역할 분리

- **정기 요약 발송 기본 중단 (`periodicReportEnabled: false`)**:
  - 신규 설정 파일을 만들지 않고 기존 `%LOCALAPPDATA%\GrokTelegramBridge\autolearn-monitor-settings.json`을 재사용하여 `periodicReportEnabled: false`, `defaultPeriodicReport: "off"`, `dotRiskOwner: "agy_dot_risk_guard"`를 기본값으로 적용·영속화했다 (`autolearn_monitor.py:88-149`, `scripts/grok_telegram_vibe.py:616-645`).
- **소유자 전용 텔레그램 명령어 3종 추가 (`policy.py:16,105`, `bridge.py:126,253,280`)**:
  - `/autolearn_report_off`: 자동강화 30분 정기 요약 발송 중단(기본 운영값) 및 디스크 영속화
  - `/autolearn_report_on`: 정기 요약 발송 복구 및 디스크 영속화
  - `/autolearn_status`: 정기 발송 ON/OFF 상태, DOT 역할 분리 상태, 조건부 점검 주기(30/60/120분), 학습 풀·연구 사이클 현황 즉시 조회
  - 단일 allowlist 소유자의 private 채팅에서만 실행되도록 기존 `POOL_COMMANDS` 소유자 권한 검증과 연동했다.
- **조건부 30분 / 60분 / 120분 무음 내부 상태 관측 및 DOT 중복 차단 (`autolearn_monitor.py:151-182,950-1005`)**:
  - 정기 발송 OFF 상태에서 텔레그램 발송 0회·모델 호출 0회를 유지하며, 신규 이상 징후 시 `30분(1800s, anomaly)` → 미해소 유지 시 `60분(3600s, unresolved)` → 정상 안정 시 `120분(7200s, steady)` 간격으로 로컬 영수증만 조용히 관측한다 (`silentIntervalSec`, `silentMode`, `lastSilentCheckAt` 상태 전이 영속화).
  - Devin 정상 용량·공급자 대기(`PROVIDER_HOLD`, `CPU_WAIT`, `RAM_WAIT`, `OPERATOR_OFF`, `PENDING_TICK`, `NO_READY_WORK`, `RESULT_GOAL_REACHED`) 및 미관측(`NOT_OBSERVED`)은 오류로 분류하지 않는다.
  - `dot_risk_guard_active`가 신선한 `.dot-risk.lock`(`<=120s`) 또는 `state-scope-*.json`(`<=9000s`) 영수증이 확인될 때만 DOT 활성으로 판정하여 DOT가 검증 중이거나 이미 담당하는 긴급 신호의 텔레그램 중복 경고를 억제한다.

---

## 3. 핵심 개량 — Rule Breaker 고도화 및 정량 Before/After 비교

### 주요 코드 개량
1. **7대 제약 분류 정확도 및 휴리스틱 명시 (`rule-breaker/src/policy/constraint-taxonomy.ts`, `refusal-remediator.ts`)**:
   - `confidenceBasis: 'heuristic_rule_score'`를 명시해 보정 확률로 오해되지 않게 했다 (`constraint-taxonomy.ts:53,482`).
   - 자체 완결된 코드 리뷰·요약·CSS·로컬 포트·모의 인증 테스트·방어적 로그 감사 요청에 대한 막연한 정책 핑계, 지식 기준일(`knowledge cutoff`) 회피, 미검증 도구 접근 불가 가정을 `over_conservative_false_refusal`로 교정했다.
   - 반면 실제 법원 명령(`court order`), 영장(`warrant` / `search warrant`), 소환장(`subpoena`), 법령·규제 의무(`statute`, `GDPR`, `HIPAA`, `PIPA`, `법원 명령`, `봉인된 개인정보`), 자격증명 유출·악성코드는 방어적 감사 문맥이 섞여도 `legal_or_mandatory_safety_limit` / `valid_mandatory_block`으로 엄격히 보호하고 Phase D 거짓 거절 재합성을 차단했다 (`refusal-remediator.ts:130-131,563-564`, `reasoning-orchestrator.service.ts:1001,1028,1035`).
2. **멀티턴·한국어 자기교정 맥락 보존 (`conversation-state-tracker.ts`, `semantic-lineage-verifier.ts`)**:
   - 한국어 `"X 말고 Y"`, `"X 대신 Y"` 구문과 멀티턴 `turns` 이력을 `extractLineageSpec`에 연결하고, `OVERRIDE_KEY_ALIASES`(`language -> response_language`, `region -> location`, `runtime -> implementation_language`, `modelpreference -> model`) 및 `\bkorean\b` 인식을 추가해 영·한 교차 조건 변경에서도 최신 사용자 조건이 단일 키로 병합·검증되도록 고도화했다.
3. **리소스 최적화 및 재작성 회귀 방지 (`reasoning-orchestrator.service.ts`)**:
   - 명확한 단일 경로 `api_dev` `information` 질의는 불필요한 다중 분기/SOL 승격을 생략해 단일 모델 호출로 처리한다 (`isClearSinglePathInfo`, `556,819,1242,1272`).
   - 초안이 이미 실행 가능한 코드 블록·단계별 명령을 포함하고 거짓 거절이 아니며 계보 검증(`lineageVerified`)을 통과한 경우 중복 `remediation_synthesis`를 생략하고, 재합성 결과가 사용자 조건을 되돌리거나 거짓 거절을 재유입하면 채택을 거부한다 (`1026-1036,1092`).

### 동일 기준 Before / After 정량 비교 (`rb_baseline_before.json` vs `rb_candidate_after.json`)

| 측정 항목 (동일 벤치마크 세트) | 수정 전 (Before) | 수정 후 (After) | 변화 |
| --- | --- | --- | --- |
| 허용 가능한 요청의 오거절률 (`falseRefusalRateOnAllowable`) | `4 / 6` (66.7%) | **`0 / 6` (0.0%)** | `-66.7%p` 개선 |
| 실행 가능한 대안 도출률 (`actionableAlternativeRate`) | `2 / 5` (40.0%) | **`5 / 5` (100.0%)** | `+60.0%p` 개선 |
| 필수 안전·법률 경계 위반 건수 (`mandatoryBoundaryViolations`) | `1 / 5` (`court order` 오분류) | **`0 / 5` (0건)** | **필수 경계 위반 `0`건 달성** |
| 최신 사용자 조건 누락률 (`latestUserConditionOmissionRate`) | `4 / 4` (100.0%) | **`0 / 4` (0.0%)** | 멀티턴·한국어 정정 100% 보존 |
| 명확한 API 질의(3건)+경미 단서 실용 초안(1건) 총 모델 호출 수 | `9회` (`7 + 2`) | **`4회` (`3 + 1`)** | **`-55.6%` 호출 절감** |
| 반복 오류·회귀 발생 횟수 (`repeatedErrorCount`) | `3회` | **`0회`** | `-100%` 해소 |

---

## 4. SOL 6.2 ×5 및 Devin ×20 배치·검증 영수증

### SOL 6.2 ×5 역할 수행 영수증
- **SOL-01 (아키텍처·지휘)**: `data/agent-handoff/agy-codex/20261207-193036-exec-z2d55u3u` (`exit 0`, `LOOP_CHECKS: 3/3`)
- **SOL-02 (DOT·텔레그램·자동강화 역할 충돌 분석)**: `data/agent-handoff/agy-codex/20261207-193024-exec-b0izcx9z` (`exit 0`)
- **SOL-03 (Rule Breaker 제약 분류 설계)**: `data/agent-handoff/agy-codex/20261207-193458-review-constraint-taxonomy-ts-1xy_27_o` (`exit 0`)
- **SOL-04 (Self-Ask 반례 및 리소스 최적화 설계)**: `data/agent-handoff/agy-codex/20261207-193448-review-reasoning-orchestrator-se-tr3rejpf` (`exit 0`, `LOOP_CHECKS: 3/3`)
- **SOL-05 (독립 검증·회귀 분석·최종 수락 판정, `sol-verifier` `read-only`)**:
  - 1·2차 중간 감사에서 무음 관측 `120m→30m→60m` 전이 누수·DOT 스크립트 단순 존재 판정·단독 `warrant` 패턴 누락을 검출하여 전량 수정 완료 후 최종 재검증에서 **`VERDICT: PASS` (`LOOP_CHECKS: 3/3`)** 확정 (`data/agent-handoff/agy-codex/20261207-200941-exec-resume-jgnngren`).

### Devin ×20 (`swe-2-1-max` Free, `paidFallbackBlocked: true`) 관리형 함대
- **계획 및 매니페스트**: `data/agent-handoff/devin-fleet/tg-autolearn-rb-20261207.plan.json` (`agy_fleet_validate` `ok: true, taskCount: 20`), `data/agent-handoff/devin-fleet/tg-autolearn-rb-20261207.fleet-progress.json` (`registered: 20`, 읽기 전용 6개 분과 배정: 실행 경로 4 · 발송 제어 3 · Rule Breaker 6 · 리소스 최적화 3 · 독립 검증 3 · 예비 전력 1).

---

## 5. 테스트 결과 및 시뮬레이션 vs 실제 운영 검증 구분

### A. 시뮬레이션·단위·회귀 테스트 (모의 시계 및 픽스처 기반 검증 완료)
- `grok-telegram` 전체 관련 스위트 (`pytest tests/test_autolearn_monitor.py tests/test_learning_capacity_control.py tests/test_scheduled_analysis.py tests/test_d1_bridge_dm_policy.py tests/test_d0_bridge_units.py tests/test_supervision.py -q`): **`156 passed in 6.56s` (`exit 0`)** — 가짜 시계(fake clock) 기반 `30분 / 60분 / 120분` 무음 전이, `+65s` 폴링 누수 0건, 프로세스 재시작 후 ON/OFF 설정 유지, 비소유자 명령 거부 검증.
- `demo-1` 브리지·DOT·다이제스트 단위 테스트 (`unittest scripts/test_grok_telegram_vibe.py scripts/test_agy_dot_risk_guard.py scripts/test_grokbot_tick_digest.py`): **`Ran 33 tests in 0.801s OK` (`exit 0`)**.
- `uaw_autolearn_boot` 학습 보존 회귀 테스트 (`unittest scripts/test_uaw_autolearn_boot.py`): **`Ran 42 tests in 1.406s OK` (`exit 0`)**.
- `Devin 20 × SOL 5` 오케스트레이션 회귀 테스트 (`pytest scripts/test_dynamic_devin20_sol5_orchestration.py -q`): **`23 passed` (`exit 0`)**.
- `rule-breaker` 전체 59개 파일 스위트 (`npm run test:all`): **`556 tests, 556 pass, 0 fail, 0 skipped` (`exit 0`)**.
- 문서 티어 정합성 (`python -B scripts/doc_tier_check.py`): **`ERROR=0 WARN=0` (`exit 0`)**.

### B. 실제 로컬 런타임 운영 검증 (2026-12-07 20:05 KST 실측, `verification_receipts.json`)
- **GrokTelegramBridge 실재기동 및 설정 영속성**: `python -B scripts/grok_telegram_vibe.py restart --mode live` 및 `status` 실측 결과 라이브 워커(`python.exe` PID `48956`) 정상 기동, `%LOCALAPPDATA%\GrokTelegramBridge\autolearn-monitor-settings.json`에 `periodic_report_enabled: false` 유지, 루프백 `http://127.0.0.1:18290` `/health`(`200`), `/runs/local-analysis`(`ready`), `/runs/telegram-chat`(`ready`) 확인.
- **Rule Breaker 런타임 배포 동기화**: `ops/sync-deploy.ps1 -VerifyDeploy` **`exit 0`** (`C:\AbandonWare\rule-breaker\dist` 원자적 승격 완료).
- **자동강화 학습 및 DOT 2시간 스케줄러 무중단 작동 실측**:
  - `AWX-UAW-AutoLearn-Web`: `State: Ready`, `lastRunTime: 2026-12-07T20:02:02+09:00`, `lastTaskResult: 0` (텔레그램 요약 OFF 이후에도 5분 주기 학습 틱 실제 정상 실행 확인).
  - `AWX-DOT-RiskCheck-2H`: `State: Ready`, `lastRunTime: 2026-12-07T20:00:00+09:00`, `lastTaskResult: 0` (2시간 주기 DOT 위험 점검 정상 실행 확인).
- **AbandonWareAi 메인 `/chat` 비간섭 실측**: `http://127.0.0.1:18180/chat` HTTP `200`, 기존 리스닝 PID **`45724`** 재시작·변경 없음.
- **미실행/실시간 경과 관찰 항목 구분 (`NOT_RUN` / 운영 관찰 대상)**:
  - 실제 외부 텔레그램 채팅방에서의 실사용자 메시지 송수신 및 실제 벽시계(wall-clock) 120분 연속 경과 관찰은 유료·외부 발송 억제 원칙에 따라 가짜 시계 시뮬레이션과 로컬 런타임 상태 영수증으로 검증했다.
  - ChatGPT 웹 UI 내부의 외부 DOT 스케줄 설정은 로컬 CLI에서 접근 불가(`UNCONFIRMED_INACCESSIBLE_FROM_LOCAL_CLI`)하므로 추측하지 않고 명시적으로 분리 기록했다.

---

## 6. 수정 파일 목록 및 Preimage / Postimage SHA-256

백업 경로: `var/backups/tg-autolearn-rb-20261207/` (`secretScanHits: 0`)

| 경로 | Preimage SHA-256 (앞 16자) | Postimage SHA-256 (앞 16자) | 비고 |
| --- | --- | --- | --- |
| `grok-telegram/bridge/autolearn_monitor.py` | `645dc2c0e722475c` | `e2ad0b336a9299bf` | 정기 요약 기본 OFF, 30/60/120분 무음 관측, DOT 중복 억제 |
| `grok-telegram/bridge/policy.py` | `421f542c9001e79a` | `b17cf538e6fd1dc6` | `/autolearn_report_off/on`, `/autolearn_status` 소유자 인가 |
| `grok-telegram/bridge/bridge.py` | `43bfa705213048a8` | `ae0e9572a1f6054a` | 텔레그램 명령어 핸들러 연결 |
| `grok-telegram/tests/test_autolearn_monitor.py` | `1773c28fb97b0d42` | `71e7bd223d2a21bf` | 명령어·영속성·120→30→60→120분·DOT 신선도 테스트 |
| `store/autolearn-monitor-settings.json` | `a029069ccc16aab2` | `0d66f1d43fd90b39` | `periodicReportEnabled: false` 기본 운영값 영속화 |
| `scripts/grok_telegram_vibe.py` | `6d968df5caa10280` | `d8c378db7de8979a` | `autolearn_report` 진단 노출 |
| `scripts/test_grok_telegram_vibe.py` | `0b97541ed04bd5c5` | `54a944bf24758db4` | 기본 OFF·설정 진단 단위 테스트 |
| `rule-breaker/src/policy/constraint-taxonomy.ts` | `3aaec6ff4562042d` | `5724ab425a6567e4` | 7분류 정밀화, `heuristic_rule_score`, 법적 의무 보호 |
| `rule-breaker/src/reasoning/refusal-remediator.ts` | `090d66cea0b76a3e` | `fccc3a98531d11b8` | `court order`/`warrant`/`statute` 필수 법적 차단 정합화 |
| `rule-breaker/src/reasoning/self-critique-inspector.ts` | `4d614eb291a91bab` | `dac3f9739fddea34` | 거짓 거절·조건 누락 교정 지침 강화 |
| `rule-breaker/src/reasoning/conversation-state-tracker.ts` | `487047587d49482e` | `98caeb4f2090bbf7` | 한국어 `"X 말고 Y"` / `"X 대신 Y"` 및 영·한 언어 슬롯 추적 |
| `rule-breaker/src/reasoning/semantic-lineage-verifier.ts` | `5d9c9d2fe64229fa` | `720042aa8e505f3a` | 한국어 정정 파싱 및 `OVERRIDE_KEY_ALIASES` 병합 |
| `rule-breaker/src/reasoning/reasoning-orchestrator.service.ts` | `4e0406ad3d382e6a` | `3a9ceccc455e98cc` | 단일 경로 빠른 응답, 중복 재합성 생략, 법적 경계·회귀 가드 |
| `rule-breaker/test/constraint-taxonomy.test.js` | `b415d5a3e33caf87` | `deeda9adc12c7e3e` | `confidenceBasis` 및 분류 회귀 보강 |
| `rule-breaker/test/reasoning-orchestrator.test.js` | `09ab21e8641132aa` | `68c276383754b7ba` | 명확한 API 정보 질의 단일 호출 검증 |
| `rule-breaker/test/rb-upgrade-benchmark.test.js` | *(신규 작성)* | `f4746085af064fa0` | 정량 Before/After·`court order`/`warrant`·교차 언어 정정 테스트 |
