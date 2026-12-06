# d12 Agent Eye snapshot_bus / agent_obs_cli concurrency (2026-12-06)

## 결론 (3줄)

`ttlMs=5000` 캐시와 double-checked singleflight는 정상적인 빌드(약 1.4-1.8초)에서 5개 동시 폴링을 1회 수집+4회 캐시 재사용으로 합류시켰다.
그러나 프로세스 테이블 수집 꼬리가 10-12.7초까지 관측돼 `LOCK_WAIT_SEC=12`를 넘으면 TTL 만료 순간의 follower들이 stale/degraded 또는 `snapshot_unavailable`로 떨어질 수 있다.
권고는 **patch**: TTL/단일비행 설계는 유지하되 프로세스 수집 비용, `force_refresh` 경로, lock-timeout/fail-soft 정책을 함께 수정한다.

## 범위와 방법

- 제품/스크립트 소스 수정, Gradle, 서버 재기동, live provider 호출, 비밀파일 열람은 하지 않았다.
- 캠페인 고정 사실만 재사용했다. 특히 queue wait p50/p90/max 335/10279/31161초, live admission 관찰은 `docs/ops/agy5-parallel-20261206/CAMPAIGN.md:18-23`이다.
- 쓰기 경계를 지키기 위해 실측 CLI는 기본 `var/agent-eye`가 아니라 허용된 `var/agy5-parallel-poc/d12-agent-eye-concurrency/stores/*`를 `--store-dir`로 사용했다.
- 기계판 요약은 `var/agy5-parallel-poc/d12-agent-eye-concurrency/summary.json`, 원시 측정은 `var/agy5-parallel-poc/d12-agent-eye-concurrency/measurement_raw.json`, 반복 component breakdown은 `var/agy5-parallel-poc/d12-agent-eye-concurrency/breakdown_repeat.json`이다.

## 실행 증거(명령과 exit)

| 명령 | exit | 핵심 결과 |
| --- | ---: | --- |
| `python -B var/agy5-parallel-poc/d12-agent-eye-concurrency/measure_d12.py` | 0 | forced seq/normal seq/normal parallel/forced parallel 각 5회 완료, `measurement_raw.json` 생성 |
| `python -B var/agy5-parallel-poc/d12-agent-eye-concurrency/measure_breakdown_repeat.py` | 0 | component별 3회 반복 측정, `breakdown_repeat.json` 생성 |
| `python -B -c "... collect_raw_process_table ..."` 3회 | 0 | raw process scan 9945.83/11076.75/11428.51ms, 각 506 procs |
| `python -B -c "... cProfile ... collect_raw_process_table ..."` | 0 | 총 11.601s 중 `psutil_windows.ppid_map` 506회 7.560s, `proc_exe` 1.805s, `proc_info` 1.713s |
| `python -B scripts/agent_obs_cli.py summary --store-dir var/agy5-parallel-poc/d12-agent-eye-concurrency/stores/manual-check-20261206-093321 --compact --refresh` | 0 | wall 12919ms, snapshot internal `elapsedMs=12708.97`, 508 procs |
| `python -B -c "... json.loads(summary.json) ..."` | 0 | `summary.json` valid JSON, contention point 6개 |

## snapshot latency 측정

| 배치 | 의미 | p50 wall ms | max wall ms | 수집 횟수/캐시 | exit |
| --- | --- | ---: | ---: | --- | --- |
| forced sequential 5 | lock 경쟁 없는 실제 빌드 5회 | 1584.96 | 1621.24 | history 5, cacheHit 0 | 모두 0 |
| normal sequential 5 | TTL 안 일반 순차 폴링 | 143.69 | 1644.50 | history 1, cacheHit 4 | 모두 0 |
| normal parallel 5 | 비어 있거나 stale한 store에 동시 진입 | 1815.83 | 1845.96 | history 1, cacheHit 4 | 모두 0 |
| forced parallel 5 | `--refresh` worst-case control | 4746.52 | 7528.72 | history 5, cacheHit 0 | 모두 0 |

근거: forced sequential 요약과 내부 빌드 시간은 `measurement_raw.json:141-158`, `:196-205`; normal sequential은 `:298-315`; normal parallel은 `:419-436`; forced parallel은 `:540-552`, `:595-604`다.

해석: 일반 동시 폴링은 leader 1회 수집 후 follower가 같은 `snapshotSeq=1`을 받았다(`measurement_raw.json:333-417`). 반면 `--refresh`는 seq 1-5가 모두 생성돼 단일비행이 아니라 직렬 convoy가 됐다(`measurement_raw.json:455-538`).

## 코드 앵커별 contention 분석

### C1. 프로세스 테이블 수집이 지배 비용이다

