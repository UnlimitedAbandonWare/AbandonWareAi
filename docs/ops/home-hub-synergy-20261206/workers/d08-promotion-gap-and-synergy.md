# D08 격리 검증 → 18180 승격 갭 및 시너지

## 결론 (3줄)

1. candidate `19950` PASS는 격리 증거일 뿐 `18180` 승격이 아니다. 라이브 변경은 coordinator 권한 아래 exact JAR/매니페스트/incumbent SHA를 다시 고정한 `--promote-prepared`로만 끝내야 한다.
2. 피어 보호는 central claim/verifyQueue, source-edit lease, cooperative writer, runtime operation lock, PID/포트 소유권, graceful drain의 순서로 이미 설계돼 있다. 외래 PID·Caddy·타 writer는 종료하거나 지우지 않는다.
3. 운영자 브라우저 세션 보존은 승격 게이트가 아니라 승격 후 `verify-only`로 별도 증명한다. 본 실행은 분석과 fake 단위테스트만 했고 실제 `18180` 승격은 `NOT_RUN`이다.

## 확인된 사실

| 영역 | 분류 | 검증된 사실과 근거 |
| --- | --- | --- |
| 격리-승격 갭 | `CONFIRMED_GAP` | 역할 포트는 main `18180`, dev `18190`, candidate `19950`이다. candidate는 시작 후 readiness/browser 검증을 하고 `finally`에서 종료하므로 main을 바꾸지 않는다. `run/g2-runtime/manage.py:11`, `run/g2-runtime/manage.py:968-975`. candidate/dev에는 loopback과 임시 메모리 H2가 들어가지만 main에는 적용되지 않는다. `run/g2-runtime/manage.py:800-804`. D04도 byte-current만으로 중앙 승격을 증명할 수 없고 중앙 검증 완료 fleet promotion이 0건이라고 분리했다. `docs/ops/home-hub-synergy-20261206/workers/d04-devin-fleet-history-audit.md:35-47` |
| 중앙 권한 | `PRESENT_COORDINATOR_ONLY` | central coordinator는 source-edit claim, 직렬 port-restart authority, verify queue를 직렬화하고 worker는 authority를 얻지 못해 `enqueue-verify`만 한다. `scripts/central_exec_coordinator.py:2-12`, `scripts/central_exec_coordinator.py:731-750`. cycle도 worker를 큐로 보내고 coordinator만 `acquire-port-auth`한다. `scripts/chat_patch_verify_cycle.py:270-293`. `manage.py promote`는 coordinator role/fence/ancestor 확인 없이 실패한다. `run/g2-runtime/manage.py:89-95`, `run/g2-runtime/manage.py:1724-1727` |
| exact 후보 고정 | `PRESENT_PINNED` | prepared receipt는 cycle id/target/mode/PASS, JAR·manifest·incumbent SHA, gate test 수, source provenance, candidate browser report를 다시 검증한다. `scripts/chat_patch_verify_cycle.py:672-706`. CLI는 `--promote-prepared`에 exact candidate와 incumbent/manifest 해시를 요구하고 session 옵션을 배제한다. `scripts/chat_patch_verify_cycle.py:1351-1369`. rollout은 exact jar와 manifest pin을 `manage.py promote`로 전달한다. `scripts/chat_patch_verify_cycle.py:936-953`. manage는 incumbent와 staged manifest hash를 다시 확인한다. `run/g2-runtime/manage.py:207-213`, `run/g2-runtime/manage.py:1724-1732` |
| 소스·빌드 정체성 | `PRESENT` | release gate 3종이 기본 selector다. `scripts/chat_patch_verify_cycle.py:22-24`. secret-like 파일은 fingerprint에서 제외하고 source/package digest를 계산한다. `scripts/chat_patch_verify_cycle.py:112-149`. Gradle은 offline/no-daemon/split-output/init-script/focused `:test` + `:bootJar`로 고정된다. `scripts/chat_patch_verify_cycle.py:469-478`. 빌드 전후 source/head가 달라지면 실패하고, XML에서 요청 selector와 실패 0을 요구하며, jar의 git.properties/buildId를 대조한다. `scripts/chat_patch_verify_cycle.py:753-786` |
| 피어 writer 보호 | `PRESENT_FAIL_CLOSED` | rollout 전후 writer-check는 central claims, source-edit leases, cooperative writers를 검사하고 겹치는 active/expired writer를 active-writer로 중단한다. `scripts/chat_patch_verify_cycle.py:304-359`. 무관한 경로만 non-blocking으로 무시하고 runtime 영향 경로는 차단한다. `scripts/chat_patch_verify_cycle.py:380-404`. cycle 자신도 rollout 동안 source-edit lease를 잡고 종료 시 해제한다. `scripts/chat_patch_verify_cycle.py:438-467` |
| 런타임 피어/프로세스 보호 | `PRESENT_IDENTITY_GRACEFUL` | runtime operation lock은 동시 manage 작업을 직렬화한다. `run/g2-runtime/manage.py:134-148`. 프로세스 정체성은 pid/created/exe/commandHash 비교이며 PID 숫자만이 아니다. `run/g2-runtime/manage.py:127-132`. graceful stop은 검증된 private console 신호를 쓰고, Caddy는 protected image라서 종료 대상에서 제외된다. `run/g2-runtime/manage.py:308-319`, `run/g2-runtime/manage.py:476-477`. PID reuse/identity-unproven은 종료 실패로 처리한다. `run/g2-runtime/manage.py:371-418`. main preflight는 18180-18182 소유권을 보고 foreign을 중단 사유로 반환한다. `run/g2-runtime/manage.py:1200-1224` |
| 무회귀 컷오버와 롤백 | `PRESENT_TRANSACTIONAL` | promotion은 build 시각과 기존 listener를 검증하고 candidate를 먼저 통과시킨 뒤 transaction에 previous selection을 기록한다. `run/g2-runtime/manage.py:1325-1334`, `run/g2-runtime/manage.py:1389-1409`. graceful stop/start/readiness/health/browser proof 중 실패하면 이전 릴리스를 복구하고, 정상 시에만 current/transaction complete를 쓴다. `run/g2-runtime/manage.py:1411-1458`. 복구 경로와 ensure 재개 경로도 있다. `run/g2-runtime/manage.py:1461-1485`, `run/g2-runtime/manage.py:1573-1614` |
| 공개 `/chat` 증거 | `PRESENT_EXACT_BUILD` | manage browser verify는 boot jar의 buildId를 actuator와 대조하고 공개 URL 또는 role URL로 Playwright 증거를 받는다. `run/g2-runtime/manage.py:986-1047`. cycle은 main rollout의 browser proof가 PASS이고 exact jar/buildId인지 확인한 뒤에만 health/browser PASS로 기록한다. `scripts/chat_patch_verify_cycle.py:1171-1192`. `publicReleaseGap`은 MATCH/CONTENT_MATCH와 PUBLIC_STALE을 구분한다. `scripts/chat_patch_verify_cycle.py:1124-1132` |
| 브라우저/운영자 세션 | `POST_PROMOTION_SEPARATE` | `verify-only`는 build/restart를 건너뛰고 health+browser만 실행한다. `scripts/chat_patch_verify_cycle.py:1144-1145`, `scripts/chat_patch_verify_cycle.py:1303-1304`. cycle은 browser profile/channel/operator-auth 옵션을 verifier로 전달할 수 있다. `scripts/chat_patch_verify_cycle.py:1020-1025`, `scripts/chat_patch_verify_cycle.py:1312-1317`. 그러나 pinned prepared promotion은 이런 session 옵션을 배제하므로, 세션 보존은 승격 후 비변경 verify-only로 증명해야 한다. `scripts/chat_patch_verify_cycle.py:1351-1359` |
| 홈허브 표면 커버리지 | `COVERAGE_GAP_SUPPLEMENT_REQUIRED` | manage의 필수 asset 목록은 g2-connect 자산뿐이고 readiness는 `/chat`와 g2-connect/자산 해시를 본다. `run/g2-runtime/manage.py:20`, `run/g2-runtime/manage.py:923-966`. 반면 홈허브에는 Fold6/Meta/Lens/Conversate/Nova와 g2-hub/g2-display/g2-agent가 있다. `docs/ops/home-hub-synergy-20261206/workers/d13-mrbd-surfaces-and-lens-audit.md:13-18`, `docs/ops/home-hub-synergy-20261206/workers/d15-even-g2-pages-and-csp-audit.md:13-16`. 따라서 `/chat` proof만으로 전체 홈허브 무회귀를 주장하면 안 된다. |

