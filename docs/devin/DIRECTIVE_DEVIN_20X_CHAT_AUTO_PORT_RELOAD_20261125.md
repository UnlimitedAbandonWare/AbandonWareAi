@objective-executor @demo1-devin-source-orchestrator @demo1-vibe-max-agency @demo1-core-request-router @meta-rayban-display @demo1-meta-display-simple-caption @demo1-meta-display-resume @frontend-display-debug @demo1-conversate-hint-context @demo1-evidence-debugging @demo1-repairing-from-live-evidence @rag-search-diagnosis @search-zero-result-recovery @safe-source-edit @compile-verify-smoke @start-rag-reload @positive-negative-neutral-judge @SKILL.md

[ANTI-STOP] 이 지시서는 읽고 끝내는 것이 아니라, 아래 명시된 4편대 20기 데빈(Devin-01~Devin-20) 분담 작업을 실제로 샤딩·출격·검증하는 총괄 실행 지휘서입니다.
[DEVIN 총괄 지휘서] https://abandonwareai.kro.kr/chat 코덱스 수정 자동 포트 재기동 체계 정교화 20기 출격 지시서 — 2026-11-25 08:35 KST
파일 ID: PASTE_DEVIN_FLEET20_CHAT_AUTO_PORT_RELOAD_20261125
상태: OVERVIEW (20기 총괄 지휘서 — 개별 20개 브리프는 비겹침 파일 범위로 분할 생성 후 devin_runner.py / devin_dispatch.ps1 단일 대기열로 일괄 접수)
Project Root: C:\AbandonWare\demo-1\demo-1\src
Set-Location C:\AbandonWare\demo-1\demo-1\src
외부 API: 0회 (실호출 0)
ledger: data\agent-handoff\devin-fleet20-chat-reload-20261125\

## 0. 한 줄 목표
`https://abandonwareai.kro.kr/chat`(포트 `18180`/`18181`/`18182`, 개발 `18190`, 격리 검증 `19950`, Caddy TLS 프록시)에 대해 코덱스(Codex) 편집 완료 시 자동으로 빌드·검증·포트 재기동·롤백을 수행하는 현행 체계(`vibe_chat_autorefresh.py` + `vibe_chat_refresh.py` + `run/g2-runtime/manage.py` + `.codex/hooks.json`)를 데빈 20기(Wave 1 병렬 17기 + Wave 2 허브 통합 3기)로 정교화하여 즉각 트리거·선택적 검증·무중단 드레인·전체 에셋 무결성·`/chat` UI 실시간 재기동/SSE 복구 관측성·E2E 카오스 검증까지 완비한다.

## 1. 라이브 사실 (읽기 전용 확인, 2026-11-25 08:25~08:33 KST)
- 가동 중인 런타임 (`python -B run\g2-runtime\manage.py status` 및 `/actuator/info`, `/actuator/health` 실측):
  - `main` (포트 `18180`/`18181`/`18182`): PID `59444`, 릴리스 `boot-f3901c26ae0dde5ba0d6` (`src111_merge15`, 브랜치 `codex/owned-runtime-browser-restart`, 빌드 `2026-11-25T00:46:36+09:00`), `/actuator/health` = `UP`, 공개 `https://abandonwareai.kro.kr/chat` HTTP 200.
  - `dev` (포트 `18190`/`18191`): PID `48732`, 릴리스 `boot-2e236bf1de3f9c6738d9`, `/actuator/health` = `UP`.
  - `candidate` (포트 `19950`): 검증 후 종료 상태 (`alive: false`).
  - `caddy.exe` (PID `37476`): `C:\Users\nninn\AppData\Local\AbandonWareAI\optional-https\abandonwareai.kro.kr\Caddyfile` (`reverse_proxy 127.0.0.1:18180` 단독 지시문, `lb_try_duration`/`lb_try_interval`/`health_uri` 미설정, `admin off`, `port_registry.json`상 `NEVER_RESTART`).
- 자동 재기동 스케줄러 및 훅 현황:
  - Windows 작업 스케줄러 `AWX-Chat-Source-Refresh`: 1분 주기(`PT1M`)로 `vibe_chat_autorefresh.py tick` 실행 (`var/chat-vibe-refresh/automatic/state.json` `target='main'`, 기준 파일 `2556`개, `last-tick.json`: `NO_CHANGE`).
  - `.codex/hooks.json`: `UserPromptSubmit` -> `vibe_chat_refresh.py begin` (`:49`), `Stop` -> `vibe_chat_refresh.py stop` (`:125`).
  - `AWX-G2-Main-Recovery` (5분 주기 `manage.py ensure`) 및 `AWX-G2-Main-Daily-Refresh` (04:00 `manage.py promote`) 공존.
  - 단위 테스트 `python -B -m unittest discover -s scripts -p "test_vibe_chat_*.py"` -> **37건 PASS** (1.670s).
