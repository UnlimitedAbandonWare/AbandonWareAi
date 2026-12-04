# Windows 재부팅 이후 개발 환경 복구 및 자동 실행 체계 고도화 보고서 (2026-12-04)

> 기준 부팅 시각(OS Boot Time): `2026-12-03T20:27:18.905728Z` (`2026-12-04 05:27:18 KST`)
> 기준 프로젝트 루트: `C:\AbandonWare\demo-1\demo-1\src`

---

## 1. 서비스·도구 전수 분류 (상시 / 온디맨드 / 제외·보류)

과거 Codex Desktop(48개 샘플 세션)·Antigravity `brain`(27개 Markdown 아티팩트)·Git 이력(`origin/codex/owned-runtime-browser-restart` 팁과 `HEAD` 동일 트리, merge base 대비 1,770개 경로)·로컬 소스·Windows 작업 스케줄러·포트 리스너·런타임 영수증을 대조해 분류했습니다.

| 구분 | 대상 서비스 / 도구 | 포트 / 프로세스 / 상태 | 분류 및 판단 근거 |
| --- | --- | --- | --- |
| **상시 코어 (부팅 복구)** | Caddy HTTPS 리버스 프록시 | `:80`, `:443` (`caddy.exe` PID `18340`) | **보존·상시**. HTTPS `:443` HTTP 200 응답. 어떤 복구 경로도 `caddy.exe`를 종료/재시작하지 않음 |
| **상시 코어 (부팅 복구)** | Spring Boot Main + Soniox 사이드카 | `:18180 /chat`, `:18181 /actuator/health`, `:18182` (PID `23952`), Soniox PID `25540` (`:50936`) | **보존·상시**. `/chat`·`/actuator/health`·`/api/chat/models`(35개 모델) HTTP 200. 강제 재시작 제외 |
| **상시 코어 (부팅 복구)** | Ollama Tier 1 임베딩 | `:11435` (PID `15852`, RTX 3060, 10개 모델, `qwen3-embedding:4b`) | **상시**. `/api/tags` HTTP 200 |
| **상시 코어 (부팅 복구)** | ChatGPT OAuth Keepalive | `AWX-OAuthKeepalive` (`Ready`, `LastTaskResult=0`), `var/chatgpt-oauth-keepalive.json` | **상시**. 네트워크 게이트 준수·기존 영수증 기반 상태 확인 |
| **상시 개발·오케스트레이션** | Spring Boot Dev + Soniox 사이드카 | `:18190 /chat`, `:18191 /actuator/health`, `:18192` (PID `17692` `@../java.args`), Soniox PID `31656` (`:50242`) | **상시 개발**. `psutil` 부재 환경 오탐(`foreign_port_conflict`)을 `g2-runtime` 영수증 기반 `cwd` 폴백으로 해소 |
| **상시 (신규 복구 발굴)** | **Rule Breaker 2.0 + 듀얼 GPU Ollama** | `:18290 /health` (PID `21620`, `ready:true`), `:11437` RTX 3060 `Ctx=16384` (PID `52904`), `:11438` RTX 3090 `Ctx=8192` (PID `32872`) | **부팅 복구 편입**. 기존 부팅 후 미기동 상태 발견 → 빌드 배포(`sync-deploy.ps1`) + `post_boot_rule_breaker.ps1` + `rule-breaker.json` + `AWX-RuleBreakerEnsure`(`PT25S`) + `AWX-PostBootRecovery`(`PT5M`) 자동 복구 실증 |
| **상시 개발·오케스트레이션** | MemSync · LiveState · DevinDispatchWatch · DevinSubTick · Hub/Gateway | MemSync(1,731 entries), LiveState, Ticker PID `25724`, MemHub `:18790/health`, RationaleHub `:18310/healthz`, OpenClaw `:18789/`, `mouse_nudge` (`6292 -> 10552`) | **상시/유휴 보존**. `devin-sub-ticker` 유휴 종료(`ticker-idle-clean`) 정상 분류, `mouse_nudge`는 venv shim 부모-자식 구조 확인 |
| **온디맨드 / 선택형 (Tier 3/4)** | Neo4j Local, AWX MCP HTTP (`:8765`), Ollama `:11434`, Hermes_Gateway, MemHubWaveRunner, HashVerify, SandboxDoctor, DocRefresh, Playwright, `Demo1-ElevatedReload`, 형제 프로젝트(`codex-rag-tooling`, `abandonware-workbench`, `display-test-01`), Codex/Devin/Grok CLI, **Antigravity IDE** | `Neo4j 5.26.32` (`checksumVerified=true`, `stopped`), `:8765` / `:11434` inactive | **자동 기동 제외**. 필요 시 수동/태스크 기동. `Antigravity`는 계정 보호 및 사용자 직접 실행 경계 준수로 자동 기동·태스크 등록 영구 차단 |
| **부작용 제외 / 치명 보류** | `AWX-DailyGitAutoCommit`, `GrokTelegramBridge-Recovery`, 레거시 Cutover 4종(`AWX_ChatGPT_OAuth_Keepalive`, `awx-oauth-refresh-aef5b5fde3`, `TriadAutoResume`, `TwinOllama-11435-3060`), `Startup\Ollama Unified E.lnk` | AutoCommit exit `2` (`secret-scan-blocked`), Telegram `HOLD_FATAL` (`http_429` since 2026-11-28), `Ollama Unified E.lnk` 격리 완료 | **보존·차단 유지**. `401/403/429` 무재시도, 비밀 스캔 보류 유지, 데이터 삭제/강제 초기화 없음 |

