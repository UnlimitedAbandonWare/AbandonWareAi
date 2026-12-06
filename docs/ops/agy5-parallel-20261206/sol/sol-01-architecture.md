**Antigravity High 5세션은 각각 계획·감독을 맡고, Devin 등록·실행 배분과 SOL 실행 예산, 18180 승격은 전역에서 조정하는 구조를 권장합니다.** 세션당 SOL 5개·Devin 20개는 역할과 작업계획의 상한으로 두고, 실제 Devin 배분은 단일 dispatcher의 hard cap 20과 관측 당시 provider ramp 16을 따릅니다. Antigravity 세션은 공식 Desktop에서 사용자가 운용합니다. `CAMPAIGN.md:3–9`, `LIVE_STATE.md:17–37`, `AGENTS.md:120–125`

## 1. 세션별 상태와 전역 권한

| 구성요소 | 권장 범위 | 소유권과 근거 |
|---|---|---|
| Supervisor | **세션별**, manifest당 하나 | plan·wave·run ID·heartbeat를 소유합니다. 기존 manifest별 `.supervisor` mutex를 재사용합니다. `agy_fleet_mcp.py:365–400`, `devin_fleet_progress.py:1887–1902,1932–1939` |
| Agent Eye | **전역 수집**, 세션별 조회 | 한 snapshot과 `snapshotSeq`를 공유합니다. OS의 headless 수로 계산한 여유는 시작 예약이 빠질 수 있는 **상한**입니다. `snapshot_bus.py:223–258,307–342` |
| Dispatcher | **전역 싱글톤** | 기존 `devin_sub`와 dispatcher를 통해 등록·예약·실행합니다. 최종 시작은 native의 ramp·점유 검사에 따릅니다. `devin_sub.py:1022–1039,2059–2065`, `devin_dispatch.ps1:1985–2006,2947–2954` |
| Coordinator claims | **전역 원장**, 작업별 claim | 공유 store에서 경로 충돌을 판정하고 claim generation·preimage·실행 ID를 연결합니다. `central_exec_coordinator.py:429–488`, `devin_fleet_orchestrate.py:189–210` |
| Intent board | **전역 게시판**, 세션별 행 | `session_id`에 작업범위·재시작 의도·heartbeat를 묶습니다. 실제 편집 권한은 기존 lease와 claim이 집행합니다. `scripts/orch/intent/intent.py:126–130,237–244,412–416,474–488` |
| Verify queue | **전역 싱글톤** | 각 세션은 완료 작업의 경로·run ID·postimage를 제출합니다. coordinator가 일치하는 티켓을 한 검증 사이클에 묶습니다. `central_exec_coordinator.py:675–722`, `chat_patch_verify_cycle.py:417–434,1196–1206` |
| Server restart token | **18180 전역 단일 보유자** | coordinator가 PID에 묶인 `portAuth`를 획득하고, writer를 차단한 상태에서 승격과 수락을 마친 뒤 반납합니다. `central_exec_coordinator.py:725–761`, `chat_patch_verify_cycle.py:270–317,1217` |
| SOL pool | **전역 실행 예산**, 세션별 역할·영수증 | 기존 fallback pool과 단일 verifier 슬롯을 재사용합니다. 일반 SOL 호출도 이 예산에 포함하는 것이 제안입니다. 캠페인별 SOL-5 결과는 해당 intent와 revision에 귀속합니다. `sol62_fallback_executor.py:443–476,507–521`, `agy_continuous_engine.py:1569–1605,1712–1738` |

**07:37 KST 제공 관측.** 캠페인 fleet는 `peerOccupied=0 / headroom=16 / effectiveSlots=16`으로 16건을 등록했고, Agent Eye는 headless 15개와 headroom 1을 봤으며, `agy-765f7e94e6a87ce1b4f6f012`에도 20건이 대기 중이었습니다. 일반 작업공간의 tick은 peer를 0으로 넘기고, helper는 ramp **상한**을 반환합니다. 이 조합은 fleet별 등록 과다를 설명합니다. 실제 16건의 동시 시작 여부는 **NOT_RUN**입니다. `CAMPAIGN.md:25–32`, `devin_fleet_progress.py:1759–1791`, `devin_fleet_supervisor_helper.py:598–614,903–911`, `snapshot_bus.py:244–258`

