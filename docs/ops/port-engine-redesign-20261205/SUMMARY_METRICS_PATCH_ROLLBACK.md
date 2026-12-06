# AbandonWareAi 동적 포트·프로세스 탈착 및 실행 엔진 재설계 — 종합 보고서 · 실측 지표 · WP5 패치 · 롤백 가이드

- **작성 시각**: 2026-12-05 21:50 KST
- **브랜치 / 기준 HEAD**: `codex/owned-runtime-browser-restart` @ `10c49d72fd2f97d4b49db69bac68a1a276ace27d`
- **총괄 지휘**: Antigravity Desktop (`a3aef524-1f41-49a5-9421-28b3bfcfec04`)
- **추론·검증**: SOL 6.2 Thinking × 5 (`gpt-6.2-sol`, `high`, `read-only`) + 기존 Devin 함대 `agy-2137ed5bc77022173a66babf` (20 슬롯, `executionOwner="codex"`, `supervisor pid=44396`)

---

## 1. 5단계 분리 상태 판정 (사실 기준)

| 단계 | 상태 | 검증 근거 요약 |
|---|---|---|
| **1) 분석 완료** | **DONE** | SOL-01~04 아키텍처·포트·통합·복구 설계 4편 + Devin 보고서 10편(`d01, d02, d03, d04, d09, d10, d12, d13, d14, d16`) 완료 |
| **2) 격리 실험 완료** | **DONE** | 격리 하네스 14/14 PASS(`F06` 수정 후 재실행 포함), `D16` 실 JAR 5회, `D10` Spring Boot 3.3.4 298요청 블루·그린, `D09` Caddy v2.11.4 9회 `PATCH`, Post-WP5 20프로세스 동시 경합 중복 0건 |
| **3) 패치 적용 완료** | **DONE (부분 수락)** | `SOL-05` 사전 게이트에 따라 **WP5-1(DEFER)·WP5-4(REJECT)** 제외, 5개 파일 + 회귀 테스트 1개 적용; `common_verifier.py` **138/138 PASS (`VERIFIED_PENDING_APPROVAL`, 14/14 SHA-256 일치)**; 단 `SOL-05` 2차 사후 검증은 `WP5-6`·`WP5-7`·`F06`·보존을 `PASS`로 수락하고 `WP5-2/3/5`의 잔여 경계 3건을 보완 전까지 묶음 승격 `REJECT` 판정 |
| **4) DEV/PREVIEW 검증 완료** | **PARTIAL** | DEV `18190/chat`·`18191/actuator/health`·`18190/api/public/devices/surfaces` HTTP `200`, `safe_service_port_ctl inspect 18190` `owned=true`, `runtime_launcher_classify 18190` `MAIN_LAUNCHER` (`dev`, exit 0), PREVIEW 포트 `25080-25083` 보호 확인. 단, DEV `build_freshness_probe --port 18191`은 작업트리 `NaverSearchService.java` 최신화로 `STALE_BUILD_ID` (`warnOnly=true`), DEV graceful stop·재빌드 후 종단 RAG/SSE는 `NOT_RUN` |
| **5) 운영(MAIN `18180`) 미반영·무접촉 보존 증명** | **PROVEN UNTOUCHED** | 전·중·후(21:49:18 KST 최종 확인) `18180-18182` = `java.exe` **PID `30908`**, 시스템 Caddy `80/443` = `caddy.exe` **PID `13496`**, DEV `18190-18192` = **PID `3396`** 무변경. `main/java/**`, `main/resources/application-meta-display.yml`, `scripts/safe_service_port_ctl.py`, `configs/orchestration-zones.yaml`(`fixed_core`), 운영 `Caddyfile`, 라이브 Windows 예약 작업 변경 **0건** |

---

## 2. 정량 실측 지표 종합 (`median / p95 / worst / N`)

> **해석 원칙**: 격리 하네스·재현 실험 수치와 실 Spring JAR/DEV 측정, 그리고 미실행(`NOT_RUN`) 항목을 엄격히 구분한다.

