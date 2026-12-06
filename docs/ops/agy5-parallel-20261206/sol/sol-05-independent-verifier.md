**판정은 B1 방향 채택, 패치 수락 보류입니다.** `effectiveModelCap`은 전역 상한입니다. 일반 작업공간에서 `peerOccupied=0`을 넘기는 현재 경로는 타 fleet 점유를 반영하지 않습니다. 제공된 07:37 KST 관측에서 이번 fleet는 `0/16/16`으로 16건을 등록했고, agent-eye는 headless Devin 15개와 headroom 1을 관측했습니다. 다른 fleet의 대기 20건은 수요입니다. agent-eye의 1은 시작 전 예약을 빠뜨릴 수 있는 **상한**입니다. 07:37 값은 제공 관측으로 인용했습니다. (`CAMPAIGN.md:25–32`, `devin_fleet_progress.py:1765–1791`, `devin_fleet_supervisor_helper.py:576–614`, `snapshot_bus.py:244–259`)

### 1. 처리량·기아 반례

| 반례 | 실패 경로와 근거 |
|---|---|
| 자기 점유 이중 차감 | cap 16, 자기 실행 5, 타 실행 10이면 신규 여유는 1입니다. 이 1을 `submit()`의 **총량 상한**에 넣으면 자기 `occupied=5`를 다시 빼서 등록이 멈춥니다. OS 행과 같은 실행의 예약도 한 번만 세어야 합니다. `devin_fleet_progress.py:1242–1261`, `devin_dispatch.ps1:450–459` |
| 오래된 파일의 유령 점유 | 마지막 스냅샷의 16개가 이미 종료됐으면 빈 풀이 잠깁니다. 반대로 수집 실패를 0개로 해석하면 여러 fleet가 동시에 등록합니다. agent-eye는 실패 시 `stale/degraded` 캐시를 반환하며, fleet 검색에도 별도 mtime 기준이 있습니다. `snapshot_bus.py:307–366`, `devin_fleet_supervisor_helper.py:484–507` |
| 단독 세션 과소 할당 | 5개 세션을 고정 분모로 쓰면 나머지가 유휴이거나 의존성 대기일 때도 실행 가능한 한 세션에 3~4개만 돌아갑니다. 실제 제출 가능 수요는 의존성·finding·편집 범위 판정을 통과해야 합니다. `devin_fleet_progress.py:1207–1211,1278–1285,1765` |
| 시작 전 예약 경합 | OS에서 15개를 본 두 supervisor가 동시에 마지막 한 자리를 배정할 수 있습니다. manifest별 mutex는 fleet 간 경합을 직렬화하지 않습니다. dispatcher는 프로세스 생성 전 예약부터 집계하고 직전 Popen 관측을 기다립니다. `devin_fleet_progress.py:1625–1631`, `devin_dispatch.ps1:450–480,3329–3348` |
| SOL takeover 폭주 | 공정 몫 0을 `native_admission_hold`로 전달하면 기존 ID가 없는 `READY`가 SOL 후보가 됩니다. 후속 supervisor tick에서 여러 fleet가 동시에 같은 판단을 내리면 검증 슬롯까지 압박할 수 있습니다. 기존 `PENDING`·불명 상태의 보호도 유지해야 합니다. `devin_fleet_progress.py:1783–1802,1535–1552`, `sol62_fallback_executor.py:323–336,395–400` |
| 이중 램프 | 네이티브 cap이 8로 회복돼도 직전 `effectiveSlots=0`이면 helper는 건강한 호스트에서도 2로 제한합니다. 일시적인 공정 대기 0을 램프 이력에 섞으면, 차례가 돌아올 때마다 회복이 늦어질 수 있습니다. `devin_fleet_supervisor_helper.py:970–975`, `devin_dispatch.ps1:416–434`, `dispatch.config.json:5–11` |
| 세션 기아와 owner 충돌 | `executionOwner="agy"`로 묶으면 독립 세션이 한 몫을 공유합니다. fleet ID로만 나누면 한 세션의 여러 wave가 여러 몫을 받습니다. dispatcher `-Watch`의 brief owner와 supervisor의 세션 ID도 구별해야 합니다. 잔여 1석을 고정 정렬 첫 세션에 주면 기아가 재현됩니다. `agy_fleet_mcp.py:342–374`, `devin_dispatch.ps1:4049–4088` |