## 2. 역할 배치와 교환

초기 배치의 **1 백엔드·계약, 2 오케스트레이션·도구, 3 프런트·UX, 4 런타임·복구**는 유지합니다. **5는 독립 수락과 성능 판정**에 집중시키고, 소스 통합은 변경을 소유한 1~3 중 한 명에게 지정합니다. 4는 검증 배치와 재시작을 집행하고, 5는 해당 변경을 작성하지 않은 SOL로 판정합니다. 캠페인 수락에는 현재 revision에 묶인 SOL-5 영수증을 사용합니다. `demo1-agy-fleet-commander/SKILL.md:12–17,31–36,51–53`, `DEMO1-CHAT-CORE-ORCHESTRATION.md:10–18`, `agy_continuous_engine.py:1741–1773`

**N=3**에서는 2가 런타임 조율을 겸하고 독립 수락은 공용 SOL에 맡깁니다. **N=4**부터 런타임 역할을 떼고, **N=5**에서 수락·성능 담당을 둡니다. 유휴 역할은 다음 wave의 의존성을 가장 많이 푸는 작업으로 이동하되, 인계 시 작업 ID·preimage·기존 run을 대조하고 writer 소유권을 먼저 정리합니다. 작성자와 독립 승인자의 분리는 교환 뒤에도 적용합니다. `devin_fleet_progress.py:1283–1314`, `central_exec_coordinator.py:429–488`, `demo1-agy-fleet-commander/SKILL.md:32–36,43–53`

## 3. N=3·4·5 배분과 직렬화

아래 **Devin 몫은 설계값**입니다. 외부 점유 없이 ramp 16을 쓸 수 있고 모든 참여 세션에 즉시 실행 가능한 작업이 있을 때의 몫입니다. 현 설정의 `perOwnerGuaranteed=1`은 Watch의 owner 기준입니다. fleet의 `devin_sub` 대기는 별도 우선순위와 등록 시각으로 정렬되므로, 세션별 공정성은 그 경로에 직접 적용해야 합니다. `LIVE_STATE.md:17–37`, `dispatch.config.json:28–29,98`, `devin_dispatch.ps1:4048–4088`, `devin_sub.py:1976–1987`

| 참여 세션 | Devin 기본 몫 | 잉여 차례 | SOL 캠페인 전체 동시 예산 제안 |
|---|---:|---:|---|
| 3 | 각 **5** | 1 | 기본 2, 여유 시 **작업 3 + 독립검증 1** |
| 4 | 각 **4** | 0 | 기본 2, 여유 시 **작업 4 + 독립검증 1** |
| 5 | 각 **3** | 1 | 기본 2, 여유 시 **작업 4 + 독립검증 1**. 작업 차례 순환 |

**차용·반납.** 매 tick에 `B = max(0, min(hard cap, ramp cap) − 캠페인 외 점유)`로 캠페인 몫을 잡고 `⌊B/N⌋`을 기본 배분합니다. 실제 신규 등록은 기존 점유와 미시작 시작 예약을 ID로 중복 제거해 차감한 뒤 host·pacing gate를 적용합니다. 기본 몫 미달인 적격 세션부터 순환하고, 유휴 몫은 빌려줍니다. 수요가 돌아오면 다음 빈 슬롯을 반납하며 실행 중인 작업은 끝까지 둡니다. 07:37에는 Eye 기준 신규 여유가 최대 1이므로 표의 몫을 즉시 채우는 방식은 적용하지 않습니다. `devin_fleet_progress.py:1242–1261`, `snapshot_bus.py:244–258`, `devin_dispatch.ps1:3179–3215,3329–3335`

