# Main 18180 승격·롤백·Actuator 점검 / Main 18180 promotion, rollback, and Actuator checklist

2026-12-06 KST · 기준 HEAD `d325a1e2d00e7c45226ed7c455a543ad4feda6a7` · SOL 6.2 fallback `fc-869f77882aaaf01e-w2-d19-main-18180-promotion-readiness`

**감사 결과.** 15:22:46 KST에 18181 `/actuator/health`는 HTTP `200`과 `UP`을, `/actuator/info`는 HTTP `200`과 `awx.buildId=d325a1e2-dirty-20261206-110357`을 반환했다. 18180 `/chat`은 HTTP `200`과 `#chatForm`을, 같은 포트의 `/api/chat/ui-heartbeat`는 동일한 `runtimeRelease.buildId`를 반환했다. 18180의 Actuator 두 경로는 각각 `404`였다. `current.json`이 선택한 Boot JAR 및 `previousRelease`의 실제 SHA-256은 각 매니페스트와 일치했다. `netstat`는 세 포트에서 PID `55904`를 관측했으나 `Get-NetTCPConnection` 권한 오류(`0x80041003`)로 관리자의 프로세스 소유권 검증을 완료할 수 없었다. 이번 세션의 승격 판정은 `HOLD`이며, 승인된 운영 세션의 `main-preflight`와 `attest-main` 결과가 필요하다. 실제 승격, 롤백, 공개 브라우저 및 모델 호출은 `NOT_RUN`이다. [기계 판독 결과](../../../../var/codex-chat-poc/wave2/w2-d19-main-18180-promotion-readiness/findings.json)

**English.** Live loopback checks found `200/UP` on 18181, a build ID that matched the local 18180 heartbeat, and `404` for both Actuator paths on 18180. The selected and previous Boot archives matched their manifests. Managed ownership remains unverified because the Windows listener query was denied. The promotion decision is `HOLD` pending authorized `main-preflight` and `attest-main` evidence.

## 1. 승격 전 / Pre-promotion

