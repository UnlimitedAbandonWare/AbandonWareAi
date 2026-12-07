# d03 — Scheduled Tasks and Holds 감사

## 결론 (3줄)
1. OAuth 중복은 실재하지만 doctor의 `duplicateOAuthTasks`는 정본 `AWX-OAuthKeepalive`까지 포함하는 과대포집이다.
2. `GrokBot-Devin10-SOL3-AutoChain`은 superseded이지만 아직 live `Ready`/최근 실행 상태이므로 drain-first이며 현재 cutover 대상이 아니다.
3. `grok-telegram-bridge`는 `rate_limit_429` `HOLD_FATAL`이 유지되고 hold 이후 자동 재시작 증거가 0건이다.

## 검증 완료 — evidence split

### 1. duplicateOAuthTasks 판정: `CONFIRMED_DUPLICATE_LEGACY_BUT_DOCTOR_FIELD_OVERINCLUSIVE`
- 스냅샷 기준 OAuth 이름 활성 작업은 3개다: 레거시 `awx-oauth-refresh-aef5b5fde3`(`var/session-evidence/scheduled_tasks_snapshot_20261206.json:585-603`), 정본 `AWX-OAuthKeepalive`(`:606-625`), 레거시 `AWX_ChatGPT_OAuth_Keepalive`(`:777-795`).
- cutover config는 두 레거시만 disable 대상으로 지정한다(`configs/post_boot_legacy_tasks.json:41-50`); 정본은 대상이 아니다. 확인 명령은 `canonical_oauth_present False`를 반환했다(exit 0).
- 정본 drop-in은 “single hidden owner”가 legacy task/limited refresh/Startup shortcut을 대체한다고 명시한다(`configs/post-boot.d/oauth.json:9`, `:67-81`). 레지스트리도 두 레거시만 `DEPRECATED_HISTORICAL`이다(`configs/orchestration-legacy-registry.json:200-203`).
- 반례/결함: doctor는 이름에 `oauth`가 있는 활성 작업을 전부 모아 `duplicateOAuthTasks`에 넣는다(`scripts/pc_power_boot_doctor.py:225`, `:240`). 따라서 정본까지 duplicate처럼 보이는 과대포집이다.
- read-only DryRun은 exit 0, `mutated=False`, 두 레거시 OAuth만 `disable`/eligible=true를 계획했다. Apply는 실행하지 않았다.
- 권고: doctor 출력을 `oauthTasks`와 `duplicateLegacyOAuthTasks`로 분리하거나 canonical 표시를 추가한다. 실제 Apply 전에는 redacted receipt coverage만 확인하고 자격증명 파일은 열지 않는다.

### 2. GrokBot-Devin10-SOL3-AutoChain 판정: `SUPERSEDED_ACTIVE_DRAIN_THEN_MIGRATE_NOT_IMMEDIATE_CUTOVER`
- 스냅샷에서 `Ready`, `restartCount=0`, `lastTaskResult=0`, 실행 파일은 `grokbot-tools/agent-pool/auto-chain.ps1`이다(`var/session-evidence/scheduled_tasks_snapshot_20261206.json:1033-1052`).
- 레지스트리는 이 작업을 `DEPRECATED_HISTORICAL`로 분류하고 대체 경로를 `agy_continuous_engine.py + devin_fleet_orchestrate.py`로 지정한다(`configs/orchestration-legacy-registry.json:206-209`). canonical fleet owner는 `devin_fleet_orchestrate.py`/`devin_fleet_progress.py`다(`:68-77`).
- 이전 triage는 “drain then migrate new intake only”, 삭제 금지/병행 owner 금지를 명시한다(`docs/ops/synergy-amp-20261206/workers/d09-legacy-scripts-triage.md:37`).
- 반례/현재성: read-only live `Get-ScheduledTask`에서도 `Ready/enabled`였고 마지막 실행은 `2026-12-07T08:23:23+09:00`이었다. 따라서 이미 정지된 historical residue가 아니다.
- 현재 `configs/post_boot_legacy_tasks.json:39-95`의 9개 대상에 AutoChain은 없다(`autchain_present False`, exit 0). 즉 현재 cutover로는 retire되지 않는다.
- 권고: in-flight run ID 회수→canonical managed-fleet parity 확인→신규 intake만 차단하는 별도 retirement/cutover 항목을 만든다. 삭제나 병행 owner는 금지한다.

