# d08 — 5세션 탄력적 역할/리소스 교환 설계

## 결론 (3줄)

1. 5개 세션 간 탄력 배분은 이미 구현된 no-preemption progressive-fill fair-share(`scripts/devin_fleet_supervisor_helper.py:1043-1057`)가 기본 기제로 존재하며, 유휴 좌석은 자동으로 빌려주고 반환은 감가(attrition)로 일어난다 — 새 데몬·큐·프레임워크는 필요 없다.
2. 다만 현재 tie-break는 사전식 id 순이라 **역할 우선순위를 모르고**(probe: cap20 N3에서 항상 S1이 먼저 7), SOL fallback은 admission과 acquire가 분리돼 cross-fleet race window가 남아 있다.
3. 권고: **patch** — 기존 primitive(LIVE_STATE cap + agent-eye + fleet_fair_share + intent.py + central_exec_coordinator)를 조합하되, logical owner 전파·역할 인식 remainder tie-break·원자적 SOL 예약 3개만 좁게 패치한다.

## 입력과 한계

- 설계 전용. 제품/스크립트 소스 수정·Gradle·서버 재시작·live provider 호출 없음. `agent_obs_cli.py admission` live 평가는 hysteresis 상태를 기록할 수 있어 NOT_RUN.
- 캠페인 사실 재사용(재계산 안 함): 7일 87 fleets/1393 jobs, PASS 462/FAIL 67/NO_RESULT 72, queueWait p50 335.2s/p90 10278.8s, runDur p50 1064.3s — `var/agy5-parallel-poc/baseline/baseline_7d.json:2-9`, `:136-182`.
- 동시성별 PASS/h: 1/2/3/4/5+ = 2.52/2.56/8.79/6.0/13.2 — `var/agy5-parallel-poc/baseline/baseline_7d.json:147-182`. d17은 fleet-hour 효율은 3 동시성이 최고(3.089)이고 5+는 수용률 91.7→79.3% 하락 + RATE_LIMIT 51건 중 29건 집중이라 **3을 steady-state, 5+는 burst-only**로 권고했다 — `docs/ops/agy5-parallel-20261206/workers/d17-session-scaling-metrics.md:35-46`.
- live cap: maxConcurrent=hardCapAbsolute=20, perOwnerGuaranteed=1, maxStartsPerTick=4, minFreeRamGB=4 — `data/agent-handoff/LIVE_STATE.md:17-37`. 캠페인 ramp cap 16/hard cap 20 — `docs/ops/agy5-parallel-20261206/CAMPAIGN.md:18-23`.

## 역할 정의 (5세션)

| id | 역할 | mission | steady elastic rank | P0 override 조건 |
| --- | --- | --- | --- | --- |
| S1 | core-backend | Java 백엔드·provider/RAG 정확성 | 1 | 사용자-facing 백엔드 정확성 blocker 또는 acceptance-critical P0 |
| S2 | orchestration-tools | fleet 오케스트레이션·큐·조정 스크립트 | 2 | admission/ownership 결함이 여러 세션을 막음 |
| S3 | frontend-ux | chat UI·display/browser UX | 5 | /chat primary surface regression 검증됨 |
| S4 | server-runtime-recovery | 18180 런타임·재시작 권한·복구 | 4 | 18180 down/복구 incident/배포 fence 활성 |
| S5 | verification-integration-perf | 독립 수용·통합·성능 증거 | 3 | RUNTIME_REVIEW/검증 backlog가 acceptance를 막음 |

## 1. Devin 슬롯 배분표 (N=3/4/5)

### 용량 모델

- `Ctotal = min(LIVE_STATE hard cap, dispatcher effectiveModelCap, 20)` — **총 풀 용량이지 남은 headroom이 아니다.**
- 세션 ceiling = `fleet_fair_share(Ctotal, group inflight/demand)`; 신규 시작 = `max(0, ceiling - own occupied)`, 여기에 host RAM/CPU/disk hysteresis와 native admission이 추가로 clamp — `scripts/devin_fleet_supervisor_helper.py:1109-1151`, `scripts/devin_fleet_progress.py:1245-1264`, `:1775-1812`.
- **anti-double-count 규칙**: agent-eye의 `providerHeadroom`은 이미 `max(0, min(20, prov_cap) - peer_occupied)`로 peer를 뺀 값(`scripts/orch/eye/hysteresis_governor.py:241-286`)이므로 이것을 `fleet_fair_share`의 Ctotal로 넣으면 이중 차감이다. headroom은 마지막 가용성 체크로만 쓴다 — `scripts/orch/eye/snapshot_bus.py:244-260`.

### 포화(max-min) 배분표 — demand >= Ctotal 가정

`G=floor(Ctotal/N)`이 세션당 보장 몫, `R=Ctotal-G*N`이 탄력 토큰(영구 보장 아님). shape은 정렬값 — active 역할 부분집합이 달라질 수 있으므로.

