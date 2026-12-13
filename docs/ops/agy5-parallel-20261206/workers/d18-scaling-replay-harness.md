# d18 — scaling replay harness

## 결론 (3줄)

1. 현재 `peer_occupied=0` 모드는 cap 16인데도 dispatcher queue를 N=3/4/5에서 48/64/80까지 부풀리고 queue wait p90을 2443/3594/4676초로 만든다.
2. peer-aware headroom 단독은 총량을 16으로 맞추지만 첫 fleet의 `[16,0,...]` 독점과 zero-inflight starvation을 만든다.
3. peer-aware + fair-share는 queue wait p90을 66/46/36초로 줄이고 starvation을 0으로 만들며 throughput은 cap-bound 범위에 머문다. 권고: **combine**.

## 실행 범위와 방법

- 실행: `python -B var\agy5-parallel-poc\d18-scaling-replay-harness\replay_scaling_harness.py --seeds 20` → exit 0. primary 180 rows(`3 scenarios × 3 session counts × 20 seeds`)와 300초 watch-tick sensitivity를 생성했다.
- 검증: `python -B var\agy5-parallel-poc\d18-scaling-replay-harness\validate_outputs.py` → exit 0. JSON 유효성, 180 rows, 조합당 20 seeds, invariant 0, fair-share 초기 shape를 확인했다 (`var/agy5-parallel-poc/d18-scaling-replay-harness/validation.json:2-17`, `:18-29`).
- compile: `python -B -m py_compile replay_scaling_harness.py validate_outputs.py` → exit 0.
- 오프라인 전용이다. 제품/스크립트 소스 수정, Gradle, 서버 재시작, live provider 호출, secret 접근은 없었다.
- baseline은 재스캔하지 않고 hash `fea11012...9a9d`, run p50/p90 1064.3/2004.9초, queue baseline p50/p90 335.2/10278.8초를 재사용했다 (`var/agy5-parallel-poc/d18-scaling-replay-harness/summary.json:7-17`; 원본 `var/agy5-parallel-poc/baseline/baseline_7d.json:136-145`).
- 캠페인 확정 사실도 재사용한다: global cap은 hard 20/ramp 16이고, B1은 non-`D:\auto\공사` fleet의 `peer_occupied=0`와 cap-vs-headroom 혼동이다 (`docs/ops/agy5-parallel-20261206/CAMPAIGN.md:18-23`, `:25-32`).

## 실제 코드와 모델 연결

- harness는 live tree의 `helper.fair_share_allocation`과 `helper.compute_dynamic_devin_budget`을 직접 import해 fleet tick마다 호출한다 (`var/agy5-parallel-poc/d18-scaling-replay-harness/replay_scaling_harness.py:198-218`).
- 실제 budget 함수는 global scope에서 `provider_cap - peer`를 headroom으로 계산하고, `fair_share_ceiling`이 더 낮으면 그 값으로 제한한다 (`scripts/devin_fleet_supervisor_helper.py:923-940`).
- 실제 submit 경로는 `ACTIVE/UNOBSERVED/SUBMITTING`을 occupied로 세고 `ceiling - occupied`만 새로 submit한다 (`scripts/devin_fleet_progress.py:1287-1327`). 따라서 harness도 queued+start-scheduled+running을 in-flight로 정의했다 (`replay_scaling_harness.py:151-168`, `summary.json:74-75`).
- fair-share progressive filling은 현재 in-flight에서 시작해 남은 capacity를 demand가 있는 fleet에 채운다 (`scripts/devin_fleet_supervisor_helper.py:1154-1217`).
- live progress는 현재 `peer_occupied`를 0으로 시작하고 `D:\auto\공사`에서만 occupancy를 읽는다 (`scripts/devin_fleet_progress.py:1870-1875`). fair-share ceiling은 별도 gate가 켜질 때만 budget에 들어간다 (`scripts/devin_fleet_progress.py:1876-1925`).

## 모델 가정 (결과 해석 전 필수)

- worst-case 동시 도착: N개 session이 t=0에 각각 runnable READY 20개를 가진다. fleet tick은 60초이며 같은 tick은 fleet id 순으로 직렬화한다 (`summary.json:70-75`).
- dispatcher는 FIFO, cap 16, 30초 tick마다 현재 빈 seat만 최대 4개 reserve하고 5초 간격으로 시작한다. tick 후에 비는 seat는 다음 tick까지 기다린다 (`summary.json:76-83`).
- 30초는 live 검증값이 아니라 direct-lane controlled assumption이다. brief가 `maxStartsPerTick`만 주고 tick 길이를 주지 않았으므로 300초 watch-style sensitivity를 따로 냈다 (`summary.json:1572-1576`). 정확한 live direct-lane tick은 이번 브리프에서 **NOT_RUN(needs evidence)**이다.
- run duration은 baseline p50/p90에 맞춘 lognormal이다. failure, cooldown, host pressure, dependency, verification, preimage invalidation, SOL fallback, external occupancy는 모델에 없다 (`summary.json:84-95`).
- PASS/h upper bound는 모든 started job이 PASS라고 가정한 용량 상한이다. 괄호의 adjusted 값은 baseline terminal subset의 `462/(462+67+72)=0.7687`을 곱한 거친 조정값이며 live 예측이 아니다 (`summary.json:14-17`, `:84-85`).

## primary 결과 (20 seeds mean; queue는 submit→start, ready→start는 t=0 READY→start)