### 3. zeroRestartCount gaps 판정: `CONFIRMED_CRITICAL_GAP_WITH_OVERBROAD_COUNTING`
- doctor 실행(exit 0)은 `total=61 active=45 disabled=16 logonTriggers=20 zeroRestart=44/45 preLogonGap=True`를 보고했다.
- 핵심 recovery owner `AWX-PostBootRecovery`는 `LogonTrigger+TimeTrigger`인데 `restartCount=0`이다(`var/session-evidence/scheduled_tasks_snapshot_20261206.json:628-647`). live read-only 확인도 `restartCount=0`이었다.
- doctor 자체 remediation은 `AWX-PostBootRecovery`에 `RestartCount 3`, `RestartInterval 2분`을 권고한다(`scripts/pc_power_boot_doctor.py:371-372`).
- 반례/과대계상: 활성 45개 중 44개가 0이지만 모든 시간 triggered/one-shot 작업이 restart-on-failure를 가져야 하는 것은 아니다. non-zero counterexample은 `GrokBot-RationaleHub`로 live `restartCount=999`였다.
- doctor는 docstring상 live task 분석을 말하지만 구현은 고정 스냅샷만 읽고 없으면 unavailable을 반환한다(`scripts/pc_power_boot_doctor.py:203-214`). 또한 readiness를 항상 `READY_WITH_RESTART_COUNT_GAP`로 hard-code한다(`:336-338`).
- 권고: raw count와 `criticalZeroRestartTasks`를 분리하고, live-task fallback을 구현하거나 docstring을 수정한다. 실제 RestartCount 변경은 별도 승인/백업 후 진행한다.

### 4. grok-telegram-bridge HOLD_FATAL 판정: `HOLD_FATAL_RATE_LIMIT_429_NO_RETRY_PRESERVED`
- 상태 파일에는 fatal 429 실패 2건이 기록돼 있다(`var/post-boot-recovery/restart-guard-state.json:697-723`). 활성 hold는 `state=HOLD_FATAL`, `cause/reason=rate_limit_429`이며 `2026-12-03T20:34:20.611428Z`에 latch됐다(`:726-737`).
- 유일한 restartEvent는 hold 이전인 `2026-12-01T22:23:56.625695Z`다(`:748-759`). empirical parse는 `restarts_after_hold=0`, `manualClears=0`을 확인했다(exit 0); 상태 파일상 `manualClears`도 비어 있다(`:750`).
- 최신 boot counter reset(`new_os_boot`, `2026-12-06T22:28:17.490341Z`) 이후에도 서비스 상태는 `HOLD_FATAL`이다(`:738-742`, `:761-764`). 구현은 boot 시 counter만 reset하고 fatal hold를 유지한다(`scripts/post_boot_restart_guard.py:509-515`).
- guard는 fatal hold에서 `authorize_restart`를 `allowed=False/HOLD_FATAL`로 거부하고(`scripts/post_boot_restart_guard.py:738-741`), healthy evidence도 hold를 지우지 않으며(`:909-917`), explicit manual clear만 hold를 제거한다(`:987-996`). recovery loop도 fatal hold를 probe/recover 전에 먼저 확인하고 continue한다(`scripts/post_boot_recover.py:1668-1674`).
- focused unittest 2개(`429 hold reboot/persistence`, `manual-clear-only recovery`)는 exit 0 / OK였다.
- 권고: 자동 재시작 금지를 유지한다. quota/rate-limit 회복 또는 route-policy 변경 후에만 operator-approved manual clear와 controlled verification 1회를 허용한다.

### 5. cutover script safety positive evidence
- DryRun은 health 포함 계획만 만들고 `mutated=false`를 반환한다(`scripts/post_boot_task_cutover.ps1:415-472`).
- Apply는 사전 health gate(`:475-480`), task XML export/hash(`:518-524`), disable readback(`:556-559`), shortcut backup/hash/readback(`:574-584`), post-health check(`:595-601`)를 갖는다.
- rollback은 Antigravity/AgyAutoTrigger를 re-enable하지 않도록 제외한다(`:654-661`, `:689-699`).

## NOT_RUN split
- `post_boot_task_cutover.ps1 -Apply/-Rollback`: audit-only 범위라 실행하지 않았다.
- `AWX-PostBootRecovery` RestartCount 변경: 별도 승인된 scheduler mutation이 필요하다.
- `grok-telegram-bridge` manual clear/restart: 429 no-retry 보존 정책상 실행하지 않았다.
- `.env`/`.secrets`/`auth.json` 또는 OAuth credential 파일 검사: 금지되어 열지 않았다.
- full test suite/Gradle/build/server restart: 범위 밖이다. scoped unittest 2개만 실행했다.

## 산출물
- machine summary: `var/postboot-synergy-20261207/workers/d03-scheduled-tasks-and-holds/summary.json`