## 무회귀 격리 → 18180 승격 체크리스트

| ID | 게이트 | PASS 조건 | 실패 시 |
| --- | --- | --- | --- |
| D08-00 | 역할 | 실행 주체가 coordinator다. worker면 `enqueue-verify`까지만 하고 종료한다. direct `manage.py promote` 우회 금지. | worker/direct 시도는 승격하지 않음 |
| D08-01 | 입력 고정 | base commit/HEAD, source+package digest, postimage map, gate+추가 focused selector, candidate JAR SHA, incumbent SHA, manifest SHA를 기록한다. secret-like 파일은 열지 않는다. | 하나라도 없으면 중단 |
| D08-02 | prepare-only | `python -B scripts/chat_patch_verify_cycle.py --target main --prepare-only`가 PASS하고 receipt의 `preparedCandidate`가 있다. 이 PASS는 후보 증거일 뿐 live 증거가 아니다. | main 무변경으로 종료 |
| D08-03 | 피어 writer quiesce | central claims/source leases/coop writers 중 rollout fence와 겹치는 active writer가 없다. 무관한 피어는 건드리지 않고 진행한다. expired lease는 approved reclaim 후 재확인한다. | active/expired conflict면 HOLD |
| D08-04 | 포트/런타임 소유권 | `main-preflight`가 owned 또는 free이고 foreign/recoveryPending이 아니다. operation lock은 기다리되 강제 해제하지 않는다. | foreign-pid/operation-busy/manual-stop/access-boundary면 중단 |
| D08-05 | 승격 직전 재검증 | 준비 receipt, source digest/HEAD, staged JAR, manifest, candidate browser report, incumbent가 모두 처음 pin과 같다. | drift면 promote 금지 |
| D08-06 | exact promotion | `python -B scripts/chat_patch_verify_cycle.py --target main --promote-prepared <cycle-id> --expected-jar-sha256 <candidate-sha256> --expected-incumbent-sha256 <main-sha256> --expected-manifest-sha256 <manifest-sha256>`만 사용한다. 재빌드/다른 JAR/직접 stop-start 금지. | 명령 불일치 시 승격 아님 |
| D08-07 | graceful 컷오버 | `--require-graceful`이 effective 하고 private console 확인 후 drain한다. `Stop-Process`, force fallback, Caddy/foreign/dangling descendant 강제 종료를 하지 않는다. | graceful unavailable/draining이면 병렬 재시도 없이 recovery 완료 대기 |
| D08-08 | readiness/health 무회귀 | 양쪽 Tomcat 시작, PID-bound listeners, `/chat` composer, exact asset hashes, g2-connect assets, actuator health가 확인된다. 기존 degraded는 동일 상태까지만 허용하고 새로운 DOWN/OUT_OF_SERVICE는 rollback이다. | 실패 시 자동 rollback 결과를 확인 |
| D08-09 | 공개 `/chat` exact proof | 공개 browser verify PASS, freshness true, heartbeat match true, exact buildId/JAR SHA가 일치하고 `publicReleaseGap`이 MATCH 또는 CONTENT_MATCH다. 필요하면 chat smoke/3-answer live trace를 gate에 추가한다. | PUBLIC_STALE/NOT_OBSERVED는 DONE 아님 |
| D08-10 | 피어 세션·큐 close | 빌드 시작 전에 존재하고 postimage가 정확히 맞은 ticket만 resolve한다. 빌드 중 들어온 ticket과 다른 worker의 ticket은 pending으로 남긴다. authority/rollout lease를 해제한다. | 누락 해제나 과잉 resolve면 PARTIAL |
| D08-11 | 운영자 브라우저 세션 | 세션 보존이 요구되면 승격 후 `verify-only`로 `--user-data-dir`, `--browser-channel`, `--require-operator-auth`를 전달해 `SESSION_REUSED`를 관측한다. 이 단계는 mutate하지 않는다. | REAUTH_REQUIRED/미관측이면 세션 보존 PASS 아님 |
| D08-12 | 홈허브 표면 팬아웃 | `/chat` 외 D13/D14/D15 표면의 HTTP/browser/visual 증거를 별도 표에 남긴다. manage.py 기본 readiness가 이들을 모두 덮지 않으므로 누락분은 `NOT_RUN`이라고 적는다. | 표면 미검증을 전체 PASS로 봉인 금지 |
| D08-13 | 증거 봉인 | receipt, transaction/current/attest-main, browser report, failure-bundle(실패 시) 경로와 해시를 남긴다. | 증거 없으면 완료 주장 금지 |

