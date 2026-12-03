# Post-boot Telegram / OAuth HOLD 운영 기준 (2026-12-03)

대상: GrokTelegramBridge의 `HOLD_FATAL`, ChatGPT OAuth keepalive 중복 실행 방지, Antigravity 계정 보호 경계. 이 문서는 메타데이터와 env var 이름만 다룬다. 토큰, OAuth credential, `auth.json`, `.env`, allowlist의 실제 사용자 ID, nonce 원문, 개인 메시지 본문은 열거나 복사하거나 출력하지 않는다.

## 1. GrokTelegramBridge 4일 `HOLD_FATAL`의 정확한 root cause

### 관측된 사실

- `%LOCALAPPDATA%\GrokTelegramBridge\run\bridge-hold.json`의 안전 필드는 `reason=http_429`, `kind=fatal`, `utc=2026-11-28T23:46:21.857324+00:00`였다. `expires_utc`와 normalized `expiresAtUtc`는 모두 없음/`null`이었다. pid/nonce 필드 존재 여부만 확인했고 값은 출력하지 않았다.
- 같은 시점의 `Get-BridgeHoldDecision` 결과는 `action=fatal`, `reason=http_429`, `kind=fatal`, `expires_utc=null`이었다.
- `bridge-instance.json`의 안전 필드는 pid 19652, `startTimeUtc=2026-11-27T09:48:23.6954188Z`, `mode=live`, `verifyMarker=-m bridge`였고, 2026-12-03 확인 시 그 pid는 살아 있지 않았다.
- heartbeat probe는 `state=stale`, `age_sec=347205`를 반환했다. 즉 bridge는 4일 동안 살아 있었던 것이 아니라, fatal latch가 4일 동안 자동 재시작을 막고 있었다.
- stdout/stderr 파일을 원문 출력 없이 마지막 64 KiB만 스캔한 결과 stdout에는 fatal code `http_429`만 있었고 stderr는 비어 있었다.
- `var\post-boot-recovery\restart-guard-state.json`의 `grok-telegram-bridge`는 `status=HOLD_FATAL`, `hold.state=HOLD_FATAL`, `hold.reason=rate_limit_429`, `fatal=true`였다.

### 인과 사슬

1. live Telegram transport는 공식 Bot API HTTPS endpoint만 사용하고, token이 URL에 포함되므로 raw HTTP exception을 로그로 전파하지 않는다(`C:\Users\nninn\grokbot-tools\grok-telegram\bridge\transport.py:1-6`).
2. HTTP 401/402/403/429는 `HoldError`로 변환되고 transient가 아니다(`transport.py:34-35`, `transport.py:59-67`). bridge의 `_safe_send`도 같은 상태를 hold로 승격하고 다시 보내지 않는다(`bridge\bridge.py:439-459`). poll retry loop도 non-transient `TransportError`를 즉시 올려보낸다(`bridge\bridge.py:489-503`).
3. `serve_forever`는 이를 `HOLD:<code>`로 반환하고 정리한다(`bridge\bridge.py:519-570`). entrypoint는 `HOLD:` 상태를 `persist_hold`에 기록하고 exit 2로 종료한다(`bridge\__main__.py:84-92`).
4. `persist_hold`는 `http_429`를 fatal로 분류한다(`bridge\recovery.py:11-21`). fatal에는 expiry를 쓰지 않고, transient에만 `expires_utc`를 쓴다(`bridge\recovery.py:35-39`). 따라서 `expiresAtUtc=null`은 데이터 손상이 아니라 “자동 만료 없음”의 정상 표현이다.
5. PowerShell recovery helper도 같은 이유를 fatal로 보고 `action=fatal`을 선택한다(`launch\Bridge-Recovery.ps1:180-236`). fatal이면 recovery를 `hold`로 차단한다(`launch\Bridge-Recovery.ps1:239-247`). Start와 Invoke 모두 이 차단을 만나면 재시작하지 않고 종료한다(`launch\Start-GrokTelegramBridge.ps1:267-272`, `launch\Invoke-GrokTelegramRecovery.ps1:22-27`).
6. post-boot orchestrator는 fatal hold를 읽어 `guardStatus=HOLD_FATAL`로 latch한다(`scripts\post_boot_recover.py:1436-1447`). restart guard는 401/403/429 fatal을 reboot을 넘겨서도 auto-retry 없이 보존한다고 명시한다(`scripts\post_boot_restart_guard.py:1-8`).

