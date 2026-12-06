## SOL 4 결론

**첫 교정 지점은 Devin의 실제 시작 한도가 아니라 플릿의 큐 등록 허가다.** 07:37 KST 제공 관측에서 캠페인 플릿은 `peerOccupied=0`, `providerHeadroom=16`, `effectiveSlots=16`으로 16건을 등록했다. 같은 시각 Agent Eye는 headless Devin 15개와 여유 1을 관측했고, 다른 플릿 `agy-765f7e94e6a87ce1b4f6f012`에도 20건이 대기 중이었다. 코드는 일반 워크스페이스에서 피어 점유를 0으로 두고 전역 램프 상한을 여유로 사용한다. Eye의 여유 1도 시작 예약을 제외한 **상한**이다. 실제 시작에는 디스패처가 점유·복구·호스트 자원을 다시 검사한다. (`CAMPAIGN.md:22–32`, `devin_fleet_progress.py:1765–1791`, `devin_fleet_supervisor_helper.py:599–614,903–911`, `snapshot_bus.py:244–259`, `devin_dispatch.ps1:3161–3186`)

### 1. 7일 비통과와 대기시간

| 기록 | 코드에서 확인한 끊김 |
|---|---|
| `fallback_exited` **57** | 대체 실행의 종료 영수증을 받으면 `NEEDS_CONFIRM`을 기록한다. 종료와 수락 사이의 단절이다. 현재 SOL 정상 종료는 독립 검증만, 종료가 확인된 비SOL 대체 실행은 조건부 SOL 재배정으로 분기한다. 57건의 공급자별 구성은 `NOT_RUN`. (`baseline_7d.json:86–90`, `provider_fallback.py:724–777`, `sol62_fallback_executor.py:288–304`) |
| `rate_limit_no_replay` **45** | 의도된 재전송 차단이다. 기존 run·종료 기록을 보존하고 `NEEDS_CONFIRM`에 둔다. Rebalancer는 `STOP_NO_RETRY`와 별도 인계안을 반환한다. 인계안 자체로 후속 실행이 성립하지 않는다. (`baseline_7d.json:91–94`, `devin_sub.py:963–984`, `devin_fleet_rebalancer.py:596–605,908–935`, `dispatch.config.json:32–33`) |
| `reallocated_to_sol62…` **15** | 큐 사유의 재배정 표식이다. 집계기는 사유를 40자로 자른다. 현재 경로는 SOL 실행·검증 결과를 별도로 기록하며, 기존 Devin ID가 있으면 정확한 종료 확인을 요구한다. 15건 각각의 SOL 시작·수락은 `NOT_RUN`. (`baseline_7d.json:95–98`, `fleet_measure.py:67–72`, `sol62_fallback_executor.py:191–208`, `devin_fleet_progress.py:1431–1465`) |
| `work_scope_preimage_changed` **11** | 큐 등록 당시의 컨텍스트·파일 SHA 바인딩을 시작 직전에 다시 계산해 불일치하면 `BLOCKED`로 둔다. 가드가 작동한 사례이며, 대기 중 어느 변경이 원인이었는지는 `NOT_RUN`. (`baseline_7d.json:99–102`, `devin_sub.py:391–410,995–1002`) |
| 미착수 **340**, `NO_RESULT` **72** | 340은 캠페인 집계다. JSON의 `READY` stage는 **333**이며 두 집계를 대조할 작업별 근거는 공통 입력에 없다. `READY`는 의존성·스코프·슬롯 조건에서 남을 수 있다. `NO_RESULT`는 종료 상태를 받았으나 `returned=true`가 없는 경우다. 미착수와 회수 실패는 다른 경계다. (`CAMPAIGN.md:16–18`, `baseline_7d.json:15–18,31–34`, `devin_fleet_progress.py:967–984,1278–1287`) |

**p90 10,278.8초(약 2.9시간)**는 등록과 시작 시각이 모두 있는 447건의 대기다. 코드상 후보는 **과잉 등록과 큐 순서**, **공급자 램프·복구·시작 간격**, **CPU·RAM·스코프 보류**다. 기준선에는 사유별 구간 시간이 없어 기여 시간과 미착수 체류시간은 `NOT_RUN`이다. 브리프 watcher의 소유자 공정성은 별도 경로이며, `devin_sub`의 해당 큐 정렬은 우선순위·복구·등록시각을 사용한다. (`baseline_7d.json:136–145`, `fleet_measure.py:44–51,64–75`, `devin_sub.py:1976–1986`, `devin_dispatch.ps1:3161–3208,4048–4078`)

