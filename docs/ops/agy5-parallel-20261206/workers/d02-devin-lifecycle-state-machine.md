# d02 — Devin lifecycle state machine

## 결론 (3줄 이내)
Devin lifecycle은 fleet `READY→SUBMITTING→ACTIVE`, devin_sub `PENDING→DISPATCHING→RUNNING→DONE/NEEDS_CONFIRM`, dispatcher `reservation→child→release`의 3층이다.
완료 슬롯은 native lock 즉시 해제가 정상이지만 devin_sub/fleet은 각각 ticker와 fleet advance가 다시 돌아야 재사용된다.
340(또는 artifact상 333) READY의 주 정체는 “죽은/없는 fleet supervisor + 0 admission + global headroom 오계산 + RUNTIME_REVIEW 순환 대기”이다.

## 입력과 한계

- 캠페인 고정 사실: 7일 87 fleets / 1393 jobs, PASS 462 / READY-never-started 340 / FAIL 67 / NO_RESULT 72, queue wait p50 335s/p90 10279s/max 31161s (`docs/ops/agy5-parallel-20261206/CAMPAIGN.md:16-23`).
- 그런데 공유 artifact는 stage `READY=333`이다 (`var/agy5-parallel-poc/baseline/baseline_7d.json:16-18`). 340 vs 333 차이 7은 별도 계수 reconciliation이 필요하다.
- 브리프상 `scripts/devin_sub.py`는 repo에 없다. 실제 canonical bridge는 `C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py`이며 repo 측 호출자가 이를 지정한다 (`scripts/devin_offload_cli.py:32`; `C:/Users/nninn/grokbot-tools/devin-dispatch/devin_dispatch.ps1:904-917`).
- 본 작업은 분석 전용이다. Gradle, 서버 재시작, live provider call, product/script source edit는 실행하지 않았다.

## Lifecycle state diagram

Mermaid 원본: `var/agy5-parallel-poc/d02-devin-lifecycle-state-machine/state_machine.mmd`

```mermaid
stateDiagram-v2
    [*] --> READY
    READY --> SUBMITTING
    SUBMITTING --> ACTIVE
    SUBMITTING --> CLAIM_WAIT
    CLAIM_WAIT --> READY
    SUBMITTING --> REGISTRATION_HOLD
    SUBMITTING --> SUB_PENDING
    SUB_PENDING --> SUB_DISPATCHING
    SUB_PENDING --> SUB_PENDING
    SUB_DISPATCHING --> SUB_RUNNING
    SUB_RUNNING --> SUB_DONE
    SUB_RUNNING --> SUB_NEEDS_CONFIRM
    ACTIVE --> REVIEW
    ACTIVE --> NO_RESULT
    REVIEW --> RUNTIME_REVIEW
    RUNTIME_REVIEW --> PASS
    REVIEW --> RELEASE_PENDING
    RELEASE_PENDING --> PASS
    RELEASE_PENDING --> FAIL
    REVIEW --> PASS
    REVIEW --> FAIL
    REVIEW --> READY
    READY --> SOL_ACTIVE
    ACCESS_HOLD --> SOL_ACTIVE
    SOL_ACTIVE --> PASS
    SOL_ACTIVE --> FAIL
    SOL_ACTIVE --> SOL_DELIVERY_HOLD
    PASS --> [*]
    FAIL --> [*]
```

## 전이 앵커

