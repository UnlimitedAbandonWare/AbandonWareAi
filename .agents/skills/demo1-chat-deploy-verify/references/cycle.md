# /chat 배포-검증 사이클 상세 (references/cycle.md)

프로젝트 루트: `C:\AbandonWare\demo-1\demo-1\src`. 모든 명령은 이 루트에서 실행한다.
대상 표면: 공개 `https://abandonwareai.kro.kr/chat`, 로컬 `http://127.0.0.1:18180/chat` (`docs/PRIMARY_SURFACE.md` SSOT).

## 런타임 맵

| 역할 | 포트 | 관리 | 비고 |
|---|---|---|---|
| main | `18180` (web) / `18181` (management, loopback) / `18182` (netty) | `run/g2-runtime/manage.py` | 공개 `/chat`은 Caddy `reverse_proxy 127.0.0.1:18180` |
| dev | `18190` / `18191` (mgmt, loopback only) | `manage.py dev` | 로컬 전용 |
| candidate | `19950` | `manage.py candidate` | 격리 검증 후 종료 |
| Caddy | `443` -> `18180` | 없음 | `port_registry.json` `NEVER_RESTART`; 종료·재기동·리로드 제안 금지(제안팩만) |

`manage.py` action: `status | capture | snapshot | candidate | promote | dev | ensure | refresh-dev`, `--pid`, `--force`.
수령인(receipt): `run/g2-runtime/{main.json,dev.json,current.json,transaction.json,last-result.json}` — PID/생성시각/argfile 해시가 소유권이며, PID 재사용은 종료 권한이 아니다.

## 단계 1 — 빌드·후보 검증

표준 진입점: `python -B scripts/chat_patch_verify_cycle.py`

- 포커스 테스트만 실행한다(릴리스 게이트 `ChatWorkflowFinalVerificationReleaseGateTest`, `FinalVerifierRuntimeContractTest` + 변경 경로 매트릭스). `gradlew :test` 단독 전체 실행 금지.
- Gradle 호출 시 분리 출력 인자를 붙인다: `--offline --no-daemon -Pawx.splitBuildOutputs=true -Pawx.buildHostId=<run-id>`.
- 검증된 JAR은 먼저 candidate `19950`에서 기동해 SHA-256·에셋 해시·헬스를 확인한다. 후보 실패 시 main은 그대로 둔다.
- 현행 동등 명령(스크립트 부재 시 참조만, 대체 실행은 작업 권한이 있을 때): `python -B scripts/vibe_chat_refresh.py build` → 상태·수령인은 `var/chat-vibe-refresh/`(`last-tick.json`, `last-completed.json`, `automatic/state.json`).

## 단계 2 — 포트 소유주 안전 재기동

표준 진입점: `python -B scripts/safe_service_port_ctl.py`

- 교체 대상은 `manage.py`가 소유권을 검증한 main/dev 프로세스뿐이다: 수령인의 `pid` + 프로세스 생성시각 + 명령줄(argfile) 해시가 일치해야 한다.
- 종료 전후 확인: `python -B run/g2-runtime/manage.py status`로 현재 PID·릴리스를 기록하고, 절차 후 새 PID·`current.json` 릴리스를 다시 기록한다.
- 포트 `18180/18181/18182/18190/18191/19950`을 듣는 외래 PID(수령인과 무관하거나 명령줄이 이 루트가 아님)는 건드리지 않고 `foreign-pid`로 기록한다.
- `caddy.exe`는 어떤 경우에도 종료·재기동하지 않는다. 재기동 중 공개 `502`는 Caddy 전이 구간이므로 프로세스 조치가 아니라 재확인으로 처리한다.
- 실패 컷오버는 이전 릴리스 복원이 관리자 책임이다(`transaction.json` 참조). 수동 `Stop-Process`/포트 강제 해제로 우회하지 않는다.
- 기본 `Start-RAG.bat`는 관리자의 `ensure`로 검증된 운영 릴리스를 유지하거나 복구한다. 운영 소스 배포와 JVM 교체는 중앙 검증 사이클을 사용한다. `Close-RAG.bat`와 레거시 root-string 재기동 탐지는 관리형 운영 JVM의 종료에 사용하지 않는다.

## 단계 3 — 액추에이터 헬스체크