1. 승인된 운영 조정자가 루트에서 아래 명령을 실행한다. `main-preflight`는 `owned`, `selectionMatches=true`, `recoveryPending=false`여야 한다. 18180과 18181은 동일한 기록 PID가 소유해야 하며 18182는 비어 있거나 같은 PID가 소유해야 한다. 관리자는 PID, 생성 시각, 실행 파일, 명령줄 해시를 대조한다. `attest-main`의 Boot JAR SHA-256과 build ID를 직전 선택으로 기록한다. 이 검사는 18181 `200/UP`, `awx.buildId`, 공개 heartbeat `runtimeRelease.buildId`까지 결합한다. 수동 정지, 운영 작업 잠금, 미완료 복구, 외부 PID, 접근 차단 또는 소유권 검증 실패가 있으면 승격을 보류한다. [소유권 및 복구 상태](../../../../run/g2-runtime/manage.py#L1183-L1224) · [선택 아카이브 증명](../../../../run/g2-runtime/manage.py#L1488-L1518)

   ```powershell
   python -B run/g2-runtime/manage.py main-preflight
   python -B run/g2-runtime/manage.py attest-main
   python -B scripts/chat_patch_verify_cycle.py --target main --prepare-only
   ```

2. `var/chat-vibe-refresh/cycles/<cycle-id>/receipt.json`에서 `mode=prepare-only`, `verdict=PASS`, `rollout=null`을 확인한다. `build.tests>0`, `build.testIdentitySchema=1`, 세 기본 셀렉터의 실행 증거를 확인한다. 기본 셀렉터는 `ChatWorkflowFinalVerificationReleaseGateTest`, `FinalVerifierRuntimeContractTest`, `ChatApiMobileRestoreAndSearchFlagTest`다. 분리 Gradle 출력의 Boot JAR 한 개를 사용한다. `sourceProvenance.archiveCommit`과 `headCommit`, 소스 및 패키지 지문, `preparedCandidate.jarSha256`, `incumbentSha256`, `manifestSha256`, `buildId`, `browserReportSha256`을 확인한다. 격리 후보 19950 브라우저는 `PASS`, `freshness.fresh=true`, `heartbeat.match=true` 및 후보 build ID 일치가 필요하다. [집중 테스트](../../../../scripts/chat_patch_verify_cycle.py#L21-L26) · [빌드 증거](../../../../scripts/chat_patch_verify_cycle.py#L749-L800) · [후보 영수증](../../../../scripts/chat_patch_verify_cycle.py#L830-L878)

3. 후보, 당시 운영 JAR, 후보 매니페스트의 세 SHA-256과 준비 `cycleId`를 승인 범위에 고정한다. 다음 변수를 준비 영수증의 실제 값으로 채우고 승인 후 실행한다. 중간 소스·HEAD·패키지, 후보 JAR, 매니페스트, 후보 브라우저 보고서 또는 현재 운영 선택이 달라지면 새 준비와 재승인이 필요하다. 중앙 사이클이 조정자 포트 권한과 쓰기 차단을 확보하고 롤아웃 동안 소스 리스를 유지한다. `worker` 역할의 검증 위임은 승격 영수증으로 사용하지 않는다. 교체가 필요한 경우 관리자는 후보를 다시 기동해 확인하고, 기존 JVM의 private console과 프로세스 소유권을 검사한 뒤 정상 종료와 포트 드레인을 수행한다. [세 해시 및 후보 재검증](../../../../scripts/chat_patch_verify_cycle.py#L672-L721) · [권한과 리스](../../../../scripts/chat_patch_verify_cycle.py#L270-L302) · [롤아웃 호출](../../../../scripts/chat_patch_verify_cycle.py#L898-L953) · [정상 종료](../../../../run/g2-runtime/manage.py#L593-L617)

   ```powershell
   python -B scripts/chat_patch_verify_cycle.py --target main --promote-prepared $preparedCycleId `
     --expected-jar-sha256 $candidateSha256 `
     --expected-incumbent-sha256 $incumbentSha256 `
     --expected-manifest-sha256 $manifestSha256
   ```

**English.** The authorized coordinator first proves listener ownership and the selected incumbent with `main-preflight` and `attest-main`. Prepare the isolated candidate and retain the successful cycle receipt, focused test identities, source provenance, three SHA-256 pins, candidate build ID and candidate browser report hash. Approve those exact values before promotion. The central cycle acquires fenced port authority, holds the source lease through rollout and revalidates the prepared evidence. A changed pin, active writer, foreign listener, manual stop, unresolved recovery or unavailable graceful console holds the applicable step.

## 2. 실패 시 복구 / Rollback on failure

| 관측 / Observation | 조치 및 증거 / Action and proof |
| --- | --- |
| 후보·권한·소유권·해시·private console 단계 실패 / Pre-stop failure | 기존 운영 선택을 보존한다. 중앙 영수증의 최초 실패 단계와 이유를 확인한다. `foreign-pid`, `operation-busy`, `graceful-shutdown-unavailable`, `pinned-incumbent-recovery-required`를 해결한 뒤 소유권과 선택을 다시 비교한다. 관리자 외부에서 JVM이나 Caddy를 종료하거나 Actuator shutdown을 열지 않는다. [롤아웃 실패 분류](../../../../scripts/chat_patch_verify_cycle.py#L920-L970) |
| `shutdown-pending`, `rollback-stopping`, `rollback-draining`, `restoring-previous`, 또는 launch intent / Pending recovery | 운영자가 `transaction.json`의 phase와 기록된 선택을 확인하고 승인된 복구에서 `python -B run/g2-runtime/manage.py ensure`를 사용한다. `waitingForShutdown=true`면 기록 프로세스가 종료할 때까지 대기한다. `ensure`가 해당 작업의 식별 정보와 이전 선택을 대조해 복구를 이어간다. [복구 재개](../../../../run/g2-runtime/manage.py#L1532-L1614) |
| 기존 JVM 종료 후 후보 기동·health·build ID·공개 브라우저 실패 / Failure during the swap | 관리자가 후보의 소유권을 확인해 정지하고 직전 검증 아카이브 복구를 시도한다. `transaction.json.phase=rolled-back`과 `attest-main`의 직전 SHA 및 build ID를 확인한다. 자동 복구는 `last-result.json.status=ROLLED_BACK`과 `startupOnly`를 기록한다. `ensure`로 재개하면 CLI가 `last-result.json`을 해당 작업의 결과로 갱신하므로 `action=ensure`, `result.recovered` 및 `result.startupOnly`를 확인한다. 후보 승격의 실패 상태는 유지한다. [승격 실패 처리](../../../../run/g2-runtime/manage.py#L1408-L1457) · [복구 증명](../../../../run/g2-runtime/manage.py#L1461-L1518) · [CLI 결과 기록](../../../../run/g2-runtime/manage.py#L1756-L1769) |
| HTTP `401`, `403`, `429` / Access boundary | 해당 요청을 재전송하지 않는다. 관리자 경로에서 main·candidate 차단 표지는 별개다. `startupOnly=true`가 보여 주는 것은 로컬 기동까지다. `ready=false`이며 공개 복구는 승인된 접근 경계 검토 이후 검증한다. [차단 기록](../../../../run/g2-runtime/manage.py#L263-L296) · [부분 복구](../../../../run/g2-runtime/manage.py#L1461-L1485) · [관리자 작업 게이트](../../../../run/g2-runtime/manage.py#L1724-L1738) |
| `phase=complete` 기록 후 별도 회귀 발견 / Regression after commit | 운영자가 직전 아카이브의 SHA·build ID와 현재 선택을 보존하고, 별도 승인된 복원 릴리스를 중앙 사이클의 후보로 다시 검증한다. 완료된 트랜잭션에는 독립 `rollback` 명령이 없다. `ensure`의 대상은 커밋된 `current.json`이다. [커밋](../../../../run/g2-runtime/manage.py#L1444-L1457) · [선택 복구](../../../../run/g2-runtime/manage.py#L1594-L1614) · [CLI](../../../../run/g2-runtime/manage.py#L1655-L1665) |

## 3. 승격 후 / Post-promotion verification

1. 새 사이클 영수증의 `verdict=PASS`, `rollout.promoted=true` 또는 동일 JAR의 `rollout.unchanged=true`, `health=200/UP`, 브라우저 `PASS` 및 권한 해제 성공을 확인한다. 세 해시로 고정한 승격에는 `artifactMatch=same-jar`와 `browser.jarSha256`의 후보 SHA 일치가 필요하다. 새 교체는 `transaction.json.phase=complete`를 남긴다. `unchanged`는 기존 선택을 재검증하는 경로다. [관리자 커밋](../../../../run/g2-runtime/manage.py#L1364-L1388) · [중앙 영수증](../../../../scripts/chat_patch_verify_cycle.py#L1097-L1133) · [중앙 검증](../../../../scripts/chat_patch_verify_cycle.py#L1171-L1192)
2. `main-preflight`와 `attest-main`을 다시 실행한다. `http://127.0.0.1:18181/actuator/health`는 HTTP 200과 JSON `status=UP`, `/actuator/info`는 HTTP 200과 `awx.buildId`를 반환해야 한다. ID는 선택 Boot JAR 및 공개 `/api/chat/ui-heartbeat`의 `runtimeRelease.buildId`와 일치해야 한다. 18180의 `/chat`은 웹 UI 점검에 쓴다. Health `503`은 degraded로 기록하고 해당 배포의 UP 판정을 보류한다. [관리 포트 바인딩](../../../../run/g2-runtime/manage.py#L777-L799) · [Health 및 ID 증명](../../../../run/g2-runtime/manage.py#L1488-L1518)
3. 롤아웃 영수증이 지정하는 공개 브라우저 보고서에서 `https://abandonwareai.kro.kr/chat`, `verdict=PASS`, `freshness.fresh=true`, `heartbeat.match=true`, 기대 build ID를 확인한다. 승인된 실제 응답·실행 트레이스 수락이 요구되는 릴리스는 동일한 배포 ID에 요청과 관측 모델, 응답별 트레이스, 재열기·이력 복원을 귀속한다. `--trace-live-model`은 이 트레이스 검증을 승격 트랜잭션에 포함하는 명시적 선택이다. [브라우저 릴리스 증명](../../../../run/g2-runtime/manage.py#L986-L1047) · [브라우저 heartbeat](../../../../scripts/chat_public_browser_verify.mjs#L337-L364)

**English.** Require a passing central receipt, an exact staged archive match, HTTP 200 with `UP` on loopback 18181, and a consistent build ID across the selected Boot JAR, Actuator info and the public heartbeat. The public `/chat` browser must also attest the served assets and heartbeat. After a failed replacement, compare the rollback transaction and the attested incumbent against the captured prior SHA and build ID. Startup-only recovery leaves public verification pending.

### 독립 검증의 한계 / Verification caveat

현재 `--verify-only`는 기존 배포를 점검한다. `step_health`는 health가 `200/UP`이면 `/info` 상태를 `infoHttp`로 기록한 뒤 health를 `PASS`로 표시한다. 합성 `/info=503`으로 이 동작을 재현했다. 이 모드의 브라우저 호출에는 준비 JAR가 없으므로 기대 build ID 인수도 전달하지 않는다. 운영자가 승격이나 복구를 판정할 때는 `attest-main`과 영수증이 가리키는 공개 브라우저 보고서에서 두 HTTP 상태와 build ID를 명시적으로 대조해야 한다. `dry-run` 세 모드와 누락된 매니페스트 해시 거절을 확인했으며, 준비·정확한 승격·복구·접근 경계를 다루는 집중 Python 테스트 12개가 통과했다. [독립 health와 브라우저 인수](../../../../scripts/chat_patch_verify_cycle.py#L972-L1025)

중앙 사이클 테스트 49개는 모두 통과했다. 확장 Python 테스트 114개 중 113개가 통과했다. 개발 런타임의 `test_stop_dev_retry_after_root_exit_and_descendant_timeout_fails_then_cleans_up`은 기대한 `owned-descendant-stop-timeout` 대신 `graceful-shutdown-still-draining`을 관측했다. [실패한 개발 런타임 테스트](../../../../scripts/test_vibe_chat_main.py#L875-L893)