## 시너지 해석

- **D04와의 연결**: D04는 strict edit 완료와 실제 승격이 분리되며 byte-current도 중앙 검증이 아니라고 확인했다. D08 체크리스트는 이를 막기 위해 “receipt exact hash + publicReleaseGap + verifyQueue ticket 범위”를 완료 조건으로 요구한다. `docs/ops/home-hub-synergy-20261206/workers/d04-devin-fleet-history-audit.md:35-47`
- **D06과의 연결**: 오래된 journal/lease는 false friction을 만들지만, 실제 lease/claim 소유권이 불완전하면 기존 차단을 유지해야 한다. D08은 피어 보호를 위해 stale 기록을 삭제하는 대신 active/expired를 분류하고 approved reclaim 후 재확인한다. `docs/ops/home-hub-synergy-20261206/workers/d06-stale-journal-lease-friction.md:5-7`, `docs/ops/home-hub-synergy-20261206/workers/d06-stale-journal-lease-friction.md:18-21`
- **D07과의 연결**: D07은 live `/chat` 종단 간 재현이 NOT_RUN이다. 분류기 수정이 생겨도 isolated PASS만으로는 사용자 표면이 바뀌지 않으므로, 본 체크리스트의 exact promotion과 공개 proof가 있어야 제품 수정 완료로 볼 수 있다. `docs/ops/home-hub-synergy-20261206/workers/d07-query-risk-false-positive.md:26-28`
- **D13/D14/D15와의 연결**: manage.py readiness는 `/chat`와 g2-connect 자산을 강하게 증명하지만 Fold6 companion, MRBD/Lens, g2-hub/display/agent의 전체 표면을 대신하지 않는다. 홈허브 무회귀는 표면별 보조 증거를 요구한다. `docs/ops/home-hub-synergy-20261206/workers/d14-fold6-companion-control-audit.md:19-23`