| 분류 | 지표 | N | median | p95 | worst | 추가 수치 / 상태 | 근거 파일 |
|---|---|---:|---:|---:|---:|---|---|
| **F01 격리 경쟁** | `probe-then-launch` 지연 / 충돌 | 100 | 4.988 ms | 5.157 ms | 5.405 ms | 충돌 **39/100 (39.0%)** *(초기 실행 22/100)* | `var/port-engine-poc/agy-commander-harness/benchmark_and_faults.json:7-20` |
| **F01 격리 경쟁** | `bind-then-register` 지연 / 충돌 | 100 | 2.995 ms | 3.333 ms | 4.888 ms | 충돌 **0/100 (0.0%)** *(초기 실행 2.645/3.034/3.511)* | `var/port-engine-poc/agy-commander-harness/benchmark_and_faults.json:21-31` |
| **F04 포트 교체** | 동일 포트 stop+rebind | 10 | 538.922 ms | 542.941 ms | 542.941 ms | Python 워커 기준 | `var/port-engine-poc/agy-commander-harness/benchmark_and_faults.json:54-60` |
| **F04 포트 교체** | 신규 임시 포트 blue/green | 10 | 516.037 ms | 522.309 ms | 522.309 ms | 구 인스턴스 대기 후 종료 | `var/port-engine-poc/agy-commander-harness/benchmark_and_faults.json:61-67` |
| **F05 후보 실패** | 기동 실패 중단(abort) 지연 | 5 | 88.568 ms | 112.243 ms | 112.243 ms | 기존 서버 HTTP 200 유지 | `var/port-engine-poc/agy-commander-harness/benchmark_and_faults.json:73-79` |
| **F09 중복 병합** | 동시 재시작 요청 직렬화 | 4 | 32.796 ms | 64.513 ms | 64.513 ms | 실제 재시작 1, 병합 3 | `var/port-engine-poc/agy-commander-harness/benchmark_and_faults.json:108-119` |
| **F10 격리 Caddy** | `stream_close_delay` 없음 / `0.8s` | 200×2 | — | — | — | reload 2.198 / 1.832 ms, HTTP 실패 각 2/200 (1.0%), SSE 18 events, `?attach=true` `green-B seq=0` | `var/port-engine-poc/agy-commander-harness/benchmark_and_faults.json:122-150` |
| **F12 Python 워커** | `python_worker_ctl.py` 핫스왑 | 1 | 1,294.29 ms | — | — | 형제 워커 PID 불변 + HTTP 200 *(초기 1,719.2 ms)* | `var/port-engine-poc/agy-commander-harness/benchmark_and_faults.json:160-165` |
| **D16 실 JAR** | Gradle `bootJar` (오프라인 캐시) | 5 | 25,564.175 ms | 72,979.293 ms | 83,432.314 ms | cold compile 포함 5회 | `docs/ops/port-engine-redesign-20261205/workers/d16-baseline-metrics.md:34` |
| **D16 실 JAR** | Cold start (`smoke_isolated_jar`) | 5 | 37,798.952 ms | 40,982.463 ms | 41,731.511 ms | Cold RSS 중앙 862.797 MB | `docs/ops/port-engine-redesign-20261205/workers/d16-baseline-metrics.md:35,40` |
| **D16 실 JAR** | Build → served-FRESH | 5 | 65,385.037 ms | 113,482.250 ms | 123,199.682 ms | `FRESH` 10/10 exit 0 | `docs/ops/port-engine-redesign-20261205/workers/d16-baseline-metrics.md:36` |
| **D16 실 JAR** | Restart total (smoke teardown+relaunch) | 5 | 33,240.612 ms | 45,714.565 ms | 47,805.062 ms | stop 715.322 / start 32,525.290 ms | `docs/ops/port-engine-redesign-20261205/workers/d16-baseline-metrics.md:37-39` |
| **D10 Spring B/G** | Spring Boot 3.3.4 루프백 전환·롤백 | 298 | 5.898 ms | 7.566 ms | 509.517 ms | **실패 0/298 (0.00%)**, B 전환 30.466 ms, A 롤백 28.727 ms, B 재적용 17.285 ms | `docs/ops/port-engine-redesign-20261205/workers/d10-blue-green-spring.md:27-33` |
| **D09 Caddy v2.11.4** | `PATCH /id/d09-proxy/upstreams` (`If-Match`) | 9 | — | — | — | PATCH ACK 1.32–2.50 ms, stale `If-Match` HTTP 412 (9/9), 미스 0/6(무설정)·각 1/6(300ms), 16 SSE 전부 완주 | `docs/ops/port-engine-redesign-20261205/workers/d09-caddy-dynamic-routing.md:25-33` |
| **Post-WP5 경합** | **실 2종 할당기 동시 20프로세스** (`max_workers=20`) | 20 | 360.515 ms | 1,532.075 ms | 1,532.075 ms | 명시 25655 승자 **1**, 자동 **18**, `cleanup_pending` 25652 보존, **중복 0건** | `var/port-engine-poc/agy-commander-harness/post_wp5_comparison.json:5-22` |
| **Post-WP5 세대** | `--expected-generation` 검증 주기 | 5 | 6.821 ms | 8.245 ms | 8.245 ms | stale 요청 전부 거부 (`stale-generation`), F13 `generation=true` | `var/port-engine-poc/agy-commander-harness/post_wp5_comparison.json:24-37` |
| **Unit 회귀 (`common_verifier`)** | 9개 pytest 스위트 + 14/14 SHA-256 핀 | 138 | — | — | 35,953 ms (전체) | **138/138 PASS**, failed 0, skipped 0, `VERIFIED_PENDING_APPROVAL` | `var/port-engine-poc/agy-commander-harness/common_verifier_receipt.json` |
| **운영 전환/드레인** | 실제 MAIN/DEV 20s graceful 드레인, Java 빌드·회귀, 동일 세대 SSE | — | `NOT_RUN` | `NOT_RUN` | `NOT_RUN` | 운영 `18180`·`Caddyfile` 변경 금지 + Java 코드 미변경 원칙 | `docs/ops/port-engine-redesign-20261205/sol05-verdict.md:115-122` |

