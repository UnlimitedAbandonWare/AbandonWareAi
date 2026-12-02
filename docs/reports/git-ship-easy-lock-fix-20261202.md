# Git-Ship-Easy.bat 원클릭 잠금 실패 포렌식 및 개량 보고서 (2026-12-02)

## 1. 실제 사용자 탐색기 실행 잠금 실패 포렌식 원인 분석

### 1.1 실측 타임라인 (`2026-12-02 KST`)
- **11:03:58 KST**: 직전 자동 반영 실행이 로컬 커밋 `322ba1f78e840e06f6561e990673420b4280cdd0` (파일 4건)을 완료하고 `ship.lock`을 `11:04:13 KST` 직전까지 해제했습니다.
- **11:04:07 KST**: 사용자가 Windows 탐색기(`explorer.exe`, `PID 13964`)에서 `Git-Ship-Easy.bat`를 첫 번째로 더블클릭하여 `cmd.exe` (`PID 37832`, `conhost.exe` `PID 19024`)가 기동됐고, 하위 Python 프로세스 **`PID 30276`**이 **11:04:13.763 KST** (`02:04:13Z`)에 `var/codex-assist-git-ship/ship.lock`, **11:04:13.815 KST**에 `var/git-autocommit/daily.lock`을 `CreateFileW(..., dwShareMode=0)` (`FILE_SHARE_NONE`)으로 배타 획득했습니다.
- **11:04:15 KST (8초 후)**: 당시 `Git-Ship-Easy.bat` 실행 콘솔에 중간 진행 로그가 전혀 출력되지 않아 사용자가 멈춘 것으로 오인하고 탐색기에서 두 번째로 더블클릭(`cmd.exe` `PID 38064`, `conhost.exe` `PID 1832`)했습니다.
- **11:04:15 ~ 11:04:51 KST**: 두 번째 실행은 선행 `PID 30276`이 실제 검사·클린 프로젝션·푸시(`~89초` 소요)를 수행하던 중 고정 `timeout_s=30.0`의 `ShipLock` 내부에서 `WinError 32` (`ERROR_SHARING_VIOLATION`)를 만났습니다. 또한 `dwShareMode=0` 때문에 `ship.lock`의 소유자 JSON 본문조차 읽지 못해 소유 PID/단계를 식별하지 못했고, 결국 `ship-lock-timeout`으로 중단되며 `3. 로컬 SHA: 확인 필요`, `4. 원격 SHA: 확인 필요`, `5~7: 없음`을 출력했습니다.
- **11:05:31 ~ 11:05:42 KST**: 정작 첫 번째 실행(`PID 30276`)은 정상적으로 완료되어 `322ba1f78e840e06f6561e990673420b4280cdd0`을 클린 프로젝션으로 `origin/codex/owned-runtime-browser-restart`의 `25b8716650714a28b272023cc8d140af569c4ed3`에 푸시(`publish-state.json` `11:05:31 KST`, `last-ship.json` `02:05:34Z`)하고 종료해 두 잠금 핸들을 모두 반환했습니다.

### 1.2 왜 기존 CLI 검증이 이 장애를 놓쳤는가
1. `--plan-only` 및 단위 모의 테스트는 `ShipLock`을 우회하거나 짧은 타임아웃(`0.05s`)·순차 실행만 검증해, 탐색기 무인자 실행 중 89초 실푸시와 겹치는 실제 다중 프로세스 경합을 재현하지 못했습니다.
2. 기존 `ShipLock`이 `dwShareMode=0`으로 잠금 파일 자체에 소유자 JSON을 기록했기 때문에 경합 시 다른 프로세스가 소유 PID·시작 시각·단계를 판독할 수 없었습니다.
3. 잠금 실패 시 `localSha`·`remoteSha`를 잠금 전에 조회하지 않아 `'확인 필요'`로 남았고, `scopeInspected=False` 상태에서도 `5~7` 항목을 `'없음'`으로 표시해 실제 미검사 상태를 오인하게 만들었습니다.

---

## 2. 원클릭 실행 메커니즘 및 동시성·보고 개량 내역

1. **`Git-Ship-Easy.bat`**
   - 순수 ASCII 유지, `title Git-Ship-Easy`, `PYTHONUTF8=1`, `PYTHONUNBUFFERED=1` 설정, `--one-click` 진입 시 즉시 `[Git-Ship-Easy] Starting automatic GitHub sync...` 배너를 출력해 무출력 대기로 인한 중복 실행 오해를 제거했습니다.
   - 탐색기 더블클릭 종료 후 결과를 읽을 수 있도록 `AWX_RAG_NO_PAUSE` 및 `AWX_NONINTERACTIVE` 기반 `pause` 정책을 보존했습니다.