### 2. 패치 수락 조건

아래 숫자는 **합성 입력과 기대값**입니다. 기존 budget 함수만 메모리에서 실행해 `cap=16, peer=0/15/16`의 `headroom/effectiveSlots`가 각각 `16/16`, `1/1`, `0/0`이고, `cap=8, prev=0`에서 `8/2`인 것을 확인했습니다. 후보 패치 테스트와 3/4/5 세션 재현은 **NOT_RUN**입니다. (`devin_fleet_supervisor_helper.py:900–911,940–975`)

| 테스트 입력 | 반드시 만족할 기대값 |
|---|---|
| cap 16, 자기 5·타 세션 10 실행, 로컬에 추가 등록 가능한 작업 있음. 동일 실행의 예약 행을 추가한 경우와 독립 미시작 예약을 추가한 경우 | 신규 등록 허용량은 각각 **1 → 1 → 0**. 마지막 한 자리를 두 tick이 동시에 요청해도 합계 1. 예약에서 PID로 전환하거나 supervisor를 재시작해도 중복 등록 0. `devin_fleet_progress.py:1242–1261,1318–1359`, `devin_dispatch.ps1:450–480` |
| TTL 만료·파손 스냅샷에 16개, 신선한 네이티브 재조회에는 0개. 재조회 실패도 주입 | 재조회 성공 시 다음 적격 tick에 빈 용량 배정. 실패 중 신규 배정 0과 관측 불명 사유 기록. 기존 ID 보존. `snapshot_bus.py:322–366`, `devin_fleet_supervisor_helper.py:600–610` |
| 가용 16, 적격 수요 `(20,0,0,0,0)` 및 `(20,1,1)`. 첫 세션이 전부 차용한 뒤 새 세션이 적격 상태로 진입 | 각각 `(16,0,0,0,0)`, `(14,1,1)`. 모든 피어가 유휴면 종전 단독 처리량 유지. 동일 우선순위의 새 세션 하나가 기다리면 다음 적격 반납분은 그 세션에 배정. 기존 실행 중단 0. `devin_fleet_progress.py:1278–1285,1765–1791` |
| 공정 몫 0, 실제 공급자 cap 양수. 별도 입력으로 CPU 88%, RAM 3GB, cooldown·복구 probe, 이후 정상 회복 | 공정 대기로 발생한 SOL 시작 0. 실제 가드와 기존 SOL 적격 판정은 유지. `PENDING`·`DELIVERY_UNKNOWN` 중복 0, 401/403/429 재시도 0. 회복 시 공정 몫 0이 호스트 램프를 재설정하지 않음. `devin_fleet_progress.py:1755–1802`, `devin_fleet_supervisor_helper.py:600–614,940–975`, `sol62_fallback_executor.py:323–365,395–400` |

격리된 쓰기 가능 테스트 환경에서 다음 명령의 종료 코드 0을 요구합니다. 위 신규 케이스는 현재 경로에서 해당 결함의 RED를 확인하고 후보에서 GREEN으로 전환해야 합니다. AGY 최초 intake와 후속 supervisor tick을 모두 통과시킵니다. 현재 명령 실행은 **NOT_RUN**입니다. (`test_devin_fleet_progress.py:31–61`, `test_agent_eye_acceptance_12scenarios.py:180,415,528`, `test_agy_fleet_mcp.py:780–825`, `test_orch_fairness_20261126.ps1:67–93,374–399,523–524`)

```powershell
python -B -m pytest -q -p no:cacheprovider scripts/test_devin_fleet_progress.py scripts/test_agy_fleet_mcp.py scripts/test_agent_eye_acceptance_12scenarios.py scripts/test_dynamic_devin20_sol5_orchestration.py scripts/test_hybrid_devin_sol62_resilience.py
powershell -NoProfile -File C:/Users/nninn/grokbot-tools/devin-dispatch/test_orch_fairness_20261126.ps1
```

