# d03 — SOL 6.2 세션 수명주기와 takeover stampede 분석

## 결론 (3줄)
최근 7일 `meta.json` 961건 기준 SOL 세션은 p50 258.01s / p90 600.07s이고, 비정상 종료의 거의 전부는 timeout이다(227/961=23.62%; nonzero-exit 228건 중 timeout 아님 1건).
5개 세션이 동시에 SOL takeover를 유발하면 fallback 자체는 공유 풀 하드캡으로 최대 worker 4 + verifier 1까지로 막히지만, fleet별 admission이 예약이 아니라서 1개 이상은 `CLAIM_WAIT`/다음 tick으로 밀린다.
권고: **patch** — 중앙 원자적 reservation/우선순위 큐로 cross-fleet 선점 경쟁을 없애고, timeout 사유·`timeoutSec`을 meta에 남겨 고장/의도적 종료를 구분해야 한다.

## 범위와 방법

- 분석 입력은 `data/agent-handoff/agy-codex/*/meta.json`만 사용했다. 992건 중 trailing 7일 961건, 31건은 창 밖, JSON 파손 0건이다: `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/summary.json:10-16`.
- 측정 명령: `python -B var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/measure_sol_meta.py` -> exit 0. 산출물: `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/summary.json`.
- 캠페인 기반 사실은 재계산하지 않고 재사용했다. 7일 fleet baseline은 87 fleets / 1393 jobs이고 PASS 462, READY-never-started 340, FAIL 67, NO_RESULT 72다: `docs/ops/agy5-parallel-20261206/CAMPAIGN.md:12-23`, `var/agy5-parallel-poc/baseline/baseline_7d.json:136-146`.
- takeover 압력의 배경인 queue inflation은 이미 commander가 코드 앵커로 확인했다: `peerOccupied=0` 왜곡과 fleet당 최대 16 submit 가능성, p90 wait 2.9h: `docs/ops/agy5-parallel-20261206/CAMPAIGN.md:25-32`.
- 제품/스크립트 소스 수정, Gradle, 서버 재시작, live provider 호출은 하지 않았다.

## 1. SOL 세션 생명주기: exec / exec-resume

### 코드상 수명주기

- 새 `exec`는 `codex exec -C <repo> --json -c model_reasoning_effort=...` 형태로 만들고, `session_id`가 있으면 `exec resume`로 전환한다. resume는 `-C` 대신 세션 ID를 뒤에 붙이고 프롬프트는 stdin `-`로 읽는다: `scripts/agy_codex_sol.py:241-274`.
- `execute_codex_sol`의 docstring대로 resume에서 model을 생략하면 native thread를 상속한다. 실제로 `automatic = model is None and not session_id`라서 resume+모델 생략은 새 default model resolve를 하지 않는다: `scripts/agy_codex_sol.py:753-760`.
- 프로세스 stdout은 `events.jsonl`로 스트리밍하고, timeout 시 owned child PID만 terminate/kill한다. machine-wide `taskkill /T`가 아니다: `scripts/agy_codex_sol.py:572-625`, `scripts/agy_codex_sol.py:554-569`.
- 완료/timeout 후 `meta.json`에 model, observedModel, requestedEffort/resolved effort, role, threadId, exitCode, timedOut, durationSec를 기록한다: `scripts/agy_codex_sol.py:924-949`.
- role 기본 sandbox는 verifier만 read-only이고, effort는 architect/verifier가 auto일 때 dynamic allocator 또는 verifier=high/기타=medium fallback을 쓴다: `scripts/agy_codex_sol.py:92-117`.

### 7일 측정값

| 항목 | 측정 | 근거 |
| --- | ---: | --- |
| 전체 세션 | 961 | `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/summary.json:18-27` |
| action family | exec 330, exec-resume exact 203, sol62-fallback 201, verify-fallback 175, custom resume 11, other 41 | `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/summary.json:20-27` |
| role | sol-architect 414, sol-verifier 405, general 142 | `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/summary.json:81-85` |
| resolved effort | high 410, ultra 239, medium 179, low 95, xhigh 37, max 1 | `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/summary.json:1279-1287` |
| 전체 durationSec | p50 258.01s, p90 600.07s, mean 307.0s, max 2783.75s | `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/summary.json:124-132` |
| exec duration/timeout | p50 360.44s / p90 652.57s, timeout 158/330=47.88% | `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/summary.json:134-149` |
| exec-resume duration/timeout | p50 109.72s / p90 413.99s, timeout 28/203=13.79%, nonzero 14.29% | `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/summary.json:151-167` |
| 전체 exit/timeout | exitCode 0은 733, 1은 228; timeout 227(23.62%), timeout 아닌 nonzero 1 | `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/summary.json:1264-1277` |