1. **seed/launch**: 새 fleet job은 seed가 아니면 `READY`, seed면 `ACTIVE`로 시작한다 (`scripts/devin_fleet_progress.py:1391-1395`).
2. **fleet admission**: `READY`는 dependency/finding/scope-overlap과 slot 여유를 통과해야 `SUBMITTING`이 된다 (`scripts/devin_fleet_progress.py:1207-1218,1242-1322`).
3. **source claim**: edit job은 delegation 전에 central `claim-edit`를 얻는다; overlap/conflict면 delegation하지 않는다 (`scripts/devin_fleet_orchestrate.py:189-211`; `scripts/central_exec_coordinator.py:429-491`).
4. **registration queue**: devin_sub `delegate`는 managed brief와 durable record를 만들고 `PENDING`으로 저장한 뒤 ticker를 확보한다 (`C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:2878-2919,2933-2947`).
5. **devin_sub admission**: 단일 `tick.lock` owner만 queue mutation을 하고, priority/recovery/createdAt 순으로 정렬해 `PENDING→DISPATCHING`을 만든다 (`devin_sub.py:1579-1590,1978-1987,2042-2065`).
6. **native dispatcher**: dispatcher는 scope/model/capacity/RAM/CPU/conflict를 통과한 뒤 run reservation을 artifact보다 먼저 게시하고 child PowerShell을 시작한다 (`devin_dispatch.ps1:3080-3204,3329-3348,3892-3901`).
7. **run terminal**: child는 runner receipt와 stdout verdict를 바탕으로 `DONE/PARTIAL/HOLD/FAILED/EXITED_UNVERIFIED/TIMEOUT`을 결정한다 (`devin_dispatch.ps1:3652-3658,3774-3813`).
8. **native release**: child finalizer가 owned reservation delete를 시도하고 실패하면 verdict를 `*_STOP_UNCONFIRMED`로 낮춘다 (`devin_dispatch.ps1:3829-3837`).
9. **devin_sub observe**: ticker는 `verdict.txt` 또는 pid 종료를 보고 정확한 result receipt가 `DONE`일 때만 record를 `DONE`, 아니면 `NEEDS_CONFIRM`으로 바꾼다 (`devin_sub.py:1456-1513`).
10. **fleet collect**: fleet은 exact run id status/result를 읽어 terminal+returned면 `REVIEW`, terminal인데 result가 없으면 `NO_RESULT`로 둔다 (`scripts/devin_fleet_progress.py:902-977`).
11. **acceptance/verify**: exact receipt는 PASS/FAIL 규칙을 따르고, runtime edit은 accepted DONE verifier가 없으면 `RUNTIME_REVIEW`에 머문다 (`scripts/devin_fleet_progress.py:773-794,985-998`; `devin_sub.py:3698-3856`).
12. **edit lease release**: runtime 변경은 `enqueue-verify` 후 central `release-edit`를 하며 generation/run/task/pid를 검증한다 (`scripts/devin_fleet_progress.py:1150-1180`; `scripts/central_exec_coordinator.py:675-722,587-643`).
13. **reassign**: context replacement는 terminal 실패 edit lease를 해제한 뒤 `READY`로 되돌리고, hybrid fallback은 적합 job을 SOL 6.2로 실행/검증해 `PASS/FAIL/SOL_DELIVERY_HOLD`를 기록한다 (`scripts/devin_fleet_progress.py:1004-1047,1491-1622,1431-1466`).

## 완료 슬롯이 재사용 전에 기다리는 위치

- **native dispatcher slot**: 정상 경로에서는 child finalizer가 verdict 기록 전에 reservation을 지우므로 대기는 child finalizer 내부 시간뿐이다 (`devin_dispatch.ps1:3829-3837,3861-3866`). 실패하면 lock이 남고 terminal marker 또는 timeout/no-owner가 입증될 때까지 stale prune 대상이 된다 (`devin_dispatch.ps1:2560-2624`).
- **devin_sub slot**: child가 끝나도 record는 다음 ticker refresh까지 `RUNNING`으로 남는다. live/drain이 있으면 ticker delay cap은 30초이고, 아니면 exponential backoff가 `poll*8` 또는 configured max까지 간다 (`devin_sub.py:1456-1513,2270-2336`).
- **fleet slot**: fleet은 `ACTIVE/UNOBSERVED/SUBMITTING`을 occupied로 계산하므로 fleet `advance`가 다시 실행돼 terminal outcome을 PASS/FAIL로 바꿔야 슬롯이 비게 된다 (`scripts/devin_fleet_progress.py:1242-1262,1997-2027`).

## READY 정체 지점

### SP1 — fleet supervisor가 없거나 heartbeat만 오래된 `RUNNING`
- 현재 tree 보조 scan에서 45개 fleet이 333개 READY-never-started(no run_id)를 보유했다 (`var/agy5-parallel-poc/d02-devin-lifecycle-state-machine/ready_supervisor_scan.json:3-4`).
- supervisor state missing 5, status RUNNING 34, HOLD 6, wait reason `ready_or_submitting` 37이다 (`ready_supervisor_scan.json:5-34`).
- 예시 heartbeat는 122.65–163.0시간 지났는데도 status가 RUNNING으로 남아 있다 (`ready_supervisor_scan.json:67-169`).
- 코드상 READY는 스스로 진행하지 않고 외부 `advance/take_handoff` loop만 tick을 호출한다 (`scripts/devin_fleet_progress.py:1923-1994,1997-2027`).

### SP2 — effective admission 0 또는 budget 없음
- `effectiveSlots<=0`이면 `submit` 자체를 건너뛰고 `budgetYielded`만 세운다 (`scripts/devin_fleet_progress.py:1783-1795`).
- provider headroom 0, RAM 부족, CPU hard wait는 모두 effective 0/축소 사유다 (`scripts/devin_fleet_supervisor_helper.py:941-966`).
- 보조 scan은 READY 333 중 hostBudgetReason 없음 216, `headroom_ok` 69, `cpu_wait` 42, `cpu_soft_throttle` 6을 보였다 (`ready_scan.json:88-143`). `headroom_ok`인데도 남은 다수는 결국 supervisor 미지속/다른 slot 점유와 함께 봐야 한다.