결론: root cause는 Telegram Bot API 호출이 HTTP 429 rate limit/quota로 거부된 것이다. 4일 지속의 직접 원인은 bridge 프로세스가 살아 있어서가 아니라, fatal hold가 expiry 없이 보존되고 recovery/task/post-boot guard가 정책상 자동 재시도를 금지했기 때문이다.

### task/config gaps

- `GrokTelegramBridge-Recovery` task는 standard user `nninn`, Limited, Interactive, hidden, `IgnoreNew`, `PT5M`, `PT2M`으로 존재하며 `Invoke-GrokTelegramRecovery.ps1`을 가리킨다. 이 task 설정 자체는 root cause가 아니다.
- 다만 fatal hold 동안 task는 5분마다 exit 2(`RECOVERY_HOLD`)를 반환한다. 현재 `lastResult=2`는 crash가 아니라 정책상 차단 신호다. Task Scheduler UI만 보면 일반 실패와 구분하기 어렵다는 운영 가시성 gap이 있다.
- `GrokTelegramBridge.lnk` Startup shortcut은 현재 없으므로 이 scheduled task가 사실상 sole recovery path다. task를 disabled로 두면 자동 복구 경로가 없어진다.
- fatal clear는 `bridge-hold.json`과 pending 파일을 삭제한다(`launch\Bridge-Recovery.ps1:368-381`); transient 자동 정리처럼 hold를 archive하지 않는다. 따라서 clear 전에 sanitized metadata(`reason/kind/utc/expires`)를 반드시 기록해야 한다.
- `transport.py`는 429 response body를 bounded read하지만(`transport.py:143-152`), `_http_error`가 429에서 먼저 `HoldError`를 반환하므로 `retry_after` 추출 분기에 도달하지 않는다(`transport.py:59-67`). 이것은 observability gap이며, 자동 재시도를 허용하는 근거는 아니다.
- post-boot `_telegram_hold_record`는 raw `expires_utc`를 normalized `expiresAtUtc`로 변환한다(`scripts\post_boot_recover.py:1102-1130`). fatal이면 expiry가 없으므로 `expiresAtUtc=null`이 맞다.

## 2. 안전한 operator verification과 manual clear 절차

원칙: 401/403/429는 절대 자동 재시도하지 않는다. 아래 1-3단계는 read-only/무해한 확인이고, 4-6단계는 owner가 원인 해결을 확인한 후 한 번만 수행하는 manual procedure다. script를 반복 실행하거나 task를 연속 재실행하지 않는다.

### 2.1 Read-only 확인

Project Root나 일반 PowerShell 어디서든 가능하다.

```powershell
. 'C:\Users\nninn\grokbot-tools\grok-telegram\launch\Bridge-Recovery.ps1'
$runDir = Join-Path $env:LOCALAPPDATA 'GrokTelegramBridge\run'
Get-BridgeHoldDecision -RunDir $runDir | Select-Object action,reason,kind,expires_utc
```

기대 해석: `action=fatal`, `reason=http_429`, `kind=fatal`, `expires_utc` 없음이면 현재 문서의 상태와 같다.

```powershell
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass `
  -File 'C:\Users\nninn\grokbot-tools\grok-telegram\launch\Test-GrokTelegramHeartbeat.ps1' `
  -RunDir (Join-Path $env:LOCALAPPDATA 'GrokTelegramBridge\run') -StaleSec 900
```

`fresh`가 아니면 bridge는 건강한 running 상태가 아니다. `stale`만으로는 원인을 알 수 없으므로 hold decision과 함께 판단한다.

```powershell
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass `
  -File 'C:\Users\nninn\grokbot-tools\grok-telegram\launch\Stop-GrokTelegramBridge.ps1' -DryRun
