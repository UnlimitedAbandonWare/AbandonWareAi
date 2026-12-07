# D08 dispatcher/memsync/LIVE_STATE 감사

## 결론 (3줄 이내)
1. 만료된 `pid=null` pre-boot coordinator claim 42개가 남아 있고, dry-run reclaim은 0개다. 중복 방지 효과는 있으나 run 미확인을 active로 취급하는 래버니스 혼합이 있다.
2. `DELIVERY_UNKNOWN`은 post-boot/devin-sub에서 no-duplicate 상태로 잘 보존된다. 반면 memsync는 generic journal durable replay일 뿐 Devin channel status ingestion authority는 아니다.
3. 단일 managed Devin queue/admission rail은 singleton ticker + dispatcher scope/cap/cooldown 게이트로 확인된다. 다만 hard-coded 87/4 게이트와 stale cap 주석 드리프트가 남아 있다.

## 검증된 근거

### 1. expired pid=null coordinator claim
- 실측(read-only Python, exit 0): `claimsTotal=57`, `pidNull=50`, `expired=49`, `preBoot=49`, 그리고 `pidNull+expired+preBoot+runBound=42`.
- `python -B scripts/central_exec_coordinator.py reap-stale --verify-runs --dry-run` exit 0: `reapedCount=0`, `heldAmbiguousCount=28`, `liveCount=29`.
- 42개 교집합의 run state는 `NEEDS_CONFIRM=21`, `PENDING=19`, `RUNNING=2`였다. 전체 pid=null에서는 `PENDING=19/RUNNING=10`이 active_run으로 분류됐다.
- positive: coordinator는 lock 직렬화와 “expiry alone never strips a bound writer” 원칙을 명시한다(`scripts/central_exec_coordinator.py:8-12`); `unknown` PID는 사망 증거가 아니다(`scripts/central_exec_coordinator.py:97-106`).
- negative: `_owner_live`는 runId가 있고 상태가 terminal이 아니면 무조건 live로 본다(`scripts/central_exec_coordinator.py:217-219`). lookup이 `None`이어도 terminal set에 없으므로 live가 된다.
- negative/counterexample: inspection은 run 상태를 TTL보다 먼저 검사해 `remote_run_unconfirmed`를 `HOLD_AMBIGUOUS`로 둔다(`scripts/central_exec_coordinator.py:1013-1029`). 따라서 42개가 만료+preboot+pid=null이어도 reclaim 0이다.
- post-boot inventory는 `liveCentralClaims=41`을 보고했으나 central verify-runs dry-run은 `active_run/live=29`, `HOLD_AMBIGUOUS=28`이었다. 이 차이는 `_owner_live` 호출이 ambiguity를 active protection으로 끌어올리기 때문이다(`scripts/post_boot_checkpoint_resume.py:856-887`).

### 2. DELIVERY_UNKNOWN preservation
- 실측(`python -B scripts/post_boot_checkpoint_resume.py --json`, exit 0): `runsTracked=1161`, run 기준 `DELIVERY_UNKNOWN=444`, `resumableRuns=0`.
- 444개 모두 action은 `reconcile-exact-run-before-any-retry`였고 boot classification은 `PRE_BOOT_DELIVERY_UNKNOWN=390`, `DELIVERY_UNKNOWN=50`, `DELIVERY_UNKNOWN_POST_BOOT=4`였다.
- positive: post-boot는 `NEEDS_CONFIRM`/`DELIVERY_UNKNOWN`과 PRE/POST boot class를 정의하고(`scripts/post_boot_checkpoint_resume.py:54-65`, `:80-82`, `:210-216`), exact reconcile/no-duplicate protection을 부여한다(`scripts/post_boot_checkpoint_resume.py:1399-1418`, `:1514-1515`).
- positive: devin-sub은 uncertain native dispatch를 `DELIVERY_UNKNOWN`으로 두고(`C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:1126-1130`), exact confirmed receipt로만 회복한다(`C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:3392-3425`).
- positive: memsync journal은 append+fsync와 `CommitUncertain` rollback/replay 경계가 있고(`scripts/memsync.py:563-600`), progress commit point는 journal fsync다(`scripts/memsync.py:1604-1643`). 테스트 코드는 uncertain append의 exact replay가 같은 receipt/한 row를 유지함을 보여준다(`scripts/test_memsync_multi_agent.py:361-383`, 실행은 NOT_RUN).
- negative/counterexample: memsync에는 `DELIVERY_UNKNOWN` literal이 없고 channel merge는 grok/dot/codex만 읽고 devin sender를 skip한다(`scripts/memsync.py:19-21`, `:731-743`). 따라서 `devin -> grok | DELIVERY_UNKNOWN` channel line만으로는 memsync가 delivery authority가 될 수 없다.