- `build_live_snapshot`은 가장 먼저 raw process table을 수집한다(`scripts/orch/eye/snapshot_bus.py:223-230`).
- psutil 경로는 모든 프로세스를 돌면서 name/ppid/create_time/memory_info를 조회하고(`scripts/orch/eye/tree_collapser.py:118-128`), 대상 프로세스에는 cmdline/cwd/exe/io를 추가 조회한다(`scripts/orch/eye/tree_collapser.py:136-163`). 이후 CPU sample을 다시 읽는다(`scripts/orch/eye/tree_collapser.py:207-216`).
- 첫 breakdown에서는 전체 11875.57ms 중 `collect_raw_process_table`이 10531.86ms였다(`measurement_raw.json:9-16`). 반복 breakdown에서도 같은 함수가 10183.83/1928.54/1721.08ms였다(`breakdown_repeat.json:16`, `:40`, `:64`).
- cProfile 명령(exit 0)은 506개 프로세스에서 ppid lookup마다 `ppid_map`이 다시 비용을 만드는 형태를 보였다. 즉 프로세스 수가 많을수록 전체 스캔 비용이 급증한다.
- 빠른 배치의 내부 빌드 p50/max는 1408.84/1440.0ms였지만(`measurement_raw.json:196-205`), 이후 스팟 강제 refresh는 12708.97ms였다. 따라서 “보통 1.4초”가 아니라 “1.4-12.7초의 큰 꼬리”로 봐야 한다.

### C2. TTL 캐시와 singleflight 자체는 정상 경로에서 효과가 있다

- TTL 기본값은 5000ms다(`scripts/orch/eye/snapshot_bus.py:30`, `scripts/agent_obs_cli.py:38`).
- fresh하면 lock 없이 fast reader가 된다(`scripts/orch/eye/snapshot_bus.py:322-327`). stale/missing이면 lock 안에서 다시 읽고 follower는 fresh prior를 재사용한다(`scripts/orch/eye/snapshot_bus.py:328-334`).
- leader만 빌드하고 `snapshot.json`과 history를 atomic write한다(`scripts/orch/eye/snapshot_bus.py:335-344`; atomic write 자체는 `scripts/orch/eye/snapshot_bus.py:105-127`).
- 실측 normal parallel은 5개 중 4개가 cache hit이었고 stale/degraded 0건이었다(`measurement_raw.json:419-436`).

### C3. lock timeout과 stale/degraded fail-soft가 핵심 위험이다

- `LOCK_WAIT_SEC=12.0`이고 Windows에서는 `msvcrt.locking(...LK_NBLCK...)`을 15ms 간격으로 재시도하다 timeout 시 `agent_eye_lock_timeout`을 던진다(`scripts/orch/eye/snapshot_bus.py:30-32`, `:49-84`).
- 예외가 나면 기존 snapshot이 있을 때 `stale=true`, `degraded=true`, `singleflightRole=fail_soft_stale`로 돌아가고(`scripts/orch/eye/snapshot_bus.py:345-356`), 없으면 `ok=false`, `reason=snapshot_unavailable`이다(`scripts/orch/eye/snapshot_bus.py:357-367`).
- server-guard는 stale/degraded 또는 port observation unavailable이면 재기동 판단을 `DEFER_OBSERVATION_UNAVAILABLE`로 미룬다(`scripts/orch/eye/snapshot_bus.py:484-496`). 안전하지만 5세션+supervisor가 동시에 만료 TTL을 치면 admission/운영 판단이 순간적으로 늙은 값 또는 unavailable로 내려간다.
- 관측된 11.88-12.71초 빌드 꼬리는 12초 lock horizon과 사실상 같은 크기라서, 현재 구조는 tail에서 follower 재사용보다 timeout fail-soft가 먼저 나올 수 있다.

### C4. `force_refresh`는 follower 재사용을 끊는다

- lock 안 recheck가 `not force_refresh`일 때만 prior를 재사용한다(`scripts/orch/eye/snapshot_bus.py:331-334`). 따라서 force 동시 호출은 각자 수집한다.
- CLI는 `--refresh`를 그대로 넘긴다(`scripts/agent_obs_cli.py:39`, `:58-70`).
- MCP는 `check_live`를 `force_refresh`로 넘기고(`scripts/agy_fleet_mcp.py:190-196`), `agy_fleet_pulse`는 `compact=false`면 `check_live=True`가 된다(`scripts/agy_fleet_mcp.py:490-501`). 즉 “크게 보기”가 의도하지 않은 live refresh 폭풍이 될 수 있다.
- 실측 forced parallel은 history 5개, cacheHit 0개, p50/max 4746.52/7528.72ms였다(`measurement_raw.json:540-552`). 10개 폴링 주체가 같은 방식이면 직렬 대기가 12초를 넘기 쉽다.

### C5. 프로세스 스캔 다음은 중복 coordinator read와 port/state 파일 IO다

