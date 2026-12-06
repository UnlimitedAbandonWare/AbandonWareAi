# d13 central_exec_coordinator claim/state-lock contention (2026-12-06)

## 결론 (3줄)

스냅샷 기준 claim 21개 중 evidence-active 11개, terminal-run으로 reclaim 가능한 hard-stale 2개, 증거 부족 HOLD_AMBIGUOUS 8개였다. TTL-expired 14개는 mutation-path reaper에 전부 남았고 pid=null 18개, verifyQueue는 22개(total)/1개(pending)였다.
5 sessions x 20 workers 실측에서는 파일 수준 lost update가 0이었지만 100개 중 88개가 `state-lock-busy`(exit 3)로 실패했다. 반면 generation CAS 부재로 `run-old -> run-new -> run-old` 되감기와 unfenced release가 재현됐다.
권고는 **patch**: fleet lookup 공유와 lock 구간 축소, mandatory generation/acquiredAt CAS, terminal-run evidence 일관 적용, read-only status lock-free화, fsync/queue aging이 필요하다.

## 범위와 방법

- 제품/스크립트 소스 수정, Gradle, 서버 재기동, live provider 호출, 비밀파일 열람은 하지 않았다.
- live `var/central-coord/state.json`은 mutate하지 않고 JSON parse가 완료된 1회 snapshot만 허용 디렉터리에 복사했다: `var/agy5-parallel-poc/d13-coordinator-claim-contention/snapshot_state.json` sha256 `767b02f0d0ca38f6b469aa60a6e6c0683cc31724c64010b1629b60e1e51574f2`, `updatedAt=2026-12-06T00:49:09.594800+00:00`(`snapshot_state.json:814`).
- 캠페인 고정 사실(7일 queue wait p90 10279초, global cap 등)은 재계산하지 않고 `docs/ops/agy5-parallel-20261206/CAMPAIGN.md:16-23`만 재사용했다.
- 기계판 요약은 `var/agy5-parallel-poc/d13-coordinator-claim-contention/summary.json`, claim 통계는 같은 디렉터리의 `claim_health_stats.json`이다.

## 실행 증거(명령과 exit)

| 명령 | exit | 핵심 결과 |
| --- | ---: | --- |
| inline Python: live state parse 후 `snapshot_state.json` 작성 | 0 | claims 21, verifyQueue 22, sha256 확정 |
| inline Python: `reap-stale --verify-runs --dry-run` subprocess | 0 | `inspect_dry_run_stdout.json` 저장, explicit inspection 완료 |
| `python -B var/agy5-parallel-poc/d13-coordinator-claim-contention/contention_probe.py` | 0 | sequential 5회 + concurrent 5x20=100process, `contention_probe_results.json` 생성 |
| inline Python component measurement | 0 | `component_measurement.json` 생성, direct `cmd_claim_edit` 748.09ms |
| inline Python logical CAS probe | 0 | `logical_cas_probe.json` 생성, runId 되감기/무펜스 release 재현 |
| inline Python read-only status 3회 | 0 | `status_readonly_measurement.json` 생성, p50 693.65ms |
| inline Python reaper divergence 비교 | 0 | `reaper_divergence.json` 생성, explicit 2 reap vs mutation-path 0 reap |
| inline Python summary generation | 0 | `summary.json` valid JSON 작성, sha256 `9382b54b0ec7d105ebef47f495d5a5842a7ba79232a6f1b06872f38b579e728b` |

## claim health 통계

평가 시점은 `2026-12-06T00:59:59.836116+00:00`, mutation-path reaper 확인은 `2026-12-06T01:00:14.031339+00:00`다(`claim_health_stats.json:3-4`).

| 항목 | 수치 | 근거 |
| --- | ---: | --- |
| total claims | 21 | `claim_health_stats.json:15` |
| active evidence | 11 | `claim_health_stats.json:16`, disposition `live` |
| hard-stale/reclaimable | 2 | `claim_health_stats.json:17`, 둘 다 `terminal_run`(`:37-40`) |
| HOLD_AMBIGUOUS | 8 | `claim_health_stats.json:18`, 모두 `remote_run_unconfirmed`(`:37-40`) |
| TTL-expired | 14 | `claim_health_stats.json:19` |
| expired-but-held | 14 | `claim_health_stats.json:21`, mutation-path reaper는 21개 전부 유지(`:27`) |
| pid=null | 18 | `claim_health_stats.json:24` |
| pid present/dead | 3/3 | `claim_health_stats.json:25-26`, probe state `dead` 3개(`:42-44`) |
| verifyQueue total/pending | 22/1 | `claim_health_stats.json:28-29`, states verified 20/superseded 1/pending 1(`:46-49`) |

