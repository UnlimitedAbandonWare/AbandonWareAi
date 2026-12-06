---
name: demo1-chat-deploy-verify
description: "Use when running or judging the end-to-end /chat deploy-verify cycle on demo-1 — focused build, safe port-owner restart on 18180, loopback actuator health, live https://abandonwareai.kro.kr/chat browser check · 배포 검증"
---

# /chat 배포-검증 사이클

`main/java`·`main/resources` 변경을 소유권이 확인된 관리형 런타임(main `18180`, mgmt `18181`, netty `18182`; dev `18190`; candidate `19950`)에 반영하고 공개 `/chat`까지 증명하는 표준 순서다. Primary surface 판정은 `docs/PRIMARY_SURFACE.md`의 `/chat` 하나다.

## 4단계 요약

1. **변경 분석·신선도·후보 검증** — 로컬 개발 사이클은 단일 진입점 `python -B scripts/codex_triage_cli.py spring cycle-dry-run --paths <changed> --port <N> --json`으로 `ChangeClassifier` 등급(`NONE/STATIC/SPRING`), 입력 지문 재사용(`artifactReuse.reuseAllowed`), `jarVerdict` vs `classesVerdict`를 먼저 확인한다. `build_freshness_probe.py --warn-only`의 exit `0`은 진단용일 뿐이며 실제 신선도 판정은 `freshnessPassed == true`(`--artifact-kind jar`)로만 인정한다. 격리 검증은 `agent_port_lease.py acquire` + `python -B scripts/smoke_isolated_jar.py`(임시 포트)로 수행하고, 중앙 `/chat` 릴리스만 `python -B scripts/chat_patch_verify_cycle.py`를 사용한다(전체 `:test` 단독 실행 금지).
2. **포트 소유주 확인·재기동** — `python -B scripts/codex_triage_cli.py spring port-owner --port <N> --json`은 `18180` 같은 보호 포트를 포함해 타 에이전트 리스와 `protectedPort` 여부를 읽기 전용으로 확인한다(`plan`/`freshness`/`cycle-dry-run`은 비보호 개발·후보·임시 포트 전용). `python -B scripts/safe_service_port_ctl.py`(임시 리스 포트 종료는 `--owner <id> --allow-leased-port`, 운영 `18180` 교체가 필요한 경우에만 `run/g2-runtime/manage.py` identity-verified owner 교체)로 처리한다. `caddy.exe`는 `NEVER_RESTART` — 건드리지 않는다.
3. **액추에이터 헬스** — `http://127.0.0.1:18181/actuator/health`와 `/actuator/info` `buildId`(loopback 전용)를 `manage.py status` 수령인(`main.json`, `current.json`)과 대조한다. `503`은 degraded로 기록하고 `UP`으로 재기재하지 않는다.
4. **라이브 브라우저 검증** — `node scripts/chat_public_browser_verify.mjs --url https://abandonwareai.kro.kr/chat --out var/chat-browser-verify/public/report.json --boot-jar $mainJar --expected-build-id $mainBuildId`(`$mainJar`/`$mainBuildId`는 `manage.py attest-main` 기준; 개발 `18190` 검증은 아래 §26–39 절차 사용): `freshness.fresh === true`와 `heartbeat.match === true`를 함께 검증한다. 모델 선택은 `demo1-test-model-policy`를 따른다.

## 불변 조건

- `.env*`·`.secrets`·`auth.json`·credentials 열람·출력·복사 금지. PID 재사용은 종료 권한이 아니다.
- 이 루트 소유가 명령줄·영수증으로 확인된 PID만 종료한다. 기본 `Start-RAG.bat`는 관리자의 `ensure`로 검증된 운영 릴리스를 유지하거나 복구한다. 소스 배포와 관리형 JVM 교체는 중앙 검증 사이클에서 수행하며 `Close-RAG.bat`는 레거시 실행용이다.
- `401/403/429`는 재시도 없이 `access-boundary`로 기록하고 그 호출을 중단한다.
- 스크립트가 없거나 한 단계를 못 돌렸으면 그 단계 `NOT_RUN`+사유이며 전체 PASS가 아니다.

세부 플래그·증거 위치·장애 분류는 [references/cycle.md](references/cycle.md)를 따른다.

## 개발자 브라우저에서 재현하고 배포 후보 준비하기