### 2. 순환 단계별 끊김과 현재 복구

| 단계 | 현재 연결과 끊김 |
|---|---|
| 목표 → 분석 → 분해 | 목표·체크·웨이브를 고정하고 DAG와 편집 중첩을 검사한다. 후속 웨이브는 작업 명세를 받아 추가하며, 캠페인 `pulse`는 상태를 읽는다. 다음 분석·분해를 자동으로 이어 주는 경로는 이 진입점에 없다. (`SKILL.md:23–41`, `agy_continuous_engine.py:647–729,1844–1867`) |
| 배치 → 실행 | AGY `launch`는 첫 `advance` 뒤 manifest별 supervisor를 요청한다. 등록 ID를 받으면 플릿은 `ACTIVE`로 올리며, 그 안에 native `PENDING`도 포함된다. `ACTIVE·UNOBSERVED·SUBMITTING`이 플릿 슬롯을 점유한다. 회수 후 같은 tick에서 보충할 수 있지만 supervisor는 60–120초 폴링이고 실제 시작은 별도 디스패치다. 완료→보충 지연 실측은 `NOT_RUN`. (`agy_fleet_mcp.py:365–400`, `devin_fleet_progress.py:1242–1261,1318–1339,1713–1718,1788–1791,1900–1902`, `devin_fleet_supervisor_helper.py:225–251`) |
| 실행 → 회수 → 교차검증 | 정확한 run ID로 상태를 읽고 종료+반환 건의 결과만 조회한다. 체크리스트·증거·수락이 일치해야 PASS다. `NO_RESULT`나 상태가 알려진 `REVIEW`만 남으면 다른 계속 조건이 없는 경우 supervisor가 `HOLD`에서 멈출 수 있다. DONE 미수락의 배치 검증은 rebalancer `apply` 경로에 있다. (`devin_fleet_progress.py:773–794,902–983,1983–1993`, `devin_fleet_supervisor_helper.py:358–388`, `devin_fleet_rebalancer.py:664–675,1612–1617`) |
| 교차검증 → 통합 → 교정 → 재배치 | 패키징 변경은 검증 영수증·런타임 티켓·claim 해제를 거친다. 캠페인 종료에는 현재 의도에 맞는 SOL-5 영수증이 필요하다. 교정 웨이브 생성은 `record_verification_outcome`에 있으나, 그 함수는 웨이브를 추가하는 데서 끝난다. 새 웨이브의 launch 및 검증 결과 반영이 별도 호출 경계다. (`devin_fleet_progress.py:985–998,1150–1179`, `agy_continuous_engine.py:1741–1773,1798–1839`) |

- **소진·실패별 처리.** 401/403/429와 소진 기록은 보존하고 재전송을 차단한다. `PENDING`·배송 불명은 기존 ID를 대조한다. 컨텍스트 오염은 실행 중이면 대기하고, 종료 확인 후에만 제한된 교체 경로를 탄다. 조건부 SOL 실행은 supervisor tick에 있고 첫 `--agy-intake` tick에서는 생략된다. (`devin_fleet_rebalancer.py:596–643,678–716,1188–1263`, `devin_fleet_progress.py:1004–1047,1796–1802`)
- **재시작 복구.** 고정 plan SHA, 기존 ID·PASS, 등록 영수증 조회는 구현되어 있다. 단, 등록만 복구된 편집 건은 claim 세대가 없으면 `RELEASE_HOLD`에 남는다. SOL 복구도 미확인 전달을 `SOL_DELIVERY_HOLD`로 보존하는 데 그친다. (`devin_fleet_progress.py:636–678,970–972,1374–1385`, `continuity_handoff.py:354–384`)
- **다른 세션 결과 재사용.** 동일 작업·캠페인·바인딩은 기존 ID 구독, 같은 캠페인의 웨이브는 고정된 캠페인 상태를 재사용한다. 다른 캠페인은 `campaign_ownership_conflict`다. Codex 검증 티켓 흡수는 현재 파일 SHA를 확인하지만 해당 작업의 acceptance 동등성까지 대조하지 않는다. 부분 체크 재사용 함수도 신규 입력 PASS의 원래 run·영수증 대신 현재 HEAD·SHA를 붙인다. (`devin_sub.py:2824–2845`, `devin_fleet_progress.py:316–356`, `agy_continuous_engine.py:733–768,1083–1096`)

