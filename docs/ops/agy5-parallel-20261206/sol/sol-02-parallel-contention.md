## 1. 판정 — B1 확인, 영향은 제출 큐와 fleet 간 공정성

**일반 workspace의 fleet supervisor는 다른 fleet의 점유를 0으로 계산합니다.** `tick()`은 `D:\auto\공사` 분기에서만 `peer_occupied`를 채웁니다. `read_live_dispatcher_capacity()`는 잔여 슬롯 대신 전역 ramp cap을 반환하고, `submit()`은 그 예산에서 자기 fleet의 등록분만 뺍니다. 따라서 여러 fleet가 같은 여유분을 각각 자기 제출 예산으로 사용할 수 있습니다. [devin_fleet_progress.py:1765](C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_progress.py:1765) · [devin_fleet_progress.py:1242](C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_progress.py:1242) · [devin_fleet_supervisor_helper.py:599](C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_supervisor_helper.py:599)

**실제 시작은 dispatcher가 별도로 제한합니다.** `devin_sub`는 먼저 `PENDING`을 등록하고, ticker가 `-Brief`로 넘긴 작업은 dispatcher의 전역 singleton과 hard cap·ramp·점유 검사를 거칩니다. `-Watch`의 owner별 예약과 라운드로빈은 별도 경로입니다. 관리 fleet의 ticker는 우선순위·복구·등록 시각 등으로 정렬하므로 Antigravity 세션별 공정 배분까지 보장하지 않습니다. [devin_sub.py:2878](C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:2878) · [devin_sub.py:1978](C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:1978) · [devin_sub.py:1023](C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:1023) · [devin_dispatch.ps1:3957](C:/Users/nninn/grokbot-tools/devin-dispatch/devin_dispatch.ps1:3957) · [devin_dispatch.ps1:3166](C:/Users/nninn/grokbot-tools/devin-dispatch/devin_dispatch.ps1:3166) · [devin_dispatch.ps1:4048](C:/Users/nninn/grokbot-tools/devin-dispatch/devin_dispatch.ps1:4048) · [dispatch.config.json:98](C:/Users/nninn/grokbot-tools/devin-dispatch/dispatch.config.json:98)

제공된 07:37 관측의 `effectiveSlots=16`과 agent-eye의 잔여 `1`은 이 경로와 일치합니다. agent-eye의 `1`은 OS 샘플 기준 상한입니다. 제공된 타 fleet 대기 20건은 경쟁 수요입니다. 기존 함수를 메모리에서 실행한 합성 검사에서는 cap 16, 정상 호스트에서 peer `0 / 15 / 16`에 대해 `16 / 1 / 0`을 확인했습니다. 기준 파일의 큐 대기 p90은 `10278.8초`이며, B1의 기여분은 `NOT_RUN`입니다. [CAMPAIGN.md:25](C:/AbandonWare/demo-1/demo-1/src/docs/ops/agy5-parallel-20261206/CAMPAIGN.md:25) · [snapshot_bus.py:244](C:/AbandonWare/demo-1/demo-1/src/scripts/orch/eye/snapshot_bus.py:244) · [devin_fleet_supervisor_helper.py:900](C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_supervisor_helper.py:900) · [baseline_7d.json:136](C:/AbandonWare/demo-1/demo-1/src/var/agy5-parallel-poc/baseline/baseline_7d.json:136)

## 2. 점유 원천 — dispatcher 점유, 큐 수요, progress 귀속