### 3. single-queue devin_dispatch admission
- LIVE_STATE는 managed queue 단일화(`data/agent-handoff/LIVE_STATE.md:52`)와 cap 20/standingTarget 20/hard 20, CPU·RAM>=4GB·cooldown·file-disjoint admission을 요구한다(`data/agent-handoff/LIVE_STATE.md:12`, `:17-38`).
- live config 확인: `maxConcurrent=20`, `freeMaxConcurrent=20`, `hardCapAbsolute=20`, `maxStartsPerTick=4`, `minFreeRamGB=4` (`C:/Users/nninn/grokbot-tools/devin-dispatch/dispatch.config.json:2-8`, `:98-104`).
- positive: dispatcher는 `-Brief`/`-Watch`가 같은 singleton lock을 사용하고(`C:/Users/nninn/grokbot-tools/devin-dispatch/devin_dispatch.ps1:200`, `:1980-2030`), pinned scope 및 lease overlap을 admission에서 거부한다(`C:/Users/nninn/grokbot-tools/devin-dispatch/devin_dispatch.ps1:2101-2152`).
- positive: devin-sub은 기존 devin_dispatch admission/cap/RAM/cooldown rail을 경유하고(`C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:8-14`), ticker byte0이 sole queue-mutation authority다(`C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:2139-2187`). pending은 priority/recovery/foreground/createdAt 순으로 정렬되고(`:1978-1987`), durable `DISPATCHING` claim이 선행한다(`:2042-2065`).
- negative/counterexample: `Get-FreeLaunchGate`는 CPU>=87/RAM<4를 hard-code한다(`C:/Users/nninn/grokbot-tools/devin-dispatch/devin_dispatch.ps1:423-438`). 현재 config와 같지만 config 변경이 반영되지 않는다.
- drift counterexample: LIVE_STATE가 fallback `$HardCap=999`를 경고하지만(`data/agent-handoff/LIVE_STATE.md:33`) 실제 hard clamp는 config의 20이다. devin_sub header도 cap 10이라고 쓰지만(`C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:8-14`) 현재 config는 20이다(`C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.config.json:2`).

## 권고(상세는 summary.json)
- P1: central claim ownerLiveness와 runDeliveryState를 분리하고, unknown/missing run state를 active로 취급하지 않는다.
- P1: 42개 expired pre-boot pid=null claim을 exact run receipt/provider 상태로 reconcile한 후에만 terminal/not_started를 release한다. unconfirmed delivery는 TTL alone으로 삭제하지 않는다.
- P2: aged HOLD_AMBIGUOUS report/operator release token을 추가한다.
- P2: memsync의 Devin status skip을 문서화하거나 redacted exact delivery line whitelist를 정의한다.
- P3: dispatcher hard-coded 87/4/8 게이트를 config-driven으로 만들거나 drift test로 고정한다.

## NOT_RUN
- Gradle/build/server restart: 브리프가 금지.
- memsync tick: shared-memory 쓰기라 strict write boundary 위반.
- central reap-stale non-dry-run: foreign claim mutation 금지.
- memsync unit test 실행: 근거 파일은 읽었으나 acceptance가 요구하지 않아 실행하지 않음.
