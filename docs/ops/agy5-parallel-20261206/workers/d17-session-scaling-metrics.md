# D17 — 세션 동시성 확장 지표

## 결론 (3줄)

- 총처리량은 5+에서 최고(13.2 PASS/h)지만 fleet-hour 효율은 3 동시성이 최고(3.089 PASS/fleet-hour; 5+는 2.64)다.
- 수용률은 3 동시성 91.7%에서 5+ 79.3%로 하락하고, RATE_LIMIT 51건 중 29건이 5+ 시간대에 집중됐다.
- 권고: **needs-evidence** — 4/5+ 표본이 3/5시간뿐이고 종결시각 proxy가 섞여 있으므로, 계측 보강 전까지는 3을 steady-state로 유지하고 5+는 burst-only로 제한한다.

## 측정 방법과 입력

- 기준 캠페인 사실은 재계산하지 않고 재사용했다. 기존 baseline은 87 fleets / 1393 jobs, PASS 462, 동시성 1/2/3/4/5+ PASS/h 2.52/2.56/8.79/6.0/13.2였다 (`docs/ops/agy5-parallel-20261206/CAMPAIGN.md:16-20`).
- 이번 확장 측정은 라이브 트리의 `.fleet-progress.json` 88개와 `sol62-fallback` handoff 171개만 읽었다. raw chat/provider 로그, secret, live provider call은 사용하지 않았다 (`var/agy5-parallel-poc/d17-session-scaling-metrics/metrics.json:6-10`, `var/agy5-parallel-poc/d17-session-scaling-metrics/metrics.json:17-18`).
- baseline 파일 해시는 `FEA11012E6A9E4BC8042CEC6F58FBBC464644A3214002013DCF7D865326A9A9D`로 캠페인 값과 일치한다 (`var/agy5-parallel-poc/d17-session-scaling-metrics/metrics.json:11-15`).
- 아래 수치는 07:54:48 KST 라이브 트리 기준 확장 측정값이므로 표 내부 비교에는 일관되지만, 07:30 KST frozen baseline의 bit-for-bit 재실행으로 해석하면 안 된다 (`var/agy5-parallel-poc/d17-session-scaling-metrics/metrics.json:2-4`, `var/agy5-parallel-poc/d17-session-scaling-metrics/metrics.json:14`).
- 활성 fleet 정의와 PASS/h는 baseline과 같이 “첫 job start부터 마지막 finish-artifact mtime까지의 KST hour” 및 “finish artifact가 있는 PASS만 finish hour에 계산”을 사용한다 (`var/agy5-parallel-poc/d17-session-scaling-metrics/fleet_measure_extended.py:460-461`).
- PASS/fleet-hour는 같은 timed PASS를 sample hour 동안의 `sum(concurrently active fleets)`로 나눈 값이다 (`var/agy5-parallel-poc/d17-session-scaling-metrics/fleet_measure_extended.py:461-462`).
- 수용률은 최종 snapshot stage의 `PASS/(PASS+FAIL+NO_RESULT)`다. finish artifact가 없으면 start/registration/fleet-file mtime proxy를 쓰므로 시간 배정은 추정이다 (`var/agy5-parallel-poc/d17-session-scaling-metrics/fleet_measure_extended.py:215-222`, `var/agy5-parallel-poc/d17-session-scaling-metrics/fleet_measure_extended.py:463`).
- rework는 fallback handoff의 `compressedContext` 첫 줄이 `replaces=`로 시작하는 건수다 (`var/agy5-parallel-poc/d17-session-scaling-metrics/fleet_measure_extended.py:181-206`, `var/agy5-parallel-poc/d17-session-scaling-metrics/fleet_measure_extended.py:464`).
- RATE_LIMIT recovery는 rate-limited job start에서 일치하는 continuity handoff `createdAtUtc`까지의 초이며, provider 실제 cooldown가 아니라 orchestration latency다 (`var/agy5-parallel-poc/d17-session-scaling-metrics/fleet_measure_extended.py:465`).
- baseline 활성-proxy가 0인 hour에 발생한 terminal 51건과 rework 44건은 1→5+ 비교에서 제외하고 별도 unattributed로 남겼다 (`var/agy5-parallel-poc/d17-session-scaling-metrics/metrics.json:238-247`).

## 1→5+ 동시성 비교표

`5`는 5+ bucket이다. 수용률 괄호는 Wilson 95% 범위와 terminal n이며, recovery p50은 continuity-handoff 매칭 표본만 사용한다.