주의: hard-stale 2개는 terminal evidence가 있어 explicit inspection에서는 reclaimable이지만 unexpired TTL이 남아 mutation-path `_owner_live`에서는 계속 살아 있는 것으로 판정됐다. 따라서 “evidence상 stale”와 “실제 mutation lock에서 reclaim되는가”를 분리해서 봐야 한다.

대표적으로 pid 44396이 죽었는데도 첫 claim은 run evidence가 확인되지 않아 `HOLD_AMBIGUOUS`로 유지됐다(`claim_health_stats.json:65-76`). 이는 테스트가 의도한 안전 보수성(`scripts/test_central_coord_liveness.py:82-100`)이지만, 운영상 장기 fence로 보인다.

## 코드 앵커별 lock/atomicity 분석

### C1. 단일 byte-range lock과 8초 timeout

- `LOCK_TIMEOUT_SEC=8`이다(`scripts/central_exec_coordinator.py:39`).
- mutation은 `state.lock`의 byte 1을 `msvcrt.locking(...LK_NBLCK...)`으로 20ms 간격 재시도하고 deadline을 넘으면 `state-lock-busy`, exit 3을 반환한다(`scripts/central_exec_coordinator.py:245-285`, 특히 `:266-276`).
- `claim-edit`는 이 lock 안에서 load -> `reap_stale` -> conflict 검사 -> claim update -> save까지 수행한다(`scripts/central_exec_coordinator.py:438-489`).

### C2. lock 안 비용이 큰 직접 원인: per-claim fleet lookup 재생성

- `_claim_run_state`는 lookup을 받지 않으면 호출마다 `fleet_run_lookup()`를 새로 만든다(`scripts/central_exec_coordinator.py:210-213`).
- `fleet_run_lookup`는 모든 `*.fleet-progress.json`을 읽어 row를 모은 뒤 run receipt를 찾는다(`scripts/central_exec_coordinator.py:899-909`, `:926-980`).
- 실측 1회 lookup 생성은 26.55ms였지만 mutation-path reap 한 번이 lookup을 21회 만들어 597.74ms가 됐고 direct `cmd_claim_edit`는 748.09ms였다(`component_measurement.json:3-6`). 대상 fleet manifest는 92개/1,934,391 bytes였다(`component_measurement.json:10-11`).
- 반대로 explicit inspection은 shared lookup을 한 번 만들어 넘기므로(`scripts/central_exec_coordinator.py:1036-1064`) divergence 실측에서는 69.14ms였고, mutation-path reap은 583.25ms였다(`reaper_divergence.json:4-7`, `:19-22`).

### C3. 파일 수준 atomicity는 강하지만 crash durability는 약하다

- `Store.save`는 pid별 `state.json.tmp.<pid>`에 전체 JSON을 쓰고 `os.replace`로 교체한다(`scripts/central_exec_coordinator.py:313-319`). 따라서 정상 동시 reader는 보통 old 또는 new complete JSON 중 하나를 본다.
- 100process probe에서도 성공한 12개 claim이 모두 persisted됐고 missing success/lost update는 0, leftover tmp도 0이었다(`contention_probe_results.json:91-99`).
- 그러나 save에는 fsync가 없고, 기존 durability test는 “write_text then os.replace without flush/fsync”를 xfail로 적어 둔다(`scripts/test_central_coord_store_durability.py:209-235`). backup recovery도 xfail이다(`scripts/test_central_coord_store_durability.py:197-206`).
- snapshot에 `recoveredFromPostBootNul: true`가 남아 있다(`snapshot_state.json:813-815`). 이것만으로 원인을 단정할 수는 없지만, atomic replace와 crash durability를 분리해서 봐야 한다는 운영 증거다.

### C4. 파일 lost update는 없었지만 logical lost update/ABA는 재현됐다

