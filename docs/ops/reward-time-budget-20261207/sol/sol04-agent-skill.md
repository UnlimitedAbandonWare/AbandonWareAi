<!-- SOL Role: sol-4 | Model: gpt-6.2-sol | Effort: high | Thread: 01a24e23-cacf-7903-a7db-d11c2b79b0c0 -->

**마감일 생략 결함은 재현했고, 메모리에서만 적용한 수정 후보는 기존 테스트 12/12와 추가 경계 검사 8/8을 통과했습니다.** 시간 예산과 피벗은 설계 검토까지 완료했습니다. 지정된 다섯 파일을 근거로 검토했으며, 작업 트리에는 변경 사항이 없습니다.

## 1. `deadline_scope_guard.py` 마감일 생략

- `--now 2026-12-07`에서 `--deadline`을 생략하고 일반 수정에 300초를 입력하면, 고정 기본값 `2026-10-16` 때문에 잔여 `-52일`로 계산되어 `reduce-scope`가 나옵니다. 기존 CLI 테스트는 마감일을 명시하므로 이 경로를 검증하지 않습니다. [마감일 기본값](C:/AbandonWare/demo-1/demo-1/src/scripts/deadline_scope_guard.py:164) · [기존 CLI 테스트](C:/AbandonWare/demo-1/demo-1/src/scripts/test_deadline_scope_guard.py:95)
- **권고 계약**은 `--deadline` 기본값을 `None`으로 두고, 생략 시 JSON의 `deadline`, `daysRemaining`, `remainingSeconds`를 `null`로 반환하는 것입니다. 일반 수정은 대상·증거·경로 위험으로 판정하고, 외부 AI 도입은 마감 근거를 요청하는 `insufficient-evidence`로 처리합니다. P0 우선순위와 명시 날짜의 기존 계산을 유지합니다. 상위 작업에 확정 마감일이 있으면 호출자가 명시적으로 전달합니다. [판정 순서](C:/AbandonWare/demo-1/demo-1/src/scripts/deadline_scope_guard.py:108)
- **후보 검증**은 기존 `python -B scripts/test_deadline_scope_guard.py -v` 12/12와 생략 시 JSON·텍스트·P0·위험 경로·외부 AI, 명시한 과거·당일 마감, 외부 AI 14일/15일 경계 8/8입니다. 기존 테스트는 원본과 메모리 후보 양쪽에서 통과했습니다.

## 2. `dynamic_time_budget_advisor.py` 권고치와 승인 예산

현재 `quick_fix`에 시스템 계수 1을 고정하면 실패 0회에서 `420초 / 20분 / 4턴`, 실패 3회에서 `735초 / 35분 / 7턴`이 나옵니다. 시간에 1.75배를 곱하고 턴을 추가한 결과가 `runtimeGuards`까지 전달됩니다. [실패 보정](C:/AbandonWare/demo-1/demo-1/src/scripts/dynamic_time_budget_advisor.py:200) · [실행 가드](C:/AbandonWare/demo-1/demo-1/src/scripts/dynamic_time_budget_advisor.py:230)

| 항목 | 설계 계약 |
|---|---|
| `recommended` | 작업 유형·파일·검증·시스템 부하로 산정한 권고치. `previous_failed_turns`는 진단에 쓰고 타임아웃·예산·턴 자동 가산을 제거합니다. |
| `approvedParentBudget` | 상위 실행기가 승인한 작업 ID, 승인 ID, 전체 경과시간 한도와 만료 시각. 하위 작업·재시도·압축 후 이어받기에서 같은 승인과 만료 시각을 사용합니다. 승인 정보가 없으면 권고치만 출력합니다. |
| `reserveSec` | 승인 한도 안에서 필수 검증·정리에 확보한 시간. 일반 실행 상한은 `min(권고 시간, max(0, 부모 잔여 초 - reserveSec))`이며 단일 시도 타임아웃도 이 상한을 따릅니다. 병렬 작업은 공통 만료 시각과 예약을 공유합니다. |
| 실패 후 재계획 | 동일 원인 **또는** 판정을 바꿀 새 증거 부재 시 권고치와 턴을 늘리지 않습니다. `401/403/429`는 해당 실행 경로를 `STOP_NO_REPLAY`로 기록합니다. 새 증거로 가설이 달라진 경우에만 부모 잔여 안에서 재산정합니다. |
| 시간 계측 | `wallElapsedSec`는 대기·검증·압축을 포함한 부모 경과시간입니다. `agentSeconds`는 시도 ID별 실제 실행 구간을 중복 제거해 합산합니다. 두 에이전트가 동시에 60초 실행하면 각각 60초와 120초이며, 부모 시간은 60초 소진됩니다. |