### 3. 3/4/5 세션 재현과 완료 판정

가상 시계에서 **현행 / peer 차감만 / peer 차감+공정 배정**을 같은 작업 ID·도착·실행시간·DAG·호스트·공급자 이벤트로 재생합니다. 포화 상태, 뒤늦은 합류, 동시 tick, stale→복구, 예약→PID 지연을 포함합니다. 원시 07:37 trace가 없으면 제공 관측은 합성 시나리오의 입력으로만 사용합니다. (`devin_fleet_progress.py:1625–1631,1730–1802`, `snapshot_bus.py:244–259`, `dispatch.config.json:5–23`)

| 적격 세션 수 | 동시 배정 가능한 16석, 점유 0, 동일 우선순위·포화 수요 | 1석씩 반환될 때 연속 적격 세션의 첫 배정 |
|---|---|---|
| 3 | `(6,5,5)`의 순열 | 3회 이내 |
| 4 | `(4,4,4,4)` | 4회 이내 |
| 5 | `(4,3,3,3,3)`의 순열 | 5회 이내 |

세션 ID·tick 순서·재시작 순서를 바꿔도 이 기대값을 충족해야 합니다. 한 세션의 여러 fleet는 같은 몫으로 합산합니다. 기회는 dispatcher가 해당 우선순위의 시작을 허용한 반환분으로 셉니다. 세 세션 수 모두 **NOT_RUN**입니다. (`agy_fleet_mcp.py:342–374`, `devin_dispatch.ps1:4049–4094`)

- **처리량**은 같은 관측창의 독립 검증을 통과한 고유 작업 수/시간입니다. 3·4·5 각각 현행 이상, 포화된 동일 작업 집합에서 5는 3·4의 최고치 이상을 요구합니다. `적격→등록`, `등록→예약→실제 시작`, `시작→수락`을 분리하고, 세션별 p90·최장 대기·창 종료 시 미시작 수·적격 수요가 있는 유휴 슬롯 시간을 함께 냅니다. 공정 배정은 peer 차감만 했을 때보다 편향 재현의 최악 대기를 줄이고 합산 처리량을 유지해야 합니다. 중복·초과 배정·공정 대기로 인한 SOL 전환은 각각 0입니다. (`devin_fleet_progress.py:781–787,1318–1359`, `devin_dispatch.ps1:450–480`)
- **시너지**는 같은 세션 수와 Devin/SOL 예산에서 **세션 간 결과 인계만** 켜고 끈 대조로 판정합니다. 인계 사용군에서 검증된 처리량 증가 또는 동일 최종 수락 집합의 완료시간 단축이 있어야 합니다. 생산 세션의 run ID·결과 해시 → 소비 세션의 의존 작업 해제 → 독립 수락 영수증까지 연결합니다. 5세션 생존, 큐 감소, 슬롯 균등만 확인되면 시너지 판정은 보류입니다. (`CAMPAIGN.md:3–4`, `test_devin_fleet_progress.py:63–80`, `agy_continuous_engine.py:1003–1024`)
- **7일 기준선은 재계산 없이 참고했습니다.** 저장된 3/4/5+ 구간은 8.79/6.0/13.2 PASS/h, 관측 구간은 14/3/5시간입니다. 집계는 fleet의 시간대별 활동 범위와 결과 파일 mtime을 쓰고, 시작 타임스탬프가 있는 작업만 큐 대기에 포함합니다. 따라서 이 수치를 5개 Antigravity 세션의 인과적 개선이나 미시작 작업의 대기 증거로 사용하지 않습니다. (`baseline_7d.json:136–182`, `fleet_measure.py:23–36,55–97`)

`LOOP_CHECKS`는 이번 사전 부검의 세 산출물인 반례·수락 조건·완료 판정 기준을 집계합니다.

LOOP_CHECKS: 3/3