- `claim-edit` parser에는 `--claim-gen`이 없고 ttl/run-id/task-id/symbols/domains/base/goal만 있다(`scripts/central_exec_coordinator.py:1166-1172`). 함수도 expected generation을 읽지 않고 generation을 `prev_gen + 1`로 올리며 runId/metadata/path를 갱신한다(`scripts/central_exec_coordinator.py:477-489`).
- run/task active conflict 검사는 `claim.get("pid")`가 있을 때만 적용된다(`scripts/central_exec_coordinator.py:460-473`). 그런데 live snapshot은 pid=null이 18/21이다(`claim_health_stats.json:24`).
- bind/release의 generation/acquiredAt 검사는 optional이다(`scripts/central_exec_coordinator.py:500-523`, `:587-640`). 특히 release는 인자가 없으면 generation mismatch 검사 자체를 하지 않는다(`scripts/central_exec_coordinator.py:600-625`).
- isolated probe에서는 generation 1 `run-old`, generation 2 `run-new` 뒤 late `run-old`가 generation 3으로 다시 기록됐고, 마지막 unfenced release가 전체 scope를 해제했다(`logical_cas_probe.json:14-45`).
- `resolve-verify`도 pending ticket을 현재 claim generation과 대조하지 않고 verdict만 바꾼다(`scripts/central_exec_coordinator.py:791-809`). 이 방향의 generation-CAS contract test는 protected in-tree module에서 xfail로 표시돼 있다(`scripts/test_central_coord_generation_cas.py:35-39`, `:185-214`).

### C5. stale reaper semantics가 두 경로에서 다르다

- mutation-path `_owner_live`는 runId가 있고 run state가 terminal이 아니면 무조건 live로 본다(`scripts/central_exec_coordinator.py:217-219`). unknown/None도 terminal이 아니므로 live다. 이후 TTL이 future면 true이고, expired라도 pid binding이 dead/reused로 증명되지 않으면 true다(`scripts/central_exec_coordinator.py:227-233`).
- explicit `inspect_claim_liveness`는 live pid/active run만 live로 보고, terminal run은 reclaimable, unknown remote run은 HOLD_AMBIGUOUS로 분리한다(`scripts/central_exec_coordinator.py:1005-1023`).
- 같은 snapshot에서 explicit inspection은 terminal 2개를 reclaim 가능으로 봤지만 mutation-path `reap_stale`은 0개를 회수하고 21개를 남겼다(`reaper_divergence.json:4-22`).
- 이 divergence가 claim 수를 늘리고, 늘어난 claim 수가 다시 per-claim fleet lookup 비용을 늘려 lock timeout을 악화한다.

### C6. read-only status와 verifyQueue도 lock 비용에 들어온다

- `status --read-only`도 같은 exclusive byte lock을 잡고, read-only인데도 `reap_stale(doc)`를 실행한다(`scripts/central_exec_coordinator.py:1082-1094`, mutex 구현 `:245-285`).
- isolated copy에서 read-only status 3회의 p50/max는 693.65/717.8ms였다(`status_readonly_measurement.json:24-36`). 5개 세션의 monitor가 status를 폴링하면 writer와 같은 convoy에 합류한다.
- verifyQueue는 현재 22개로 작지만, append는 매번 있고(`scripts/central_exec_coordinator.py:720-721`) resolve 시 resolved history만 최근 50개로 자르고 pending는 전부 유지한다(`scripts/central_exec_coordinator.py:806-809`).
- 현재 pending 1개는 2026-12-02 ticket이다(`snapshot_state.json:799-811`). 전체 document를 매번 rewrite하므로 queue growth는 lock hold time을 직접 늘린다(`scripts/central_exec_coordinator.py:313-319`).

## 5 sessions x 20 workers 동시 claim 실측

| 항목 | 값 | 근거 |
| --- | ---: | --- |
| sequential claim-edit p50/max | 780.28/793.25ms | `contention_probe_results.json:62-69` |
| 계획/실제 spawned | 100/100 | `contention_probe_results.json:75-77` |
| exit 0 / exit 3 | 12 / 88 | `contention_probe_results.json:80-83` |
| `state-lock-busy` | 88 | `contention_probe_results.json:88-91` |
| successful/persisted probe claims | 12/12 | `contention_probe_results.json:92-93` |
| file-level lostUpdateCount | 0 | `contention_probe_results.json:94-96` |
| process elapsed p50/p90/max | 8254.56/8383.61/8834.45ms | `contention_probe_results.json:100-103` |
| total wall | 9898.86ms | `contention_probe_results.json:78-79` |

해석: cooperating process의 byte-range lock과 `os.replace`는 파일 상태를 섞지 않았다. 그러나 직렬화된 mutation 한 건이 대략 0.7-0.8초라서 8초 timeout 안에는 약 10-12건만 통과한다. 100개 동시 writer에서는 나머지가 exit 3으로 떨어지며, 재시도를 붙이면 같은 convoy가 반복된다.

## 위험 목록(앵커 포함)