---

## 3. 장애·반례 시나리오 14건 검증 결과 (`F01`~`F14` + Post-WP5)

| ID | 시나리오 | Baseline 결과 | Post-WP5 상태 | 근거 |
|---|---|---|---|---|
| `F01` | 동시 동일 포트 경쟁 (N=100) | probe-launch 22~39% 충돌 vs bind-register 0% | 해결 (`20-proc` 실 할당기 중복 **0건**) | `benchmark_and_faults.json:7-32`, `post_wp5_comparison.json` |
| `F02` | 정상 외부 프로세스 보호 | `safe_service_port_ctl` exit 3, `acquire` 거부 | 유지 (`80/443`, foreign 무접촉) | `benchmark_and_faults.json:34-42` |
| `F03` | PID 재사용 거부 | `pid-reused` / `pid-reused-refused`, 킬 0건 | 강화 (`register-bound` `pidStart` 필수 대조) | `benchmark_and_faults.json:44-50` |
| `F04` | 포트 해제 지연 & 재바인딩 | same-port 538.9ms vs blue/green 516.0ms | 유지 (`D10` 실제 Spring 298/298 PASS) | `benchmark_and_faults.json:52-68` |
| `F05` | 신규 서버 부팅 실패 시 incumbent 유지 | abort 88.6ms, 기존 서버 200 유지 | 유지 (`SOL-05 PASS`) | `benchmark_and_faults.json:70-80` |
| `F06` | stale 빌드 지문 차단 | **초기 오탐 결함** (`awxBuildId` vs `awx.build.id`) | **수정 완료 · `SOL-05 PASS`** (`build-B` 허용/`build-A` 차단) | `benchmark_and_faults.json:82-93`, `sol05-verdict.md:109` |
| `F07` | 잘못된 Caddy 라우트 전환 거부 | `/load` HTTP 400, 기존 `upstream-ok` 유지 | 유지 (`D09` stale `If-Match` HTTP 412 9/9) | `benchmark_and_faults.json:95-99` |
| `F08` | 관리자 비정상 종료 비전파 | 관리자 킬 후 워커 HTTP 200 유지 | 유지 (`SOL-05 PASS`) | `benchmark_and_faults.json:101-106` |
| `F09` | 동시 Watchdog 재시작 병합 | 4요청 → 재시작 1, 병합 3 | 유지 (`d13` lock 보강 대상 식별) | `benchmark_and_faults.json:108-120` |
| `F10` | Caddy reload 중 HTTP/SSE 영향 | HTTP 198/200(1% fail), `?attach=true` `green-B seq=0` | `D09`로 `stream_close_delay` 동작 규명 (HTTP/SSE 분리) | `benchmark_and_faults.json:122-150`, `d09-caddy-dynamic-routing.md:33` |
| `F11` | 부팅 후 stale 리스 처리 | baseline `lookup` dead PID 999999 `running` 노출 | 해결 (`reap-stale` dead/old-boot 회수 + `cleanup_pending` 보존) | `benchmark_and_faults.json:152-158`, `post_wp5_comparison.json` |
| `F12` | Python 워커 핫스왑 형제 격리 | 교체 1,294.29 ms, 형제 PID 불변·HTTP 200 | 유지 (`SOL-05` Candidate C 격리 교체의 단일 근거 수락) | `benchmark_and_faults.json:160-165` |
| `F13` | 중복 전달 / 세대 충돌 | baseline `generation` 필드 부재(`false`) | 개선 (`generation` + `--expected-generation` 전 경로 반영) | `benchmark_and_faults.json:167-171`, `post_wp5_comparison.json` |
| `F14` | 롤백 2차 장애 fail-closed | exit 3 거부, 외부 프로세스 보존 | 유지 (`quarantined occupied-foreign`) | `benchmark_and_faults.json:173-177` |