| 동시성 | sample hours | PASS/h | PASS/fleet-hour | 수용률(Wilson 95%, n) | rework replaces(count,/h) | RATE_LIMIT events | recovery p50 sec(n) | proxy share / caveat |
| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | --- |
| 1 | 40 | 2.52 | 2.525 | 80.4% [73.5, 85.8], n=158 | 44 / 1.10 | 3 | 12909.7 (3) | 34.2% / moderate hours |
| 2 | 26 | 2.65 | 1.327 | 70.7% [62.5, 77.8], n=133 | 31 / 1.19 | 11 | 9527.5 (4) | 45.9% / moderate hours |
| 3 | 15 | 9.27 | 3.089 | 91.7% [86.6, 95.0], n=169 | 33 / 2.20 | 8 | 1605.6 (4) | 17.2% / moderate hours |
| 4 | 3 | 6.00 | 1.500 | 90.5% [71.1, 97.4], n=21 | 4 / 1.33 | 0 | — (0) | 9.5% / very low hours+n |
| 5+ | 5 | 13.20 | 2.640 | 79.3% [69.7, 86.5], n=87 | 15 / 3.00 | 29 | 1931.2 (18) | 23.0% / low hours |

근거: 기계판독 요약은 `var/agy5-parallel-poc/d17-session-scaling-metrics/summary.json:4-60`와 `var/agy5-parallel-poc/d17-session-scaling-metrics/summary.json:61-208`, 상세 3/4/5 row는 `var/agy5-parallel-poc/d17-session-scaling-metrics/metrics.json:348-473`에 있다.

## 3 vs 4 vs 5 해석

1. **처리량과 효율이 엇갈린다.** 3→5+에서 PASS/h는 9.27→13.20으로 증가하지만 PASS/fleet-hour는 3.089→2.640으로 약 14.6% 하락한다 (`var/agy5-parallel-poc/d17-session-scaling-metrics/metrics.json:348-355`, `var/agy5-parallel-poc/d17-session-scaling-metrics/metrics.json:433-440`).
2. **품질 비용이 보인다.** 수용률은 91.7%→79.3%로 12.4포인트 하락하고, rework/h는 2.20→3.00으로 증가한다 (`var/agy5-parallel-poc/d17-session-scaling-metrics/metrics.json:356-375`, `var/agy5-parallel-poc/d17-session-scaling-metrics/metrics.json:441-459`).
3. **RATE_LIMIT은 5+에 집중된다.** 전체 51건 중 29건이 5+ 시간대다. recovery handoff p50은 3에서 1605.6초(n=4), 5+에서 1931.2초(n=18)지만 3의 n이 작아 우열 판정은 불가하다 (`var/agy5-parallel-poc/d17-session-scaling-metrics/metrics.json:232-236`, `var/agy5-parallel-poc/d17-session-scaling-metrics/metrics.json:376-382`, `var/agy5-parallel-poc/d17-session-scaling-metrics/metrics.json:460-465`).
4. **4 동시성은 판정 불가.** sample hours=3, terminal n=21이라 90.5% 수용률과 6.0 PASS/h를 scaling 근거로 쓰면 안 된다 (`var/agy5-parallel-poc/d17-session-scaling-metrics/metrics.json:391-431`).
5. **recovery 관측 자체가 불완전하다.** RATE_LIMIT 51건 중 continuity handoff 매칭은 29건(56.9%), 미매칭 22건이다. 따라서 recovery 시간은 “복구 handoff가 관측된 subset”의 지표다 (`var/agy5-parallel-poc/d17-session-scaling-metrics/metrics.json:232-236`).
6. **baseline 활성-proxy 누락이 크다.** 21개 hour가 concurrency 0으로 분류돼 terminal 51건과 rework 44건이 비교에서 빠졌다. 이는 active-span 계측이 finish artifact 부재에 취약하다는 뜻이다 (`var/agy5-parallel-poc/d17-session-scaling-metrics/metrics.json:226-247`).

## 권고

**needs-evidence.** 현재 증거로는 3 동시성이 가장 효율적인 steady-state 후보이고, 5+는 단기 burst에서는 총처리량을 올리지만 수용률 하락·rework 증가·RATE_LIMIT 집중 비용이 있다. 4는 표본 부족으로 판정하지 않는다. fleet/job terminal timestamp, exact finish time, recovery chain, concurrency-at-event를 직접 기록하는 최소 계측 패치 후 같은 표를 다시 생성해 keep/patch 여부를 결정해야 한다.

## Acceptance mapping

1. `var/agy5-parallel-poc/d17-session-scaling-metrics/summary.json` machine-readable findings — PASS (`var/agy5-parallel-poc/d17-session-scaling-metrics/summary.json:4-60`).
2. metrics json + method — PASS (`var/agy5-parallel-poc/d17-session-scaling-metrics/metrics.json:17-25`, 생성 명령 `python -B var/agy5-parallel-poc/d17-session-scaling-metrics/fleet_measure_extended.py 7 var/agy5-parallel-poc/d17-session-scaling-metrics` -> exit 0).
3. 3 vs 4 vs 5 comparison table with sample sizes — PASS (`var/agy5-parallel-poc/d17-session-scaling-metrics/summary.json:61-208`, 위 표).
4. Korean report with conclusion/evidence/recommendation — PASS: 이 파일.
5. 추가 검증 receipt — PASS (`var/agy5-parallel-poc/d17-session-scaling-metrics/validation.json:1-78`; metric formula와 RATE_LIMIT matched+unmatched 합계 검증 exit 0).