### 3. 최소 교정과 검증 방법

아래는 소스에서 도출한 반례다. 5세션 동시 실험과 교정 후 검증은 모두 **`NOT_RUN`**이다.

| 반례 | 최소 교정 및 검증 |
|---|---|
| **5세션이 같은 여유를 보고 과잉 등록** | 기존 디스패처의 점유+예약을 기준으로 신규 등록권을 원자적으로 부여한다. 플릿 자체 `PENDING`을 이중 차감하지 않고 같은 우선순위 내에서는 세션별로 순환한다. 5개 tick에 동일한 여유 1을 주입해 총 신규 예약 1건, 종료 영수증 한 건당 보충 한 건을 확인한다. 등록→예약→시작과 종료→회수→보충을 각각 기록한다. (`devin_fleet_progress.py:1765–1791,1242–1261`, `snapshot_bus.py:244–259`, `devin_sub.py:1976–1986,2059–2065`) |
| **동시 takeover·claim 경합** | 동일 manifest 락과 공유 SOL 슬롯은 이미 있다. 다른 manifest 사이에서는 기존 claim 해제와 재획득 사이에 제3자가 끼어들 수 있다. 기존 coordinator 락 안에서 `runId+generation`을 비교해 인계를 한 번만 확정한다. 5개 경쟁자와 해제 직전 중단을 주입해 승자 한 명, 기존 `PENDING`·배송 불명 보존, 4xx Devin 재시도 0건을 검사한다. (`devin_fleet_rebalancer.py:1240–1263,1353–1368`, `sol62_fallback_executor.py:191–208,443–457,1165–1175`, `central_exec_coordinator.py:438–453,516–529`) |
| **같은 scope 중복 출격·등록 복구** | 공용 claim은 겹치는 편집을 차단하지만 읽기 전용은 claim을 생략하고 목표 문구가 바뀌면 작업 키도 달라진다. 같은 의도에는 공유 작업 ID를 쓰고, 편집은 정확한 claim bind 성공을 시작 조건으로 삼는다. 현재 bind 실패에도 ID가 남으면 progress가 `ACTIVE`로 기록한다. 제목을 바꾼 동일 의도와 독립 의도, 등록 직후 중단을 주입해 중복 실행 방지와 정확한 ID 복구를 확인한다. (`devin_sub.py:383–388,2802–2845`, `devin_fleet_orchestrate.py:189–210`, `central_exec_coordinator.py:571–584`, `devin_fleet_progress.py:1329–1339`) |
| **늦은 결과·낡은 검증·교정 누락** | 기존 tick에서 미회수 ID의 제한된 재대조를 유지하고, 긍정 수락·현재 postimage·acceptance가 일치하는 영수증만 재사용한다. preimage 불일치는 승인된 새 revision에만 재등록한다. 검증 결과에서 생성한 교정 웨이브는 고정 ID로 한 번 인계한다. 늦은 영수증, SHA 변경, 체크 변경, 중복 완료 통지를 각각 주입해 재실행 없이 회수되고 유효한 체크만 재사용되는지 확인한다. (`devin_fleet_supervisor_helper.py:375–388`, `devin_fleet_progress.py:636–678,973–998`, `devin_sub.py:995–1002`, `agy_continuous_engine.py:733–768,1816–1839`) |
| **서버 재시작 폭주** | Eye precheck는 조회이고 포트 권한은 서로 다른 worker를 직렬화한다. 직렬화만으로 동일 변경의 연속 요청을 합치지는 못한다. 기존 coordinator에서 포트·산출물 SHA별 티켓을 합치고 권한 획득 후 리스너와 기배포 증거를 다시 확인한다. 5개 동시 티켓에 동일 산출물 시작 최대 1회, 나머지 영수증 연결, 외부 소유·보호 포트 시작 0회를 검증한다. (`port_server_guard.py:444–505,524–553`, `central_exec_coordinator.py:713–721,725–747`, `chat_patch_verify_cycle.py:270–299,407–434`) |

`LOOP_CHECKS`는 요청된 정적 분석 네 항목의 확인 수다. 기준선은 재계산하지 않았다.

LOOP_CHECKS: 4/4