---

## 4. WP5 적용 패치 인벤토리, SHA-12 해시, 롤백 절차 및 `SOL-05` 판정

### 4.1 적용 파일 (5개 수정 + 1개 신규 테스트)

| 대상 | Preimage SHA-12 | Postimage SHA-12 | 주요 변경 요약 | `SOL-05` 2차 판정 |
|---|---|---|---|---|
| `scripts/agent_port_lease.py` | `ae3593983754` *(작업트리 기준)* | `74264811cfcf` | `PROTECTED_PORTS` 25080-25083/18190-18192/19950-19952/80/443 확장, v1 8-key `lookup_port_owner` 보존 + `include_v2`/`--v2`, 단조 증가 `generation`·`--expected-generation`(`start`/`stop`/`release`/`heartbeat`/`close`/`reap`/`reap-stale`), `register-bound`(PID+listener+`launch_receipt`+`pidStart`+`taskId` 멱등), `reap-stale`(`cleanup_pending` 보존 + 손상·외부점유 격리), `_sandbox_held_ports` 교차 검사 | `FAIL` *(미확인 호출자 제공 영수증 & 복수 리스너 포트 `killAllowed=true`, `health` 세대 인자 부재)* |
| `scripts/multiagent_sandbox_allocator.py` | `f579c835bf5d` | `abc7d2fbf65a` | `CORE_SERVICE_PORTS`에 preview `25080-25083`/candidate `19951-19952`, `FOREIGN`에 `18290` 추가, `store.mutex() -> _lease_alloc_lock()` 락 순서로 양 저장소 직렬화, 파싱 불가 리스 `lease-store-unreadable` 거부 | `FAIL` *(파싱 불가 JSON은 거부하나 유효 JSON `{}` 누락 필드는 점유 없음 처리)* |
| `scripts/runtime_launcher_classify.py` | `8e3eadbf0894` | `97efeb23a75e` | `run/g2-runtime/runs/*/java.args` SHA-256 + `<role>.json` 영수증 + PID·포트·역할·`created`(±3s 필수) 대조로 `18180`/`18190` → `MAIN_LAUNCHER` (`exit 0`), `candidate` → `SECOND_INSTANCE` (`exit 3`), 위조·변조·복수리스너 → `UNKNOWN` (`exit 2`), 따옴표·`Bearer` 비밀 마스킹 | `FAIL` *(`runs_dir` 경로 자체의 체크아웃 내부 검증 및 공백 구분 `--token val` 마스킹 미흡)* |
| `proc-toolkit/pex/ports/ports.py` | `fb074f846728` | `ffb278375582` | `who_owns(snap, port, listen_only=False)` 추가 및 CLI `--who-owns --listen` 연결(기본 호출 100% 호환, `LISTEN`만 필터 시 `TIME_WAIT PID 0`/`ESTABLISHED` 배제) | **`PASS` (개별 수락)** |
| `scripts/port_reload/port_registry.json` | `fe577f093360` | `88179bf079c7` | `generated: 2026-12-05` 갱신, `spring-dev`/`isolated-candidate`/`private-preview` 3개 정의 추가 (`pathGlobs=[]`, 시작·종료 명령 공백, `dependencyEdges` 0개), `Test-PortRegistry` 12행 오류 0건 | **`PASS` (개별 수락)** |
| `scripts/test_port_engine_redesign_wp5.py` | *(신규)* | `7c3765cede1a` | WP5-2/3/5/6/7 사전 조건 및 반례(복수 리스너·타임스탬프 누락·위조 argfile·손상 JSON·동시 경합·`cleanup_pending` 보존) 9개 테스트 추가 | `common_verifier` **138/138 PASS** 포함 |

