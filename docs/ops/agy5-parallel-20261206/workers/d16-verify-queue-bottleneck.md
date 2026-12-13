# d16 — verify queue bottleneck 분석

## 결론(3줄 이내)

1. 중앙 `verifyQueue`는 실행기가 아니라 exact-postimage 티켓 저장소다. 실제 병목은 공유 checkout/18180 권한 아래 직렬화되는 heavy verification과 `chat_patch_verify_cycle` 통합 검증이다.
2. 5개 세션이 서로 다른 런타임 수정 wave를 동시에 끝내면 통합 검증은 선형으로 쌓인다. fresh PASS cycle p50 279.2초 기준 5개 약 23.3분, 20개 약 93.1분이다.
3. 판정은 **patch**: 새 큐/데몬을 만들지 말고 기존 batch resolve, exact dedupe, `reconcile-verify`, 단일 coop runner, compile 재사용을 조합해 파동 단위로 직렬 배치한다.

## 범위와 실행 제한

- 본 작업은 분석/보고 전용이다. 제품·스크립트 소스 수정, Gradle 실행, 서버 재시작, live provider 호출은 하지 않았다.
- 기존 receipt와 live tree의 읽기 전용 파일만 사용했다. receipt 스캔 원본 집계는 `var/agy5-parallel-poc/d16-verify-queue-bottleneck/receipt_scan.json`, 최종 기계판독 요약은 `var/agy5-parallel-poc/d16-verify-queue-bottleneck/summary.json`이다.
- central `enqueue-verify` mutation probe는 strict write boundary 때문에 실행하지 않았다. 대신 d13이 남긴 사전 격리 probe와 현재 코드의 공통 mutex 경로를 근거로 사용했다.

## 파이프라인 구조

1. `central_exec_coordinator enqueue-verify`는 claim owner, generation/run/task binding, packaged-path preimage, expected postimage를 검증한 뒤 티켓을 state에 append한다. 명령 실행은 없다. 같은 worker+binding+postimage만 dedupe한다: `scripts/central_exec_coordinator.py:681-728`.
2. coordinator는 `resolve-verify`에서 하나 이상의 `--ticket`을 받아 pending 티켓을 순회하며 verdict/resolvedAt/cycleId를 기록한다. resolved history는 최근 50개만 유지하고 pending는 unbounded다: `scripts/central_exec_coordinator.py:787-818`.
3. stale pending은 `reconcile-verify`로 worker death/pid reuse와 postimage divergence 또는 replacement coverage가 증명될 때 superseded로 정리할 수 있다: `scripts/central_exec_coordinator.py:821-882`.
4. `chat_patch_verify_cycle` worker role은 enqueue 후 멈추고, coordinator role만 singleton port authority를 잡는다: `scripts/chat_patch_verify_cycle.py:270-293`.
5. coordinator는 writer-check에서 pending을 수집하고, completed-edit postimage가 현재 live 파일과 정확히 같은 티켓만 matching 집합에 넣는다: `scripts/chat_patch_verify_cycle.py:407-434`.
6. 실제 통합 검증은 split-output Gradle build/test/bootJar, candidate, rollout, loopback health, browser proof 순서다. Gradle 호출에는 `--max-workers=2`가 있다: `scripts/chat_patch_verify_cycle.py:469-478`.
7. 모든 단계가 PASS면 coordinator는 선택된 ticket id들을 repeated `--ticket` 인자로 한 번의 `resolve-verify` 호출에 넣어 batch-resolve한다: `scripts/chat_patch_verify_cycle.py:1196-1206`.

## 동시성 판정

### outer verification 동시성

- coop verify 문서는 `.verify.lock`이 single heavy verifier lock이며 여러 writer가 있어도 heavy verifier는 한 번에 하나라고 명시한다: `scripts/coop_verify.py:16-25`.
- store layout도 `.verify.lock`을 single-flight execution lease로 정의하고, `receipts/<ticket>.json`은 durable execution receipt로 둔다: `scripts/coop_verify.py:50-58`.
- `run-once`는 VERIFYING 원자 claim을 만든 뒤 `.verify.lock`을 잡지 못하면 실행하지 않고 `DEFERRED verifier-busy`를 반환한다: `scripts/coop_verify.py:1218-1247`.
- 따라서 coop heavy verification의 설계상 최대 동시 실행 수는 **1**이다. receipt sweep에서도 617개 실행 구간의 최대 overlap은 1이었다: `var/agy5-parallel-poc/d16-verify-queue-bottleneck/receipt_scan.json:129-141`.