1. `python -B run/g2-runtime/manage.py status`로 운영·개발·후보 PID와 릴리스를 확인한다. 운영의 SHA-256과 공개 heartbeat의 빌드 ID는 `python -B run/g2-runtime/manage.py attest-main`으로 대조한다. `codex_triage_cli.py spring port-owner --port 18190 --json`으로 개발 포트 리스를 확인한다. 관리자는 개발용 `18190–18192`와 후보용 `19950–19952`를 루프백에 바인딩하며 각각 별도 작업 디렉터리와 H2를 사용한다.
2. `python -B run/g2-runtime/manage.py ensure-dev`로 마지막 검증 개발 빌드를 시작한다. `dev`는 개발만 재시작하고 `stop-dev`는 소유권이 확인된 개발 프로세스만 정지한다. 개발 H2는 메모리 DB라서 서버를 재시작하면 서버 측 테스트 계정과 대화가 초기화된다. 새 소스를 반영할 때는 `python -B scripts/chat_patch_verify_cycle.py --target dev`로 집중 테스트, 빌드, 후보 기동, 개발 반영을 수행한다. 별도 포트에서 재현할 때는 `smoke_isolated_jar.py`의 리스 기반 실행을 사용한다.
3. 개발 전용 프로필로 브라우저를 연다. 자동 관측은 `verify-session`을 사용하고, 로그인이 필요한 경우에는 같은 프로필로 `enroll-profile`을 실행해 정상 로그인한다. 열린 창을 닫은 뒤 해당 개발 JAR와 빌드 ID를 지정해 인증 세션이 복원되는지 확인한다. 개발·후보·공개 프로필에 서로 다른 이름을 사용한다. 격리 환경의 임시 계정과 실제 SOL 호출은 `demo1-codex-oauth-route-assist`의 기존 승인 범위를 적용한다.

   ```powershell
   python -B scripts/vibe_browser_session.py verify-session --url http://127.0.0.1:18190/chat --profile chat-dev-18190 --channel msedge --headful --json
   python -B scripts/vibe_browser_session.py enroll-profile --url http://127.0.0.1:18190/chat --profile chat-dev-18190 --channel msedge
   python -B run/g2-runtime/manage.py verify-browser --role dev
   node scripts/chat_public_browser_verify.mjs --url http://127.0.0.1:18190/chat --out var/chat-browser-verify/dev-auth.json --boot-jar $devJar --expected-build-id $devBuildId --user-data-dir var/vibe-browser-profiles/chat-dev-18190 --browser-channel msedge --require-operator-auth
   ```

   `$devJar`와 `$devBuildId`에는 개발 런타임의 JAR 경로와 빌드 ID를 지정한다. `operatorAuth.status`가 `SESSION_REUSED`이면 브라우저 재실행 뒤 인증 재사용이 확인된다.

4. 같은 증상을 같은 브라우저 동작으로 다시 실행한다. `chat_public_browser_verify.mjs`에 해당 개발 JAR, 빌드 ID와 개발 프로필을 전달한다. 필요한 경우 `--trace-live-model chatgpt-oauth:<model-id>`와 `--require-operator-auth`로 정확한 모델, 실제 공급자, 스트리밍과 이력 복원을 확인한다. 검색·벡터·GraphRAG·융합은 요청에 귀속된 양의 관측값을, GitHub와 첨부는 요청에 귀속된 본문 근거와 인용을 확인한다. HTTP 200이나 모델 목록은 답변 성공으로 간주하지 않는다.
5. 운영 배포 승인 전에는 다음 명령으로 후보만 준비한다. `receipt.json`의 `preparedCandidate`에서 `jarSha256`, `incumbentSha256`, `manifestSha256`, `buildId`, 후보 브라우저 영수증을 확인한다. `build.sourceProvenance.headCommit`과 집중 테스트 결과를 함께 검토한다. 이 단계의 `PASS`는 후보 빌드·브라우저 검증을 의미하며, 실제 모델/RAG 시나리오 수락 근거는 같은 JAR에 귀속해 별도로 확인한다.

   ```powershell
   python -B scripts/chat_patch_verify_cycle.py --target main --prepare-only
   ```

   기존 `vibe_chat_refresh.py build --main`과 `--main --on-stop`도 후보 준비 영수증을 남긴다. 예약 소스 갱신은 개발만 대상으로 실행하며, 운영 예약 작업은 선택된 릴리스를 복구한다.

6. 정확한 후보가 배포 승인을 받은 경우에만 아래 명령을 실행한다. 기존 JAR를 재사용한다. 승인 때 확인한 소스, JAR, 매니페스트, 운영 JAR 중 하나라도 달라지면 중단한다. 공개 브라우저 또는 JAR 대조가 교체 중 실패하면 관리자가 직전 릴리스를 복구한다. `transaction.json`, `attest-main`과 공개 브라우저 영수증을 대조해 복구 여부를 판정한다.

   ```powershell
   python -B scripts/chat_patch_verify_cycle.py --target main --promote-prepared <cycle-id> --expected-jar-sha256 <candidate-sha256> --expected-incumbent-sha256 <main-sha256> --expected-manifest-sha256 <manifest-sha256>
   ```

## 영속 브라우저 프로필 재사용 및 검증 영수증 연계

- 기본 익명 공개 `/chat` 검증 외에 기존 로그인 세션 유지 확인이 필요한 경우 `node scripts/chat_public_browser_verify.mjs`에 `--user-data-dir var/vibe-browser-profiles/<surface>`(또는 `--storage-state`, 루프백 `--cdp-url`)와 필요 시 `--browser-channel chrome`을 비관리자 권한으로 함께 전달해 `report.operatorAuth`(`SESSION_REUSED` / `REAUTH_REQUIRED`)를 관측한다.
- 웹/UI 변경 검증 완료 시 `scripts/browser_verify_receipt.py record/validate` 영수증을 함께 남기고, 클라이언트 브라우저 장애 시 `handoff-plan`으로 Codex Desktop ↔ Antigravity Desktop 준법 인계를 수행한다. 공통 절차: [demo1-vibe-browser-auth](../demo1-vibe-browser-auth/SKILL.md).

