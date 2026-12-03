<!-- BEGIN DEMO1-VIBE-BROWSER-AUTH-AUTOMATION -->
# DEMO1-VIBE-BROWSER-AUTH-AUTOMATION (T1, 2026-12-02)

바이브 코딩 환경에서 반복 로그인, 중복 브라우저 접속 승인, 불필요한 관리자 승격, 브라우저 검증 누락을 제거하고, 보안 경계와 Antigravity 계정 보호를 유지하기 위한 공통 규칙이다.

## 1. 인증 세션 재사용 및 프로필 격리
- 에이전트는 유효한 기존 브라우저 인증 상태를 우선 재사용한다: (1) Codex Chrome 확장(`chrome` 백엔드) 또는 루프백 CDP, (2) `scripts/vibe_browser_session.py`로 잠금 관리되는 표면별 영속 프로필(`var/vibe-browser-profiles/<surface>`), (3) 병렬 읽기 전용 `--storage-state`.
- 동일 프로필을 두 에이전트가 동시에 수정하지 않는다. 살아 있는 PID의 락이 있으면 `PROFILE_LOCKED`로 차단하고, 같은 호스트의 종료된 PID 락만 안전 회수한다.
- 비밀번호, 쿠키 값, Bearer/OAuth 토큰은 평문으로 출력·저장·인계하지 않는다. `storageState`는 존재 여부·mtime·SHA-256 메타데이터만 기록한다.

## 2. 로컬 개발 홈페이지·대시보드 자동 접속 및 영수증 필수화
- `http://127.0.0.1:<port>`, `http://localhost:<port>`, `http://[::1]:<port>`(자격증명 없는 루프백 개발 주소)과 공식 승인 표면(`https://abandonwareai.kro.kr`)은 `LOOPBACK_DEV_AUTO` / `APPROVED_PUBLIC_SURFACE`로 분류하며 반복 접속 승인을 묻지 않는다.
- 홈페이지·대시보드·웹 UI 제작·수정 작업은 실제 브라우저 접속, 화면/콘솔 오류 확인, 기능 검증을 수행하고 `scripts/browser_verify_receipt.py record/validate` 영수증(`PASS`)을 남기기 전까지 완료 처리하지 않는다. HTTP GET 단일 확인만으로 브라우저 PASS를 선언하지 않는다.

## 3. 일반 권한(비관리자) 기본 실행
- 브라우저 자동화, 로컬 서버 점검, 포트 소유권 확인, 테스트 실행은 일반 사용자 권한으로 수행한다.
- `scripts/devin_computer_browser_escalator.py`의 관리자 릴레이(`run_admin.py`)는 기본 비활성(`--elevate=False`)이며, 일반 포트 충돌이나 앱 접근 오류에서는 호출하지 않는다. 확인된 OS 관리자 작업에만 명시적 opt-in으로 사용한다.
- `demo.auth.proto-open` 환경의 로컬 검증은 기존 `docs/agents-rules/DEMO1-AGENT-ADMIN-AUTO.md` (`agent_admin_access_gate.py`)를 그대로 따른다.

## 4. 사용자 요청 허용 경계 (중복 승인 제거 + 필수 보안 유지)
- 다음 3가지 경우에만 사용자에게 확인 또는 조치를 요청한다:
  1. 실제 인증 만료(`REAUTH_REQUIRED`: 401/403 또는 로그인 페이지 리다이렉트, 재전송 0회)
  2. 미승인 외부 출처 또는 신규 권한 요청(`PERMISSION_REQUIRED`)
  3. 필수 보안 절차(`USER_CONFIRM_REQUIRED`: 결제, 비밀번호 변경, CAPTCHA, 파괴적 삭제, 외부 민감정보 전송)
- 그 외 이미 승인된 범위의 브라우저 탐색·화면 확인·기능 테스트는 `DEMO1-NO-QUESTION-AUTO.md`에 따라 묻지 않고 자동 진행한다.

## 5. Codex Desktop ↔ Antigravity Desktop 대체 실행 경계
- 한 클라이언트에서 브라우저 접속이 불가하면 1차로 로컬 영속 Playwright(`vibe_browser_session.py` / `codex_browser_agent.js --url-smoke`)로 대체하고, 2차로 `scripts/browser_verify_receipt.py handoff-plan`을 통해 `orchestra_signal.py` + `orchestra_paste.py --continuation` 수동 인계 브리프를 생성한다.
- **2026-12-01 Antigravity 계정 보호 엄수**: 외부 도구나 에이전트가 Antigravity를 하위 실행기로 시작하거나 `~/.gemini` 파일/OAuth 자료를 읽기·수정·복사하거나 열린 창에 자동 입력하지 않는다.

관련 스킬: `.agents/skills/demo1-vibe-browser-auth/SKILL.md` · 플레이북: `docs/kb/VIBE-BROWSER-AUTH-PLAYBOOK.md`
<!-- END DEMO1-VIBE-BROWSER-AUTH-AUTOMATION -->