2. **`scripts/git_ship_concurrency.py`**
   - `CreateFileW` 호출에 `FILE_SHARE_READ` (`0x1`, `FILE_SHARE_WRITE` 비허용)와 `FILE_FLAG_OPEN_REPARSE_POINT` (`0x00200000`) + 정규 파일 검증(`_assert_regular_lock_target`)을 적용하고, `SetHandleInformation(..., HANDLE_FLAG_INHERIT, 0)`·`O_NOINHERIT`·`os.set_inheritable(fd, False)`로 자식 프로세스 핸들 상속 잔류를 차단했습니다.
   - 잠금 상태 관측용 원자적 사이드카 `<lock>.owner.json` (`var/codex-assist-git-ship/ship.lock.owner.json`, `var/git-autocommit/daily.lock.owner.json`)을 도입해 배타 잠금 중에도 타 프로세스가 소유 PID·시작 시각·단계(`update_stage`)·호스트 해시를 안전하게 읽을 수 있도록 했습니다.
   - 6종 잠금 상태를 정밀 분류합니다: `active_owner`, `lingering_child_handle`, `orphan_lock`, `permission_denied`, `sharing_violation`, `same_process_duplicate` (동일 프로세스 재진입 차단 및 획득 중 실패 시 `pending_handles` 역순 롤백 포함, `_try_lock` 내 `errno.EIO` 등 치명 I/O 오류 즉시 전파).
   - `central_exec_coordinator` `portAuth.fenceWriters`와 `wait_for_ownership` 연동 시 `pid`, `pidStart`, `hostHash`를 교차 검증합니다.
   - `scan_in_isolated_index` 내부 `_run_isolated_staged_guard`로 격리 인덱스 대상 `git_staged_guard.py` 사전 검사를 수행하고, `awx.git-staged-scan.v1` 스키마·종료 코드 `(0, 1)`·엄격한 UTF-8 해시 매핑으로 fail-closed 검증해 단일 파일 차단이 전체 클린 커밋을 중단시키지 않도록 했습니다.
3. **`scripts/run_daily_git_autocommit.ps1`**
   - `daily.lock` 배타 `[IO.File]::Open(..., 'OpenOrCreate', 'ReadWrite', 'None')` 핸들을 유지한 채 `Write-LockOwner`로 `daily.lock.owner.json`을 기록(`File.Replace` 재시도 및 공유 쓰기 폴백 포함)하여 Windows 읽기 경합으로 해제 기록이 누락되지 않도록 개선했습니다.
4. **`scripts/git_ship_easy.py`**
   - 즉시 flush되는 한국어 진행 단계(`[1/8]`~`[8/8]`, `[대기]`, `[복구]`)를 출력합니다.
   - 잠금 대기 전 읽기 전용으로 `localSha`와 `remoteSha`를 선조회하며(`401/403/429`/rate-limit은 재시도 없이 즉시 실패 보고), `_one_click_wait_for_locks`가 `active_owner`(타 PID)에 한해 30초 슬라이스(`AWX_SHIP_LOCK_SLICE_S=30.0`, `AWX_SHIP_LOCK_MAX_WAIT_S=180.0`)로 협동 대기한 뒤 획득 시 `_one_click_env` 저장소·원격 기준선을 재검증하고 이어서 커밋·푸시를 진행합니다.
   - `_one_click_scan`에서 `pre-commit-guard:<rule>` 차단을 파일 단위로 보류(`secret-scan:openai` 우선순위 유지)하며, `[4/8]` 원격 조회에는 `_ls_remote_sha_bounded`로 비인증 `remote-unreachable` 일시 오류만 유한 재시도(`401/403/429` 무재시도)합니다.
   - `inspect_locks`의 `OSError`는 fail-closed(`lock_contended=True`)로 처리하고, 영수증 저장은 `ShipLock` 보유 상태에서 `[8/8]` 출력 전에 수행하며, 콘솔 `BrokenPipeError`/`OSError`에도 종료 코드와 영수증이 손실되지 않습니다.
5. **`scripts/git_ship_report.py`**
   - `scopeInspected is False`일 때 5~7번 항목을 `'없음'` 대신 `'미확인'`(`UNINSPECTED`)으로 정확히 표시하고, `format_lock_failure`로 잠금 경로·카테고리·소유 PID·단계·대기 시간을 한국어로 보고합니다.
   - `var/git-ship-easy/last-success.json` 및 실패 영수증 내 `lastSuccessfulShip` 보존, 타 프로세스 잠금 경합(`live_foreign_lock=True`) 시 `last-failed-attempt.json` 분리 기록으로 기존 `last-ship.json` 덮어쓰기를 방지합니다.
   - `_COOKIE_HEADER_RE` 및 ECMA-48 7-bit/8-bit C1 CSI·OSC 시퀀스와 제어문자 정화를 강화했습니다.

---

## 3. 에이전트 지휘 및 교차 검증 기록