- 확인된 현행 한계(정교화 대상):
  1. [트리거/감지] `Stop` 훅(`vibe_chat_refresh.py:82-122`)은 수동 `build --on-stop` 큐만 실행하며, 일반 리스 편집 완료 시 최대 60초 스케줄러 폴링 대기 발생; `source_edit_lease_contract.ps1:419`는 디렉터리(`reservePaths`)에 대해 `codexRuntime.images`를 생략; `vibe_chat_autorefresh.py:244-270`는 일시적 런타임/네트워크 오류에도 `lastAttempt`로 스냅샷을 영구 동결하며 `another-runtime-operation-active`만 1회 재시도.
  2. [빌드/에셋 검증] `vibe_chat_refresh.py:17-20`은 변경 경로와 무관하게 Java 테스트 2개만 고정 실행(`ChatWorkflowFinalVerificationReleaseGateTest`, `FinalVerifierRuntimeContractTest`)하고 프론트엔드 JS/CSS 변경 시 JS 계약 테스트를 돌리지 않음; `manage.py:15, 269-283`의 `prove_chat_asset`은 `/js/chat.js` 1개와 `/assets/g2-connect/*`만 해시 검증하고 `chat-ui.html`의 나머지 `/js/*.js`, `/css/*.css`를 미검증; `build/restart-verify-vibe-chat-*` 및 `releases/boot-*` 자동 정리 부재.
  3. [포트 컷오버/드레인] `application-meta-display.yml`에 `server.shutdown: graceful` 및 `management.endpoint.health.probes.enabled: true` 미설정; `manage.py:203-213`은 `Stop-Process` 즉시 종료 전 활성 SSE 스트림(`ChatRunRegistry`) 드레인 대기와 종료 후 `18180/18181/18182` 포트 해제 폴링(`wait_ports_free`)이 없음; `ensure`가 `wait_seconds=0`으로 `promote`와 `operation.lock` 경합 시 `FAIL` 기록; `var/live-test/active.json` 유예 가드 미연동.
  4. [`/chat` UI/SSE 관측성] 공개 `/api/chat/ui-heartbeat`(`ChatUiHeartbeatController`/`Payload`)에 비민감 `runtimeRelease`(`buildId`/`jvmStartedAt`) 미노출; `/chat` 브라우저 화면에 포트 18180 재기동 중 안내 배너·새 릴리스 감지·SSE `502/503` 백오프 재연결 모듈 부재; 자동 갱신 상태 1초 요약 CLI 및 `#chatInspector` 연동 부재.

## 2. 기준 해시 표 (2026-11-25 08:33 KST 실측)
| 경로 | sha12 | git 상태 | 권한 (Wave / 오너) |
|---|---|---|---|
| scripts/vibe_chat_refresh.py | 887cc5612028 | - | 수정 (Wave 1: Devin-01) |
| scripts/test_vibe_chat_refresh.py | 7597f50b793e | - | 수정 (Wave 1: Devin-01) |
| __patch_drop__/source_edit_lease_contract.ps1 | 231427dafe7c | - | 수정 (Wave 1: Devin-03) |
| main/resources/application-meta-display.yml | 3c47bb2f558a | - | 수정 (Wave 1: Devin-11) |
| main/java/com/example/lms/service/chat/ChatRunRegistry.java | a83aec949ac3 | - | 수정 (Wave 1: Devin-12) |
| main/java/com/example/lms/web/ChatUiHeartbeatController.java | 327c6525a679 | - | 수정 (Wave 1: Devin-16) |
| main/java/com/example/lms/web/ChatUiHeartbeatPayload.java | de1a97178182 | - | 수정 (Wave 1: Devin-16) |
| run/g2-runtime/manage.py | aeef36794d37 | - | 수정 (Wave 2: Devin-13) |
| scripts/test_vibe_chat_main.py | 0d8ac2b13660 | - | 수정 (Wave 2: Devin-13) |
| scripts/vibe_chat_autorefresh.py | 4a1373f2b919 | - | 수정 (Wave 2: Devin-15) |
| scripts/install_vibe_chat_autorefresh_task.ps1 | 0928d37fec30 | - | 수정 (Wave 2: Devin-15) |
| scripts/test_vibe_chat_autorefresh.py | f6b2a5e22af4 | - | 수정 (Wave 2: Devin-15) |
| main/resources/templates/chat-ui.html | 90ed77d3f3ec | - | 수정 (Wave 2: Devin-20) |
| main/resources/static/js/chat.js | 66dbbfd90423 | - | 절대 금지 (건드리지 않음; 신규 모듈 분리) |
| main/resources/static/js/chat-progress-view.js | 503c0ef1a237 | - | 읽기 전용 (참조용) |
| main/java/com/example/lms/debug/buildinfo/AwxBuildInfoContributor.java | fa42713ef176 | - | 읽기 전용 (참조용) |
| main/java/com/example/lms/security/ChatOpenSecurityConfig.java | 83bf3fde0f37 | - | 읽기 전용 (프로브/보안 경계 확인) |
| run/g2-runtime/launch.ps1 | 6294a7d2e536 | - | 읽기 전용 |
| run/g2-runtime/spawn.py | 77b8fa130071 | - | 읽기 전용 |
| run/g2-runtime/README.md | 8c57b59328a6 | - | 읽기 전용 |
| scripts/port_reload/ChangeClassifier.ps1 | 557142e998ae | - | 읽기 전용 (정합 참조) |
| scripts/port_reload/ReloadLock.ps1 | 57d703ae38a5 | - | 읽기 전용 (참조) |
| scripts/port_reload/PostReloadVerify.ps1 | df2e15c86f7b | - | 읽기 전용 (참조) |
| docs/PRIMARY_SURFACE.md | 35c072c4eee5 | - | 읽기 전용 (SSOT) |
| C:/Users/nninn/AppData/Local/AbandonWareAI/optional-https/abandonwareai.kro.kr/Caddyfile | fadfaefb4f8b | - | 읽기 전용 (Caddy NEVER_RESTART; 제안/검증만) |