| ID | 심각도 | 위험 | 핵심 앵커 |
| --- | --- | --- | --- |
| R1 | HIGH | lock-timeout convoy: per-claim fleet scan을 lock 안에서 반복, 88% writer timeout | `scripts/central_exec_coordinator.py:39`, `scripts/central_exec_coordinator.py:266-276`, `scripts/central_exec_coordinator.py:438-441`; `var/agy5-parallel-poc/d13-coordinator-claim-contention/contention_probe_results.json:80-103` |
| R2 | HIGH | logical lost update/ABA: generation CAS 없음, pid=null conflict fence 약함, unfenced release | `scripts/central_exec_coordinator.py:460-489`, `scripts/central_exec_coordinator.py:587-640`, `scripts/central_exec_coordinator.py:1166-1172`; `var/agy5-parallel-poc/d13-coordinator-claim-contention/logical_cas_probe.json:14-45` |
| R3 | HIGH | stale retention/reaper divergence: terminal과 expired claim이 mutation lock에서 남음 | `scripts/central_exec_coordinator.py:217-233`, `scripts/central_exec_coordinator.py:985-1023`; `var/agy5-parallel-poc/d13-coordinator-claim-contention/reaper_divergence.json:4-22` |
| R4 | MEDIUM | read-only status도 exclusive lock + reap 비용 | `scripts/central_exec_coordinator.py:245-285`, `scripts/central_exec_coordinator.py:1082-1094`; `var/agy5-parallel-poc/d13-coordinator-claim-contention/status_readonly_measurement.json:24-36` |
| R5 | MEDIUM | atomic replace는 reader atomicity를 주지만 fsync/backup recovery 부재 | `scripts/central_exec_coordinator.py:313-319`; `scripts/test_central_coord_store_durability.py:197-235` |
| R6 | MEDIUM | pending verifyQueue 비 aging + full-document rewrite가 lock 시간 증폭 | `scripts/central_exec_coordinator.py:720-721`, `scripts/central_exec_coordinator.py:806-809`; `var/agy5-parallel-poc/d13-coordinator-claim-contention/snapshot_state.json:799-815` |

## 권고: **patch**

1. **patch — lock 안 fleet scan 제거/공유**: `reap_stale`가 claim마다 `fleet_run_lookup()`을 만들지 않게 하고, 명시적 inspection처럼 한 lookup을 공유한다(`scripts/central_exec_coordinator.py:210-213`, `:1036-1064`). 가능하면 evidence snapshot은 lock 밖에서 읽고 lock 안에서는 검증/쓰기만 한다.
2. **patch — generation CAS mandatory**: claim heartbeat/rebind/release/bind/verify resolve에 generation+acquiredAt(+runId/taskId)를 필수화한다. 특히 pid=null remote preclaim에서는 pid 조건 대신 run/worker evidence를 사용해야 한다(`scripts/central_exec_coordinator.py:460-489`, `:587-640`). 현재 xfail contract(`scripts/test_central_coord_generation_cas.py:121-167`, `:185-214`)를 제품 코드로 옮긴다.
3. **patch — terminal evidence 일관화**: terminal-run receipt가 있으면 TTL이 남아 있어도 mutation-path reaper가 회수하게 하되, unknown/NEEDS_CONFIRM은 현재처럼 HOLD_AMBIGUOUS로 보호한다(`scripts/central_exec_coordinator.py:217-233`, `:1005-1023`). ambiguous claim에는 age/lastEvidence 색인을 붙여 운영자가 reconciliation할 수 있게 한다.
4. **patch — read-only status lock-free**: atomic replace를 이용해 state snapshot을 lock 없이 읽고, reap이 필요한 status는 명시적 mutation으로 분리한다(`scripts/central_exec_coordinator.py:1082-1094`).
5. **patch — durability**: temp 파일 fsync 후 replace, directory sync/backup recovery를 추가한다. 기존 xfail(`scripts/test_central_coord_store_durability.py:197-235`)을 green contract로 승격한다.
6. **patch — verifyQueue aging/bounding**: pending는 별도 cap/age/reconcile 대상으로 관리하고, resolved history 50개 제한과 분리한다(`scripts/central_exec_coordinator.py:806-809`). queue length가 lock hold time에 미치는 영향을 summary에 노출한다.
7. **keep — byte-range mutex + atomic replace 방향**: 파일 수준 serialization은 실측에서 lost update 0이었다. retire/merge 대상이 아니라 lock 안에서 하는 일과 logical CAS를 고치는 것이 맞다.

## NOT_RUN

- 제품/스크립트 소스 패치: analysis/report-only brief라 실행하지 않음.
- Gradle/test suite/server restart/live provider call: brief에서 금지.
- live `var/central-coord/state.json` 쓰기/회수: read-only 요구라 isolated copy만 mutate.
- true power-loss 재현: 기존 durability test도 in-process 재현 불가로 skip 명시(`scripts/test_central_coord_store_durability.py:238-240`).