| Ctotal | N | 보장 G | 탈력 R | 정렬 ceiling shape |
| ---: | ---: | ---: | ---: | --- |
| 16 | 3 | 5 | 1 | [6,5,5] |
| 16 | 4 | 4 | 0 | [4,4,4,4] |
| 16 | 5 | 3 | 1 | [4,3,3,3,3] |
| 20 | 3 | 6 | 2 | [7,7,6] |
| 20 | 4 | 5 | 0 | [5,5,5,5] |
| 20 | 5 | 4 | 0 | [4,4,4,4,4] |

근거: 실제 `fair_share_allocation` probe → exit 0, `var/agy5-parallel-poc/d08-priority-elastic-allocation/fairshare_probe.txt`. 현재 구현 tie는 lexicographic id가 항상 먼저 가져간다(cap20 N3 insertion-order = {S1:7,S2:7,S3:6}) — `scripts/devin_fleet_supervisor_helper.py:1043-1057`의 `min(cands, key=lambda x: (alloc[x], x))`.

### remainder 토큰 우선순위

- incident override: ① server-runtime-recovery(18180 P0) ② verification-integration-perf(검증 backlog P0).
- steady-state: core-backend → orchestration-tools → verification-integration-perf → server-runtime-recovery → frontend-ux.
- 규칙: 각 토큰은 unmet demand가 있는 active 세션 중 최고 우선순위에 1개씩. R<N이므로 2차 패스 없음. **현재 구현은 이 규칙을 모른다** — 수동 demand-cap shaping 또는 패치 필요(§4).

### 전원(5세션) steady 예시

| Ctotal | core | orch | frontend | server | verify | 비고 |
| ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 16 | 4 | 3 | 3 | 3 | 3 | R=1 토큰은 core(또는 incident 시 server/verify) |
| 20 | 4 | 4 | 4 | 4 | 4 | R=0 — 완전 균등, 토큰 없음 |

## 2. borrow/return 프로토콜 (기존 명령 참조)

| step | 이름 | 명령/기제 | 규칙 |
| ---: | --- | --- | --- |
| 1 | live cap 읽기 | `data/agent-handoff/LIVE_STATE.md` (<30분) 아니면 `Get-LiveState.ps1` | Ctotal=총 풀 cap. headroom은 최종 가용성 체크로만 |
| 2 | 역할/intent 선언 | `python -B scripts/orch/intent/intent.py declare --agent agy --session-id <role-session> --goal <goal> --write <path> --topic role-<role> --launch-gate` | overlap이면 exit 3/WAITING. 빌린 작업도 선언 생략 불가 — `scripts/orch/intent/intent.py` declare/launch-gate |
| 3 | board 확인 | `python -B scripts/orch/intent/intent.py board` | CONFLICT=큐/연기, DUPLICATE=증거 재사용 또는 disjoint 작업 선택 |
| 4 | edit scope claim | `python -B scripts/central_exec_coordinator.py claim-edit --worker <role-session> --path <repo-path> --pid <pid> --task-id <task> --run-id <run>` | overlap이면 exit 7 hard stop — `scripts/central_exec_coordinator.py:429-491` |
| 5 | fair-share ceiling 사용 | fleet tick의 `fleet_fair_share`+`compute_dynamic_devin_budget`; submit은 occupied 차감 — `scripts/devin_fleet_progress.py:1245-1264` | 유휴 demand는 자동으로 borrowable. 초과 실행분은 절대 preempt 안 함 |
| 6 | 완료·반환 | `enqueue-verify` → `release-edit` → `intent.py done` — `scripts/central_exec_coordinator.py:1067-1079` | 반환은 claim 해제+검증 publish+intent 종료 후 다음 fair-share tick이 freed seat를 재배분하는 것으로 완결 |

**반환의 수학적 근거(실측 probe)**: A가 유휴 좌석 10개를 빌려 inflight=10일 때 B–E가 demand 4씩 들어와도 A는 절대 10 아래로 안 내려가고, 남은 6석만 underserved B–E에 간다. A가 drain되면 다음 tick에 A4/B3/C3/D3/E3로 수렴 — `var/agy5-parallel-poc/d08-priority-elastic-allocation/fairshare_probe.txt`, 구현 `scripts/devin_fleet_supervisor_helper.py:1046-1056`(`alloc`이 `inflight`에서 시작).

## 3. idle-assist 프로토콜 (남의 것 덮어쓰지 않음)