| 후보 | 판정 |
|---|---|
| **(a) OS headless** | 직접 실행까지 관측하는 교차검증값. 전체 OS 수에는 자기 fleet도 포함되고 PID가 생기기 전 예약은 빠집니다. 전체 수를 `peer_occupied`에 넣으면 `submit()`에서 자기 작업이 다시 차감됩니다. `snapshot_bus.py:244–258`, `devin_fleet_progress.py:1242–1261` |
| **(b) 다른 progress의 `ACTIVE/SUBMITTING`** | fleet 귀속과 미등록 수요를 추정하는 자료. `ACTIVE`에는 `PENDING`도 들어가고 `SUBMITTING`은 등록 영수증 전에도 기록됩니다. 정규화된 자기 manifest를 제외하고, 타 manifest의 현재 supervisor 세대·PID·heartbeat·비종료 상태를 확인합니다. stale manifest의 수요만 제거하고, dispatcher가 확인한 실행·예약은 유지합니다. `devin_fleet_progress.py:1318–1359`, `devin_fleet_supervisor_helper.py:289–309,430–459` |
| **(c) dispatcher 큐·락** | **채택.** `PENDING`은 대기 수요로, 유효 launch 예약은 점유로 집계합니다. `Get-FreeLaunchGate`의 방식대로 OS 실행에 아직 대응 PID가 없는 `outcomePending` 예약만 더합니다. 종료 확인·만료·멱등성 락은 점유에서 제외합니다. `run_id → devin_sub 레코드 → brief hash/runDir + generation`으로 귀속을 대조합니다. 순수 조회에서 stale 락 정리까지 수행하는 `Get-LiveRuns`를 호출하지 않고, dispatcher의 판정 결과를 읽기 전용 스냅샷으로 재사용합니다. `devin_dispatch.ps1:450–462,2625–2639,2704–2712,3290–3346`, `devin_sub.py:1064–1067,1175–1201` |

## 3. 최소 패치 설계

1. **입력 한 개 추가.** `compute_dynamic_devin_budget(..., peer_occupied=0, fair_load: FairLoad | None = None)`으로 확장합니다. `FairLoad`는 자기 manifest ID, 동일 스냅샷의 fleet별 네이티브 점유·등록분·제출 가능 수요, 확인된 외부 점유, 관측 신뢰도를 담습니다. `None`과 경쟁·외부 점유가 모두 없는 단독 fleet는 기존 계산을 그대로 사용합니다. 확인 불가 스냅샷은 확인된 0과 구별해 신규 제출만 유보합니다. `D:\auto\공사`의 기존 집계는 호환 경로에 두고 같은 실행을 새 집계에 합산하지 않습니다. [devin_fleet_supervisor_helper.py:882](C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_supervisor_helper.py:882) · [devin_fleet_progress.py:1767](C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_progress.py:1767)
2. **세션 수는 경쟁 수요에서 추정.** 정확한 `orchestrationSession`을 우선하고, 없으면 `campaignId`, 그것도 없으면 정규화된 활성 manifest ID를 대용값으로 씁니다. 동일 세션의 여러 wave는 한 그룹으로 묶고 그룹의 신규 허용량을 소속 wave에 한 번만 배분합니다. 대기 등록 또는 의존성·모델·스코프 검사를 통과한 `READY`가 경쟁 수요입니다. `executionOwner=agy`와 캠페인 목표 세션 수는 분모에 쓰지 않습니다. [devin_offload_cli.py:339](C:/AbandonWare/demo-1/demo-1/src/scripts/devin_offload_cli.py:339) · [devin_fleet_progress.py:423](C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_progress.py:423) · [devin_fleet_progress.py:1278](C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_progress.py:1278)
3. **정수 max-min과 유휴 차용.** 전역 cap에서 확인된 외부 점유를 제외하고, 각 그룹의 현재 네이티브 실행·예약을 초기 배정으로 둡니다. 남은 자리는 미충족 수요가 있는 그룹 중 배정이 가장 적은 곳에 한 자리씩 배정합니다. 동률은 가장 오래 기다린 수요, 이후 안정 ID 순으로 풉니다. 수요가 찬 그룹은 건너뛰어 여유분을 차용하고, 이미 실행 중인 작업은 선점하지 않습니다. 배정 결과를 기존 CPU·RAM·I/O·ramp 계산의 추가 상한으로 적용합니다. `effectiveSlots`는 계속 **자기 fleet의 총 등록 상한**입니다. 자기 `ACTIVE/UNOBSERVED/SUBMITTING`은 `submit()`에서 한 번만 빼며, 이미 상한을 넘은 등록분은 신규 제출 없이 소진합니다. 스냅샷 기반 배정은 동시 tick의 등록을 원자적으로 직렬화하지 않으므로 실제 시작 한도는 기존 dispatcher가 집행합니다. [devin_fleet_supervisor_helper.py:937](C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_supervisor_helper.py:937) · [devin_fleet_progress.py:1242](C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_progress.py:1242) · [devin_dispatch.ps1:3957](C:/Users/nninn/grokbot-tools/devin-dispatch/devin_dispatch.ps1:3957)
4. **5개 세션이 동시에 0이어도 takeover 요청은 0건.** peer 포화·공정 몫 소진·점유 미확인은 대기로 기록합니다. 이 경우 `SOL_62_TAKEOVER_P0`를 추천하지 않고 `native_admission_hold`에도 넘기지 않습니다. 현재는 해당 인자에 값만 있으면 아직 등록되지 않은 `READY`가 fallback 후보가 되므로, 추천 문자열만 바꾸면 부족합니다. 실제 provider hard hold와 종료 실패는 기존 분류를 사용하고, 실행은 같은 store의 원자적 SOL pool 획득과 검증자 예약을 거칩니다. AGY 최초 intake는 fallback tick을 건너뛰므로 회귀 검사는 이어지는 supervisor tick까지 포함합니다. [devin_fleet_supervisor_helper.py:941](C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_supervisor_helper.py:941) · [devin_fleet_progress.py:1783](C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_progress.py:1783) · [sol62_fallback_executor.py:395](C:/AbandonWare/demo-1/demo-1/src/scripts/sol62_fallback_executor.py:395) · [sol62_fallback_executor.py:443](C:/AbandonWare/demo-1/demo-1/src/scripts/sol62_fallback_executor.py:443) · [agy_fleet_mcp.py:365](C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py:365)

