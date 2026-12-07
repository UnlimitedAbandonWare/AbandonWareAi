# d19 live chat browser verify audit

## 결론
1. 로컬 `127.0.0.1:18180/chat`과 공개 `https://abandonwareai.kro.kr/chat`은 둘 다 HTTP 200+`chatForm`, heartbeat `OK`, 동일 buildId를 보였고 healthy `18180` PID 29720과 `caddy.exe` PID 16724는 재시작하지 않았다.
2. 현재 boot JAR의 JS/CSS 38개를 로컬·공개 각각에서 읽어 76/76 HTTP 200 및 SHA-256 exact match를 확인했지만, 기존 `--verify-only` PASS는 freshness expectation이 없는 반례가 있어 단독 빌드 신선도 증명으로는 부족하다.
3. graceful shutdown과 H2 파일 지속성은 정적 설정·런타임 보조 증거가 양호하나, 두 검증 스크립트는 이를 명시 acceptance로 검사하지 않는다.

## 검증된 증거

### 1. 런타임·프로세스
- `run/g2-runtime/main.json:4-20`: PID 29720, 생성시각 `2026-12-06T22:27:25.9374330Z`, port 18180, release `boot-78cc274b039f29f87a29`, jarSha256 `78cc274b...85b1d`, ready=true.
- `run/g2-runtime/main.json:21-38`: pages200, aggregateHealth `{http:200,status:UP}`, owner schema `g2-owner-token/v1`, verified timestamp가 갱신된 runtime receipt.
- 독립 read-only probe -> exit 0: WMI creationUtc와 commandHash가 main.json과 일치; 18180/18181/18182 listener owner는 모두 PID 29720. `caddy.exe` PID 16724도 그대로 alive.
- 런치 인자 `run/g2-runtime/runs/main-20261207-072724-113957/java.args:9-20`: web 18180, mgmt 18181, netty 18182, profiles `local,meta-display`, mgmt loopback, `demo.auth.proto-open=false`.

### 2. 라이브 `/chat` readiness(무작성 HTTP probe)
- `python -B - urllib.request ...` -> exit 0: local `/chat` HTTP 200, 41,873 bytes, `chatForm=true`; public `/chat` HTTP 200, 41,873 bytes, `chatForm=true`.
- 같은 probe -> exit 0: local/public heartbeat 모두 HTTP 200, `statusBand=OK`, buildId `877b779f-dirty-20261206-223542`, `classpathKind=jar`.
- mgmt read-only probe -> exit 0: `http://127.0.0.1:18181/actuator/health` HTTP 200/status `UP`; `/actuator/info` canonical `awx.buildId`는 heartbeat와 동일.
- 공개 owner status probe -> exit 0: HTTP 200, schema `g2-owner-token/v1` (`run/g2-runtime/main.json:32-35`의 TLS proxy evidence와 일치).
- 주의: heartbeat top-level은 OK지만 nested `chatHarmony=WARN`, `traceMemory=WARN`, `optionalLanes[0]=WARN(agent_db_context_unavailable)`가 있었다. 따라서 이 판정은 core surface readiness이지 전 subsystem green이 아니다.