---

## 2. 재부팅 이후 결함 원인 및 패치 내역

| 영역 | 발견한 구조적 결함 | 적용한 패치 및 핵심 파일 |
| --- | --- | --- |
| **비-psutil 헬스 프로브** | 기본 `uv` CPython에서 `psutil` 부재 시 `probeErrors: ['psutil-unavailable']`, `bootTime: None` 발생 및 `spring-dev`(`@../java.args`)의 `cwd` 미확보로 `foreign_port_conflict` 오탐 | [post_boot_health.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/post_boot_health.py), [test_post_boot_health_usability.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_post_boot_health_usability.py): Windows `netstat -ano` · `LastBootUpTime`/`GetTickCount64` 폴백 + `pid`/`exe`/`created` 검증 기반 `g2-runtime` `cwd` 폴백 추가, Rule Breaker/`11437`/`11438`/Neo4j 카탈로그 정합화 |
| **Devin Sub-Ticker 유휴 오탐** | `devin_sub.py:2327`이 유휴 큐 시 `tick.pid`/`tick-runtime.json`을 삭제하고 정상 종료하는데 `env_session_ensure.py`가 이를 `down`으로 오판 | [env_session_ensure.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/env_session_ensure.py), [test_env_session_ensure_eye.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_env_session_ensure_eye.py): 유휴 + dispatcher 감시 영수증 유효 시 `ticker-idle-clean`(`healthy`) 분류, `<150ms` 큐 타임아웃 가드 |
| **부팅 복구 DAG 및 워치독** | `AWX-PostBootRecovery` 기본 등록 시 워치독 반복 트리거 누락·상대 경로·`START_PENDING` 고착 및 `"httpStatus":401/403/429` JSON 키 미탐지로 인한 재시도 위험 | [post_boot_recover.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/post_boot_recover.py), [test_post_boot_recover_hardening.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_post_boot_recover_hardening.py): 드롭인 DAG 로드(14건), 워치독 백오프·`"httpStatus":401/403/429` 치명 보류 즉시 잠금(`latch_fatal`) 강화 |
| **MemSync 손상 자가 복구** | 재부팅 직후 tail 손상 레코드 복구 시 이력 손실 위험·구조화 진단 부족 | [memsync.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/memsync.py), [test_memsync_post_boot_recovery.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_memsync_post_boot_recovery.py): 원자적 백업·유효 이력 보존·corrupt tail 격리(`repair-journal`, `--auto-repair-corrupt`) |
| **Rule Breaker 2.0 & GPU** | `/health`가 Ollama 오류에도 `ok:true` 반환, `sync-deploy.ps1` 빌드·백업 경계 약함, `start-ollama-gpu.ps1` 기본 `Ctx=8192` 테스트 충돌, 런처의 Ollama `401/403/429` HTTP 상태 영수증 누락 및 부팅 자동기동 부재 | [health.controller.ts](file:///C:/AbandonWare/demo-1/demo-1/src/rule-breaker/src/health/health.controller.ts), [sync-deploy.ps1](file:///C:/AbandonWare/demo-1/demo-1/src/rule-breaker/ops/sync-deploy.ps1), [start-ollama-gpu.ps1](file:///C:/AbandonWare/demo-1/demo-1/src/rule-breaker/ops/start-ollama-gpu.ps1), [health-readiness.test.js](file:///C:/AbandonWare/demo-1/demo-1/src/rule-breaker/test/health-readiness.test.js), [post_boot_rule_breaker.ps1](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/post_boot_rule_breaker.ps1), [rule-breaker.json](file:///C:/AbandonWare/demo-1/demo-1/src/configs/post-boot.d/rule-breaker.json), [test_rule_breaker_post_boot.ps1](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_rule_breaker_post_boot.ps1): `httpStatus` 보존·`OLLAMA_BLOCKED` 전파·`401/403/429` 무재시도 확인 |
| **의존성 순서·중복 기동 방지** | 스윕 스크립트에 RuleBreaker 미포함 및 유휴 Ticker 재기동 위험 | [check_and_autostart_services.ps1](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/check_and_autostart_services.ps1), [test_check_autostart_idempotency.ps1](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_check_autostart_idempotency.ps1): `Caddy→Spring→Ollama→RuleBreaker→MemSync→LiveState→DevinDispatchWatch→DevinSubTick` 순서·Mutex·기존 PID 보존 |
| **Windows 작업 스케줄러·Cutover** | `AWX-PostBootRecovery` 기본 5분 워치독/Hermes `pythonw.exe` 미적용, `post_boot_task_cutover.ps1` 권한 거부 `missing` 혼동·롤백 시 `AgyAutoTriggerTick` 재활성화 위험, `AuditAllApply`가 `DevinSubTick` 권한 거부에서 중단 | [install_post_boot_task.ps1](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/install_post_boot_task.ps1), [post_boot_task_cutover.ps1](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/post_boot_task_cutover.ps1), [post_boot_legacy_tasks.json](file:///C:/AbandonWare/demo-1/demo-1/src/configs/post_boot_legacy_tasks.json), [test_post_boot_task_installer.ps1](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_post_boot_task_installer.ps1): `PT5M` 워치독 기본화, `AWX-RuleBreakerEnsure`(`PT25S`), `access_denied`/`elevation_required` vs `missing` 분리, 롤백 시 `AgyAutoTriggerTick`·Antigravity 작업 재등록/재활성화 영구 차단, `Ollama Unified E.lnk` 격리, `APPLY_PARTIAL` |
| **런타임 상태·드롭인 정리** | 부팅 전 잔류 스윕·세션 파일 정리 미흡 및 `desktop-helpers.json`/`hubs.json` 메타데이터 보강 필요 | [post_boot_runtime_state.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/post_boot_runtime_state.py), [desktop-helpers.json](file:///C:/AbandonWare/demo-1/demo-1/src/configs/post-boot.d/desktop-helpers.json), [hubs.json](file:///C:/AbandonWare/demo-1/demo-1/src/configs/post-boot.d/hubs.json), [test_post_boot_runtime_state_heal.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_post_boot_runtime_state_heal.py): `--apply` 시 pre-boot 잔류 아카이빙 + `operation.lock`/`manage.py` 무변이 보장 |
| **Hub·Hermes·Helper·BAT 래퍼** | 허브·헬퍼 중복 기동/작업 디렉터리 누락 및 `Doctor-Scripts.bat`/`Watch-Agents.bat` 비대화형 `pause`·CPython 경로 문제 | [post_boot_hubs_ctl.ps1](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/post_boot_hubs_ctl.ps1), [post_boot_hermes_launch.ps1](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/post_boot_hermes_launch.ps1), [post_boot_helpers.ps1](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/post_boot_helpers.ps1), [test_post_boot_hubs_idempotency.ps1](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_post_boot_hubs_idempotency.ps1), [Doctor-Scripts.bat](file:///C:/AbandonWare/demo-1/demo-1/src/Doctor-Scripts.bat), [Watch-Agents.bat](file:///C:/AbandonWare/demo-1/demo-1/src/Watch-Agents.bat), [test_root_bat_wrappers.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_root_bat_wrappers.py) |
| **체크포인트·Agent Eye 오분류** | 재부팅 중단 vs 현 부팅 실행(`ACTIVE_LIVE`) 구분 부족 및 과거 `RATE_LIMITED=1`의 거짓 SOL 재라우팅 지시 발행 | [post_boot_checkpoint_resume.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/post_boot_checkpoint_resume.py), [test_post_boot_checkpoint_reconcile.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_post_boot_checkpoint_reconcile.py), [state_classifier.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/orch/eye/state_classifier.py), [test_eye_cooldown_directive.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_eye_cooldown_directive.py) |
| **통합 제어 진입점 & E2E 스위트** | 전체 복구를 한 번에 실행·점검하는 통합 CLI 부재 및 워치독 `exit=3` `ALREADY_RUNNING` 오인 처리, `PYTHONUTF8=1` 하위 테스트 충돌 및 `PT5M` 레이스 | [Vibe.bat](file:///C:/AbandonWare/demo-1/demo-1/src/Vibe.bat), [post_boot_env_ctl.ps1](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/post_boot_env_ctl.ps1), [test_post_boot_env_ctl.ps1](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_post_boot_env_ctl.ps1), [test_post_boot_e2e_dryrun.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_post_boot_e2e_dryrun.py) |

---

## 3. 실제 실행 및 검증 결과 (비재부팅 호스트 검증)

### 3.1 통합 복구·배포·스케줄러 실제 적용 결과
- **Rule Breaker 빌드 배포**: `rule-breaker/ops/sync-deploy.ps1 -VerifyDeploy` → exit `0`, `C:\AbandonWare\rule-breaker\dist\main.js` 생성 확인, `rb.config.json` SHA-256 무변이(`1241efec...64c4`).
- **Windows 작업 스케줄러 적용 (`install_post_boot_task.ps1`)**:
  - `AWX-PostBootRecovery`: Hermes `pythonw.exe`, `AtLogOn PT15S` + `PT5M` 워치독 반복, `IgnoreNew`로 등록(`APPLY_OK`). 이후 `07:11:11 KST`에 스케줄러가 스스로 기동하여 중지된 Rule Breaker(`21620`)를 자동 복구함.
  - `AWX-RuleBreakerEnsure`: `AtLogOn PT25S` 등록(`APPLY_OK`).
  - `-Apply -AuditAll`: `DevinDispatchWatch`, `GrokTelegramBridge-Recovery`, `GrokBot-RationaleHourly`, `GrokBot-RationaleHub`(트리거 중복 `0x800710E0`·빈 작업 디렉터리 제거) 자동 복구(`APPLY_PARTIAL`). 관리자 권한 ACL 보호 작업 4건(`DevinSubTick`, `MemHub`, `MemHubWaveRunner`, `AWX_ChatGPT_OAuth_Keepalive`)은 `skipped-permission-denied`로 안전 분리.
- **레거시 Cutover (`post_boot_task_cutover.ps1 -Apply`)**: `APPLY_OK` — `Startup\Ollama Unified E.lnk` 격리 1건 완료, 권한 필요 작업 4건은 `skippedPermissionDenied: 4`(`skippedMissing: 0`)로 정확 분류.
- **통합 진입점 연속 2회 실실행 (`Vibe.bat env recover -Headless -Json`)**:
  - 1차·2차 모두 `rc: 0`, `status: HELD` (`watchdog=ALREADY_RUNNING/3`, `rule-breaker=OK/0`, `live-state=OK/0`, `memsync=OK/0`, `env-session=OK/0`, `health=HELD/2` — 제외 대상 `grok-telegram-bridge` 1건만 `HOLD_FATAL`).
  - 7개 핵심 프로세스 PID(`18340` Caddy, `23952` Main Spring, `17692` Dev Spring, `15852` Ollama 11435, `21620` Rule Breaker, `52904`/`32872` GPU Ollama) 연속 실행 전후 **100% 동일**.

### 3.2 라이브 엔드포인트 · 브라우저 · DB · 오케스트레이션 상태
- **웹·HTTP 프로브**: `https://abandonwareai.kro.kr/` (`200`), `/chat` (`200`), `127.0.0.1:18180/`·`/chat` (`200`), `18181/actuator/health` (`200`), `18190/chat` (`200`), `18191/actuator/health` (`200`), `18180/api/chat/models` (`200`, 35개 모델), `18290/health` (`200`, `ready: true`), `11435`/`11437`/`11438` `/api/tags` (`200`), `18790/health` (`200`), `18310/healthz` (`200`), `18789/` (`200`).
- **Playwright Edge & Live Browser 검증**: `chat_public_browser_verify.mjs` (`http://127.0.0.1:18180/chat` & `https://abandonwareai.kro.kr/chat`, `--browser-channel msedge`) → 모두 `verdict: PASS`, `consoleErrors: 0`, `assetFailures: 0`. `browser` 서브에이전트 화면 검증에서도 홈페이지→`/chat`, `GPT-6.2 Sol · OAuth`, 입력창·전송 버튼·요청 실패 0건 확인. (`operatorAuth` 로그인 프로필 상태는 `NOT_RUN`)
- **종합 헬스(`post_boot_health.py --json --summary-table`)**: `failed: 0`, `agentUsabilityAttention: 0` (`memsync`, `live-state`, `devin-sub-ticker`, `devin-dispatcher`, `mcp-launchers`, `sol62-oauth-readiness` 전부 `healthy`), `healthy: 17`, `inactive: 10`, `attention: 1` (`grok-telegram-bridge` `HOLD_FATAL`).
- **H2 DB / Neo4j / MCP / SOL / Devin**: `lmsdb.mv.db`(28,069,888B, `18180` 정상 점유), `Neo4j 5.26.32`(`initialized=true`, `checksumVerified=true`, opt-in `stopped`), `awx_host_runtime.py status` exit `0`, `agy_codex_sol.py status` (`gpt-6.2-sol`, `Active Processes: 0/999`), `devin_sub.py pool-status` (`tickerAlive: 25724`, `accountPaused: false`).

### 3.3 자동화 E2E 및 집중 회귀 테스트 (`test_post_boot_e2e_dryrun.py` 최종 통과)
- `C:\Users\nninn\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe -B -m unittest -v scripts/test_post_boot_e2e_dryrun.py` → **`Ran 14 tests in 379.789s — OK` (`failures=0`, `errors=0`)**:
  - 내부 `test_focused_regression_suites`를 통해 W07~W18 Python unittest 16종 + pytest 3종 + PowerShell 5종 + Rule Breaker Node 4종 테스트 전부 재통과 확인 (Agent Eye `test_eye_cooldown_directive.py`·`test_agent_eye_acceptance_12scenarios.py`, `Rule Breaker` `33/33`·`test_rule_breaker_post_boot.ps1` 다중 차단 `httpStatus` 전파 포함, `test_post_boot_task_installer.ps1` `127 checks`, `test_post_boot_recover_hardening.py` `12/12` 포함).

---

## 4. 미실행(`NOT_RUN`) · 남은 문제 및 운영자 안내

1. **실제 Windows 재부팅 검증 (`NOT_RUN`)**: 사용자 승인 전 OS 재부팅은 수행하지 않았습니다. 실제 재부팅 직후 `PT15S`/`PT25S`/`PT30S` 지연 트리거 및 전체 스택 무개입 복원 여부는 사용자 승인 후 재부팅으로 최종 확정해야 합니다.
2. **관리자 권한 상승 작업 1회 적용 권장 (`NOT_RUN` — 표준 권한 한계)**:
   아래 두 명령을 관리자(Elevated) PowerShell에서 1회 실행하면 권한 ACL이 잠긴 잔여 4개 작업 수리 및 레거시 4개 비활성화가 완료됩니다.
   - `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/install_post_boot_task.ps1 -AuditAll -Apply`
   - `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/post_boot_task_cutover.ps1 -Apply`
3. **기존 스코프 외 레거시·보류 항목**:
   - `scripts/tests/test_post_boot_15_cutover.py`는 단독 실행 시 `6/6` 통과하며(`170`행 `missing` 단언은 의도적 부재 테스트용), `scripts/tests/test_post_boot_19_runtime_state.py`는 `11건 중 9건 통과, 1건 실패·1건 오류`로 보안·보존 강화 동작과 대비되는 구버전 계약(`operation.lock` in-place `would-repair`·`last-sweep.json` 재기록 기대)을 반영한 레거시 테스트입니다.
   - `aw-dev.ps1` / `Doctor-Agents.bat`는 기존 작업 트리의 tracked-deleted 파일(`tools/local_dev/*`, `tools/agents/*`)로 인해 미동작 상태(사용자/이전 세션 삭제분 보존).
   - `GrokTelegramBridge-Recovery` `HOLD_FATAL` (`http_429`) 및 `AWX-DailyGitAutoCommit` Unit 3 (`secret-scan-blocked`) 보류 유지.

---

## 5. `Vibe.bat env` 통합 진입점 사용법

```bat
Vibe.bat env                  :: recover 실행 (의존성 순 전체 복구·상태 반영)
Vibe.bat env recover -DryRun  :: 변경 없이 복구 계획 시뮬레이션
Vibe.bat env status           :: 전체 헬스·세션·스케줄러 감사·체크포인트 조회
Vibe.bat env start-missing    :: 중지된 Tier 1/2 및 Rule Breaker만 선택 기동
Vibe.bat env resume           :: 재부팅 중단 체크포인트·플릿·검증 대기열 읽기 전용 점검
Vibe.bat env autostart -DryRun :: 작업 스케줄러·레거시 Cutover 시뮬레이션 (-Apply로 반영)
```
