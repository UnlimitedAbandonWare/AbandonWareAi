# D04 — BHT/Bot 자동화 레인 감사 (post-boot recovery vs hold 분리)

## 결론 (3줄)
- Telegram과 중앙 RestartGuard는 manual-stop과 fatal auth/quota hold를 부팅 후에도 구분하지만, hub/bot 레인 전반의 적용은 아직 불균일하다.
- 현재 스케줄러 증거에서 MemHub·MemHubWaveRunner·RationaleHub·Hermes 4개가 canonical contract와 다른 legacy 형태로 남아 post-boot 복구 의도와 중복/재시작 위험이 있다.
- 감사 범위 28개 파일에서 Antigravity 실행·OAuth 상태 접근 위반은 발견되지 않았고, AgyAutoTriggerTick은 Disabled로 확인됐다.

## 검증된 증거 — positive

1. **중앙 분리 로직 존재**: 새 부팅에서도 `manualStop`이면 `HOLD_MANUAL_STOP`을 유지하고(`post_boot_restart_guard.py:518-519`), restart 승인 전 manual stop을 fatal hold보다 먼저 거부한다(`post_boot_restart_guard.py:733-737`). fatal auth/quota hold는 재부팅 후에도 유지한다는 구현이 `post_boot_recover.py:462-465`에 있다.
2. **manual-stop 조작 경로 존재**: `post_boot_recover.py:946-956`은 `HOLD_MANUAL_STOP`을 반환하고, `1719-1728`은 실행 대신 `manual-stop` action을 내며, `2192-2217`/`2229-2230`은 mark/clear CLI를 제공한다.
3. **hub auth-hold no-retry**: `post_boot_hubs_ctl.ps1:657-671`은 HTTP 401/403/429를 authHold로 분류하고, `1271-1286`은 fatal hold로 기록 후 시작하지 않는다. 설정은 `configs/post-boot.d/hubs.json:24-30`에서 동일한 3개 코드와 boot 보존을 지정한다.
4. **Telegram 강함**: manual Stop은 `Stop-GrokTelegramBridge.ps1:38-42`에서 refusal과 무관하게 의도를 보존하고, `Bridge-Recovery.ps1:141-154`는 `manual_stop` marker를 쓴다. `Bridge-Recovery.ps1:180-187`은 401/402/403/429 등을 fatal로 분류하고 `576-615`는 disabled/fatal/wait를 recovery 차단으로 처리한다. 반면 `640-680`은 prior-boot backoff만 리셋한다.
5. **프로세스 소유권 보호**: Hermes는 `post_boot_hermes_launch.ps1:292-305`에서 검증되지 않은 PID면 spawn하지 않고 HOLD를 반환한다. RationaleHub는 `run_hub.ps1:66-72`에서 foreign port owner면 시작하지 않는다. MemHub supervisor는 own node PID만 멈춘다(`memhub/scripts/supervisor.ps1:24-30,41`).
6. **배치/단일 인스턴스**: HashVerify는 repo에 read-only이며 lock 중복 실행을 skip한다(`hashverify/hv_auto.py:3-10,252-254`). MouseNudge는 `Global\GrokBotMouseNudge` mutex로 중복 loop를 막는다(`mouse_nudge.py:6-8`).
7. **Antigravity 보호**: `configs/post-boot.d/hubs.json:4-7`과 `desktop-helpers.json:4-7`은 Antigravity를 명시적으로 제외하고, `post_boot_recover.py:217-218`은 antigravity drop-in을 거부하며, `post_boot_env_ctl.ps1:264-269`은 cutover에서 제외한다. `post_boot_legacy_tasks.json:147-148`은 rollback에서도 재등록/재활성화 금지다.

## 검증된 증거 — negative / counterexample

1. **소유권 분산**: `post_boot_env_ctl.ps1:15-21`의 watchdog는 spring/ollama/oauth 4개뿐이고 `206-207`에서 devin-sub-ticker만 추가된다. 대부분의 BHT/bot lane은 이 컨트롤러가 직접 복구하지 않는다.
2. **hub manual-stop 공백**: hub state schema에는 `manualStop`이 없고(`post_boot_hubs_ctl.ps1:958-970`), local fallback은 fatal/held/budget만 본다(`1025-1049`). 중앙 guard에 exact-name으로 미리 표시하지 않으면 manual stop이 missing/unhealthy로 오인될 수 있다.
3. **MemHub stop-file 미통합**: supervisor는 `data\supervisor.stop`을 보면 종료하지만(`supervisor.ps1:34-41`), hub owner는 이 파일을 first-class manual stop으로 해석하지 않는다. `memhub-ctl.ps1:17-26`만 marker를 만들고 제거한다.
4. **CE-1/CE-2 scheduler 불일치**: read-only `Get-ScheduledTask`에서 MemHub와 MemHubWaveRunner는 `BootTrigger+LogonTrigger`, `RestartCount=999`, `lastResult=2147946720`였다. RationaleHub는 `Hidden=False`, `RestartCount=999`였다. 이는 `configs/post-boot.d/hubs.json:39-50`의 단일 delayed logon/hidden/restart 0 계약과 다르다.
5. **CE-3 Hermes legacy wrapper**: live Hermes_Gateway는 `Hermes_Gateway.cmd`를 실행하고 `Hidden=False`였다. canonical은 `configs/post-boot.d/hermes.json:82-98`의 direct pythonw/hidden/IgnoreNew다.
6. **CE-4 legacy installer**: `mouse-nudge/install_mouse_nudge.ps1:4-13`은 여전히 startup shortcut 생성, 기존 프로세스 stop, 즉시 start를 수행한다. 현재 계약은 `desktop-helpers.json:166-188`에서 duplicate shortcut 금지와 never kill/modify를 요구한다. 다만 live Startup 조회에서는 `mouse_nudge.lnk`가 absent였다.
7. **MouseNudge stop 비영속**: ctl stop은 현재 process unit만 종료하고(`mouse_nudge_ctl.ps1:55-70`) intentional-stop marker를 남기지 않는다. live task는 logon-only라 주기 부활은 없지만 다음 logon에서는 복구될 수 있다.

