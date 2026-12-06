# d05 — dispatcher owner fairness

## 결론 (3줄)
1. owner-aware公平성은 `-Watch` 경로에만 있고, 이 브리프가 속한 devin-sub 직접 `-Brief` admission은 owner 없이 priority/createdAt로 뽑으므로 5-owner 동시 투입에서 먼저 직렬화된 owner가 독점할 수 있다.
2. 오프라인 primary 모델에서 max-min fair-share+borrowing은 총처리량을 유지하면서 max-min deficit을 cap16 40,947.9→4,825.5 owner-sec, cap20 47,440.6→962.5 owner-sec로 줄였다.
3. 권고: **patch** — logical owner를 devin-sub 레코드/브리프에 보존하고 native direct admission에서 max-min fair-share를 적용하되, `-Watch`의 4 starts/5min 제한도 같이 재조정한다.

## 확인된 현재 규칙

| 항목 | 확인 |
| --- | --- |
| cap/owner 설정 | `maxConcurrent=20`, `maxStartsPerTick=4`, `startStaggerSec=5`, `freeMaxConcurrent=20`은 `C:\Users\nninn\grokbot-tools\devin-dispatch\dispatch.config.json:2-9`; `perOwnerGuaranteed=1`, `perOwnerMax=20`은 `:28-30`; `hardCapAbsolute=20`, `softCap=20`은 `:98-100`. |
| live admission cap | 현재 ordinary new Devin admission은 16, configured cap은 20: `data/agent-handoff/LIVE_STATE.md:17-24`, `:32-38`. 캠페인도 ramp cap 16/hard cap 20을 확정 사실로 둔다: `docs/ops/agy5-parallel-20261206/CAMPAIGN.md:18-23`. |
| owner 파생 | `-Watch`는 brief 첫 15줄의 `(요청자|소유|owner|agent|requester):`를 소문자 owner로 쓰고, 없으면 `PASTE_DEVIN_<tag>` 파일명 접두사, 둘 다 없으면 `misc`: `C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1:4048-4056`. live lock은 runDir 이름에서만 owner를 reconstruct하고 못 찾으면 `unknown`: `:4061-4062`. |
| `-Watch` 선택 | 명시 QUEUED 번호 → `data/agent-queue/devin.md` → 미표시 brief tail → evergreen tail 순으로 모으고(`devin_dispatch.ps1:3982-4047`), owner별 live 수 오름차순 + 첫 등장 순서로 round-robin flatten 후 owner reserve/max를 검사한다: `:4063-4084`. `maxStartsPerTick` 제한은 이 `-Watch` sweep 루프에 있다: `:4069-4072`. |
| managed direct 경로 | `-Brief`는 바로 `Invoke-One`을 호출하고 owner round-robin 블록을 거치지 않는다: `devin_dispatch.ps1:3972-3979`. devin-sub는 `start_devin`에서 이 직접 `-Brief`를 호출한다: `C:\Users\nninn\grokbot-tools\devin-sub\devin_sub.py:1022-1046`. 대기열 정렬 key는 priority, unrecovered model, recovery/replacement, foreground, createdAt이며 owner가 없다: `devin_sub.py:1978-1987`; 시작 루프도 이 순서를 소비한다: `:2042-2083`. |
| owner collapse | devin-sub가 만드는 brief는 항상 `- owner: codex-sub`를 넣는다: `devin_sub.py:441-446`. 따라서 이 파일들이 나중에 `-Watch` 분류에 들어가도 logical 제출 owner가 아니라 모두 `codex-sub`로 합쳐진다. |
| 직접 capacity gate | direct `Invoke-One`은 globalCli/active count가 cap 이상이면 거부하고 owner 필드를 보지 않는다: `devin_dispatch.ps1:3179-3180`. Free model은 `freeStartMin/MaxSec` 8–15초를 쓰므로 configured `startStaggerSec=5`보다 실제 간격이 더 길 수 있다: `:3172-3178`. |

## 시뮬레이션 계약

- 스크립트: `var/agy5-parallel-poc/d05-dispatcher-owner-fairness/simulate_owner_fairness.py`; 결과: 같은 폴더 `simulation_results.json`, `summary.json`.
- primary arrival: 5 owner가 20/19/18/17/16개씩 총 90개를 같은 시각에 제출하지만 serializer는 ownerA batch를 먼저 본다. 30초 stagger와 완전 interleaved control도 sensitivity로 포함했다: `simulate_owner_fairness.py:49-92`.
- duration은 baseline p50 1064.3초(`baseline_7d.json:142-145`), cap은 16과 20, start gap은 비교 격리를 위해 5초로 고정했다: `simulate_owner_fairness.py:19-31`. CPU/RAM/rate-limit/file conflict는 일정하다고 가정했으므로 절대 latency는 live 예측이 아니라 정책 비교다.
- starvation의 primary 지표는 queued demand가 있는 owner의 max-min target 대비 부족분 적분(owner-sec)과 deficit>=1인 시간이며, zero-live queued time과 >2×p50 latency는 보조 지표다: `simulate_owner_fairness.py:95-129`. fair-share 선택은 waterfill target deficit 우선, 남는 용량은 borrowing이다: `:150-200`.