### 3. 빌드/신선도 영수증
- JAR read-only hash probe -> exit 0: 실제 `app.jar` SHA-256이 `run/g2-runtime/main.json:16`과 동일; archived `git.properties`에는 buildId `877b779f-dirty-20261206-223542`, commit `877b779f93aa5cf890aa97a87127e5dc834c1c67`가 각각 1개씩 있었다.
- 현재 static asset probe -> exit 0: JAR 내 JS/CSS 38개 기준 local 38/38 + public 38/38 HTTP 200, 76/76 exact SHA-256 match, mismatch 0, local/public hash equality 38/38.
- `run/g2-runtime/current.json:2-24`: promoted release, `inputKind=verified-boot-jar`, `browserVerify PASS`, consoleErrors 0, assetFailures 0, fresh=true, 동일 jarSha256, `artifactMatch=same-jar`, 이후 recovery 기록.
- `var/chat-browser-verify/main-20261206-224030-8dabd2.json:3-12`, `:18-45`, `:266-286`: public browser PASS, nav 200, DOM 3요소 존재, console/page error 0, asset failure 0, freshness boot-jar fresh=true, heartbeat expected build match=true, synthetic execution trace disclosure PASS.
- `var/chat-vibe-refresh/cycles/cycle-20261206-133422-06bab6/receipt.json:111-175`, `:188-194`: prepare-only PASS, build sha256 동일, tests 403, source/archive commit 동일, archiveBuildId 동일. read-only XML 감사 -> exit 0: TEST XML 4개, tests 403, failures 0, errors 0, skipped 0.
- 생성 근거: `scripts/chat_patch_verify_cycle.py:469-478`은 per-cycle split outputs와 buildHostId를 Gradle에 전달하고, `:753-800`은 XML·단일 boot jar·source archive provenance를 검사한다.

### 4. graceful shutdown 구성
- `main/resources/application.yml:6-7`, `:24-29` 및 `main/resources/application-meta-display.yml:4-12`: lifecycle timeout 20s, `server.shutdown` 기본값 graceful, main port 18180.
- `main/resources/application-meta-display.yml:17-26`: management 18181 loopback, health/info/loggers exposure.
- running JAR 내부 `application.yml`, `application-local.yml`, `application-meta-display.yml`이 source와 byte-identical함을 read-only zip probe로 확인 -> exit 0.
- `run/g2-runtime/manage.py:308-316`은 private console 없으면 `graceful-shutdown-unavailable`; `:593-615`는 graceful 신호 후 drain과 port vacancy를 기다린다. 승격 경로는 `scripts/chat_patch_verify_cycle.py:936-970`과 `run/g2-runtime/manage.py:1389-1424`에서 `--require-graceful`를 사용한다.
- `run/g2-runtime/spawn.py:11-40`, `:98-100`: `--console-check`는 신호를 보내지 않고 소유/시작시각/private console만 확인한다. 실제 실행 `python -B run/g2-runtime/spawn.py --console-check 29720 2026-12-06T22:27:25.9374330Z` -> exit 0.

### 5. H2 지속성
- `main/resources/application-local.yml:3-7`의 기본은 memory H2지만, `main/resources/application-meta-display.yml:6-9`는 `./var/meta-display-db/lmsdb` 파일 H2다. 런치 인자는 `local,meta-display` 순서(`java.args:14`)이고 datasource override 인자는 없다(`java.args:9-20`).
- read-only 파일 probe -> exit 0: `var/meta-display-db/lmsdb.mv.db` 31,477,760 bytes, lastWriteUtc `2026-12-07T00:32:43.3034604Z`; main start 이후 약 7,517초 뒤 갱신. 이는 파일 H2가 살아 있음을 강하게 시사한다.
- 한계: `LMS_DB_URL` 환경 변수는 우선권이 있고 프로세스 env는 비밀·경계 규칙상 검사하지 않았다. 파일 mtime은 강한 보조 증거지만 exclusive proof는 아니다.

## positive / negative / counterexample

### positive
- 로컬/공개 `/chat` 200+DOM anchor, heartbeat OK+동일 buildId, mgmt UP, owner schema 200이 현재 시점에 교차 확인됐다.
- 기존 promotion chain은 focused tests 403/403 PASS, prepare-only PASS, public browser PASS, 27/27 probed assets FRESH를 갖춘다.
- 현재 raw asset probe는 더 넓은 38개 JAR asset 기준으로 76/76 exact match였다.
- private console check가 exit 0이라 graceful stop 경로의 런타임 전제가 확인됐다.