1. **idle 정의**: fresh OPEN intent 없음 + live central edit claim 없음 + fleet demand 0. stale intent는 30분 후 gc(STALE_SECONDS=1800), central claim은 owner pid/run 증거로 reap — `scripts/central_exec_coordinator.py` reap-stale/status.
2. 유휴 세션은 demand가 0이므로 **자동으로** 용량을 빌려준다. 별도 loan ledger 없음, 남의 파일 접촉 없음.
3. assist를 하려면 **자기 session id로 새 intent를 declare**하고 disjoint write path를 골라 launch-gate/board/claim-edit를 거친다. DUPLICATE topic이면 병렬 구현이 아니라 증거 재사용.
4. 원래 세션이 돌아와도 in-flight 작업은 죽이거나 덮어쓰지 않는다. freed seat가 attrition으로 under-served 반환 세션에 간다(probe 근거 위).
5. 서버 재시작 권한은 worker에게 이전 불가: worker는 `enqueue-verify`만 하고 port authority acquire/release는 coordinator role만 — `scripts/central_exec_coordinator.py:725-763`.

## 4. SOL per-session 예산

- 총 SOL cap 5 = worker 4 + reserved verifier 1 — `scripts/sol62_fallback_executor.py:44-49`, `:472-479`. verifier는 별도 bucket에서 max 1 직렬 — `:942-961`. regression이 5 concurrent 중 4 accepted/1 `sol62_pool_cap_reached`/verifier peak 1을 assert — `scripts/test_dynamic_devin20_sol5_orchestration.py:394-427`.
- quantumSec 600 근거: fallback worker p90 600.06s — `docs/ops/agy5-parallel-20261206/workers/d03-sol-lifecycle-and-takeover.md:26-40`.

| N | 세션당 보장 동시 worker | steady hard cap | borrow hard cap | 규칙 |
| ---: | ---: | ---: | ---: | --- |
| 3 | 1 | 1 | 2 | 4번째 worker는 회전 탄력 토큰. peer에 eligible SOL demand가 없을 때만 2번째 borrow |
| 4 | 1 | 1 | 1 | 4세션 모두 demand 있으면 정확히 1개씩. idle yield는 borrow 가능하나 preempt 불가 |
| 5 | 0 (보장 대신 공정 접근) | 1 | 1 | 동시 2개 보유 금지. 4 worker를 최고 우선순위 demanding 4세션에 배정하고 5번째는 다음 release slot을 가져감. demand 지속 시 5-worker completion quantum마다 우선순위 회전 재심사 |

verifier 1 slot은 공유·직렬이며 세션 worker 예산에 포함하지 않는다.

## 5. 확인된 gap과 좁은 패치 대상

| gap | 근거 | 패치 |
| --- | --- | --- |
| lexicographic tie-break는 역할 우선순위를 모름 | `scripts/devin_fleet_supervisor_helper.py:1050-1056` + probe | per-session demand-cap shaping 또는 deterministic 역할 우선 tie-break |
| managed direct devin-sub 레인에서 logical owner 소실 | `docs/ops/agy5-parallel-20261206/workers/d05-dispatcher-owner-fairness.md:14-18` | logical owner first-class field 전파 |
| SOL fallback은 admission 계산과 acquire가 분리 → race window, mutex 도착 순서가 winner 결정 | `docs/ops/agy5-parallel-20261206/workers/d03-sol-lifecycle-and-takeover.md:57-69` | shared pool mutex 안 원자적 reservation 또는 중앙 우선순위 큐 |
| 5+ 동시성은 수용률 하락·RATE_LIMIT 집중 | `docs/ops/agy5-parallel-20261206/workers/d17-session-scaling-metrics.md:35-46` | 5역할은 burst/elastic 조직이지 상시 강제 fill이 아님. steady-state 기본은 3 |

## 권고 — **patch**

기존 primitive(LIVE_STATE cap + agent-eye admission + `fleet_fair_share` + intent.py declare/board/launch-gate + central_exec_coordinator claim/release)를 **조합**해서 쓰되, 위 4개 gap 중 logical owner 전파·역할 인식 remainder tie-break·원자적 SOL reservation을 좁게 patch한다. 새 데몬/큐/프레임워크(retire/merge 대상 아님)를 만들지 않는다. shared pool mutex·verifier 직렬화·worker/verifier 세션 분리·no-preemption attrition 설계는 방향이 맞으므로 유지.

## 산출물

- `var/agy5-parallel-poc/d08-priority-elastic-allocation/summary.json` — machine-readable findings.
- `var/agy5-parallel-poc/d08-priority-elastic-allocation/fairshare_probe.txt` — 실제 `fair_share_allocation` 포화/attrition probe (exit 0).

## NOT_RUN

- `python -B scripts/agent_obs_cli.py admission --refresh`: NOT_RUN — 설계 브리프의 strict write boundary; live 평가는 hysteresis/cache 상태를 기록할 수 있음.
- Gradle/test/서버 재시작/live provider 호출: NOT_RUN — 브리프 금지.
- central_exec_coordinator mutation 명령(claim/release): NOT_RUN — 설계 전용이며 프로토콜 참조로만 인용.