- coordinator 상태는 port 분류 전에 한 번(`scripts/orch/eye/snapshot_bus.py:229-230`) 읽고, workspace linking 안에서 다시 읽는다(`scripts/orch/eye/state_classifier.py:321-324`; 실제 read는 `scripts/orch/eye/state_classifier.py:148-162`). 반복 breakdown에서는 각각 약 0.44-0.49초였다(`breakdown_repeat.json:20-21`, `:44-45`, `:68-69`).
- port lease는 lease 디렉터리 전체 JSON을 읽고(`scripts/orch/eye/port_server_guard.py:111-155`), runtime manifest는 rag-launcher/g2/private-preview를 읽는다(`scripts/orch/eye/port_server_guard.py:202-279`). TCP는 전체 `psutil.net_connections(kind="tcp")`를 읽은 뒤 monitored port만 남긴다(`scripts/orch/eye/port_server_guard.py:294-312`).
- fleet manifest는 최근 6개로 제한하지만(`scripts/orch/eye/state_classifier.py:209-214`) 각 manifest의 모든 job을 순회한다(`scripts/orch/eye/state_classifier.py:221-261`). SOL session은 최근 8개 디렉터리만 보나 `events.jsonl` 전체를 읽은 뒤 첫 60줄을 자른다(`scripts/orch/eye/state_classifier.py:272-282`).
- 이번 측정에서는 fleet tasks 7-9ms, SOL scan 83-98ms, port lease+manifest 약 210-230ms로 process scan보다 작았지만(`breakdown_repeat.json:9-21`, `:33-45`, `:57-69`), process scan을 고치면 다음 병목이 된다.

### C6. admission/hysteresis 자체는 병목이 아니다

- provider capacity는 dispatcher cooldown/config 파일을 읽고 cap을 계산한다(`scripts/devin_fleet_supervisor_helper.py:576-614`). admission은 이 값과 host metrics를 hysteresis에 넣는다(`scripts/orch/eye/snapshot_bus.py:241-264`, `scripts/orch/eye/hysteresis_governor.py:154-169`).
- `_read_provider_capacity` 약 1ms, `evaluate_hysteresis_admission` 약 1-2ms, SOL model catalog 약 3ms였다(`breakdown_repeat.json:16-21`, `:40-45`, `:64-69`).

## 5 sessions + supervisors 동시 폴링 시나리오 판단

1. TTL 안: 각 폴러는 process scan 없이 JSON cache만 읽는다. normal sequential의 cache-hit p50 143.69ms가 이 경로다.
2. TTL 만료 직후 정상 꼬리: leader 1개만 약 1.4-1.8초 수집, 나머지는 lock 안 recheck 후 재사용한다. normal parallel 실측이 이 경로다.
3. TTL 만료 직후 느린 꼬리: leader가 12초 안팎이면 follower는 lock timeout에 먼저 도달할 수 있다. 기존 snapshot이 있으면 stale/degraded, 없으면 `snapshot_unavailable`이다.
4. noncompact/check-live 남용: `force_refresh`가 붙으면 follower reuse가 꺼져 N개가 N번 직렬 수집한다. 5 sessions+supervisors(최대 10 poller)에서는 forced p50 4.75초 관측의 약 2배 이상으로 lock horizon을 넘기 쉽다.

## 권고: **patch**

1. **patch — process-table collector 최우선**: `proc.ppid()`를 프로세스마다 부르는 현재 psutil 경로의 반복 `ppid_map` 비용을 제거한다. 한 스캔당 1회 process/ppid map을 만들어 재사용하거나, 이미 있는 `win32_ctypes` collector(`scripts/orch/eye/win32_native_collect.py:118-149`, `:156-170`)와 의미가 맞는 범위에서 통합한다. 수정 후 이 문서의 5+5 harness를 다시 실행해 p50/max와 unobserved count를 비교해야 한다.
2. **patch — refresh routing**: `agy_fleet_pulse`의 `compact=false`가 자동으로 `check_live=True`가 되지 않게 분리한다(`scripts/agy_fleet_mcp.py:490-501`). 운영자가 명시적으로 live refresh를 요청한 경우만 force한다.
3. **patch — lock/fail-soft 정책**: 12초 고정 대기 대신 build p99를 반영한 wait 또는 “lock contended 시 마지막 snapshot 즉시 반환 + leader 완료 후 다음 read가 fresh” 방식이 필요하다. 최소한 timeout 발생 시 `singleflightRole`/`collectorError`가 summary meta에도 드러나게 해 운영자가 cache hit과 정상 fresh를 구분할 수 있어야 한다.
4. **patch — secondary IO**: process scan 수정 후 coordinator read를 한 번으로 합치고, SOL `events.jsonl`은 전체 `read_text`가 아니라 bounded binary/line read로 바꾼다.
5. **keep — TTL과 singleflight**: `ttlMs=5000`과 double-checked singleflight는 제거 대상이 아니다. 정상 꼬리에서는 실제로 5개 폴러를 1회 수집으로 합류시켰다. retire/merge가 아니라 collector tail과 refresh misuse를 patch하는 것이 맞다.

## NOT_RUN

- 제품/스크립트 소스 패치: analysis/report-only brief라 실행하지 않음.
- Gradle/test suite/server restart/live provider call: brief에서 금지.
- 기본 `var/agent-eye` store 직접 쓰기: strict write boundary 때문에 허용된 store로 대체 측정.