## 이번 실행에서 검증한 것

- `python -B scripts/chat_patch_verify_cycle.py --target main --dry-run` → exit `0`. role `coordinator`, helper 4종 present, 단계는 preflight→authority→writer-check→port-inspect→build→candidate→rollout→health→browser→receipt로 출력됐다. dry-run은 plan을 출력하고 실행 전에 반환한다. `scripts/chat_patch_verify_cycle.py:1375-1380`
- 첫 시도 `python -B -m unittest ...` → exit `1`, `central_exec_coordinator`/`vibe_chat_autorefresh` import 오류 10건. 직접 스크립트 경로로 고쳐 실행한 `python -B scripts/test_chat_patch_verify_cycle.py <16 selected tests>` → exit `0`, `Ran 16 tests ... OK`. 이 테스트 파일은 subprocess/HTTP를 fake하고 live port/Gradle/network를 사용하지 않는다고 명시한다. `scripts/test_chat_patch_verify_cycle.py:1-7`
- 통과한 selected 테스트는 prepared exact promotion, worker queue routing/enqueue, active-writer/foreign-pid 차단, free-main recovery ordering, smoke/live trace promotion gate, writer/source drift hold, pre-build ticket only resolution, candidate lock hold, expired lease hint, stale asset/heartbeat rejection, graceful lock wait, public verification rollback, delayed shutdown recovery다. 대표 앵커: `scripts/test_chat_patch_verify_cycle.py:196-247`, `scripts/test_chat_patch_verify_cycle.py:359-390`, `scripts/test_chat_patch_verify_cycle.py:451-476`, `scripts/test_chat_patch_verify_cycle.py:852-899`, `scripts/test_chat_patch_verify_cycle.py:901-914`, `scripts/test_chat_patch_verify_cycle.py:1004-1070`

## NOT_RUN

- 실제 Gradle build/test, `18180/18181/18182` 포트 검사·재시작·승격, live candidate 기동, 공개 `/chat` Playwright, 운영자 세션 재사용, 기기 표면 HTTP/browser/visual 팬아웃, 실제 모델/RAG 시나리오는 실행하지 않았다.
- central state와 live lease의 현재값은 읽지 않았다. 본 산출물은 워크플로 정적 분석과 fake 단위테스트다.
- git write, secret/credential 파일 열람, 유료/외부 API 호출은 없었다.