### 4.2 `SOL-05` 게이트에 따른 무변경 보존 파일

- `main/resources/application-meta-display.yml`: SHA-12 `5a14d17a5030` **무변경 보존** (`SOL-05` Pre-WP5 **DEFER**: `manage.py` CLI 인자 주입이 이미 활성이며 `NETTY_PORT=0` 등 부작용·기동 선행조건 미검증)
- `scripts/safe_service_port_ctl.py`: SHA-12 `47e6733dd098` **무변경 보존** (`SOL-05` Pre-WP5 **REJECT**: `MANAGED_PORTS`에 `25080-25083` 추가 시 `preview_runtime.py`의 단독 정지·자식트리 정리 권한 침해 방지 + 기존 작업트리 diff 543줄 보존)
- `configs/orchestration-zones.yaml` (`fixed_core`): SHA-12 `b139c48eeb8a` **무변경 보존**
- `main/java/**`: 작업트리 기존 58개 변경 파일 외 본 작업 편집 **0건**

### 4.3 개별/부분 롤백 방법

> **주의**: `scripts/agent_port_lease.py`는 작업트리 기존 diff(+177줄) 위에서 WP5를 적용했으므로 무작정 `git checkout --` 시 작업트리 기존 변경까지 덮어쓸 수 있다. 안전 롤백은 아래 순서를 따른다.
1. **개별 수락된 안전 패치 유지 + WP5-2/3/5만 되돌리거나 추가 보완할 경우**:
   - `git diff`에서 WP5-2/3/5 Hunk만 역패치하거나 `var/agent-port-lease/generations.json` 고수위 마크를 보존한 채 활성 리스 정리 후 코드 복원 (`SOL-05` 권고: 이미 발급된 `generation` 카운터·리스는 코드 롤백 전 기존 소유자로 정산).
2. **WP5-6 / WP5-7 원상 복구 (HEAD가 클린했던 4개 파일)**:
   - `git restore -- proc-toolkit/pex/ports/ports.py scripts/port_reload/port_registry.json scripts/multiagent_sandbox_allocator.py scripts/runtime_launcher_classify.py`
   - 신규 테스트 제거 시: `Remove-Item scripts/test_port_engine_redesign_wp5.py`
3. **검증 포스트체크**:
   - 롤백 후 `C:\Users\nninn\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe -B -m pytest -p no:cacheprovider scripts/test_agent_port_lease.py scripts/test_multiagent_sandbox_allocator.py proc-toolkit/pex/ports/tests/test_ports.py` 및 `. ./scripts/port_reload/PortRegistry.ps1; Test-PortRegistry` 재실행.

---

## 5. 기존 도구(14개) · 루트 BAT(50개) · Windows 예약 작업(25개) 통합 매트릭스

- **삭제된 파일/예약 작업**: **0개** (모든 중복·고아 항목은 보존·분류 또는 별도 승인 제안으로만 제시)