## 3. 입력 판정표 (현행 체계 재대조)
| 주장 | 판정 | 근거 (file:line 또는 명령+출력) |
|---|---|---|
| 코덱스 수정 완료 시 `/chat` 포트(`18180`)를 자동 재기동하는 체계가 이미 존재한다 | RIGHT | `scripts/vibe_chat_autorefresh.py:223-273`, `scripts/install_vibe_chat_autorefresh_task.ps1:41`, `run/g2-runtime/manage.py:445-519`, 스케줄러 `AWX-Chat-Source-Refresh` 가동 중 |
| 현재 체계는 `Stop` 훅과 스케줄러 간 즉각 연동 및 오류 재시도 분류가 미흡하다 | RIGHT | `scripts/vibe_chat_refresh.py:82-122`는 수동 `build --on-stop`만 처리, `vibe_chat_autorefresh.py:244-270`는 1회 `busyRetry` 외 `lastAttempt` 영구 동결 |
| 현재 `manage.py`는 `chat-ui.html`의 `/js/chat.js` 1개만 해시 검증하고 Graceful Drain/포트 해제 폴링이 없다 | RIGHT | `run/g2-runtime/manage.py:269-283`(`/js/chat.js` 단일 검증), `:203-213`(`Stop-Process` 직후 exit 확인만 수행), `application-meta-display.yml`에 `server.shutdown: graceful` 부재 |
| 공개 `/chat`과 Caddy 프록시에 재기동 과도기 방어(`lb_try_duration`, UI 배너, `ui-heartbeat` 버전)가 빠져 있다 | RIGHT | `Caddyfile:17`(`reverse_proxy 127.0.0.1:18180` 단독), `ChatUiHeartbeatPayload.java:103-127`(`runtimeRelease` 없음) |
| 데빈 20기 동시 병렬 출격이 현재 운영 정책 및 자원 한도 안에서 허용된다 | RIGHT | `LIVE_STATE.md` §1 (`maxConcurrent=999`, `hardCapAbsolute=999`, Free RAM `31.79 GB >= 4 GB/run`), 단 1파일=1오너 비겹침 필수 |

수정 허용:
- [Wave 1 — 편대 1~4 독립 모듈·설정·단위테스트 17기]
  - Devin-01: `scripts/vibe_chat_refresh.py`, `scripts/test_vibe_chat_refresh.py`
  - Devin-02: `scripts/vibe_chat_refresh_diag.py`(신규), `scripts/test_vibe_chat_refresh_diag.py`(신규)
  - Devin-03: `__patch_drop__/source_edit_lease_contract.ps1`, `scripts/test_lease_runtime_images.py`(신규)
  - Devin-04: `scripts/vibe_chat_retry_policy.py`(신규), `scripts/test_vibe_chat_retry_policy.py`(신규)
  - Devin-05: `scripts/vibe_chat_impact.py`(신규), `scripts/test_vibe_chat_impact.py`(신규)
  - Devin-06: `scripts/vibe_chat_test_matrix.py`(신규), `scripts/test_vibe_chat_test_matrix.py`(신규)
  - Devin-07: `scripts/vibe_chat_prune.py`(신규), `scripts/test_vibe_chat_prune.py`(신규)
  - Devin-08: `scripts/vibe_chat_asset_proof.py`(신규), `scripts/test_vibe_chat_asset_proof.py`(신규)
  - Devin-09: `scripts/vibe_chat_boot_diff.py`(신규), `scripts/test_vibe_chat_boot_equivalence.py`(신규)
  - Devin-10: `scripts/vibe_chat_build_guards.py`(신규), `scripts/test_vibe_chat_build_guards.py`(신규)
  - Devin-11: `main/resources/application-meta-display.yml`, `src/test/java/com/example/lms/config/RuntimeShutdownProbesContractTest.java`(신규)
  - Devin-12: `main/java/com/example/lms/service/chat/ChatRunRegistry.java`, `main/java/com/example/lms/web/RuntimeDrainStatusEndpoint.java`(신규), `src/test/java/com/example/lms/service/chat/ChatRunRegistryDrainTest.java`(신규)
  - Devin-14: `data/agent-handoff/devin-fleet20-chat-reload-20261125/caddy_resilience_proposal.md`(신규), `scripts/test_caddy_proxy_contract.py`(신규)
  - Devin-16: `main/java/com/example/lms/web/ChatUiHeartbeatController.java`, `main/java/com/example/lms/web/ChatUiHeartbeatPayload.java`, `src/test/java/com/example/lms/web/ChatUiHeartbeatRuntimeReleaseTest.java`(신규)
  - Devin-17: `main/resources/static/js/chat-runtime-refresh.js`(신규), `scripts/chat_runtime_refresh_tests.cjs`(신규)
  - Devin-18: `main/resources/static/js/chat-stream-reconnect.js`(신규), `scripts/chat_stream_reconnect_tests.cjs`(신규)
  - Devin-19: `scripts/vibe_chat_status.py`(신규), `scripts/test_vibe_chat_status.py`(신규)