- **20-Devin 플릿 편성 및 실행**: `data/agent-handoff/devin-fleet/agy-ff0cd6d8f90fd653bfc2efe0.plan.json` (20개 작업, 충돌 0) 검증·출격 후 실시간 공급자 상한(`providerCap=1..2`, `effectiveSlots=0`, `cpu_wait`, 권고 `SOL_62_TAKEOVER_P0`)에 따라 `d01` 읽기 전용 1건 대기 상태에서 핵심 구현을 `SOL 6.2` 및 부모 에이전트가 적시에 인수·완료했습니다.
- **SOL 6.2 이중 교차 검증**:
  - `SOL 6.2 #1` (설계·구현 주도): `ShipLock` 6종 상태 모델, 사이드카 프로토콜, 슬라이스 재대기, 보고·영수증 분리, 회귀 테스트 보강 수행.
  - `SOL 6.2 #2` (독립 검증, 읽기 전용): 1~4차 잠금·보고 체계 검증 `verdict: PASS` (`data/agent-handoff/agy-codex/20261202-lockfix-sol62-2-r4/last_message.md`, `defects: []`), 5~7차 격리 인덱스 가드 스키마 검증 `verdict: PASS` (`data/agent-handoff/agy-codex/20261202-lockfix-sol62-2-r7b/last_message.md`, `defects: []`), 8차 푸시 후 GitHub CDN 지연 비인증 재시도(`scripts/git_conditional_push.py` `_github_retry_call`, `401/403/429` 무재시도 및 영수증 `verification` 보존) 검증 `verdict: PASS` (`data/agent-handoff/agy-codex/20261202-lockfix-sol62-2-r8/last_message.md`, `defects: []`, `LOOP_CHECKS: 6/6`).

---

## 4. 회귀 테스트 및 실환경 탐색기 검증 현황

### 4.1 13개 자동 회귀 스위트 (전부 `exit 0` 통과)
- `scripts/test_git_ship_concurrency.py`: `23/23` OK (최종 스키마 보완 후 재실행 포함)
- `scripts/test_git_ship_report.py`: `17/17` OK
- `scripts.test_git_ship`: `28/28` OK
- `scripts.test_git_ship_one_click_e2e`: `24/24` OK (스키마 보완 직전 전체 통과, 이후 가드 격리 핵심 E2E `2/2` OK 재확인)
- `scripts.test_git_ship_easy`: `57/57` OK
- `scripts/test_git_ship_env.py`: `16/16` OK
- `scripts/test_git_ship_scope.py`: `10/10` OK
- `scripts/test_git_ship_sync.py`: `11/11` OK
- `scripts/test_gitignore_hygiene.py`: `1/1` OK
- `scripts.test_git_tools_cli` + `scripts.test_git_ship_release_main`: `50/50` OK
- `scripts/test_git_conditional_push.py`: `9/9` OK (`_github_retry_call` CDN 지연 재시도 및 `401/403/429` 무재시도 포함)
- `scripts/test_git_backlog_triage.py`: `4/4` OK
- `scripts/test_daily_git_autocommit.ps1`: `20/20` OK (`{"total":20,"passed":20}`)
- `scripts/git_secret_guard.ps1 -SelfTest`: `[AWX][git-guard][self-test] PASS`

### 4.2 Windows 탐색기 무인자 실환경 인수 검증
- **Live Check 1 (잠금 시간 초과 시 정확한 진단 + 영수증 보호)**: `PID 22140`이 `ship.lock` (`단계: push`) 보유 중 `cmd.exe /d /c ""C:\AbandonWare\demo-1\demo-1\src\Git-Ship-Easy.bat" "` 무인자 실행 시 `exit=3`, `var/codex-assist-git-ship/ship.lock - 활성 작업 대기 초과 (PID 22140, 단계 push, ...)`, `3. 로컬 SHA: 322ba1f78e840e06f6561e990673420b4280cdd0`, `4. 원격 SHA: 25b8716650714a28b272023cc8d140af569c4ed3`, `5~7: 미확인`, `last-ship.json` SHA-256 불변(`c88f30dca92e90dbd9d56449f0838620b03ba22b28c76412fccfdc82bdf6e118`), `last-failed-attempt.json` 분리 기록 확인 완료.
- **Wave 1 실환경 반영 (`task-1913`)**: `PID 43144`가 `ship.lock` (`단계: push`) 40초 점유 중 30초 슬라이스를 넘는 `37.2s` 협동 대기 후 자동 재개하여, `scripts/test_sol62_fallback_executor.py`(`pre-commit-guard:provider-key`)만 격리 보류하고 핵심 파일 **82개**(`scripts-ops 34, test-harness 29, backend-core 7, docs-skills 6, web-ui 3, build-config 2, rag-llm 1`)를 로컬 `3cd2ca94486a2ecae69e8784b0896be81928def7` → 원격 `origin/codex/owned-runtime-browser-restart` `0c5af451127931589445e358db47224505140a7a` (`tree = c9c332f2da102f069e519977a1f2615bb6c26d02`)에 푸시 완료(`verify_github_api` 후속 확인 `ok=True`, 5/5 blob SHA 일치).
- **Live Check 2·3**: GitHub CDN 비인증 재시도 패치 및 본 보고서 반영 이후 최종 Live Check 2(`exit=0` 및 `var/git-ship-easy/last-success.json` 갱신)와 비정상 종료 `[복구]`·이중 동시 실행 무중복 `noop` 검증(Live Check 3)의 최종 영수증은 `var/git-ship-easy/last-ship.json` 및 `var/git-ship-easy/last-success.json`에 기록됩니다.