| 분류 대상 | 분류 결과 | 항목 목록 및 권고 |
|---|---|---|
| **14개 핵심 도구 — Keep (`ACTIVE`, 5)** | 현행 유지 | `agent_port_lease.py`, `build_freshness_probe.py`, `smoke_isolated_jar.py`, `post_boot_recover.py`, `devin_fleet_rebalancer.py`(`fixed_core`) |
| **14개 핵심 도구 — Consolidate (`WEAK`, 6)** | 호출 보존·계약 수렴 | `safe_service_port_ctl.py`, `PortWait.ps1`, `port_aware_reload.ps1`, `scoped_reload_router.py`, `python_worker_ctl.py` (`restart` 단일 락 보강 후보), `port_registry.json` (WP5-7 갱신 완료) |
| **14개 핵심 도구 — Keep/Archive (`ORPHAN`, 3)** | 비삭제 보존 | `verify_served_fresh.ps1`, `stack_evolution_advisor.py`, `agent_work_pipeline.py` (비명령형·테스트 참조만 존재하므로 삭제 금지) |
| **루트 `.bat` 50개** | **Keep 44 · Merge 2 · Archive 4** | Keep: 관리 진입 4(`Start-RAG.bat`, `ForceRestart-RAG.bat`, `Start-Vibe.bat`, `Vibe.bat`), Display 5, 검증·진단 11, 빌드·Git 5, 운영 유틸 19 · Merge(호환 위임 유지): `Close-RAG.bat`, `Port-Aware-Reload.bat` · Archive(비활성 스텁 보존): `Agy-Auth.bat`, `Start-Agy-CLI-Yolo.bat`, `Start-Agy-CLI.bat`, `Start-Agy-GrokBot.bat` (`d03`, `sol03:102-117`) |
| **예약 작업 — 직렬화 소유자 (6군)** | 현행 소유 유지 | `AWX-G2-Main-Recovery`(`operation.lock`), `AWX-G2-Dev-Recovery`(`ensure-dev`), `AWX-PostBootRecovery`(`recover.lock` 평가→소유자 위임; 단 `:1494-1498` `spring-dev` `initialize-dev`→`ensure-dev` 전환 제안), `AWX-Preview-Refresh`(`preview.lock`), `AWX-RuleBreakerEnsure`, `GrokTelegramBridge-Recovery` |
| **예약 작업 — 중복·충돌 전환 제안 (5건, 미실행)** | **사용자 승인 전 비활성화 금지** | `Demo1-ElevatedReload`(락 밖 Java/DevWatch 정지), `TwinOllama-11435-3060`(`ollama.json` 중복 표기 yet `Ready`), `AWX_ChatGPT_OAuth_Keepalive` ↔ `AWX-OAuthKeepalive`, `Hermes_Gateway.cmd` ↔ `AWX-HermesEnsure`, `MemHubWatchdog` ↔ `Global\memhub-supervisor` (`sol04:39-57`) |

---

## 6. SOL 6.2 × 5 및 Devin × 20 함대 실행 영수증

### 6.1 SOL 6.2 Thinking (`gpt-6.2-sol`, `high`, `read-only`)