### common_verifier 동시성

- `common_verifier` 내부는 subprocess 하나를 blocking으로 실행하고 결과를 기록한다: `scripts/common_verifier.py:162-190`.
- 여러 declared command는 Python list comprehension 순서대로 실행된다: `scripts/common_verifier.py:346-352`.
- 즉 common_verifier 프로세스 안에는 worker pool/parallel command 실행이 없다. 외부가 여러 프로세스를 직접 띄우면 병렬이 가능하지만, coop rail을 통하면 위의 single heavy lease가 다시 1개로 제한한다.

### Gradle/test 동시성

- repo Gradle 설정은 daemon off, project parallel on, configure-on-demand on이다: `gradle.properties:4-7`.
- `chat_patch_verify_cycle`은 Gradle에 `--max-workers=2`를 전달한다. 이것은 Gradle task scheduling 상한이지 verification ticket 병렬화가 아니다: `scripts/chat_patch_verify_cycle.py:469-478`.
- build script에는 명시적으로 `toolbeltTest.maxParallelForks = 1`이 있고 일반 `Test`에는 `forkEvery = 256`만 있다: `build.gradle.kts:255-267`, `build.gradle.kts:1053-1057`. 루트 `:test`의 명시적 `maxParallelForks` opt-in은 발견하지 못했다.
- 결론적으로 내부 컴파일/테스트가 일부 병렬화돼도 outer admission은 coop 한 개 또는 port authority 한 개이므로 검증 티켓 자체는 병렬로 소비되지 않는다.

## 처리량 추정(existing receipts)

- coop receipts 617개: VERIFIED_PASS 339, FAILED 268, INVALIDATED 8, TIMEOUT 2. 전체 duration p50 38.1초, p90 130.9초, mean 57.7초, 직렬 p50 용량 약 94.6건/시간: `var/agy5-parallel-poc/d16-verify-queue-bottleneck/receipt_scan.json:25-34`.
- Gradle/coop 계열 466개: p50 41.8초, p90 126.2초, mean 55.5초, 직렬 p50 용량 약 86.1건/시간: `var/agy5-parallel-poc/d16-verify-queue-bottleneck/receipt_scan.json:46-55`.
- 최근 7일 coop 69개는 p50 63.6초로 더 느리며 직렬 p50 용량은 약 56.6건/시간이다: `var/agy5-parallel-poc/d16-verify-queue-bottleneck/receipt_scan.json:129-139`.
- `common_verifier` receipt는 4개뿐이라 low-n이지만 p50 268.6초, 직렬 용량 약 13.4건/시간이다. 이것은 큰 multi-command spec의 outer duration으로 해석해야 한다: `var/agy5-parallel-poc/d16-verify-queue-bottleneck/receipt_scan.json:36-45`.
- chat integration receipts 198개 중 PASS 88개의 end-to-end duration은 p50 275.0초, p90 370.1초, mean 245.8초다. fresh-build PASS 79개는 p50 279.2초, 직렬 용량 약 12.89 cycle/시간이다: `var/agy5-parallel-poc/d16-verify-queue-bottleneck/receipt_scan.json:282-320`.
- fresh PASS의 build 기록부만 보면 p50 111.2초지만 mean 244.3초로 outlier가 크다. 즉 build/test 외 candidate/rollout/health/browser proof도 end-to-end 지연의 큰 부분이다: `var/agy5-parallel-poc/d16-verify-queue-bottleneck/receipt_scan.json:312-320`.

## 파동 충돌 모델

독립적이고 incompatible한 final runtime postimage는 하나의 build로 batch-resolve할 수 없다. 이 경우 full integration service time p50 279.2초를 단순 직렬 모델로 적용하면:

| 동시 완료 units | full integration drain p50 | focused coop Gradle만 |
|---:|---:|---:|
| 5 | 약 23.3분 | 약 3.5분 |
| 20 | 약 93.1분 | 약 13.9분 |
| 100 | 약 465.3분(7.8시간) | 약 69.7분 |

해석 주의:

- 100은 현재 global cap 20 아래 동시 in-flight 한도를 넘는 이론 상한이지 현재 정책상 허용 wave가 아니다.
- focused coop Gradle 수치는 compile/focused test 중심이며 rollout/browser proof를 포함하지 않는다. `/chat` main runtime에 영향을 주는 작업은 full integration 시간을 봐야 한다.
- baseline의 5+ fleet 처리량은 13.2 PASS/h였다. 모든 PASS가 독립 runtime integration을 요구한다면 p50 fresh cycle 용량 12.89/h와 거의 같거나 초과한다. 하지만 실제 jobs 대부분은 read-only/docs/analysis이거나 packaged runtime change가 아니므로 이 비교는 worst-case 용량 판정이지 현재 workload의 보편 결론은 아니다.

## central queue 상태와 admission 위험

- 현재 central state는 claims 49, verifyQueue total 23, verified 21, superseded 1, pending 1이다. pending ticket `vq-1796209351977473-53064`의 age는 약 369,122초(102.5시간)이고 portAuth는 held가 아니다: `var/agy5-parallel-poc/d16-verify-queue-bottleneck/receipt_scan.json:476-497`.
- 이 오래된 pending 1건은 현재 실행 pressure보다 stale-ticket aging/reconciliation gap을 보여준다. exact postimage가 현재 live 상태와 달라지면 matching에서 제외되지만 pending row는 자동으로 사라지지 않으므로 기존 `reconcile-verify`로 정리해야 한다.
- d13의 사전 격리 probe는 100개 동시 claim-edit mutation 중 12개만 success하고 88개가 `state-lock-busy`였다고 기록한다: `docs/ops/agy5-parallel-20261206/workers/d13-coordinator-claim-contention.md:93-106`.
- 이 probe는 enqueue를 직접 측정한 것이 아니다. 다만 `enqueue-verify`도 같은 state mutex/reap/save 경로를 사용하므로 synchronized writer burst에서는 admission convoy가 생길 수 있다. `scripts/central_exec_coordinator.py:681-728`과 d13 비교의 이 한계는 유지한다.

## 최종 병목 판정

**조건부 YES.** read-only/docs/analysis wave, exact duplicate ticket, 하나의 최종 build로 모두 만족되는 ticket은 기존 dedupe/batch로 병목이 크지 않다. 반면 여러 세션이 서로 다른 packaged runtime 최종 상태를 동시에 완료하면 full integration lane이 선형 bottleneck이 된다. 중앙 queue 자체보다 실행 직렬화와 port authority가 1차 병목이며, state-lock admission은 2차 병목이다.

## 권고 — patch(기존 도구 조합)

1. **직렬화 유지:** 공유 checkout과 18180에 대해 concurrent runtime verification을 허용하지 않는다. coop `.verify.lock`과 central singleton port authority를 그대로 유지한다.
2. **배치 처리:** 한 coordinator cycle에서 현재 live postimage와 exact-match하는 모든 pending ticket을 모아 build/rollout/browser proof 한 번으로 검증하고 repeated `--ticket`으로 batch resolve한다. 이 메커니즘은 이미 있다.
3. **중복 제거:** enqueue 전 exact postimage dedupe와 coop `request --target-mode latest`의 same-intent merge를 사용한다. `impact`/inputSeal이 있는 durable ticket은 drift 후 affected checks만 다시 요청한다.
4. **stale 정리:** dead-worker 또는 superseded pending은 새 실행 대신 기존 `reconcile-verify`로 정리하고, pending age를 status/summary에 노출한다.
5. **파동 스케줄:** worker는 enqueue 후 종료하고, wave coordinator 하나가 backlog를 drain한다. 서로 다른 final state는 마지막 compatible batch 중심으로 합치고, incompatible state만 별도 cycle로 남긴다.
6. **narrow patch:** d13과 동일하게 central mutation lock 안의 reap/lookup 시간을 줄이고, cycle receipt에 matched/unmatched ticket reason을 기록한다. 새 queue/daemon/framework는 추가하지 않는다.

## NOT_RUN

- Gradle/test 실행: brief가 금지.
- 서버 재시작, live provider 호출: brief가 금지.
- central enqueue mutation probe: strict write boundary 때문에 실행하지 않음.
- live `reconcile-verify` 실행: 분석-only brief라 상태 mutation 불가.