**SOL과 검증.** 기본 SOL 2는 작업·설계 1개와 독립검증 1개입니다. 표의 확장은 전역 headroom이 확인될 때만 열고, 캠페인별 다섯 역할은 순환 수행합니다. 분리된 집중 테스트와 영수증 수집은 병렬로 둡니다. **현행 중앙 사이클은 `portAuth` 획득 뒤 writer 검사·빌드·공용 후보 포트 검증·18180 승격·공개 브라우저의 build ID 확인·티켓 해소까지 직렬**입니다. 캠페인별 SOL-5 판정은 공용 검증 슬롯에서 순차 처리하고 각 영수증을 별도로 기록합니다. `LIVE_STATE.md:31,40–42`, `sol62_fallback_executor.py:48,443–476,507–521`, `chat_patch_verify_cycle.py:48,270–317,1151–1217`, `agy_continuous_engine.py:1712–1773`

## 4. 최소 변경 우선순위

순위는 **(처리량 × 안정성) / 변경 크기**의 정성 판단입니다. 기존 7일 기준선에서 등록→시작 p90은 `10,278.8초`였습니다. 동시 3·4·5+ fleet의 PASS/h는 각각 `8.79 / 6.0 / 13.2`, 관측 시간은 `14 / 3 / 5시간`입니다. 이 표본에서 새 배치의 처리량 개선폭은 **NOT_RUN**입니다. `baseline_7d.json:136–145,162–181`, `CAMPAIGN.md:16–21`

1. **전역 등록 한도부터 묶기.** `devin_fleet_progress`는 미승인 작업을 기존 `READY`에 두고, 기존 dispatcher 경로에서 점유 확인과 등록 예약을 원자적으로 처리합니다. 현 fleet 점유를 두 번 차감하지 않도록 신규 허용량과 동시 점유 상한을 구분합니다. 기존 대기 run ID는 이어받습니다. `devin_fleet_progress.py:1242–1261,1309–1337,1767–1791`, `devin_sub.py:2059–2065`, `devin_dispatch.ps1:3329–3335`
2. **실제 fleet 경로에 세션 공정성 적용.** 기존 campaign·commander binding에 안정적인 세션 ID를 연결하고, 기존 대기 정렬에 기본 몫 미달과 차례를 반영합니다. 입장 보류와 복구 probe는 기존 정책을 따릅니다. `devin_sub.py:1024–1033,1972–2005`, `devin_dispatch.ps1:4051–4088`
3. **공용 검증 배치를 한 번에 집행.** postimage가 맞는 티켓을 기존 `chat_patch_verify_cycle.py --target main`에 묶고, 한 coordinator가 한 번의 승격과 브라우저 증거로 처리합니다. `chat_patch_verify_cycle.py:417–434,1151–1206`, `DEMO1-CHAT-CORE-ORCHESTRATION.md:10–11`
4. **SOL 직접 호출과 fallback에 공용 예산 적용.** manifest의 fallback 요청치는 유지하되 기존 pool의 실행 예산을 함께 확인하고, 독립검증 슬롯과 캠페인별 SOL-5 영수증을 보존합니다. `agy_fleet_mcp.py:313–320,370–374`, `devin_fleet_progress.py:1538–1572`, `sol62_fallback_executor.py:443–476`, `agy_continuous_engine.py:1569–1605`
5. **기존 Intent Board와 Eye에서 같은 작업 추적.** 세션 ID·manifest·run ID·snapshot seq를 연결해 등록 대기, 실제 시작, 수락을 확인하고 역할 교환에 사용합니다. 게시판과 snapshot을 재사용해 새 큐와 데몬 없이 운영합니다. `scripts/orch/intent/intent.py:412–416,474–552`, `snapshot_bus.py:307–342`, `devin_fleet_progress.py:1823–1837`

읽기 전용 설계 검토입니다. **NOT_RUN**은 N=3·4·5 동시 등록 경쟁, 15개 점유와 미시작 예약이 겹칠 때의 초과 등록 방지, 18180 승격 경쟁, 변경 후 처리량·대기시간·안정성 계측입니다. `snapshot_bus.py:244–258`, `devin_dispatch.ps1:3329–3335`, `central_exec_coordinator.py:725–745`

LOOP_CHECKS: 4/4