- [Wave 2 — 허브 통합 및 E2E 3기 (Wave 1 완료 후 착수, 각 허브 파일 1인 독점)]
  - Devin-13: `run/g2-runtime/manage.py`, `scripts/test_vibe_chat_main.py`
  - Devin-15: `scripts/vibe_chat_autorefresh.py`, `scripts/install_vibe_chat_autorefresh_task.ps1`, `scripts/test_vibe_chat_autorefresh.py`
  - Devin-20: `main/resources/templates/chat-ui.html`, `scripts/test_vibe_chat_e2e_cutover.py`(신규)
- [각 기별 보고서]: `data/agent-handoff/devin-fleet20-chat-reload-20261125/worker-<01..20>/audit.json` (각 기 1개 경로 고정)

절대 금지:
- `git push`, `git pull`, `git fetch`, `git merge`, `git rebase`, `git commit`, `git add -A`, `git reset`, `remote 추가` 전면 금지
- `.env`, `.env.*`, `.secrets`, `auth.json`, `credentials.json`, 비밀/토큰 값 열람·출력·로그·리포트 포함 금지 (환경변수 이름만 허용)
- `main/resources/static/js/chat.js` 수정 절대 금지 (Wave 1~2 전 기수에서 `chat-runtime-refresh.js` / `chat-stream-reconnect.js` 모듈로 분리 후 `chat-ui.html`에서만 연결)
- 전체 테스트 스위트(`.\gradlew.bat :test` 단독 전체 실행) 금지 — 반드시 포커스드 `--tests <FQCN>` + `--offline --no-daemon -Pawx.splitBuildOutputs=true`만 사용
- 실행 중인 `caddy.exe` 프로세스 강제 종료/재기동 금지 (`port_registry.json` `NEVER_RESTART` 준수; Caddy 설정은 검증·제안팩으로만 산출)
- `DEMO_AUTH_PROTO_OPEN=true`(`PROTO_OPEN`)를 `main`/`candidate` 릴리스 인자에 넣기 금지 (`manage.py:237` 유지)
- 유료 API 실호출(`0회`) 및 미실행 항목을 `PASS`로 위장 금지 (반드시 `NOT_RUN` + 사유 기록)
- 타 데빈 워커와 `수정 허용` 파일이 1개라도 겹치는 동시 실행 금지 (`BLOCKED_OVERLAP` 시 Wave 2 대기 또는 `lease-wait` 사용)

## 4. WP (4편대 20기 데빈 샤딩 매트릭스 — 2-Wave 비겹침 실행)

### WP1 [Strata A — Devin-01 ~ Devin-05] Codex 편집 감지·리스 바인딩·트리거 정교화
| 워커 | 웨이브 | 담당 파일 (배타적) | RED 검사 & 최소 구현 | 완료 조건 |
|---|---|---|---|---|
| **Devin-01** | Wave 1 | `scripts/vibe_chat_refresh.py`, `scripts/test_vibe_chat_refresh.py` | RED: `stop()`이 `request.json` 없는 일반 Codex 리스 편집 턴을 깨우지 못함. 구현: `stop()`에서 `automatic/state.json` 활성 시 `vibe_chat_autorefresh.py tick --trigger stop-hook`을 detached `DETACHED_PROCESS`로 비차단 기동(60초 폴링 대기 제거, `stop_hook_active` 루프 방지 유지). | `python -B -m unittest scripts/test_vibe_chat_refresh.py` exit=0 |
| **Devin-02** | Wave 1 | `scripts/vibe_chat_refresh_diag.py`(신규), `scripts/test_vibe_chat_refresh_diag.py`(신규) | RED: `WAITING_FOR_CODEX_COMPLETION` 시 어느 파일이 턴/리스/해시 불일치로 대기 중인지 불명. 구현: Windows `normcase`/`resolve` 기준 턴 매칭 보조 + 파일별 비민감 대기 사유(`pendingReasons`: `turn_open`, `lease_active`, `hash_mismatch`, `unleased_edit`) 진단 JSON 생성기 구현. | `python -B -m unittest scripts/test_vibe_chat_refresh_diag.py` exit=0 |
| **Devin-03** | Wave 1 | `__patch_drop__/source_edit_lease_contract.ps1`, `scripts/test_lease_runtime_images.py`(신규) | RED: `Get-AwxCodexRuntimeImages`가 디렉터리(`Test-Path -PathType Container` `:419`) 입력을 건너뛰어 디렉터리 예약 리스가 릴리스 이미지를 못 남김. 구현: `TargetPaths` 내 디렉터리 항목도 경계 내 변경 후보(최대 상한 제한 + 보호 파일 제외)를 안전하게 해시 스냅샷하거나 명시적 `directoryScoped=true` 기록. | `python -B -m unittest scripts/test_lease_runtime_images.py` exit=0 |
| **Devin-04** | Wave 1 | `scripts/vibe_chat_retry_policy.py`(신규), `scripts/test_vibe_chat_retry_policy.py`(신규) | RED: 현행은 `another-runtime-operation-active` 1회 외 모든 오류가 `FAILED_SNAPSHOT` 영구 동결. 구현: `PERMANENT_BUILD_FAIL`(`focused-build-failed`, `protected-archive-entry-present`), `ACCESS_BOUNDARY`(401/403/429 즉시 중단·재시도 0), `TRANSIENT_ENV_FAIL`(유한 지수 백오프 최대 3회·쿨다운 상태 영속화) 판정기 구현. | `python -B -m unittest scripts/test_vibe_chat_retry_policy.py` exit=0 |
| **Devin-05** | Wave 1 | `scripts/vibe_chat_impact.py`(신규), `scripts/test_vibe_chat_impact.py`(신규) | RED: 주석/문서/비런타임 수정에도 전체 `:bootJar`+`18180` 재기동 유발, 반대로 `templates/*.html`은 `ChangeClassifier.ps1`에 누락. 구현: 델타 경로 집합을 `IGNORE_BASELINE_ONLY` / `CHAT_STATIC_ONLY` / `CHAT_BACKEND_OR_TEMPLATE` / `BUILD_INFRA`로 분류하고 `restartRequired` bool 산출. | `python -B -m unittest scripts/test_vibe_chat_impact.py` exit=0 |