```

`-DryRun`은 stop하지 않는다. ownership이 확인되지 않으면 어떤 clear도 진행하지 않는다.

### 2.2 Clear 전제

- operator가 Telegram provider 쪽 rate-limit 원인이 해소됐다고 외부에서 확인했다.
- 새로운 401/403/429를 유발할 수 있는 자동 probe/retry loop를 만들지 않았다.
- sanitized hold metadata를 별도 작업 기록에 남겼다. raw `bridge-hold.json` 전체를 복사할 필요는 없고 `reason/kind/utc/expires`만 남긴다.
- bridge 프로세스가 살아 있으면 official Stop으로만 정지한다. pid를 임의 `taskkill`하지 않는다.

### 2.3 Manual clear와 단일 재시작

Project Root에서 실행한다. 각 명령은 한 번만 실행하고, 401/403/429 또는 `RECOVERY_HOLD`가 보이면 그 방향을 중단한다.

```powershell
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass `
  -File 'C:\Users\nninn\grokbot-tools\grok-telegram\launch\Stop-GrokTelegramBridge.ps1'
```

예상 결과는 `STOPPED` 또는 `NOT_RUNNING`이다. Stop script는 검증된 owned process만 멈추고, stale run file만 정리한다(`launch\Stop-GrokTelegramBridge.ps1:1-7`, `:69-76`, `:124-160`).

```powershell
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass `
  -File 'C:\Users\nninn\grokbot-tools\grok-telegram\launch\Set-GrokTelegramRecovery.ps1' `
  -State Enabled -ClearHold -Run
```

`-ClearHold`는 live process가 남아 있으면 거부되고(`launch\Set-GrokTelegramRecovery.ps1:69-81`), stdout/stderr를 `.acknowledged`로 rename한 뒤 hold 파일을 지운다(`launch\Bridge-Recovery.ps1:368-381`). Telegram network 호출은 하지 않는다.

```powershell
python -B scripts\post_boot_restart_guard.py `
  --state var\post-boot-recovery\restart-guard-state.json `
  clear --service grok-telegram-bridge --reason operator-clear-telegram-http-429
```

restart guard의 `clear`는 hold를 제거하고 counter를 manual clear reason과 함께 초기화한다(`scripts\post_boot_restart_guard.py:981-1009`). 이것도 recovery를 시작하지 않는다.

```powershell
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass `
  -File 'C:\Users\nninn\grokbot-tools\grok-telegram\launch\Invoke-GrokTelegramRecovery.ps1' -Run
