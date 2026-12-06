# d06 — B1 peer occupancy gap offline simulation

## 결론 (3줄)
1. B1은 재현된다: `peer_occupied=0`이면 provider cap 16에서 N=3/4/5 fleet가 각각 총 48/64/80개를 queue에 넣어 3/4/5배 초과 제출한다.
2. `peer_occupied=<다른 fleet active+submitted>`는 총량을 16으로 맞추지만, 순차 bulk admission에서는 첫 fleet가 16을 독점하고 N-1 fleet가 `eff=0` → `SOL_62_TAKEOVER_P0` 압력을 받는다.
3. 결론적으로 raw peer subtraction 단독이 아니라 fresh snapshot discipline + deterministic fair-share ceiling과 **combine**해야 하며, live 적용 여부는 별도 needs-evidence다.

## 범위와 방법

- 실행: `python -B var\agy5-parallel-poc\d06-peer-occupancy-gap-sim\simulate_peer_occupancy.py` → exit 0.
- 오프라인 전용: product/source 수정 없음, Gradle 없음, live provider 호출 없음. helper는 `compute_dynamic_devin_budget`을 import해 사용했다 (`var/agy5-parallel-poc/d06-peer-occupancy-gap-sim/simulate_peer_occupancy.py:16-37`).
- 가정: fleet당 READY 20, requested slots 20, provider cap 16, 정상 host(CPU 20%, free RAM 32GB, disk 10%), admission wave 중 완료 없음 (`simulate_peer_occupancy.py:21-27`; `summary.json:6-22`).
- 제출량 정의: READY가 effectiveSlots보다 크므로 `submittedIntoQueue=min(READY,effectiveSlots)=effectiveSlots` (`simulate_peer_occupancy.py:44-59`).
- primary mode 2개는 현재 결함 모드(`peer_occupied=0`)와 완전 가시성 순차 peer accounting(`다른 fleet active+submitted`)이다 (`simulate_peer_occupancy.py:82-109`).
- 추가로 stale simultaneous snapshot 반례와 fair-share 결합 참조를 함께 기록했다 (`simulate_peer_occupancy.py:112-154`).

## 코드/베이스라인 근거

- 캠페인은 non-`D:\auto\공사` fleet의 `peer_occupied=0`, global ramp CAP 해석, 37/38 fleet의 `peerOccupied=0`을 B1로 확정했다 (`docs/ops/agy5-parallel-20261206/CAMPAIGN.md:25-32`).
- live progress 코드는 `peer_occupied`를 0으로 초기화하고 `D:\auto\공사` 안에서만 occupancy를 읽는다 (`scripts/devin_fleet_progress.py:1767-1775`).
- 같은 코드가 dispatcher cap payload를 `globalScope=True`로 넘기고 budget 계산에 `peer_occupied`를 전달한다 (`scripts/devin_fleet_progress.py:1775-1801`).
- budget 함수는 provider cap을 읽고 global scope에서는 `provider_cap - peer`를 headroom으로 사용한다 (`scripts/devin_fleet_supervisor_helper.py:905-916`).
- headroom이 0이고 READY가 있으면 `SOL_62_TAKEOVER_P0` adjustment를 단다 (`scripts/devin_fleet_supervisor_helper.py:955-959`).
- 정상 host면 effectiveSlots는 `min(requested, providerHeadroom, ramSlots)`에 수렴한다 (`scripts/devin_fleet_supervisor_helper.py:970-980`).
- 7일 baseline은 queue wait p90 10278.8초/max 31160.9초를 보여 queue inflation 비용이 크다 (`var/agy5-parallel-poc/baseline/baseline_7d.json:136-145`).
- baseline의 `peerOccupiedSeen`은 None 49, 0 37, 7 1이다 (`var/agy5-parallel-poc/baseline/baseline_7d.json:202-214`).

## 주요 시뮬레이션 결과