## primary 결과 — per-owner start latency p50/p90 (초)

### cap 16 (managed direct FIFO vs max-min fair-share)

| owner | current p50 | current p90 | fair p50 | fair p90 | zero-live current→fair |
| --- | ---: | ---: | ---: | ---: | ---: |
| ownerA | 47.5 | 1069.8 | 2166.1 | 4284.7 | 0→0 |
| ownerB | 1129.3 | 2149.6 | 3197.9 | 5331.5 | 1084.3→5.0 |
| ownerC | 2698.25 | 3224.4 | 2695.75 | 5336.0 | 2163.6→10.0 |
| ownerD | 4262.2 | 4294.2 | 2193.6 | 4727.92 | 3237.9→15.0 |
| ownerE | 5329.0 | 5359.0 | 2186.1 | 4314.7 | 4307.2→20.0 |

근거: current `summary.json:141-249`, fair-share `summary.json:250-358`.

### cap 20 (managed direct FIFO vs max-min fair-share)

| owner | current p50 | current p90 | fair p50 | fair p90 | zero-live current→fair |
| --- | ---: | ---: | ---: | ---: | ---: |
| ownerA | 47.5 | 85.5 | 2166.1 | 4277.7 | 0→0 |
| ownerB | 1109.3 | 1145.3 | 2158.6 | 4267.2 | 1064.3→5.0 |
| ownerC | 2166.1 | 2200.1 | 2151.1 | 3574.69 | 1159.3→10.0 |
| ownerD | 3217.9 | 3249.9 | 2143.6 | 3267.9 | 2213.6→15.0 |
| ownerE | 4264.7 | 4294.7 | 1653.95 | 3250.4 | 3262.9→20.0 |

근거: current `summary.json:579-687`, fair-share `summary.json:688-796`.

## starvation과 throughput 해석

| cap | sum max-min deficit owner-sec | deficit>=1 시간 합 | max zero-live queued | aggregate p90 |
| ---: | ---: | ---: | ---: | ---: |
| 16 current | 40,947.92 | 11,867.3 | 4,307.2 | 5,322.0 |
| 16 fair | 4,825.533 | 300.0 | 20.0 | 5,322.0 |
| 20 current | 47,440.633 | 10,713.0 | 3,262.9 | 4,257.7 |
| 20 fair | 962.5 | 425.0 | 20.0 | 4,257.7 |

근거: `summary.json:914-939`.

- aggregate p90와 >2×p50 job count가 current/fair에서 같게 나오는 것은 버그가 아니라, 두 정책이 같은 용량에서 같은 start-time multiset을 사용하고 owner에게만 다르게 배정하기 때문이다. 따라서 이 count는 owner starvation 지표로 쓰면 안 되고 per-owner latency와 deficit을 봐야 한다.
- sensitivity에서 완전 interleaved FIFO는 fair-share와 동일하게 나와 current의 위험은 “createdAt serializer 순서 의존”임을 확인했다. 30초 stagger에서도 deficit은 크게 줄지만 과거 headstart는 비선점형이라 완전히 되돌릴 수 없다. 세부값: `simulation_results.json`의 `sensitivity` 블록.
- `-Watch` literal은 owner-aware지만 5분 sweep당 4개 제한 때문에 cap16/20 모두 시뮬레이션 최대 active가 16에 머물렀고 cap20 utilization이 더 낮았다: `summary.json:922-939`. 다만 managed direct lane은 이 제한을 우회하므로, 실제 effective bottleneck은 어느 submission path를 쓰는지에 따라 갈린다.

## 권고 — **patch**

1. devin-sub registration에 logical owner(commander/agent/lane)를 first-class field로 저장하고, brief에는 실행 lane인 `owner: codex-sub`를 유지하면서 `logicalOwner:`(또는 동등한 명시 필드)를 추가해 owner 파생 우선순위에 연결한다.
2. direct `-Brief`/`Invoke-One` admission 앞단에 owner-aware max-min fair-share+borrowing을 넣는다. `-Watch` round-robin만 고치면 managed direct lane은 계속 owner-blind다.
3. fair-share는 용량을 예약하되 비선점이어야 하며, demand가 없는 owner의 몫은 borrowing으로 채워 utilization을 유지한다.
4. `maxStartsPerTick=4`/5분 sweep은 cap20을 지속 가능하게 채우지 못하므로 direct lane과의 관계를 문서화하고, watch가 실제 submit path로 남는다면 starts/tick 또는 tick 간격을 따로 조정한다.
5. 구현 전에는 campaign의 true owner 정의(commander session vs agent vs filename lane)를 한 번만 확정한다. 이 보고서는 그 정의를 가정하지 않고 owner 식별자 전파 필요성만 증명했다.

## 실행 증거

- `python -B var\agy5-parallel-poc\d05-dispatcher-owner-fairness\simulate_owner_fairness.py` → exit 0, `simulation_results.json`/`summary.json` 생성.
- `python -B -m py_compile var\agy5-parallel-poc\d05-dispatcher-owner-fairness\simulate_owner_fairness.py` → exit 0.
- `Get-ScheduledTask -TaskName DevinDispatchWatch ...` → exit 0, 반복 `PT5M` 확인(시뮬레이션의 watch tick 가정에 사용).