| 세션 | 역할 | `threadId` | 상태 / 산출물 |
|---|---|---|---|
| **SOL-01** | 아키텍처·Java/Python 최적화 | `01a24610-fe43-7f03-8927-4517e12d4369` | `exit=0` → [sol01-architecture.md](docs/ops/port-engine-redesign-20261205/sol01-architecture.md) (Candidate G 설계, 14,510 chars) |
| **SOL-02** | 동적 포트·리스·세대 소유권 | `01a24611-3597-7de0-a2c6-dbc0cbccdde6` | `exit=0` → [sol02-port-lease.md](docs/ops/port-engine-redesign-20261205/sol02-port-lease.md) (13필드 스키마·v1 호환, 13,299 chars) |
| **SOL-03** | Spring·Python·Caddy·MCP·의존성 | `01a24614-cb75-7111-a69c-24de03f27948` | `exit=0` → [sol03-integration.md](docs/ops/port-engine-redesign-20261205/sol03-integration.md) (14도구·50BAT 분류, 18,534 chars) |
| **SOL-04** | 복구·단일 재시작·성능·반례 | `01a24614-cb65-7252-9382-2170f9a583d9` | `exit=0` → [sol04-recovery-perf.md](docs/ops/port-engine-redesign-20261205/sol04-recovery-perf.md) (11상태·25예약작업 감사, 22,532 chars) |
| **SOL-05 (Pre)** | 사전 독립 게이트 | `01a2461a-8ed8-7432-961d-420e9111d030` | `exit=0` → F06 오탐 적발, WP5-6/7 ACCEPT, WP5-1/2/3/5 DEFER, WP5-4 REJECT |
| **SOL-05 (Post R1)** | 1차 사후 검증 | `01a24631-05d7-74d2-94f0-27c7a727d5f3` | `exit=0` → WP5-2/5 합성 반례 3건 적발 → Cycle-3 보완 유발 |
| **SOL-05 (Post R2)** | **최종 사후 독립 판정** | `01a2463a-f31d-7853-be69-f840c338e505` | `exit=0` → [sol05-verdict.md](docs/ops/port-engine-redesign-20261205/sol05-verdict.md#L98-L123): **WP5-6/7·F06·Common Verifier 138/138·보존 `PASS`**, 잔여 3경계 미충족으로 묶음 승격 **`REJECT`** |

### 6.2 Devin × 20 함대 (`agy-2137ed5bc77022173a66babf`, `supervisor pid=44396`, cycle 31)

- **완료 보고서 수합 (10건)**:
  - Wave-1 (`PASS`): `d01-java-lifecycle`, `d02-python-tools-inventory`, `d03-ps-bat-schedtask-deps`, `d04-legacy-port-dup`, `d12-service-dep-graph`, `d13-restart-actor-census`
  - Wave-2 완료: `d09-caddy-dynamic-routing` (`solFallback=True`), `d10-blue-green-spring` (`PASS`, `solFallback=True`), `d14-post-boot-recovery` (`DONE`), `d16-baseline-metrics` (`DONE`, 실 JAR `n=5`)
- **Free 공급자 제한 대피 (`RATE_LIMITED` 4건, 무재시도 펜스 적용)**: `d05-dynamic-port-alloc`, `d06-lease-ownership`, `d07-graceful-stop-reclaim`, `d15-agent-isolation` — 및 후속 슬롯 `d08`, `d11`, `d17`, `d18`, `d19`, `d20` (`READY` 6 / `RATE_LIMITED` 4 / `ACCESS_HOLD` 3 / `SOL_DELIVERY_HOLD` 1). 이 중 `d05/d06/d07/d15/d17/d19` 핵심 검증 항목은 Antigravity 총괄 하네스(`measure_post_wp5.py`, `common_verifier.py`, `test_port_engine_redesign_wp5.py`)에서 독립 실측으로 대체 검증했다.

---

## 7. 묶음 최종 승격을 위해 남은 작업 (`SOL-05` 지적 3건 + `NOT_RUN`)

1. **`WP5-2` (`agent_port_lease.py`)**: `register-bound`가 호출자 인자가 아닌 신뢰된 런처 영수증(`run/g2-runtime/*.json` 등)·단일 리스너 포트만 `killAllowed=true` 승인하도록 제한하고 `health()`에 `--expected-generation` 추가.
2. **`WP5-3` (`multiagent_sandbox_allocator.py`)**: `_active_lease_ports()`에서 JSON 파싱은 성공했으나 필수 필드(`leaseId`/`state`/`port`)가 누락된 비정상 객체 `{}`도 `lease-store-unreadable`로 fail-closed 거부.
3. **`WP5-5` (`runtime_launcher_classify.py`)**: `runs_dir.resolve()` 자체가 `root.resolve()` 하위인지 검증하고 `--token secretvalue` 형태의 공백 구분 비밀값까지 `SECRETISH` 마스킹 확장.
4. **DEV/PREVIEW 통합 검증(`NOT_RUN`)**: DEV 재빌드 후 `build_freshness_probe --fresh` 통과, `stop_dev()` `graceful=True` 20초 드레인 실측, `post_boot_recover.py:1494-1498` `spring-dev -> ensure-dev` 전환 검증, 인증 `/chat`·RAG·GraphRAG·MCP·동일 세대 SSE 연속성 종단 검증.
