---
name: demo1-vibe-browser-auth
description: Reuse valid browser profiles and authentication sessions, auto-verify local dev homepages and dashboards without admin elevation, record browser verification receipts, and hand off compliantly between Codex Desktop and Antigravity Desktop.
---

# 바이브 코딩 브라우저 접속·인증 재사용 표준 스킬

홈페이지·대시보드·웹 UI를 개발·수정·검증할 때 반복 로그인, 중복 접속 승인, 불필요한 관리자 권한 승격, 브라우저 검증 누락을 방지하기 위한 표준 절차다.

## 1. 인증 세션 재사용 우선순위

평문 비밀번호·토큰·쿠키를 별도로 저장하거나 필수 보안 절차를 우회하지 않고, 정상 발급된 브라우저 세션만 아래 순서로 재사용한다.

1. **기존 로그인 Chrome 세션(Codex Chrome 확장 / 루프백 CDP)**: 사용자가 이미 로그인한 웹 앱은 일회성 `in-app-browser`나 incognito 대신 Chrome 백엔드(`chrome`)를 우선 사용한다.
2. **표면별 전용 영속 프로필 (`var/vibe-browser-profiles/<surface>`)**: 자동화·반복 검증에는 `scripts/vibe_browser_session.py`로 잠금된 영속 프로필을 사용한다. 브라우저나 에이전트 세션이 재시작되어도 유효 쿠키/스토리지가 유지된다.
3. **병렬 읽기 전용 `storageState`**: 여러 워커가 동시에 같은 표면을 읽어야 하면 프로필 디렉터리를 공유하지 말고 잠금 충돌(`PROFILE_LOCKED`)을 존중하거나 별도 읽기 스냅샷(`--storage-state`)을 사용한다.
4. **익명 루프백 / `PROTO_OPEN` 관찰**: 인증이 필요 없는 로컬 개발 페이지나 `demo.auth.proto-open` 환경은 `python -B scripts/agent_admin_access_gate.py`로 `proto_open_observe`를 확인해 로그인 질문 없이 진행한다.

## 2. 표준 실행 흐름 (홈페이지·대시보드 개발/수정 시 필수)

```powershell
# 1) 런타임·URL 정책·기존 프로필 상태 확인 (읽기 전용, 비관리자)
python -B scripts/vibe_browser_session.py status --url http://127.0.0.1:3000/dashboard --profile local-dev --json

# 2) 로컬 개발 홈페이지/대시보드 접속 + DOM/콘솔/세션 상태 실측 (LLM 호출 0회)
node scripts/codex_browser_agent.js --url-smoke http://127.0.0.1:3000/dashboard --user-data-dir var/vibe-browser-profiles/local-dev --browser-channel chrome

# (공개/운영 /chat 영속 프로필 검증 시 — dev 18190은 chat-dev-18190, candidate 19950은 chat-candidate-19950 분리 사용)
node scripts/chat_public_browser_verify.mjs --url http://127.0.0.1:18190/chat --out var/chat-browser-verify/dev/report.json --boot-jar $devJar --expected-build-id $devBuildId --user-data-dir var/vibe-browser-profiles/chat-dev-18190 --browser-channel chrome

# (표면별 freshness.fresh === true 및 heartbeat.match === true 일치 필수; 운영 18180은 attest-main 기준 $mainJar/$mainBuildId로 승인 후 read-only/검증 전용으로만 대조, 로그인 재사용 확인 시 --require-operator-auth 추가)
node scripts/chat_public_browser_verify.mjs --url https://abandonwareai.kro.kr/chat --out var/chat-browser-verify/run/report.json --boot-jar $mainJar --expected-build-id $mainBuildId --user-data-dir var/vibe-browser-profiles/chat-op --browser-channel chrome

# 3) 브라우저 검증 영수증 기록 및 완료 게이트 통과 확인 (누락 시 완료 금지)
python -B scripts/browser_verify_receipt.py record --run-id <run-id> --url http://127.0.0.1:3000/dashboard --client playwright-persistent --auth-mode REUSE_VALID --check dashboard-rendered --http-status 200 --console-errors 0 --page-errors 0
python -B scripts/browser_verify_receipt.py validate --run-id <run-id> --url http://127.0.0.1:3000/dashboard
```