### WP2 [Strata B — Devin-06 ~ Devin-10] 스마트 검증 빌드·테스트 매트릭스·에셋·디스크 위생
| 워커 | 웨이브 | 담당 파일 (배타적) | RED 검사 & 최소 구현 | 완료 조건 |
|---|---|---|---|---|
| **Devin-06** | Wave 1 | `scripts/vibe_chat_test_matrix.py`(신규), `scripts/test_vibe_chat_test_matrix.py`(신규) | RED: 현행 `vibe_chat_refresh.py:17-20`이 Java 테스트 2개만 고정 실행하여 `static/js/*.js`·`templates/chat-ui.html` 회귀 미탐지. 구현: 기본 2대 릴리스 게이트 + 변경 경로 기반 추가 Java `--tests` 셀렉터 및 Node 계약 테스트(`chat_ui_stream_contract_tests.js`, `chat_model_picker_behavior_tests.cjs`, `chat_wait_routing_tests.cjs`) 실행 플랜 생성. | `python -B -m unittest scripts/test_vibe_chat_test_matrix.py` exit=0 |
| **Devin-07** | Wave 1 | `scripts/vibe_chat_prune.py`(신규), `scripts/test_vibe_chat_prune.py`(신규) | RED: `build/restart-verify-vibe-chat-*` 및 `run/g2-runtime/releases/boot-*`, `runs/candidate-*`가 무한 누적됨. 구현: `current.json`·`previousRelease`·최근 `keep=3` 릴리스 및 실행 중 PID 참조 경로를 제외하고 잠금 없는 오래된 빌드/후보 디렉터리만 안전 삭제(`dry-run` 지원). | `python -B -m unittest scripts/test_vibe_chat_prune.py` exit=0 |
| **Devin-08** | Wave 1 | `scripts/vibe_chat_asset_proof.py`(신규), `scripts/test_vibe_chat_asset_proof.py`(신규) | RED: `manage.py:269-283`이 `/js/chat.js` 1개만 검증하여 `chat-ui.html`의 나머지 `/js/*.js`, `/css/*.css` 불일치 미검출. 구현: `chat-ui.html` 내 모든 로컬 `<script src>`/`<link rel="stylesheet" href>` URL(`?v=` 포함) 파싱 후 JAR `BOOT-INF/classes/static/...` SHA-256과 HTTP 서빙 바이트 100% 대조 검증(리다이렉트 비추종). | `python -B -m unittest scripts/test_vibe_chat_asset_proof.py` exit=0 |
| **Devin-09** | Wave 1 | `scripts/vibe_chat_boot_diff.py`(신규), `scripts/test_vibe_chat_boot_equivalence.py`(신규) | RED: JAR 내 `git.properties` dirty/buildHost 차이만으로 불필요한 18180 재기동이 유발될 수 있음. 구현: `manage.py:354-380` `boot_content` 로직을 독립 검증 가능한 모듈로 고도화하여 실질 바이트코드/리소스/템플릿 변경 델타 요약(`changedEntries[]`)까지 출력. | `python -B -m unittest scripts/test_vibe_chat_boot_equivalence.py` exit=0 |
| **Devin-10** | Wave 1 | `scripts/vibe_chat_build_guards.py`(신규), `scripts/test_vibe_chat_build_guards.py`(신규) | RED: `vibe_chat_refresh.py`가 `var/live-test/active.json`과 `data/agent-queue/java-gradle-slot.md`, 활성 `gradlew`/`GradleDaemon` 경합, 최소 RAM/디스크 여유를 사전 점검하지 않음. 구현: 빌드·컷오버 직전 입회 가드(`check_live_test_window`, `check_gradle_busy`, `check_resources`) 구현. | `python -B -m unittest scripts/test_vibe_chat_build_guards.py` exit=0 |