| N | 모드 | makespan h | queue p50/p90 s | ready→start p90 s | PASS/h upper(adjusted) | peak queue | first-start max min | completion spread h | Jain |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 3 | (a) current peer0 | 1.65 | 1254/2443 | 3296 | 37.30 (28.67) | 48 | 29.3 | 0.35 | 0.984 |
| 3 | (b) peer-aware | 1.69 | 1/66 | 3285 | 36.34 (27.93) | 16 | 29.9 | 0.90 | 0.911 |
| 3 | (c) peer+fair | 1.66 | 0/66 | 3340 | 37.10 (28.52) | 16 | 1.2 | 0.35 | 0.985 |
| 4 | (a) current peer0 | 2.12 | 1908/3594 | 4638 | 38.18 (29.35) | 64 | 48.0 | 0.50 | 0.987 |
| 4 | (b) peer-aware | 2.15 | 0/46 | 4733 | 37.82 (29.07) | 16 | 58.0 | 1.36 | 0.885 |
| 4 | (c) peer+fair | 2.09 | 0/46 | 4681 | 38.80 (29.83) | 16 | 1.5 | 0.44 | 0.989 |
| 5 | (a) current peer0 | 2.43 | 2525/4676 | 5999 | 41.37 (31.80) | 80 | 68.6 | 0.48 | 0.993 |
| 5 | (b) peer-aware | 2.44 | 0/36 | 6026 | 41.28 (31.73) | 16 | 82.0 | 1.65 | 0.881 |
| 5 | (c) peer+fair | 2.49 | 0/36 | 6076 | 40.43 (31.08) | 16 | 1.6 | 0.64 | 0.988 |

근거: N=3 rows `summary.json:129-595`, N=4 rows `summary.json:596-1064`, N=5 rows `summary.json:1065-1536`; 비교 delta `summary.json:1537-1571`.

## 해석

1. **queue inflation은 확실히 제거된다.** (c)는 (a) 대비 queue wait p90을 N=3/4/5에서 97.3%/98.7%/99.2% 줄이고 peak queue도 66.7%/75%/80% 줄인다 (`summary.json:1539-1543`, `:1550-1554`, `:1561-1565`).
2. **그러나 end-to-end latency가 빨라지는 것은 아니다.** ready→start p90은 N=3/5에서 peer-only보다 오히려 약간 나쁘고 N=4에서만 1.1% 좋다 (`summary.json:1542`, `:1553`, `:1564`). peer-aware/fair-share는 대기를 dispatcher queue 밖으로 옮길 뿐 총 capacity를 늘리지 않는다.
3. **peer-aware 단독은 starvation이 크다.** N=5에서 초기 shape는 `[16,0,0,0,0]`, 초기 zero-effective fleet 4개, zero-inflight starvation 총합 평균 11219초, first-start max 4919초다 (`summary.json:1339-1359`, `:1362-1372`).
4. **fair-share는 starvation을 없앤다.** N=5에서 초기 shape `[4,3,3,3,3]`, zero-inflight starvation 0, first-start max 95초, Jain 0.988로 회복한다 (`summary.json:1476-1517`, `:1520-1530`). raw peer-only의 Jain 0.881/spread 1.65h와 대비된다 (`summary.json:1318-1338`).
5. **PASS/h와 makespan은 throughput 개선 근거로 쓰면 안 된다.** (c)-(a) PASS/h delta는 -0.195/+0.618/-0.937로 일관되지 않고, (c)-(b)도 +0.764/+0.978/-0.849다 (`summary.json:1544-1547`, `:1555-1558`, `:1566-1569`). 짧은 queue가 refill buffer를 줄이는 비용과 fairness benefit이 상쇄된다.
6. **300초 watch-tick sensitivity에서도 방향은 유지된다.** 절대 makespan/PASS-h는 나빠지지만 (a)의 queue p90은 N=5에서 6025초인 반면 (b)/(c)는 약 449-450초다 (`summary.json:1572-1576`, `:2513-3036`). 따라서 결론은 tick 선택에 크게 의존하지 않지만 절대값은 의존한다.

## 권고 — **combine**

- peer-aware headroom은 유지하되 **raw subtraction 단독으로 배포하지 말고** deterministic fair-share와 결합한다. peer-only는 starvation/SOL fallback 압력을 만들고, peer0는 queue inflation을 만든다.
- live 반영 전 필요한 추가 evidence는 2개다: ① direct managed lane의 실제 dispatcher tick/start behavior, ② fair-share refill latency가 PASS/h·rework·rate-limit에 미치는 영향. 이번 harness는 둘 다 live에서 검증하지 않았다.
- 이 결과는 “5세션 상시 확장”을 정당화하지 않는다. d17의 수용률/RATE_LIMIT 경고와 별개로, 본 모델은 queue/fairness 기제만 비교한다.

## Acceptance mapping과 NOT_RUN

1. `var/agy5-parallel-poc/d18-scaling-replay-harness/summary.json` machine-readable findings — PASS (`summary.json:97-127`).
2. harness script + results for (a)(b)(c) × N=3,4,5 — PASS (`replay_scaling_harness.py:116-337`, `results.json`, 검증 `validation.json:18-29`).
3. Korean report with conclusion/evidence/recommendation — PASS: 이 파일.
4. Gradle/server/live provider/secret/git write — NOT_RUN, 브리프 금지.