## 4. 패치 수락 테스트 — 합성 기대값, `NOT_RUN`

기본 입력은 전역 cap 16, 요청 20, 정상 호스트, 이전 예산 없음입니다. 테스트는 기존 예산 함수와 `submit()`을 기준으로 추가합니다. [test_gongsa_orchestration.py:248](C:/AbandonWare/demo-1/demo-1/src/scripts/test_gongsa_orchestration.py:248) · [devin_fleet_progress.py:1261](C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_progress.py:1261)

| 입력 | 기대 `effectiveSlots` |
|---|---:|
| `fair_load=None` 또는 확인된 단독 fleet | `16` |
| 5개 fleet 모두 수요 20, 네이티브 점유 0 | `[4, 3, 3, 3, 3]` |
| 5개 fleet 수요 `[20, 2, 0, 0, 0]`, 점유 0 | `[14, 2, 0, 0, 0]` |
| OS 15 중 자기 4·peer 11, 자기 등록 4, 양쪽 수요 충분 | `5` → 신규 `1` |
| peer OS 15 + 미표출 예약 1, 자기 0 | `0` |
| 위 예약이 이미 peer OS 15에 포함 | `1` |
| stale progress에만 peer `ACTIVE/SUBMITTING`, 큐·락·OS 일치 없음 | `16` |
| 같은 stale progress에 dispatcher가 확인한 peer 실행 1건 | `15` |
| 자기 기존 등록 6, 공정 배정 3 | `3` → 신규 `0` |
| 잠재 자기 예약의 귀속 불명, 또는 점유 스냅샷 불명 | `0` → 관측 대기 |
| 단독 fleet, CPU 80% / RAM 4GB 미만 / 이전 예산 1·증가폭 2 | 각각 `8 / 0 / 3` |
| 외부 네이티브 점유 16, 수요가 있는 5개 supervisor 동시 tick | `[0, 0, 0, 0, 0]` 및 신규 SOL takeover `0건` |

파일 변경 없이 코드 판정과 기존 함수의 합성 검사를 수행했습니다. 제안 패치의 단위 테스트와 5세션 라이브 검증은 `NOT_RUN`입니다.

LOOP_CHECKS: 4/4