### WP3 [Strata C — Devin-11 ~ Devin-15] 무중단 포트 컷오버·드레인·Caddy·복구 통합
| 워커 | 웨이브 | 담당 파일 (배타적) | RED 검사 & 최소 구현 | 완료 조건 |
|---|---|---|---|---|
| **Devin-11** | Wave 1 | `main/resources/application-meta-display.yml`, `src/test/java/com/example/lms/config/RuntimeShutdownProbesContractTest.java`(신규) | RED: `server.shutdown: graceful` 및 `management.endpoint.health.probes.enabled: true` 미설정. 구현: `server.shutdown: graceful`, `spring.lifecycle.timeout-per-shutdown-phase: 15s`, `management.endpoint.health.probes.enabled: true` 추가(`18181` 루프백 한정 유지) + 스프링 설정 계약 테스트. | `.\gradlew.bat :test --tests com.example.lms.config.RuntimeShutdownProbesContractTest --offline --no-daemon -Pawx.splitBuildOutputs=true -Pawx.buildHostId=devin-w11` exit=0 |
| **Devin-12** | Wave 1 | `main/java/com/example/lms/service/chat/ChatRunRegistry.java`, `main/java/com/example/lms/web/RuntimeDrainStatusEndpoint.java`(신규), `src/test/java/com/example/lms/service/chat/ChatRunRegistryDrainTest.java`(신규) | RED: 포트 `18180` 종료 전 진행 중인 SSE 채팅 스트림(`RUNNING`/`COMMITTING`) 개수 조회 수단 부재. 구현: `ChatRunRegistry`에 `activeRunCount()` 제공 + 루프백 전용 `18181` 또는 `/actuator/health` 보완용 비민감 드레인 상태(카운트·draining boolean만, 프롬프트/PII 0) 노출 및 단위 테스트. | `.\gradlew.bat :test --tests com.example.lms.service.chat.ChatRunRegistryDrainTest --offline --no-daemon -Pawx.splitBuildOutputs=true -Pawx.buildHostId=devin-w12` exit=0 |
| **Devin-13** | **Wave 2** | `run/g2-runtime/manage.py`, `scripts/test_vibe_chat_main.py` | RED: `stop(old)` 후 Windows 소켓 해제 폴링 없음 + `ensure`가 `promote` 실행 중 `lock(wait_seconds=0)`으로 FAIL 오보 + `chat-ui.html` 다중 에셋/드레인 대기 미적용. 구현: D08/D09/D12 연동, bounded drain 대기(최대 20s), `wait_ports_free([18180,18181,18182])`, 고아 `19950` 정리, `ensure` 락 경합 시 `DEFERRED_OPERATION_ACTIVE` 반환. | `python -B -m unittest scripts/test_vibe_chat_main.py` exit=0 |
| **Devin-14** | Wave 1 | `data/agent-handoff/devin-fleet20-chat-reload-20261125/caddy_resilience_proposal.md`(신규), `scripts/test_caddy_proxy_contract.py`(신규) | RED: `Caddyfile:17`이 `reverse_proxy 127.0.0.1:18180` 단독이라 재기동 5~15초 동안 공개 `/chat`이 즉시 502 반환. 구현: Caddy 공식 `lb_try_duration 15s`·`lb_try_interval 250ms`·`lb_retries 3`·`dial_timeout 2s` 적용 패치안 및 `caddy validate` 기반 오프라인 검증기 작성(실행 중 Caddy 프로세스 미중단). | `python -B -m unittest scripts/test_caddy_proxy_contract.py` exit=0 |
| **Devin-15** | **Wave 2** | `scripts/vibe_chat_autorefresh.py`, `scripts/install_vibe_chat_autorefresh_task.ps1`, `scripts/test_vibe_chat_autorefresh.py` | RED: 현행 `tick()`이 D02/D04/D05/D06/D07/D10 미연동 및 `--trigger stop-hook` 디바운스/통합 상태 JSON 부재. 구현: Wave 1 모듈 통합, `var/live-test/active.json` 유예, `--trigger` 플래그 및 `unified-status.json` 발행, 작업 스케줄러 `install_vibe_chat_autorefresh_task.ps1` 호환성 테스트. | `python -B -m unittest scripts/test_vibe_chat_autorefresh.py` exit=0 |