### negative
- `--verify-only`는 build가 없으므로 `step_browser`가 `--boot-jar`/`--expected-build-id`를 전달하지 않는다: `scripts/chat_patch_verify_cycle.py:1009-1017`, `:1143-1146`.
- browser verifier는 expectation이 없으면 `NO_EXPECTATION`/`fresh=null`/`OBSERVED_NO_EXPECTATION`인데도 PASS가 가능하다: `scripts/chat_public_browser_verify.mjs:357-370`, `:959-971`.
- H2/datasource 검사는 두 스크립트에서 0건, shutdown/graceful 검사는 browser verifier에서 0건이다.
- `step_health`는 actuator buildId를 읽지만 verify-only browser proof에 연결하지 않는다: `scripts/chat_patch_verify_cycle.py:983-998`.

### counterexample
- verify-only corpus 17개 중 PASS 14개; 14/14가 `fresh=null`, `build=null`, `publicReleaseGap` 없음. 예: `var/chat-vibe-refresh/cycles/cycle-20261204-120007-a4c7aa/receipt.json:8-9`, `:38-59`, `:76-84`.
- 그 PASS의 browser report는 `mode=none`, 전부 `NO_EXPECTATION`, `expectedBuildId=null`, `match=OBSERVED_NO_EXPECTATION`: `var/chat-browser-verify/cycle-20261204-120007-a4c7aa.json:46-58`, `:258-269`.
- actuator info의 canonical `awx.buildId`는 `...223542`지만 nested `build.awx.build.id`는 `...223443`이다. 원인 후보는 `build.gradle.kts:1201-1213`의 timestamped properties를 `:1220-1236`와 `:1245-1251` 두 경로가 따로 계산하는 구조다.
- passing browser report에서 `sendButton` 존재=true지만 enabled=false였다(`main-20261206-224030-8dabd2.json:18-31`). empty composer라면 정상일 수 있으나 PASS predicate가 그 의미를 구분해 기록하지 않는다.

## 권고
1. P0 patch — `scripts/chat_patch_verify_cycle.py::step_browser/finalize`: verify-only에서도 `main.json`+release manifest로 incumbent JAR를 검증하고 `--boot-jar`·`--expected-build-id`를 전달한다. `freshness.fresh !== true`, `heartbeat.match !== true`, `publicReleaseGap` 부재면 PASS 금지.
2. P0 patch — `build.gradle.kts`: timestamped awx build properties를 한 번만 생성해 `git.properties`와 boot buildInfo가 공유하게 하거나, nested `build.awx.build.id` 중복 노출을 제거한다.
3. P1 patch — runtime attestation: actuator info 또는 managed launch receipt에 비밀이 아닌 `serverShutdown`, `lifecycleTimeout`, `datasourceKind`(full URL/password 아님)를 기록하고, verify-only가 `spawn --console-check` exit을 receipt에 포함한다.
4. P1 ops — 다음 브라우저 검증 worker는 `var/chat-browser-verify` 쓰기를 명시 허용하거나, `chat_public_browser_verify.mjs`에 bounded `--report-root var/postboot-synergy-*/workers/<id>`를 추가한다.
5. P2 patch — browser DOM readiness: composer를 로컬에서 fill/clear만 하고 send는 누르지 않은 채 `sendButtonEnabledWhenNonEmpty`를 기록한다. 실제 chat POST는 기존처럼 명시 옵션에서만 허용한다.
6. P2 ops — readiness 보고서는 top-level OK와 nested WARN lane을 분리 표기한다.

## NOT_RUN / 확인 필요
- Playwright browser 실행: NOT_RUN. 출력이 `var/chat-browser-verify`로 고정되어 현재 strict write boundary와 충돌한다(`scripts/chat_public_browser_verify.mjs:20-21`, `:132-137`). 대신 read-only HTTP/asset probe와 기존 PASS 영수증을 사용했다.
- Gradle/test 실행: NOT_RUN. brief가 Gradle을 금지했고 기존 fresh XML/receipt만 감사했다.
- server/Caddy restart, 실제 shutdown signal: NOT_RUN. healthy 운영 프로세스 보호가 우선이다.
- chat POST, 실제 모델 스트리밍, paid provider API: NOT_RUN.
- 프로세스 env의 `LMS_DB_URL` 실효값: 확인 필요. 비밀·환경 경계 때문에 읽지 않았다.