```

이 명령이 canonical single start다. 정상 기동 후 heartbeat가 `fresh`인지 한 번 확인한다. 다시 `HOLD:http_429`, `RECOVERY_HOLD`, 또는 401/403/429가 관측되면 같은 명령을 반복하지 말고 hold를 유지한 채 원인을 다시 조사한다.

## 3. OAuth keepalive dedup guidance

Canonical contract은 `configs\post-boot.d\oauth.json`이다. 이 파일은 “single hidden ChatGPT OAuth keepalive owner”가 legacy task, limited refresh task, Startup shortcut을 대체한다고 선언한다(`configs\post-boot.d\oauth.json:4-10`). canonical launcher는 hidden PowerShell wrapper `scripts/post_boot_oauth_keepalive.ps1`이고(`:18-35`), 실제 target은 `pythonw.exe -B scripts/chatgpt_oauth_keepalive.py --run`이다(`:36-45`). retry는 `maxAttempts=1`, `restartOnFailure=false`다(`:62-65`).

wrapper는 network unavailable이면 child를 시작하지 않고(`scripts\post_boot_oauth_keepalive.ps1:366-377`), launcher lock collision이면 duplicate child 없이 `ALREADY_RUNNING`을 반환한다(`:386-400`). child는 `CreateNoWindow`/`UseShellExecute=false`로 실행된다(`:211-224`). python 쪽도 receipt lock을 공유하고(`scripts\chatgpt_oauth_keepalive.py:304-315`), reauth/access/rate-limit 이후 refresh를 latch로 억제한다(`:317-353`). receipt는 schema/status/reason/alert/atUtc만 노출하는 redacted status다(`chatgpt_oauth_keepalive.py:259-282`, `post_boot_oauth_keepalive.ps1:268-290`).

2026-12-03 scheduler observation:

- `AWX-OAuthKeepalive`: present, enabled, Ready, lastResult 0, 6시간 반복, action은 `powershell.exe` + `post_boot_oauth_keepalive.ps1`를 참조한다. canonical task로 간주한다.
- `AWX_ChatGPT_OAuth_Keepalive`: present, enabled, Ready, lastResult 0, 6시간 반복, action은 legacy `oauth_keepalive.cmd`다. canonical config은 이를 `disable-after-cutover` 대상으로 지정한다(`configs\post-boot.d\oauth.json:67-75`).
- `awx-oauth-refresh-aef5b5fde3`: present, enabled, nextRun 없음, legacy `.cmd` 계열이다. 이것도 `disable-after-cutover` 대상이다(`configs\post-boot.d\oauth.json:76-82`).
- `AWX ChatGPT OAuth keepalive.lnk` Startup shortcut은 현재 없다. quarantine 목표는 이미 반영된 것으로 보인다.
- 현재 실행 중인 keepalive process는 없었다. 이 task들은 one-shot 점검 형태이므로 상주 process가 없는 것 자체는 이상이 아니다.

운영 결론:

1. enabled 상태로 남길 OAuth keepalive task는 `AWX-OAuthKeepalive` 하나다.
2. `AWX_ChatGPT_OAuth_Keepalive`와 `awx-oauth-refresh-aef5b5fde3`은 삭제하지 말고 approved cutover workflow로 disable한다. `configs\post_boot_legacy_tasks.json`도 두 task를 `disable` 대상으로 명시하고(`configs\post_boot_legacy_tasks.json:39-51`), task XML export/backup/rollback을 요구한다(`:136-142`).
3. cutover 전에 `scripts\post_boot_oauth_keepalive.ps1 -DryRun`과 `scripts\post_boot_task_cutover.ps1 -DryRun`을 확인한다. `-Apply`는 canonical health gate가 green일 때만 operator가 명시적으로 실행한다. 이 문서는 apply를 수행하지 않는다.
4. 현재 `post_boot_recover.py`의 `oauth-run`은 wrapper가 아니라 python keepalive를 직접 호출한다(`scripts\post_boot_recover.py:1319-1323`). python receipt lock은 있지만 wrapper의 hidden launch/network gate/launcher lock 계층을 우회하므로, 추가 caller를 만들지 말고 별도 source-edit brief에서 canonical wrapper로 정합화해야 한다.
5. 어떤 경우에도 또 다른 OAuth refresh task, Startup shortcut, cmd wrapper, visible console runner를 새로 만들지 않는다.

## 4. Antigravity account-protection과 secret-redaction 경계

- 사용자는 공식 Antigravity IDE/CLI에서 직접 작업한다. Codex, Devin, Grok, 제품 서버, MCP, scheduler, recovery tool은 Antigravity를 하위 실행기로 시작하거나 OAuth 자료를 읽기/복사/재사용하지 않는다. headless option, stdin, wrapper, local proxy, 자동 계정 전환, 한도 우회도 같은 금지다(`AGENTS.md:114-121`).
- 이미 열린 Antigravity 창에도 외부 도구가 자동 입력/붙여넣기/제출하지 않는다. Antigravity 검토는 `orchestra_paste.py --id <signal-id> --agent agy`로 지시서를 만들고 사용자가 공식 세션에 인계한다(`AGENTS.md:118-120`).
- 인증/접근/한도 실패(401/403/429)는 재전송, 계정 변경, Antigravity 실행 복구를 유발할 수 없다. 검증은 정적·격리 검사로 한다(`AGENTS.md:121`).
- raw API key, client secret, owner token, auth header, private env value, raw sensitive query, environment dump를 로그/출력하지 않는다. `hasKey`, `keySource`, host/path summary, count, timing, reason code, masked tail, hash-only value만 사용한다(`AGENTS.md:131-132`).
- OAuth credential file 자체는 절대 열지 않는다. canonical config도 `.secrets/chatgpt_oauth_credentials.json`, `.secrets/auth.json`, `auth.json`을 `neverRead`로 선언하고 `readSecretFiles=false`다(`configs\post-boot.d\oauth.json:52-61`).
- Telegram bot token은 memory provider로만 사용되며 값 자체를 로그/출력/저장하지 않는다(`C:\Users\nninn\grokbot-tools\grok-telegram\bridge\config.py:105-133`, `:235-237`). `describe()`는 mode/count/boolean/path 같은 safe status만 반환한다(`:257-267`).
