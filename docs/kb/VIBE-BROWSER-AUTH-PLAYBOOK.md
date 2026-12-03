# 바이브 코딩 브라우저 접속·인증 자동화 플레이북 (2026-12-02)

이 문서는 demo-1 환경에서 반복 로그인·접속 승인·관리자 권한 프롬프트·브라우저 검증 누락을 일으킨 실측 원인과, Codex Desktop 및 Antigravity Desktop 양쪽에서의 실전 해결 절차를 정리한다.

## 1. 실측 진단 요약

| 증상 | 확인된 근본 원인 | 적용된 해결 |
|---|---|---|
| 로그인한 사이트에서 새 세션마다 재로그인 요구 | Windows 기본 브라우저는 `Edge`인데 Codex 브라우저 확장(`hehggadaopoacecdllhhajmbjkdcmajg`)은 **Chrome(`Default` 프로필)** 에만 설치·활성화됨. Codex 링크 기본값이 `in-app-browser`이고, 기존 Playwright 스크립트들이 매번 새 incognito `msedge` 컨텍스트를 열었음. | `scripts/vibe_browser_session.py` 영속 프로필(`var/vibe-browser-profiles/<surface>`) + 락 도입, `chat_public_browser_verify.mjs`와 `codex_browser_agent.js`에 `--user-data-dir`/`--storage-state`/`--cdp-url`/`--browser-channel chrome` 지원 추가. |
| 새 로컬 대시보드/홈페이지 개발 시 접속 승인 반복 또는 차단 | `devin_computer_browser_escalator.py`가 `/chat` 2개 URL만 허용. Antigravity `browserAllowlist.txt`에는 `localhost`만 있고 `127.0.0.1`·`abandonwareai.kro.kr`가 누락됨. | 로컬 루프백 개발 포트(`127.0.0.1:<port>`, `localhost:<port>`, `[::1]:<port>`)를 `LOOPBACK_DEV_AUTO`로 자동 허용(`scoped_browser_smoke.py --dev-url`, `codex_browser_agent.js --url-smoke`). Antigravity 설정은 사용자 공식 UI에서 추가(아래 §3 참고). |
| 브라우저 검증 누락 후 완료 처리 | `scoped_browser_smoke.py --probe`의 HTTP 200만으로 PASS 처리되거나 브라우저 실행기가 빠져 검증 없이 종료됨. | `scripts/browser_verify_receipt.py` (`record`/`validate`)와 공통 스킬 `demo1-vibe-browser-auth`로 실제 브라우저 접속·DOM·오류 0건 영수증을 필수화. |
| 일반 개발·테스트 중 관리자 권한 요구 및 Windows 샌드박스 잠금 | `devin_computer_browser_escalator.py`가 포트 충돌에도 기본 `--elevate=True`로 `run_admin.py` 호출. `~/.codex/config.toml`의 `[windows] sandbox = "elevated"`는 합성 Windows 계정을 사용해 병렬 `codex exec` 시 `CreateProcessWithLogonW failed: 1909` (계정 잠금) 발생 가능. | 에스컬레이터에서 포트 충돌 승격 제거 및 `--elevate` 기본값 `False` 전환. Codex Windows 샌드박스는 공식 `mxc` 비관리자 샌드박스 전환 권장(아래 §3 참고). |
| Codex Desktop ↔ Antigravity Desktop 전환 실패 | 한 클라이언트에서 막혔을 때 표준 대체 절차와 검증 영수증 인계가 없었음. | 1차 영속 Playwright 대체, 2차 `browser_verify_receipt.py handoff-plan` → `orchestra_signal.py` + `orchestra_paste.py --continuation` 준법 인계 표준화. |

## 2. 일상 바이브 코딩 빠른 실행