| N | mode | submitted into queue | oversubscription ratio | excess over cap | starved eff=0 fleets | SOL_62_TAKEOVER_P0 fleets | evidence |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| 3 | current `peer0` | 48 | 3.0 | 32 | 0 | 0 | `simulation_n3.json:89-98` |
| 3 | peer accounting | 16 | 1.0 | 0 | 2 | 2 | `simulation_n3.json:163-172` |
| 4 | current `peer0` | 64 | 4.0 | 48 | 0 | 0 | `simulation_n4.json:111-120` |
| 4 | peer accounting | 16 | 1.0 | 0 | 3 | 3 | `simulation_n4.json:209-218` |
| 5 | current `peer0` | 80 | 5.0 | 64 | 0 | 0 | `simulation_n5.json:135-144` |
| 5 | peer accounting | 16 | 1.0 | 0 | 4 | 4 | `simulation_n5.json:259-268` |

Machine-readable 요약도 같은 값을 담고 있다 (`var/agy5-parallel-poc/d06-peer-occupancy-gap-sim/summary.json:28-35`, `summary.json:36-142`).

## peer accounting이 해롭거나 불충분한 반례

1. **bulk-order monopoly starvation**: 완전 가시성이어도 fleet-01이 먼저 16개를 제출하면 fleet-02 이후는 `peerOccupiedInput=16`, `providerHeadroom=0`, `effectiveSlots=0`이 되고 `SOL_62_TAKEOVER_P0`가 붙는다. N=3 예시는 `simulation_n3.json:123-155`, N=4는 `simulation_n4.json:146-200`, N=5는 `simulation_n5.json:171-249`에 있다.
2. **stale simultaneous snapshot race**: 모든 fleet가 제출 반영 전 스냅샷으로 동시에 계산하면 peer accounting인데도 N=3/4/5에서 48/64/80개가 제출되어 각각 3/4/5배 초과한다 (`simulation_n3.json:233-242`; `simulation_n4.json:302-306`; `simulation_n5.json:376-380`; `summary.json:151-185`).
3. **원인 가시성 부족**: starvation row의 reason은 `peer_pool_occupied`가 아니라 `canonical_ramp`로 남는다. 이는 cap 문서의 reason을 우선 사용하기 때문이다 (`scripts/devin_fleet_supervisor_helper.py:955-958`; `simulation_n4.json:148-156`). 운영 로그만으로 peer starvation과 provider ramp을 구분하기 어렵다.

## fair-share 결합 참조

- deterministic max-min fair-share ceiling을 결합한 참조 실행은 N=3에서 6/5/5, N=4에서 4/4/4/4, N=5에서 4/4/4/3/3으로 총 16을 유지하면서 starvation 0이었다 (`simulation_n3.json:245-326`; `summary.json:59-68`, `summary.json:94-103`, `summary.json:129-138`).
- 현재 live tree에는 progressive filling fair-share allocation 함수와 fleet fair-share hook이 이미 존재한다 (`scripts/devin_fleet_supervisor_helper.py:1043-1057`, `scripts/devin_fleet_supervisor_helper.py:1109-1151`; `scripts/devin_fleet_progress.py:1776-1801`). 그러나 이 보고는 그 live hook의 실제 fleet 행동을 검증하지 않았다.

## 판정과 권고

- 판정: **B1 validated**. `peer_occupied=0`는 cap 16에 대한 N배 oversubscription을 직접 만든다.
- 권고: **combine**. peer accounting은 유지하되 raw subtraction 단독으로 배포하지 말고 deterministic fair-share ceiling, fresh peer snapshot/lease discipline, starvation observability를 함께 적용한다.
- 후속 필요 evidence: live `.fleet-progress.json`들에서 active+submitted 집계가 fresh하게 반영되는지, fair-share ceiling이 starvation 없이 cap 16을 유지하는지, SOL fallback 실증가가 없는지 확인한다.