스레드 관점에서는 961개 세션 artifact가 743개 distinct threadId로 묶였고, continuation artifact 218건, multi-session thread 121개, 최대 16회 연속 resume chain이 있었다: `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/summary.json:1297-1317`.
같은 구간 thread total duration은 p50 309.23s / p90 701.02s / max 5447.95s다: `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/summary.json:1308-1315`.

관측 caveat: exact `exec-resume` 203건 중 175건(86.21%)은 `model` 필드가 비어 있다. 이는 위의 resume 모델 상속 규칙과 일치하며 곧바로 모델 오류는 아니다: `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/summary.json:1316-1317`, `scripts/agy_codex_sol.py:753-760`. 다만 observedModel도 606/961건에서는 비어 있으므로 회계·감사용으로는 모델 관측 보강이 필요하다: `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/summary.json:96-100`.

## 2. fallback/takeover 실행 경로

- `apply_sol62_fallback_tick`은 완료되지 않은 job 중 dependency/scope를 통과한 항목을 `classify_fallback_eligibility`로 분류해 candidate를 만든다: `scripts/devin_fleet_progress.py:1503-1524`.
- provider limit/cooldown, dispatch/registration 실패, abnormal exit/stall이면 SOL fallback 후보가 된다: `scripts/sol62_fallback_executor.py:353-393`.
- scheduler는 active Codex 수, free RAM, CPU, 글로벌 headroom, local in-flight와 shared pool in-flight를 보고 admit/defer를 정한다: `scripts/sol62_fallback_executor.py:507-553`. 관측된 in-flight 때문에 못 들어가면 `sol62_capacity_serialized`로 defer한다: `scripts/sol62_fallback_executor.py:555-569`.
- 현재 live fleet manifest들은 공통으로 `store=C:\...\var\central-coord`이고 `maxConcurrent=2`, `reserveVerifierSlots=1`, `dynamicPool=true`다: `data/agent-handoff/devin-fleet/agy-ff4a9d80307275ef760a2380.fleet-progress.json:5`, `data/agent-handoff/devin-fleet/agy-ff4a9d80307275ef760a2380.fleet-progress.json:964-970`, `data/agent-handoff/devin-fleet/tg-rb-v2-20261206.fleet-progress.json:915-921`.
- 그러나 실제 worker pool cap은 per-fleet `maxConcurrent`가 아니라 `MAX_SOL62_TOTAL(5)-reserve(1)=4`로 계산된다: `scripts/devin_fleet_progress.py:1549-1552`, `scripts/sol62_fallback_executor.py:48-49`.
- 한 fleet 내 여러 unit은 `ThreadPoolExecutor(max_workers=len(wave))`로 동시에 실행된다. fleet tick mutex는 progress 파일별 mutex라 다른 fleet의 동시 tick을 막지 않는다: `scripts/devin_fleet_progress.py:1611-1618`, `scripts/devin_fleet_progress.py:1625-1628`.

## 3. 5개 세션 동시 takeover stampede 평가

### 무슨 일이 일어나는가