### WP4 [Strata D — Devin-16 ~ Devin-20] `https://abandonwareai.kro.kr/chat` UI·SSE 복구·진단·E2E 증명
| 워커 | 웨이브 | 담당 파일 (배타적) | RED 검사 & 최소 구현 | 완료 조건 |
|---|---|---|---|---|
| **Devin-16** | Wave 1 | `main/java/com/example/lms/web/ChatUiHeartbeatController.java`, `main/java/com/example/lms/web/ChatUiHeartbeatPayload.java`, `src/test/java/com/example/lms/web/ChatUiHeartbeatRuntimeReleaseTest.java`(신규) | RED: `/api/chat/ui-heartbeat`가 현재 서빙 중인 `buildId`/`jvmStartedAt`를 노출하지 않아 브라우저 탭이 서버 재기동 완료·버전 변경을 판별 불가. 구현: `AwxBuildTag` 기반 비민감 `runtimeRelease: { buildId, jvmStartedAt, availability }` allowlist 투영(경로·PID·시크릿 0). | `.\gradlew.bat :test --tests com.example.lms.web.ChatUiHeartbeatRuntimeReleaseTest --offline --no-daemon -Pawx.splitBuildOutputs=true -Pawx.buildHostId=devin-w16` exit=0 |
| **Devin-17** | Wave 1 | `main/resources/static/js/chat-runtime-refresh.js`(신규), `scripts/chat_runtime_refresh_tests.cjs`(신규) | RED: `18180` 재기동 시 `/chat` UI에 안내 배너 및 새 `buildId` 감지 새로고침 유도 부재. 구현: `chat.js` 무수정 독립 모듈로 `/api/chat/ui-heartbeat`의 `runtimeRelease.buildId` 변화를 감지해 1) 재기동 중 안내 배너("서버 업데이트 반영 중 — 입력 중인 메시지는 보존됩니다"), 2) 복구 후 새 버전 배너/버튼 표시(생성 중일 땐 자동 리로드 금지). | `node scripts/chat_runtime_refresh_tests.cjs` exit=0 |
| **Devin-18** | Wave 1 | `main/resources/static/js/chat-stream-reconnect.js`(신규), `scripts/chat_stream_reconnect_tests.cjs`(신규) | RED: 재기동 직전/직중 `502`/`503`/네트워크 단절 시 SSE 연결이 즉시 에러 종료. 구현: `fetch` 기반 SSE 재연결 유틸리티(1s->2s->4s->8s 유한 지수 백오프, 최대 20s) + `Last-Event-ID`/기존 실행 재부착 신호와 `chat-progress-view.js` `'이전 응답에 다시 연결 중'` 연동 계약 테스트. | `node scripts/chat_stream_reconnect_tests.cjs` exit=0 |
| **Devin-19** | Wave 1 | `scripts/vibe_chat_status.py`(신규), `scripts/test_vibe_chat_status.py`(신규) | RED: 자동 재기동 상태(`NO_CHANGE`, `WAITING_*`, `FAIL`, 최근 `buildId`, `18180/18190/19950` 상태)를 1초에 조회할 전용 CLI 부재. 구현: `last-tick.json`, `last-completed.json`, `run/g2-runtime/status`, 스케줄러 상태를 합쳐 `--json` 및 10줄 한국어 요약 출력(비밀/경로 마스킹 준수). | `python -B -m unittest scripts/test_vibe_chat_status.py` exit=0 |
| **Devin-20** | **Wave 2** | `main/resources/templates/chat-ui.html`, `scripts/test_vibe_chat_e2e_cutover.py`(신규) | RED: Wave 1~2 전체를 아우르는 `chat-ui.html` 스크립트 연결 + `#chatInspector` 자동 재기동 상태 표시 + E2E 카오스 검증(턴 완료->빌드->`19950` 전체 에셋 검증->드레인->`18180` 컷오버->주입 실패 시 자동 롤백) 부재. 구현: `chat-ui.html`에 `chat-runtime-refresh.js`·`chat-stream-reconnect.js` defer 연결 및 `test_vibe_chat_e2e_cutover.py` 작성·실행. | `python -B -m unittest scripts/test_vibe_chat_e2e_cutover.py` 및 `python -B scripts/vibe_chat_status.py --json` exit=0 |

4-1. SKILL_PACK
해당 없음

## 5. 검증 명령 블록 (명령마다 exit 기록)
```powershell
Set-Location C:\AbandonWare\demo-1\demo-1\src
python -B -m unittest discover -s scripts -p "test_vibe_chat_*.py"; "exit=$LASTEXITCODE"
python -B -m unittest scripts\test_lease_runtime_images.py scripts\test_caddy_proxy_contract.py; "exit=$LASTEXITCODE"
node scripts\chat_runtime_refresh_tests.cjs; "exit=$LASTEXITCODE"
node scripts\chat_stream_reconnect_tests.cjs; "exit=$LASTEXITCODE"
node scripts\chat_ui_stream_contract_tests.js; "exit=$LASTEXITCODE"
node scripts\chat_model_picker_behavior_tests.cjs; "exit=$LASTEXITCODE"
.\gradlew.bat :test --tests com.example.lms.config.RuntimeShutdownProbesContractTest --tests com.example.lms.service.chat.ChatRunRegistryDrainTest --tests com.example.lms.web.ChatUiHeartbeatRuntimeReleaseTest --tests com.example.lms.service.ChatWorkflowFinalVerificationReleaseGateTest --tests com.example.lms.service.FinalVerifierRuntimeContractTest --offline --no-daemon -Pawx.splitBuildOutputs=true -Pawx.buildHostId=fleet20-verify; "exit=$LASTEXITCODE"
python -B scripts\vibe_chat_status.py --json; "exit=$LASTEXITCODE"
```

## 6. lease · journal 절차
- 20기 중 제품 소스(`main/java`, `main/resources`, `__patch_drop__`, `run/g2-runtime`, `scripts/*.py`)를 수정하는 각 기수는 반드시 자신의 **단독 `수정 허용` 파일만**으로 `agent_scope_lease.py` claim -> heartbeat -> done을 수행한다.
- lease 충돌 시 즉시 `HOLD`로 멈추지 말고 대기 명령을 사용한다: `python -B scripts/codex_auto_unblock.py lease-wait --paths <files> --max-min auto --enqueue --task <task>`
- Wave 1(17기)은 상호 파일 0% 중첩이므로 `devin_dispatch.ps1` / `devin_runner.py`에 동시 투입 가능(단, 신규 런당 가용 RAM `>= 4 GB` 확인).
- Wave 2(Devin-13, Devin-15, Devin-20)는 Wave 1 의존 모듈 파일의 sha256이 확정되고 Wave 1 해당 리스가 해제된 뒤 순차 투입한다.
- 공통 인프라(`build.gradle.kts`, `AGENTS.md`, `GEMINI.md`, `chat.js`)는 수정하지 않는다.