## 레인별 판정 요약

| 레인 | 판정 | 핵심 |
|---|---|---|
| GrokBotAutoWatch | mostly-positive-observational | 상태 probe 중심, restart owner 아님; manual-stop 통합 없음 |
| GrokTelegramBridge | PASS-strong | manual stop/fatal auth hold가 lane-local로 강하게 분리됨 |
| Hermes_Gateway | PARTIAL-gap | unverified PID hold는 좋음; persistent manual/auth hold와 현대화된 task 부족 |
| MemHub | PARTIAL-gap | stop-file은 있으나 hub owner와 미통합; legacy overlapping task |
| MemHubWaveRunner | GAP | dependency는 명확; lane-local manual-stop 미검증; legacy overlapping task |
| GrokBot-RationaleHub | PARTIAL-gap | foreign-port 방어 있음; manual-stop 없음; hidden/restart 계약 불일치 |
| GrokBotMouseNudge | PARTIAL | mutex/no-op start는 양호; stop은 비영속 |
| GrokBot-HashVerify | positive-batch-not-daemon | read-only batch + lock skip; lastTaskResult=1은 별도 ops 조사 |
| Vibe.bat | positive-manual-facade | env는 controller로 위임; 자체 boot recovery loop 없음 |
| Doctor-Scripts.bat | positive-readonly | read-only diagnostic facade |
| Watch-Agents.bat | positive-readonly | read-only scan; ANTIGRAVITY는 pause 감지 env 변수뿐 |
| post_boot_env_ctl.ps1 | PARTIAL-positive-controller | auth hold 분류/AGY filter는 양호; bot lane 직접 커버는 좁음 |
| post_boot_hubs_ctl.ps1 | PARTIAL-positive-controller | fatal auth hold/bounded restart는 양호; manual-stop은 명시 계약 부족 |

## Antigravity compliance

- 정적 scan: audited corpus 28개 파일에서 `antigravity|\.gemini|gemini` keyword 10줄을 확인했고, 실행/spawn/OAuth-state 접근 적중은 0이었다.
- `Watch-Agents.bat:19-23`와 `post_boot_env_ctl.ps1:309-310`의 `ANTIGRAVITY`는 headless/pause 판별용 env presence이며 공식 IDE/CLI 하위 실행이나 `~/.gemini` 접근이 아니다.
- read-only task 조회에서 `AgyAutoTriggerTick`은 `state=Disabled enabled=False`였다.

## 권고

### Patch
1. **P0**: hubs.json에 per-hub manualStop marker 계약을 추가하고, `post_boot_hubs_ctl.ps1`이 `manual-stop` action으로 반환하며 central guard exact-name mark/clear wrapper를 제공하게 한다. MemHub는 `data\supervisor.stop`을 marker로 인식시킨다.
2. **P0**: hub task cutover 전에 현재 XML을 export/backup하고 canonical contract(단일 delayed logon, hidden, IgnoreNew, restartCount 0)로 정합화한다.
3. **P1**: Hermes task를 direct pythonw hidden action으로 교체하고 launcher에 persistent manual-stop/auth-hold state seam을 추가한다.
4. **P1**: legacy `install_mouse_nudge.ps1`을 retire/rewrite해 shortcut 생성과 기존 process stop을 막는다.
5. **P2**: env_ctl/hubs_ctl/Telegram/task-only/observe-only ownership matrix를 status 출력에 노출한다.

### Ops
1. AgyAutoTriggerTick을 재활성화하거나 rollback으로 되살리지 않는다.
2. `GrokBot-HashVerify`의 현재 `lastTaskResult=1`은 별도 bounded read-only follow-up으로 조사한다.
3. scheduler 정합화는 hand-edit 대신 승인된 hub cutover dry-run/apply 경로로 수행한다.
4. Telegram installer의 "Startup shortcut sole logon trigger" 주석은 현재 observed owner(5분 task, shortcut absent)와 맞지 않으므로 다음 패치 때 정정한다.

## NOT_RUN

- Gradle/build/tests: NOT_RUN — analysis/evidence mode 지시.
- service restart, task registration/cutover Apply, process stop/start: NOT_RUN — read-only audit.
- paid/provider API 호출: NOT_RUN.
- `.env`/`.secrets`/`auth.json`/token/keyring 읽기: NOT_RUN.
- manual-stop live mutation test: NOT_RUN — runtime state를 바꾸므로 수행하지 않음.
- Telegram stdout/stderr 내용 검토: NOT_RUN — 이 감사에 불필요하고 민감 가능성이 있어 메타데이터만 확인.
