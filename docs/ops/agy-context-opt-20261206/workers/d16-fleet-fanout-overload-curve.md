# d16 — 부모 세션 fan-out 컨텍스트 바이트·폴링 과부하 곡선

## 결론 (3줄)

1. 실측 회귀 모델에서 배치 full-status는 **약 `552.297 + 960.054*N` B/폴**이므로, 25워커 15초 전수 폴링은 3시간 **17,852,151B**까지 커진다. 같은 조건 커서 델타는 **9,839B(-99.945%)**였다.
2. 상태 호출은 반드시 배치로 묶어야 한다. N=20 기준 개별 single-status 반복 대비 배치 effective byte는 **46.88%** 절감이고, 델타 전이는 **10개/펄스**가 신선도·완결성·바이트의 균형점이다.
3. digest cap은 운영 기본 **1,199B**를 유지해야 한다. 25개 동시 전이는 1,199B에서도 8건이 누락됐고, 현재 구현은 cap에 밀린 전이를 다음 무변경 폴에서 재전송하지 않는다.

## 범위·재사용 기준선

- 본 작업은 분석 전용이다. 제품 소스/스크립트 수정 0, Gradle 0, 서버 재시작 0, 유료·라이브 외부 API 0, `.env`/secret/auth.json 읽기 0이다.
- 캠페인 지시대로 640개 brain 디렉터리를 재스캔하지 않았다. 기존 검증 자산인 d04/d07/d09/d10/d11/d17과 캠페인 리플레이 결과를 재사용했다.
- 부모 컨텍스트 유입 정의는 d04의 `visibleResultBytes`와 `directContextBytes`를 따른다. provider 정확 tokenizer는 없으므로 byte가 주 지표이고 bytes/4는 상한 추정이다: `docs/ops/agy-context-opt-20261206/workers/d04-subagent-report-bloat-audit.md:15-16`.
- d04 실측에서 하위 호출 1,567회는 부모 trajectory에 결과 4,117,027B + 호출 wire 502,210B = 직접 유입 4,619,237B를 남겼다: `docs/ops/agy-context-opt-20261206/workers/d04-subagent-report-bloat-audit.md:5`.
- 최대 팽창원은 상태 폴링 반복이다. `agy_fleet_pulse` 843회/2,361,457B, same-argument 97.59%, semantic no-change extra 688,782B였다: `docs/ops/agy-context-opt-20261206/workers/d04-subagent-report-bloat-audit.md:6`, `:42-45`.
- 생성 산출물: `var/agy-context-opt-20261206/d16-fleet-fanout-overload-curve/summary.json` (`65,437B`), 생성기: 같은 디렉터리의 `model_d16.py`. 실행 `python -B var\agy-context-opt-20261206\d16-fleet-fanout-overload-curve\model_d16.py` -> exit 0.

## 1. Full status dump의 N-scaling 실측 모델

### 1.1 측정 기반

d04 `devin_sub_status` 배치 출력의 raw payload 중앙값(N=1..9 상세 배치 + 상세 N=20)과 호출 wire 중앙값을 선형 회귀했다. 혼합 compact/detailed 모집단인 N=15는 fit에서 제외하고 caveat로 남겼다: `var/agy-context-opt-20261206/d16-fleet-fanout-overload-curve/summary.json:1540-1553`.

모델식:

- raw payload: **`337.118 + 904.190*N` B**
- 호출 wire: **`137.179 + 55.865*N` B**
- inline 부모 유입: **`552.297 + 960.054*N` B** (`raw + 78B 관측 래퍼 + call wire`)

근거: `var/agy-context-opt-20261206/d16-fleet-fanout-overload-curve/summary.json:1566-1568`.

호스트는 큰 tool output을 파일로 빼고 transcript에는 약 319B placeholder만 남길 수 있다. corpus에서는 inline 최대 9,315B, offload된 최소 raw 14,355B만 관측돼 정확 임계값은 `NOT_RUN`이다. 그러나 부모가 실제로 상태를 쓰려면 파일을 다시 읽어야 하므로 운영 byte는 placeholder만큼 작아지지 않는다: `summary.json:1430-1447`.

### 1.2 N={1,5,10,20,25} byte 곡선

| N | full effective B/폴 | full 15s×3h | full 60s×3h | 커서 델타 15s×3h | 감소율 vs 15s |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 1,512.4 | 1,088,893 | 272,223 | 687 | 99.937% |
| 5 | 5,352.6 | 3,853,849 | 963,462 | 2,263 | 99.941% |
| 10 | 10,152.8 | 7,310,045 | 1,827,511 | 4,236 | 99.942% |
| 20 | 19,994.4 | 14,395,956 | 3,598,989 | 8,099 | 99.944% |
| 25 | 24,794.7 | 17,852,151 | 4,463,038 | 9,839 | 99.945% |