- `GET http://127.0.0.1:18181/actuator/health` → `status: UP` 기대. `503`은 degraded로 기록하고 절대 `UP`으로 재기재하지 않는다.
- `GET http://127.0.0.1:18181/actuator/info` → `buildId`/릴리스가 `current.json`과 일치하는지 대조한다.
- `python -B run/g2-runtime/manage.py status` → `alive`, PID, 릴리스(`boot-*`), 수령인 일치 여부를 함께 남긴다.
- readiness는 datasource·양쪽 web start·PID-bound listener·`/chat` 응답·필수 에셋 해시를 포함한다. HTTP 200만으로 완료 판정하지 않는다.

## 단계 4 — 라이브 공개 브라우저 검증

표준 진입점: `node scripts/chat_public_browser_verify.mjs --url https://abandonwareai.kro.kr/chat --out var/chat-browser-verify/public/report.json --boot-jar <bootJar> --expected-build-id <buildId> --with-chat-smoke` (실모델 이력·스트림 추적 시 `--with-chat-smoke` 대신 `--trace-live-model <model>` 사용)

- Playwright 실브라우저로 `https://abandonwareai.kro.kr/chat`을 연다. TLS/Caddy 경유 응답이 대상이다.
- 확인 항목: 페이지 로드, 질문 전송·응답 수신(SSE 완료), `/api/chat/ui-heartbeat`의 `runtimeRelease.buildId`가 단계 3 `buildId`와 일치.
- 모델 선택은 화면 기본값을 그대로 쓰지 말고 `demo1-test-model-policy` 정책으로 고른다.
- 재기동 직후 `502/503`은 유한 백오프 재확인(최대 ~20s)으로 처리하고, 그래도 실패면 `public-unreachable`로 분류한다.
- 증거는 비민감 항목만 남긴다: HTTP status, `buildId`, 왕복 시간, 스크린샷 경로. 질문·답변 원문, cookie, 토큰, 내부 절대경로는 기록하지 않는다.
- 로컬 `127.0.0.1:18180/chat` 검증은 보조 근거다. 공개 URL 미확인 상태에서 로컬 PASS만으로 live 판정하지 않는다.

## 장애 분류 (단계별 fail-closed)

| 분류 | 의미 | 조치 |
|---|---|---|
| `build-failed` | 포커스 테스트/`bootJar` 실패 | 재기동 없음. 로그에서 첫 실패만 발췌 |
| `candidate-failed` | `19950` 기동·해시·헬스 불일치 | main 유지, 후보 로그 보존 |
| `foreign-pid` | 소유권 불일치 리스너 | 종료 금지, 기록 후 중단 |
| `drain-timeout` | 활성 SSE/포트 해제 대기 초과 | 재시도 대신 degrade 기록 |
| `health-degraded` | 액추에이터 `503`/DOWN | 원인 조사 전 재기동 반복 금지 |
| `access-boundary` | `401/403/429` | 즉시 중단, 재시도 0, `access-boundary.json` 계열 기록 |
| `public-unreachable` | Caddy/TLS 구간 지속 실패 | 로컬 증거와 분리 표기, PARTIAL |
| `browser-failed` | Playwright 구동/셀렉터 실패 | 서버 헬스와 분리해 기록 |

## 증거 위치

- `var/chat-vibe-refresh/` — 빌드·롤아웃 결과(`last-completed.json`, `last-tick.json`).
- `run/g2-runtime/` — `main.json`, `current.json`, `transaction.json`, `last-result.json`, run별 로그.
- 브라우저 증거 — 작업 handoff 폴더(`data/agent-handoff/<task>/`)에 PNG/JSON만; 시크릿·원문 대화 0.

## 트러블슈팅

- `another-runtime-operation-active`: 다른 `manage.py`/스케줄러(`AWX-G2-Main-Recovery`, `AWX-Chat-Source-Refresh`, `AWX-G2-Main-Daily-Refresh`)가 락 보유 중. 강제 해제하지 말고 종료를 기다린다.
- `WAITING_FOR_CODEX_COMPLETION`/`lease_active`: 활성 소스 리스가 있으면 새로운 빌드를 큐하지 말고 대기 후 재확인.
- 재기동 후 공개 `/chat`만 실패: 로컬 `18180` 헬스와 Caddy 업스트림을 분리해 기록한다. Caddy 설정은 제안팩으로만 산출한다.
- 스크립트 부재(`chat_patch_verify_cycle.py` 등): 임의 대체 명령을 만들지 말고 해당 단계 `NOT_RUN` + `script-missing`으로 남긴다.
