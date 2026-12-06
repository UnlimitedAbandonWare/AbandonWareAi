**C안은 기존 공정 배분에 종료 이벤트 기반 보충과 원자적 등록 한도를 붙이는 방식이 적합합니다.** B안은 5세션 동시 도착에서 등록→시작 p90을 **4,715→120초**로 줄였고, jobs/h는 동시 도착에서 **−1.2%**, 간격 도착에서 **−1.6%**였습니다. SOL-5의 등록 19건 반례는 남아 있습니다. C안의 처리량 회복과 라이브 수락은 `NOT_RUN`입니다. `REPORT.md:99–114`, `sol-05-final-round3.launch.log:13,18–20`

## 1. B안의 처리량 손실

- **보충 공백.** 재현 모델은 supervisor가 60초마다 등록하고 dispatcher가 30초마다 시작합니다. 다음 supervisor tick 전 시작 가능한 빈자리가 `k`개 생기면, 전역 prefetch 한 건은 그중 한 자리만 미리 채울 수 있습니다. `k>1`이면 나머지는 등록 후 다음 시작 기회를 기다립니다. 이때 손실은 **실행 가능한 일이 있는데 비어 있던 좌석·초의 합**입니다. 라이브 supervisor도 `READY`가 있으면 기본 60초 간격을 쓰고, `devin_sub` ticker는 별도 주기로 돕니다. `replay_sessions.py:21–56`, `devin_fleet_supervisor_helper.py:225–251,1284–1287`, `devin_fleet_progress.py:1973–1984,2021`, `devin_sub.py:2301–2335`
- **Tail과 순서.** B는 이미 수요 비례 progressive fill과 유휴 차용을 합니다. 다만 `READY` 집계가 실제 submit의 의존성·스코프 검사보다 넓어, 당장 출발할 수 없는 세션에 몫이 잡힐 수 있습니다. 또 동일 작업 세트의 `jobs/h = 작업 수 / 전체 완료 시간`이므로 마지막 장기 작업이 한 번 늦게 시작해도 전체 처리량이 내려갑니다. 실제 수요가 소진된 tail과 보충 실패로 비는 tail은 따로 계측해야 합니다. `devin_fleet_supervisor_helper.py:1045–1067,1082–1100`, `devin_fleet_progress.py:1278–1289`, `replay_sessions.py:58–69`
- **우선순위의 적용 위치.** B의 세션 배정은 현재 할당량→완료 건수→epoch 해시 순입니다. 기존 fleet 내부 선택에는 작업 우선순위가 있지만, 세션 간 다음 좌석에는 최장 대기와 DAG 임계경로가 들어가지 않습니다. 재현도 FIFO·무실패 모델이므로 **−1.2~1.6% 중 보충 지연과 실행 순서가 각각 차지한 비율은 `NOT_RUN`**입니다. `devin_fleet_supervisor_helper.py:1083–1098`, `adaptive_allocator.py:463–478`, `d08-priority-elastic-allocation.md:49–70`, `replay_sessions.py:1–5,40–56`

## 2. C안 최소 변경