- 로컬 개발 URL(`http://127.0.0.1:<port>`, `http://localhost:<port>`, `http://[::1]:<port>`)은 `LOOPBACK_DEV_AUTO`로 분류되어 반복 접속 승인 없이 바로 확인한다.
- UI·웹 변경 작업에서 `browser_verify_receipt.py validate` 결과가 `BROWSER_VERIFY_MISSING` 또는 `FAIL`이면 작업을 완료 처리하지 않는다.

## 3. 일반 권한 기본 실행 (비관리자 원칙)

- 브라우저 실행, 로컬 서버 상태/포트 확인, Playwright 스모크, 프로필 관리는 **항상 일반 사용자 권한(non-admin)** 으로 실행한다.
- `scripts/devin_computer_browser_escalator.py`는 기본 `--elevate=False`이며, 일반 개발 포트 충돌(`already in use`)에는 관리자 릴레이(`run_admin.py`)를 호출하지 않는다. 실제 OS 관리자 작업(Windows 서비스/시스템 방화벽 등)에만 명시적 `--elevate`를 사용한다.

## 4. 사용자에게 요청해야 하는 3가지 경우만 허용

이미 승인된 로컬 개발·검증 범위에서는 중복 질문을 하지 않으며, 아래 3가지 경우에만 사용자에게 요청한다.

1. **`REAUTH_REQUIRED`**: HTTP `401`/`403` 또는 `/login`·`/signin` 리다이렉트 등 실제 인증 만료가 관측된 경우.
2. **`PERMISSION_REQUIRED`**: 미승인 외부 출처(`EXTERNAL_APPROVAL_REQUIRED`) 또는 신규 권한 범위가 필요한 경우.
3. **`USER_CONFIRM_REQUIRED`**: 결제, 비밀번호 변경, CAPTCHA, 파괴적 데이터 삭제, 외부 민감정보 전송 등 필수 보안 확인 절차에 해당하는 경우.

## 5. Codex Desktop ↔ Antigravity Desktop 대체 실행 및 준법 인계

한 클라이언트에서 브라우저 접속이 막히면(확장 미연결, `origin_not_in_allowlist`, `iab_auth_missing`, `profile_locked` 등) 아래 순서로 대체한다.

1. **1차 대체**: 로컬 비관리자 영속 Playwright(`scripts/vibe_browser_session.py` 또는 `scripts/codex_browser_agent.js --url-smoke --user-data-dir var/vibe-browser-profiles/<surface>`).
2. **2차 클라이언트 전환**: `scripts/browser_verify_receipt.py handoff-plan --from-client <codex-desktop|antigravity-desktop> --reason <blocker> --url <url> --task-id <task-id>`로 `orchestra_signal.py` + `orchestra_paste.py --continuation` 인계 브리프를 생성해 사용자가 공식 Desktop 세션에서 직접 연다.
3. **2026-12-01 Antigravity 계정 보호 엄수**: 외부 스크립트·Codex·Devin이 Antigravity를 하위 프로세스로 실행하거나 `~/.gemini` 설정/OAuth 자료를 수정·복사·재사용하거나 열린 창에 자동 입력하지 않는다.

## 6. 회귀 및 E2E 검증 명령

```powershell
python -B -m unittest scripts/test_vibe_browser_session.py scripts/test_browser_verify_receipt.py scripts/test_devin_computer_browser_escalator.py scripts/test_scoped_browser_smoke.py scripts/test_codex_desktop_vibe.py
node --test scripts/test_chat_public_browser_verify.mjs scripts/test_chat_public_browser_verify_interactions.mjs
python -B scripts/test_vibe_browser_e2e_persistence.py
```

상세 규칙: [DEMO1-VIBE-BROWSER-AUTH-AUTOMATION.md](../../../docs/agents-rules/DEMO1-VIBE-BROWSER-AUTH-AUTOMATION.md) · 플레이북: [VIBE-BROWSER-AUTH-PLAYBOOK.md](../../../docs/kb/VIBE-BROWSER-AUTH-PLAYBOOK.md)