`recommended`에 있는 기존 추정 필드는 유지하고, 실제 실행을 허용하는 `signal`·`shell` 계약은 버전을 올려 호출부와 함께 전환합니다. 분 단위 출력에서 올림으로 승인 상한을 넘기거나 `0`이 무제한으로 해석될 수 있으면 실행을 보류합니다. [현재 CLI 출력 경로](C:/AbandonWare/demo-1/demo-1/src/scripts/dynamic_time_budget_advisor.py:285)

## 3. 피벗·자동 트리거·압축

- **`scripts/reward_time_budget_pivot.py`**는 승인 예산, 실패 원인 코드, 증거 영수증, 미완료 수락 조건을 받아 `CONTINUE`, `PIVOT`, `CHECKPOINT`, `HOLD`, `STOP_NO_REPLAY` 중 하나와 근거를 반환하는 읽기 전용 판정기로 설계합니다. 완료된 필수 수락 조건은 계승하고, 열린 조건 중 실행 권한과 시간 여유가 있으며 판정을 바꿀 수 있는 다음 검사 하나를 고릅니다.
- **`dot_tool_pick.py`**는 승인된 작업에서 반복 실패, 잔여 실행 시간 부족, 컨텍스트 임계치 신호를 받으면 새 스킬을 선택합니다. **`awx_auto_trigger_engine.py`**는 같은 작업·부모 실행에 귀속된 신호만 평가하고 중복 이벤트를 한 번만 처리합니다. 컨텍스트 임계치 도달은 체크포인트 요청으로, 같은 세션의 서로 다른 샘플에 반복된 품질 신호는 피벗 평가 요청으로 사용합니다. 외부 작업의 체크포인트·정리 증거를 확인한 뒤 인계합니다. 두 호출부의 정확한 연결 위치는 구현 검증 항목입니다. [컨텍스트 관측 및 반복 판정](C:/AbandonWare/demo-1/demo-1/src/scripts/fleet_context_policy.py:148) · [종료 영수증 검증](C:/AbandonWare/demo-1/demo-1/src/scripts/fleet_context_policy.py:167)
- **`.agents/skills/demo1-reward-time-budget-pivot/SKILL.md`**는 안전한 작업 단위 경계에서 아래 **10개 상위 필드**만 `RESUME.md`에 기록하도록 정의합니다. 기존 40줄·3KB 한도와 `RESUME.md` 우선 재개 순서를 사용합니다. 컨텍스트 임계치 관측과 실제 압축 완료는 별도 이벤트로 기록합니다. [기존 압축 규약](C:/AbandonWare/demo-1/demo-1/src/.agents/skills/demo1-codex-context-compaction/SKILL.md:14)

| # | 필드 | 보존할 내용 |
|---:|---|---|
| 1 | `schemaVersion` | 카드 규격 |
| 2 | `identity` | 작업·부모 실행·시도 ID |
| 3 | `objectiveRef` | 원본 지시서와 수락 조건 참조 |
| 4 | `scopeRef` | 허용 범위·리스·기준 소스 해시 참조 |
| 5 | `verifiedPassRefs` | 수락 항목별 검증 영수증 참조 |
| 6 | `openChecks` | 미완료 항목·첫 실패 원인 코드·재개 조건 |
| 7 | `evidenceRefs` | 새 증거의 승인된 저장소 참조와 해시 |
| 8 | `parentBudgetRef` | 승인 ID·원래 만료 시각·잔여 초·예약 초 |
| 9 | `usage` | 부모 경과 초·누적 에이전트 초·마지막 반영 이벤트 ID |
| 10 | `nextAction` | 허용된 다음 검사 하나와 판정 근거 코드 |

카드에는 타입을 검증한 ID·숫자·코드·허용된 참조만 넣습니다. 재개 시 원본 지시와 승인 예산을 다시 대조하고 잔여 시간은 원래 만료 시각에서 재계산합니다. PASS는 영수증의 소스 해시와 해당 검증 표면의 식별자가 일치할 때 계승하며, 달라진 항목은 `STALE_PASS`로 표시합니다. 제공된 digest는 세션이 `unbound`이므로 자동 실행이나 PASS 승계의 근거로 사용할 수 없습니다.

## 검증 현황

| 검사 | 결과 |
|---|---|
| 원본 마감일 생략 결함 및 기존 회귀 | 재현 성공 · 12/12 PASS |
| 메모리 내 마감일 수정 후보 | 기존 12/12 · 추가 8/8 PASS |
| 원본 실패 횟수에 따른 실행 가드 증가 | 재현 성공 · `420 → 735초`, `20 → 35분` |
| 개정 예산 계약 | `NOT_RUN` · 동일 원인·새 증거 없음·HTTP 상태별 차단, 승인 누락·예약 소진, 병렬 60초/120초, 중복 이벤트 검증 |
| 피벗·압축 통합 | `NOT_RUN` · 트리거 중복·미귀속 거부, PASS 계승과 `STALE_PASS`, 압축 전후 동일 만료 및 잔여 시간 비증가 검증 |

LOOP_CHECKS: 3/5