1. **실행 가능한 수요로 차용하고 자연 반환.** 기존 세션·wave 그룹을 사용해 네이티브 실행·시작 예약과 실제 제출 가능한 `READY`를 집계합니다. 자기 등록분은 한 번만 셉니다. 명목 몫을 쓰지 않는 세션의 자리는 즉시 빌려주고, 신규 세션에 적격 수요가 생기면 초과 사용 중인 세션의 **추가 차용을 중단**합니다. 이미 등록·실행된 건은 유지하고, 반환되는 자리를 미달 세션에 배정합니다. APF의 명목 몫·대여·회수 원리를 적용한 비선점 방식입니다. `devin_fleet_supervisor_helper.py:1246–1287`, `devin_fleet_progress.py:1245–1264,1283–1289` · [Kubernetes APF](https://kubernetes.io/docs/concepts/cluster-administration/flow-control/#priority-levels)
2. **P0와 장기 대기를 함께 반영.** 세션별 명목 몫 회복을 우선하고, 같은 배정 단계에서 P0·임계경로 작업을 먼저 고릅니다. 대기 SLO를 넘긴 연속 적격 작업은 다음 반환 좌석에서 우선권을 얻습니다. 동률은 적격 대기 시작 시각→최근 실제 시작 수가 적은 세션→안정 ID 순으로 풉니다. 대기 시각은 일시 차단과 epoch 변경에도 유지하고, 서비스는 실제 시작 영수증으로 갱신합니다. `devin_fleet_supervisor_helper.py:1074–1100`, `adaptive_allocator.py:463–478`, `d08-priority-elastic-allocation.md:49–53`
3. **이벤트로 먼저 채우고, 부족할 때만 버퍼.** 기존 ticker가 확인한 종료·예약 해제·신규 등록의 공용 revision을 사용해 supervisor의 sleep을 조기 해제합니다. 적격 수요가 있을 때만 이벤트를 합쳐 tick 한 번을 실행하고, 누락 시 기존 타이머로 복구합니다. 등록 후 ticker가 잠들어 있다면 같은 변경 신호로 깨웁니다. 예측 종료 시각은 깨우는 힌트로만 씁니다. 버퍼는 0부터 시험하고, 실측 보충 지연 안에 예상되는 **미충족 시작 기회**만큼 승인된 전역 상한 안에서 늘립니다. CPU·공급자 hold에서는 버퍼를 0으로 둡니다. IDE 훅이나 세션별 강제 Agent Eye 조회를 보충 루프에 넣지 않습니다. `devin_fleet_progress.py:1978–1984,2011–2021`, `devin_sub.py:2301–2335`, `agy_fleet_hook.py:238,304`, `d12-agent-eye-concurrency.md:42–57`
4. **총량은 등록 시점에 확정.** `devin_sub`의 기존 `ledger_lock` 안에서 dedupe 후 최신 cap·점유·커밋을 재확인하고 작업 ID별 예약을 신규 등록과 함께 기록합니다. 고유 실행+PID 없는 시작 예약+미시작 등록+아직 영수증이 없는 등록 예약의 합이 `cap + 전역 버퍼`를 넘길 신규 등록은 거절합니다. epoch는 정렬 힌트로만 쓰고 예약은 epoch를 넘어 유지합니다. 타임아웃은 정확한 영수증으로 대조하고, cap 하락으로 이미 초과한 경우 신규 등록을 멈추고 소진합니다. 이 보장은 같은 등록 경계를 통과하는 fleet에 적용되며 실제 시작은 dispatcher가 제한합니다. 공정 대기는 SOL takeover로 보내지 않습니다. 수정 범위는 배분·tick·기존 등록 경계이며, terminal telemetry의 `refresh_strategy=bool(ok)` 분기는 보존합니다. `devin_sub.py:2777–2789,2847–2919`, `devin_dispatch.ps1:450–462`, `devin_fleet_progress.py:1811–1829`, `devin_fleet_supervisor_helper.py:755–762`

## 3. A/B/C 비교와 중단 기준

- **대조군 고정.** A는 기존 등록, B는 저장된 v4+전역 prefetch 1, C는 위 설계입니다. 기존 replay의 `mode="C"`는 fleet별 추가 prefetch이므로 이름을 분리합니다. 같은 seed·작업·도착·cap으로 3→4→5세션을 비교하고, 단·장기 혼합, 동시/간격 도착, 신규 세션 진입, P0 의존성 해제, tail을 포함합니다. C에서 보충만 켠 경우와 우선순위까지 켠 경우를 짝지어 손실 원인을 검증합니다. `replay_sessions.py:14–21,40–48,72–84`, `REPORT.md:99–114`
- **카나리와 허용 오차.** 오프라인→읽기 전용 shadow→격리된 소규모 라이브→3/4/5 순으로 진행합니다. 단일 풀에서는 정책을 섞지 않고, 이전 arm 소진 후 순서를 무작위로 바꾼 대응 블록을 씁니다. 장기 작업이 독립 수락까지 끝나는 관측 창을 확보합니다. 승인 전 기준은 **독립 수락 PASS/h의 C−A 단측 신뢰하한 ≥0**, `READY→시작` 및 P0 지연은 사전 합의한 허용 오차 이내입니다. 등록→시작 p90도 B와 비교하고, 미착수·세션별 최장 대기·빈 좌석 시간을 함께 기록합니다. `REPORT.md:116–126,158,193`, `d17-session-scaling-metrics.md:36–47` · [Google SRE Canarying Releases](https://sre.google/workbook/canarying-releases/#dependencies-and-isolation)
- **즉시 중단.** epoch 양쪽 동시 tick에서 등록 상한 위반, 실제 시작 cap 위반, 중복 발사, 공정 대기로 인한 SOL takeover는 허용 **0건**입니다. 성능 기준을 벗어나면 확대를 중지합니다. 공급자 제한·복구 구간은 정상 구간과 별도로 보고하고 401/403/429는 재시도하지 않습니다. 제공된 LIVE_STATE의 일반 admission도 `0/free_recovery_wait`이므로 해당 스냅샷은 정상 처리량 표본에서 분리합니다. `sol-05-final-round3.launch.log:13–20`, `devin_fleet_progress.py:1759–1760,1811–1827`, `LIVE_STATE.md:35–37`

기준 자료는 재계산하지 않았습니다. C안 구현·재현·라이브 수락은 `NOT_RUN`입니다.

LOOP_CHECKS: 3/3