## 7. 루프 · 이관
- 개별 기수는 자가 수정 최대 3회 실패 시 `BLOCKED_NEED_SOL` 및 원인을 `worker-<id>/audit.json`에 기록하고 즉시 종료한다(타 기수 파일 침범 금지).
- Wave 2 통합 및 최종 라이브 `18180`/`https://abandonwareai.kro.kr/chat` 승격 판정은 상위 Codex SOL 6.2 (`gpt-6.2-sol` ultra) 검수 레인이 영수증 20건을 수합하여 1회 최종 판정한다.
- AUTO: 가역적 로컬 스크립트·단위 테스트 범위는 묻지 않고 진행하고, Caddy 재기동 및 운영 비밀값 접근은 HOLD/제안으로 남긴다.

## 8. 종료 상태 (하나만)
DONE_OFFLINE | DONE_LIVE | ALREADY_COVERED | BLOCKED_LEASE | NOT_RUN_ENV | APPROVAL_REQUIRED

## 9. 보고 표
| 편대 (WP) | 워커 범위 | 핵심 정교화 항목 | 검증 상태 (PASS/FAIL/NOT_RUN) | 증거 경로 |
|---|---|---|---|---|
| WP1 (Strata A) | Devin-01 ~ Devin-05 | Stop 훅 즉각 트리거·경로 정규화 진단·디렉터리 리스 이미지·일시 오류 재시도·영향 계층 분류 | - | `data/agent-handoff/devin-fleet20-chat-reload-20261125/worker-01..05/audit.json` |
| WP2 (Strata B) | Devin-06 ~ Devin-10 | 경로별 테스트 매트릭스·산출물 자동 정리·chat-ui 전수 에셋 해시 증명·boot 동등성·빌드 슬롯/라이브윈도우 가드 | - | `data/agent-handoff/devin-fleet20-chat-reload-20261125/worker-06..10/audit.json` |
| WP3 (Strata C) | Devin-11 ~ Devin-15 | Graceful Shutdown·SSE 드레인 게이트·포트 해제 폴링(`manage.py`)·Caddy 백오프 검증안·`autorefresh` 통합 | - | `data/agent-handoff/devin-fleet20-chat-reload-20261125/worker-11..15/audit.json` |
| WP4 (Strata D) | Devin-16 ~ Devin-20 | `ui-heartbeat` 릴리스 노출·`/chat` 재기동 배너·SSE 지수 백오프 재연결·1초 상태 CLI·E2E 컷오버/롤백 증명 | - | `data/agent-handoff/devin-fleet20-chat-reload-20261125/worker-16..20/audit.json` |

## 10. 사용자 결정 (최대 6개, 권장값 먼저)
- U-1 [20기 출격 실행 방식] (a) 권장: Wave 1(17기) 비겹침 브리프를 `devin_dispatch.ps1` 단일 대기열로 동시 접수 후, Wave 2(3기)로 허브(`manage.py`, `vibe_chat_autorefresh.py`, `chat-ui.html`) 통합 (b) 20기 브리프 생성 후 `--dry-run` 프리플라이트만 선검증 (c) 상위 Codex가 먼저 Wave 1 중 우선순위 5기만 선행 출격
- U-2 [Caddy 무중단 프록시(`lb_try_duration 15s`) 실반영] (a) 권장: Devin-14가 산출한 `caddy_resilience_proposal.md`와 `caddy validate` 통과분을 확인한 뒤 사용자/운영자가 Caddy 리로드 시점 결정 (`port_registry.json` `NEVER_RESTART` 보존) (b) 현행 `reverse_proxy 127.0.0.1:18180` 유지

## Acceptance
- A1 (WP1): Devin-01~05 산출물 및 단위 테스트가 모두 PASS(exit 0)이며 `Stop` 훅 트리거·진단·리스 이미지·재시도 분류·영향 분류가 검증됨 (`NOT_RUN` 항목이 하나라도 남아 있으면 완료가 아님).
- A2 (WP2): Devin-06~10 산출물 및 단위 테스트가 모두 PASS(exit 0)이며 경로별 테스트 매트릭스·정리·`chat-ui.html` 전수 에셋 증명·boot 동등성·빌드 가드가 검증됨 (`NOT_RUN` 시 미완료).
- A3 (WP3): Devin-11~15 산출물 및 Java/Python 테스트가 모두 PASS(exit 0)이며 Graceful Shutdown·드레인 게이트·`manage.py` 포트 해제·Caddy 백오프 검증안·`autorefresh` 통합이 검증됨 (`NOT_RUN` 시 미완료).
- A4 (WP4): Devin-16~20 산출물 및 Java/Node/Python E2E 테스트가 모두 PASS(exit 0)이며 공개 `https://abandonwareai.kro.kr/chat` 및 `18180`/`18190` 실기동 검증 증거와 `audit.json` 20건이 기록됨 (`NOT_RUN` 시 미완료).

근거 SSOT: AGENTS.md#demo-1-codex-operating-rules, GEMINI.md, docs/PRIMARY_SURFACE.md, docs/agents-rules/DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61.md, docs/agents-rules/DEMO1-CODEX-PARALLEL-LANES.md, run/g2-runtime/README.md

[ANTI-STOP] 미실행 항목은 반드시 `NOT_RUN`과 사유를 기록하며 `NOT_RUN`이 하나라도 남으면 전체 완료로 판정하지 않습니다. 20기 각각의 산출물 SHA-256과 실행 exit code를 `data/agent-handoff/devin-fleet20-chat-reload-20261125/` 아래 기록한 뒤 종료하세요.