```powershell
# 1) 개발 중인 로컬 홈페이지/대시보드 상태·런타임 진단
python -B scripts/vibe_browser_session.py status --url http://127.0.0.1:3000/dashboard --profile my-dash --json

# 2) 영속 프로필로 접속·세션 유효성 확인 (브라우저 재시작 후에도 세션 유지)
python -B scripts/vibe_browser_session.py verify-session --url http://127.0.0.1:3000/dashboard --profile my-dash --expect-text "Dashboard" --json

# 3) 로컬 URL 스모크 (LLM 호출 0회, 비관리자)
node scripts/codex_browser_agent.js --url-smoke http://127.0.0.1:3000/dashboard --user-data-dir var/vibe-browser-profiles/my-dash --browser-channel chrome

# 4) 검증 영수증 기록 및 검증
python -B scripts/browser_verify_receipt.py record --run-id dash-01 --url http://127.0.0.1:3000/dashboard --client playwright-persistent --auth-mode REUSE_VALID --check dom-visible --http-status 200 --console-errors 0 --page-errors 0
python -B scripts/browser_verify_receipt.py validate --run-id dash-01 --url http://127.0.0.1:3000/dashboard
```

## 3. 사용자 공식 설정 권장 사항 (에이전트가 자동 변조하지 않는 호스트 설정)

보안 경계 및 2026-12-01 Antigravity 계정 보호 원칙에 따라 에이전트는 `~/.gemini`와 `~/.codex` 호스트 보안 설정을 자동 수정하지 않는다. 사용자가 직접 1회 설정하면 체감 마찰이 더 크게 줄어든다.

1. **Antigravity Desktop 브라우저 허용 목록** (Antigravity 설정 UI → Browser Allowlist):
   - 현재 `localhost`만 등록되어 있어 `http://127.0.0.1:18180`·`https://abandonwareai.kro.kr` 접속 시 승인을 반복 요청한다.
   - 개발 편의를 원하면 공식 설정 화면에서 `127.0.0.1`과 `abandonwareai.kro.kr`을 추가한다.
2. **Codex Desktop 링크·브라우저 백엔드** (Codex Desktop 설정):
   - 로그인 세션이 유지된 Chrome 확장이 이미 `Default` 프로필에 활성화되어 있으므로, 인증이 필요한 사이트는 `in-app-browser` 대신 **Chrome 확장 백엔드** 사용을 우선한다.
3. **Codex Windows 샌드박스 (`elevated` → `mxc`)** (OpenAI 공식 Windows 샌드박스 문서 기준):
   - 현재 `[windows] sandbox = "elevated"`는 합성 계정에 `CreateProcessWithLogonW`를 호출해 병렬 실행 시 Windows 오류 `1909`(계정 잠금)를 유발할 수 있다.
   - 지원되는 Windows 빌드에서는 관리자 권한 없이 프로세스를 격리하는 공식 `mxc` 샌드박스로 전환하면 관리자 설정 요구와 `1909` 잠금을 함께 줄일 수 있다.
4. **Chrome 원격 디버깅(`--autoConnect` / `chrome://inspect/#remote-debugging`)**:
   - Chrome M144+에서 사용자가 직접 `chrome://inspect/#remote-debugging`을 켜고 최초 1회 허용하면, 기존 로그인 프로필의 탭을 `chrome-devtools-mcp --autoConnect` 또는 루프백 `--cdp-url http://127.0.0.1:9222`로 안전하게 재사용할 수 있다(외부 네트워크 노출 절대 금지).

## 4. 트러블슈팅 상태 코드

- `REUSE_VALID`: 유효 인증 세션 재사용 성공. 추가 로그인 없이 계속 진행.
- `REAUTH_REQUIRED`: 401/403 또는 로그인 페이지 리다이렉트 감지. 우회/재전송 없이 사용자에게 공식 로그인 요청.
- `PROFILE_LOCKED`: 다른 활성 에이전트가 동일 영속 프로필을 사용 중. 덮어쓰지 말고 별도 surface 이름을 쓰거나 대기.
- `PERMISSION_REQUIRED`: 미승인 외부 출처 또는 새 권한 범위. 사용자 승인 후 진행.
- `USER_CONFIRM_REQUIRED`: 결제·비밀번호 변경·CAPTCHA·파괴적 삭제·외부 민감전송. 반드시 사용자 직접 확인/수행.
- `BROWSER_VERIFY_MISSING`: 웹/UI 변경에 대한 브라우저 검증 영수증 부재. 검증 후 완료 처리.