1. 5개 fleet이 같은 empty pool을 보고 각자 계획하면, fleet당 1개 candidate 시나리오에서도 5개 모두 admission 1개씩 계산한다. 오프라인 시뮬레이션은 `[1,1,1,1,1]`을 확인했다: `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/stampede_simulation.json:5-32`.
2. fleet당 2개 candidate면 각각 2개씩, 총 10개 admission이 계산된다: `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/stampede_simulation.json:147-174`.
3. 실행 단계에서는 shared pool byte-range mutex가 직렬화한다: `scripts/central_exec_coordinator.py:236-299`, `scripts/sol62_fallback_executor.py:443-457`.
4. 따라서 empty-pool 5-way race는 worker 4개만 acquire에 성공하고 1개는 실패한다. 기존 worker 1개가 있으면 신규 3개만 성공하고 2개는 실패한다: `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/stampede_simulation.json:289-321`.
5. 실패한 worker는 `sol62_pool_cap_reached`로 `CLAIM_WAIT`/DEFERRED가 되고, `record_result`가 PASS/FAIL/SOL_DELIVERY_HOLD가 아니면 이전 job 상태로 되돌려 다음 tick에 재시도한다: `scripts/sol62_fallback_executor.py:1142-1147`, `scripts/devin_fleet_progress.py:1575-1585`.
6. worker가 성공적으로 끝나면 verifier 전에 active worker slot을 release하므로, fallback 기준 최대 동시 SOL codex 프로세스는 worker 4 + verifier 1이다. verifier는 별도 bucket에서 max 1로 직렬화된다: `scripts/sol62_fallback_executor.py:1277-1284`, `scripts/sol62_fallback_executor.py:472-479`, `scripts/sol62_fallback_executor.py:942-961`.
7. 기존 regression test도 5개 concurrent job 중 4개만 accepted, 1개는 `sol62_pool_cap_reached`, verifier peak 1을 assert한다: `scripts/test_dynamic_devin20_sol5_orchestration.py:394-427`.

### 위험도: MEDIUM

- HIGH가 아닌 이유: 하드캡은 중앙 mutex로 실제 작동하고, regression coverage와 오프라인 race 모두 worker 4 상한을 확인했다. verifier identity도 worker와 분리된다: `scripts/sol62_fallback_executor.py:967-993`.
- LOW가 아닌 이유: admission 계산은 slot reservation이 아니다. 5개 fleet이 같은 순간 empty pool을 보면 모두 admit한 뒤 실행 gate에서 경쟁하므로, 우선순위/DAG가 아니라 mutex 도착 순서가 winner를 정한다. 패자는 fallback worker p50 320.02s / p90 600.06s 뒤로 밀릴 수 있다: `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/summary.json:202-218`, `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/summary.json:2050-2061`.
- verifier 직렬화 비용도 있다. 독립 percentile 단순 합산 기준 worker p50 320.02s + verifier p50 190.35s = 510.37s, p90 성분 합산은 960.14s다. 이것은 paired chain percentile이 아니라 직렬 검증이 지배 비용임을 보여 주는 근사치다: `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/summary.json:1673-1712`.
- fallback pool 밖의 일반 exec/exec-resume은 이 cap에 포함되지 않는다. artifact-derived overlap은 7일 중 peak 13, 같은 minute 최대 7 starts였다(근사치): `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/summary.json:1644-1649`. PC cap은 999로 사실상 무제한이다: `scripts/agy_codex_sol.py:67`.

## 4. 권고

**patch**

1. **중앙 원자적 reservation 도입**: `plan_sol62_fallback_schedule`가 admit만 계산하게 하지 말고, shared pool mutex 안에서 reservation token을 만들거나 중앙 priority queue를 두어 cross-fleet winner를 priority/DAG/age 순으로 정해야 한다. 현재는 per-fleet admission 후 execution acquire라는 두 단계라 race window가 있다: `scripts/devin_fleet_progress.py:1535-1552`, `scripts/sol62_fallback_executor.py:1142-1147`.
2. **공정성 지표 추가**: fleet id, priority, downstreamUnblockCount, queue wait, pool wait를 artifact에 남겨 low-priority fleet의 선점 또는 starvation을 측정해야 한다.
3. **timeout 관측 보강**: `meta.json`에 `timeoutSec`, timeout 전 마지막 event type/age, effort 선택 근거를 추가해야 한다. 현재 nonzero 228건 중 227건이 timeout인데 `reasonCountsTop20`가 비어 있어 의도적 turn-boundary와 실제 stall을 구분할 수 없다: `var/agy5-parallel-poc/d03-sol-lifecycle-and-takeover/summary.json:1264-1277`.
4. **총 SOL concurrency 경계 명확화**: fallback는 4+1로 막히지만 일반 exec/resume은 별도다. 캠페인 목표가 “SOL x5 per commander”라면 fallback pool cap과 무관한 외부 exec/resume admission을 따로 계측/제한해야 한다.

유지할 부분: shared pool mutex, verifier 1개 직렬화, worker/verifier session 분리, timeout 시 owned PID만 종료하는 설계는 방향이 맞으므로 retire/merge 대상이 아니다.