근거: `summary.json:1597-1754`. full effective는 offloaded high-N에서도 파일 읽기 하한을 포함한 모델이며 read-call envelope는 제외한 하한이다.

### 1.3 기존 25-agent benchmark와의 관계

캠페인 benchmark는 합성 최소 jobs JSON 기준으로 25에이전트 3시간 full polling 1,388,220B(15s), 346,970B(60s), sentinel 7,938B, 699회 0B 억제를 기록했다: `var/agy-context-opt-20261206/benchmark_results.json:166-175`. 본 d16 모델은 실제 `devin_sub_status` 상세 payload의 회귀이므로 같은 25×3h 조건에서 full이 17.85MB로 더 크다. 두 값은 모순이 아니라 **최소 합성 하한 vs 실측 상세 상태 하한**이다.

라이브 캠페인에서는 최초 스냅샷 1,185B, 무변경 0B, 전이 670B가 확인됐다: `docs/ops/agy-context-opt-20261206/REPORT.md:57`. 최종 보고서의 3시간 압축률은 `REPORT.md:90`에도 고정돼 있다.

## 2. 커서 델타 게이트의 동작과 시뮬레이션

현재 게이트 상수는 pulse 최대 1,199B, 시간당 24,000B, 비긴급 최소 간격 60초다: `scripts/agy_context_sentinel.py:65-69`. 함수는 raw fleet state를 compact tuple로 바꾸고 digest가 같으면 `wireBytes=0`으로 억제한다: `scripts/agy_context_sentinel.py:1008-1010`, `:1063-1071`. 비긴급 60초 throttle은 `:1074-1084`, cap에 맞춰 transitions를 pop하고 `hasMore`를 세우는 로직은 `:1122-1136`, 상태 갱신 후 반환은 `:1149-1160`에 있다.

시뮬레이션 조건: 3시간, 15초 폴링, 워커당 1회 `PASS:DONE(sol-5)` 완료 전이, 전이 그룹 간격 75초, cap 1,199B. 초기 스냅샷은 부모 유입에 포함했다.

| N | 초기 스냅샷 B | 초기 누락 entries | post-initial 누락 | 총 delta B/3h |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 341 | 0 | 0 | 687 |
| 5 | 533 | 0 | 0 | 2,263 |
| 10 | 773 | 0 | 0 | 4,236 |
| 20 | 1,156 | 2 | 0 | 8,099 |
| 25 | 1,156 | 7 | 0 | 9,839 |

근거: `summary.json:1597-1754`. N≥20 초기 누락은 cap에 밀린 NEW entries가 이후 unchanged poll에서 replay되지 않기 때문에 생긴다. 부모가 방금 launch한 fleet라면 중요도는 낮지만, 이미 진행 중인 manifest에 첫 커서를 붙일 때는 정보 손실이다.

## 3. 최적 batching

배치 크기별 post-initial byte(초기 스냅샷 제외)는 다음과 같다.

| N | batch=1 | batch=3 | batch=5 | batch=10 | batch=N | 권고 |
| ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 5 | 1,730 | 851 | 558 | — | 558(b5) | 5 |
| 10 | 3,463 | 1,703 | 1,117 | 824 | 824(b10) | 10 |
| 20 | 6,943 | 3,115 | 2,235 | 1,648 | 1,194(b20) | 10 |
| 25 | 8,683 | 3,969 | 2,794 | 2,207 | 1,194(b25) | 10 |

근거: `summary.json:1765-1815`, 상세 rows `summary.json:200-715`.

해석:

- batch=5는 N=25 기준 batch=1 대비 67.82% 절감, batch=10은 74.58% 절감이다.
- batch=25는 byte는 더 작지만 1,199B cap 안에 25개 전이가 다 들어가지 않아 8개 post-initial transition이 누락됐다.
- 따라서 비긴급 완료 전이는 **최대 10개/펄스 또는 60초 중 먼저 도달하는 조건**으로 묶는 것이 최적이다. urgent failure/401/403/429는 batching하지 않고 즉시 우회해야 한다.
- 개별 single-status를 N회 반복하는 대비 batch status는 N=1에서 19.64%, N=5에서 43.12%, N=10에서 46.05%, N=20에서 46.88%, N=25에서 47.30% 절감이다: `summary.json:1597-1754`.

## 4. digest cap 시험과 권고

25워커 시뮬레이션에서 post-initial 전이가 모두 살아남는 최소 관측 cap은 batch=1에서 400B, batch=5에서 600B, batch=10에서 999B였다. batch=25는 시험한 어떤 cap에서도 post-initial 누락이 남았다: `summary.json:728-829`.

| batch | cap 400 | cap 600 | cap 800 | cap 999 | cap 1199 |
| ---: | --- | --- | --- | --- | --- |
| 1 | post누락 0 | 0 | 0 | 0 | 0 |
| 5 | 15 | 0 | 0 | 0 | 0 |
| 10 | 19 | 10 | 2 | 0 | 0 |
| 25 | 23 | 20 | 16 | 12 | 8 |