### SP3 — global capacity/peer occupancy 오계산으로 queue inflation
- 캠페인 확정 defect B1: non-`D:\auto\공사` fleet은 `peer_occupied=0`을 쓰고, capacity reader는 global ramp CAP을 반환한다. 그래서 각 fleet이 headroom을 과대계산해 단일 dispatcher queue를 부풀린다 (`docs/ops/agy5-parallel-20261206/CAMPAIGN.md:25-32`).
- 코드 앵커는 `peer_occupied` 조건부 계산과 global cap 해석이다 (`scripts/devin_fleet_progress.py:1767-1781`; `scripts/devin_fleet_supervisor_helper.py:576-614,903-912`).

### SP4 — RUNTIME_REVIEW 순환 대기
- runtime edit은 accepted DONE verifier가 없으면 `RUNTIME_REVIEW`에 고정된다 (`scripts/devin_fleet_progress.py:985-991`).
- 그런데 verifier launch는 `ready_for_review(jobs)`가 true일 때만 `advance_sol_review`로 이어지고, `ready_for_review`는 모든 stage가 FINISHED여야 한다 (`scripts/devin_fleet_progress.py:1124-1129,1803-1809,749-757`).
- `RUNTIME_REVIEW`는 FINISHED가 아니므로 외부/manual verify가 없으면 fleet 내부 논리만으로는 verifier가 시작되지 않는다. baseline에도 `RUNTIME_REVIEW=27`이 있다 (`var/agy5-parallel-poc/baseline/baseline_7d.json:52-54`).

### SP5 — NO_RESULT의 generic reassignment 부재
- terminal이지만 returned/proven result가 없으면 `NO_RESULT`다 (`scripts/devin_fleet_progress.py:973-977`).
- `receipt_outcome`은 result가 없거나 상태가 맞지 않으면 None을 반환하고, replacement는 context overflow/persistent-quality 등 좁은 조건에서만 발생한다 (`scripts/devin_fleet_progress.py:773-777,1004-1047`).
- baseline `NO_RESULT=72`다 (`var/agy5-parallel-poc/baseline/baseline_7d.json:32-34`).

### SP6 — campaign PENDING은 만료 제외
- non-campaign PENDING만 `pendingMaxAgeHours` 후 `stale_pending_expired`가 되고 campaign record는 명시적으로 제외된다 (`devin_sub.py:1882-1915`).
- cap/cpu/model/free admission wait은 다시 `PENDING`으로 저장되므로 campaign lane은 capacity 회복이나 외부 재배정이 없으면 무기한 기다릴 수 있다 (`devin_sub.py:1102-1125,2037-2096`; `devin_dispatch.ps1:3179-3194`).

### SP7 — release/registration 잔여 상태
- `release-edit` mismatch denial은 `RELEASE_PENDING`을 만들고 fleet tick이 있어야만 재시도된다 (`scripts/devin_fleet_progress.py:992-996,1150-1161`; `scripts/central_exec_coordinator.py:587-643`).
- 보조 scan에는 `RELEASE_PENDING=2`, `SUBMITTING=1` 잔여가 있다 (`ready_scan.json:59-65`).

## 권고

**patch** (단, 340 vs 333 계수는 **needs-evidence**).

1. READY를 가진 manifest는 live supervisor heartbeat 또는 explicit reap/reassign을 강제한다. stale `status=RUNNING` 문자열만으로 생존을 인정하지 않는다.
2. campaign B1부터 patch한다: global provider cap이 아니라 observed peer headroom을 모든 fleet가 같은 기준으로 사용하게 한다.
3. runtime edit terminal 직후 exact verifier를 fleet 전체 FINISHED와 무관하게 시작하거나, 외부 resolver owner를 명시한다.
4. NO_RESULT에는 bounded exact-recovery 후 reassign/escalate 정책을 추가한다.
5. 340 READY-never-started 주장과 `baseline_7d.json` READY=333의 차이 7을 fleet_measure 계산식 또는 artifact 생성 시점 기준으로 reconcile한다.

## 산출물

- Machine summary: `var/agy5-parallel-poc/d02-devin-lifecycle-state-machine/summary.json`
- Mermaid: `var/agy5-parallel-poc/d02-devin-lifecycle-state-machine/state_machine.mmd`
- READY scan: `var/agy5-parallel-poc/d02-devin-lifecycle-state-machine/ready_scan.json`
- Supervisor scan: `var/agy5-parallel-poc/d02-devin-lifecycle-state-machine/ready_supervisor_scan.json`