권고는 **1,199B 유지 + batch 상한 10**이다. cap을 낮추면 sparse 구간의 절약은 작고 burst에서 전이 손실이 커진다. 특히 현재 구현은 cap에 밀린 transition을 `jobStages`에 이미 반영한 뒤 다음 unchanged poll에서 0B로 억제하므로, dropped entry는 사실상 유실된다: `scripts/agy_context_sentinel.py:1122-1155`. 따라서 `hasMore=true`면 cursor client가 즉시 다음 페이지/세부 조회를 하도록 보강하거나, 최소한 batch를 cap 용량 안으로 제한해야 한다.

## 5. `trace_reuse_index` dedupe 효과

현재 live index는 104행/104 unique runId이며 exact-contract duplicate group과 full-contract duplicate group은 모두 0이다. 즉 이 스냅샷에서 측정된 직접 실행 생략 절약은 **0회**이고, 운영 절약 호출 수는 여전히 미측정이다: `summary.json:1846-1858`.

`trace_reuse_index`의 `DIRECT_REUSE`는 목표·문맥·수락 조건·허용 경로·현행 파일 해시·결과 산출물이 모두 맞는 read-only 단일 후보에만 부여된다: `scripts/orch/trace_reuse_index.py:183-197`, `:387-425`. SOL-02도 운영 절약 호출 수는 미측정이라고 명시했다: `docs/ops/agy-context-opt-20261206/sol/sol-02-empirical-forensics.md:37`.

상한 시나리오로는 d07의 7일 plan 중복률을 사용할 수 있다. 1,417개 task 중 objectiveExact 618개(43.61%), wave-family 제외 602개(42.48%)였다: `docs/ops/agy5-parallel-20261206/workers/d07-cross-session-dedupe.md:5`, `var/agy5-parallel-poc/d07-cross-session-dedupe/overlap_analysis.json:315-320`. 그러나 이는 파일/목표 중복 신호이지 `DIRECT_REUSE` 적격률이 아니다.

따라서 본 보고서의 결론은:

- **현재 측정치:** dedupe 절감 0%로 보고한다.
- **계획 민감도:** 10%를 보수 목표, 42.48%를 upper-bound sensitivity로만 사용한다.
- dedupe가 성공하면 full-status 비용은 marginal worker당 약 960B/폴 비율로 줄고, delta 비용도 전이 수 감소만큼 줄지만 parent-visible 최대 절감원은 dedupe보다 cursor delta다. 상세 시나리오는 `summary.json:14-148`.

## 6. 운영 권고

1. 부모 모델에 full status를 직접 반복 주입하지 않는다. `agy_fleet_pulse`의 commander/sentinel cursor를 사용하고 무변경은 0B로 유지한다. 연결부는 `scripts/agy_fleet_mcp.py:505-540`.
2. non-urgent parent-visible flush는 60초 이상 간격으로 둔다. 15초 감시는 로컬/서버 측에서만 하고 parent에는 변경이 있을 때만 전달한다.
3. `devin_sub_status`/`results_batch`는 run당 개별 호출이 아니라 한 번의 batch로 묶는다. batch API는 최대 20 run/call 제한과 summary-only 축약을 이미 갖고 있다: `C:/Users/nninn/grokbot-tools/devin-sub/devin_sub_mcp.py:325-350`.
4. 20-25 worker burst에서는 digest batch를 10으로 제한한다. 25개 동시 전이를 한 펄스에 넣으면 현재 cap에서 손실이 생긴다.
5. digest cap은 1,199B를 유지하고 시간당 24KB 예산을 상위 안전장치로 둔다. cap 상향보다 `hasMore` 페이지네이션/재전송 보강이 먼저다.
6. trace-reuse dedupe는 exact-only로 유지한다. semantic similarity 자동 재사용은 금지하고, 운영 절약률은 skipped dispatch receipt를 별도로 계측하기 전까지 0%/미측정으로 보고한다.

## NOT_RUN / 한계

- provider tokenizer·비용 측정: NOT_RUN(라이브/유료 API 금지). byte/4는 d04의 상한 추정일 뿐이다.
- host large-output offload 정확 임계값: NOT_RUN(9.5~11k raw 구간 표본 없음).
- 400/600/800/999/1199 이외의 중간 digest cap: NOT_RUN.
- `hasMore` 후속 페이지네이션 구현·실제 fleet 재시작·Gradle: NOT_RUN(본 brief의 분석 범위 밖).
- N=15는 compact/detailed 혼합 모집단이라 fit 입력에서 제외했다: `summary.json:1540-1553`.

## Acceptance mapping

1. `var/agy-context-opt-20261206/d16-fleet-fanout-overload-curve/summary.json` with N-scaling byte curves — PASS (`summary.json:1597-1754`).
2. Korean report — PASS: 본 문서.
