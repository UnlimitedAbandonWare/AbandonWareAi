---
title: G2 개발자 모드·개발자 계정 등록 체크리스트 — SDK attach 전 필수 1회 (실패 시 시뮬레이터만)
verified_at: 2026-11-03
review_by: 2027-02-01
importance: high
triggers: [developer mode, 개발자 모드, developer account, 개발자 계정, evenhub login, evenhub self-check, hub.evenrealities.com/login, Scan QR 안 보임, developer section, simulator only, 시뮬레이터만, role 0, role 1, credentials.yaml, G2 개발자 등록, QR 사이드로드 안 됨]
sources:
  - url: https://hub.evenrealities.com/docs/get-started/quickstart
    note: 공식 Quickstart — "Developer Mode is what unlocks QR sideload and local testing"; 계정 등록→hub 로그인→앱 재기동 순서 (본문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/get-started/quickstart/hardware
    note: 공식 Hardware — "There is no toggle. Signing in to the web hub flips your account to developer"; Scan QR 위치(Even Hub 탭 우상단 developer 섹션), 방화벽/AP isolation 진단 (Last updated 2026-06-04, 본문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/get-started/quickstart/sign-in
    note: 공식 Sign in — 계정은 폰 앱에서만 생성, 웹 hub에 sign-up 없음; 같은 자격으로 CLI 로그인 (본문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/cli/auth
    note: 공식 CLI Accounts — evenhub login이 "enables developer access on login"; self-check role 0=user/1=developer/42=admin; credentials.yaml 경로; exit 2=자격 부재·만료 (Last updated 2026-10-20, 본문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/cli
    note: 공식 CLI — Node 요구 20.17+/22.13+/23.5+, `evenhub`/`eh` 동일 바이너리 (본문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/test/local-testing
    note: 공식 Local Testing — QR 사이드로드 일일 루프·HMR·미커버 항목(권한/패키징/백그라운드) (본문 확인 2026-11-03, T1)
  - url: https://www.npmjs.com/package/@evenrealities/evenhub-cli
    note: npm — v0.2.0(2026-10-20), "Log in first" 절, credentials 경로·토큰 갱신·exit 2 (본문 확인 2026-11-03, T1)
  - url: https://github.com/chanakyav/hermes-glass/blob/main/docs/development.md
    note: 커뮤니티 개발 문서 — 동일 해금 절차 + "Scan QR 안 보일 때" 점검 표(계정 불일치·앱 재기동·버전) (요약 기준, 접근 2026-11-03, T3)
  - url: https://github.com/gpsnmeajp/g2_helloworld
    note: 커뮤니티 샘플 — Prototype mode 메뉴 경로(Even Hub 탭 → 우상단 아이콘 → My plugin → 이름 탭) (요약 기준, 접근 2026-11-03, T3)
  - url: docs/kb/evenhub-sdk-devqr.md
    note: 자매 KB — `evenhub qr` 옵션·Prototype mode 라벨·실패 모드 표 (2026-11-03)
  - url: .agents/skills/demo1-g2-real-device-bringup/SKILL.md
    note: 이 체크아웃 실기 브링업 SSOT — 도달성 3경로·방화벽 USER_STEP·QR payload 규칙 (2026-11-03)
---

# G2 개발자 모드·개발자 계정 등록 체크리스트

**핵심 주장(공식 확인)**: Even Hub SDK가 **실물 G2에 attach**되려면 (a) Even Realities 계정이 developer로 전환되어 있고 (b) 폰 앱의 Even Hub 탭에 developer 섹션(=Scan QR)이 보여야 한다. 이 등록은 **설치/연결당 정확히 1회만** 필요하다 — 계정 플래그는 서버 측에서 유지되고 앱 재기동 후 UI에 반영된다. 이 게이트를 통과하지 못하면 Scan QR 진입 자체가 없어 **시뮬레이터(`@evenrealities/evenhub-simulator`)에서만 렌더**되고 실기 출력은 불가하다 [1][2][4].

- 계정 생성은 **폰 앱에서만** 가능 — 웹 hub에는 sign-up이 없다 [3].
- developer 전환 트리거 2개가 같은 계정 플래그를 건드린다: ① 웹 `hub.evenrealities.com/login` 로그인 [2], ② `evenhub login` CLI 로그인("enables developer access on login") [4].
- PC 측(CLI) 로그인과 폰 측(앱 developer 섹션) 표시는 **같은 계정**일 때만 연결된다 — 다른 이메일이면 폰 쪽이 절대 안 열린다 [2][8].

## 체크리스트 (REG-1..REG-6 — guard 스크립트와 1:1 매핑)

실행: `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\g2\check_g2_devmode.ps1 [-DevPort <n>] [-QrUrl <url>] [-Json]` — 각 FAIL 라인이 아래 step을 지목한다. 스크립트는 읽기 전용이며 자격 값을 읽거나 출력하지 않는다.

| Step | 확인 내용 | 명령/경로 | PASS 기준 | FAIL 시 증상 |
|------|-----------|-----------|-----------|--------------|
| **REG-1** | Node.js 런타임 floor | `node --version` | 20.17+ / 22.13+ / 23.5+ (24+ 허용) [5] | `node` 명령 없음, CLI 설치/실행 실패 |
| **REG-2** | evenhub-cli 설치 | `evenhub --version` (`eh` 동일) | PATH에서 해석 + 버전 출력; 최신 0.2.0 [5][7] | `evenhub`/`eh` 명령 없음 |
| **REG-3** | CLI 로그인 1회 | `evenhub login` (대화형, `--email`로 프롬프트 생략 가능) | `%APPDATA%\evenhub\credentials.yaml` 생성(Unix는 `~/.config/evenhub/`, `XDG_CONFIG_HOME` 우선); 인증 명령들이 exit 2 없이 동작 [4][7] | self-check 등이 exit 2 — access+refresh 토큰 둘 다 만료 시 재로그인 필수 |
| **REG-4** | 계정 developer 플래그 + 폰 앱 표시 | `evenhub self-check --json` → `role` | `role` ∈ {1(developer), 42(admin)}; 폰 앱: hub 웹 로그인(동일 계정) → **force-quit 후 재기동** → Even Hub 탭 우상단 developer 섹션 + **Scan QR** 출현 [2][4] | role=0 → developer 미등록; 앱에 Scan QR 버튼이 없음 → **실기 attach 불가, 시뮬레이터만** |
| **REG-5** | 디바이스 연결 전제 | 폰 브라우저에서 dev URL 직접 오픈 + `Get-NetTCPConnection -State Listen -LocalPort <n>` + 인바운드 규칙 | dev 서버가 0.0.0.0/LAN IP에 listen; 인바운드 Allow 규칙이 dev 포트 커버(USER_STEP); QR payload 비루프백; 폰↔PC 도달 경로 1개(LAN/tailnet/public) [2][6][10] | QR은 스캔되는데 앱이 로드 안 됨 — 방화벽/AP isolation이 표준 원인 |
| **REG-6** | attach 검증 | 실기 육안 확인 | 렌즈에 실제 렌더가 보임(목격자=사용자) | 시뮬레이터 렌더는 attach 증거가 아님 — 실기 확인 전까지 NOT_RUN |

## 증상 → step 역조회

| 증상 | 원인 step |
|------|-----------|
| 앱에 Scan QR 메뉴/ developer 섹션이 없다 | REG-4 — hub 로그인 동일 계정 여부 → 앱 force-quit 재기동 → Even Hub 탭 우상단 순으로 재확인 [2][8] |
| `evenhub self-check`가 exit 2 | REG-3 — 토큰 만료/부재 → `evenhub login` 재실행 [4] |
| `self-check` role=0 | REG-4 — 계정이 아직 developer 아님 → hub.evenrealities.com/login 1회 [4] |
| QR 스캔 후 무한 로딩/"Couldn't connect" | REG-5 — 인바운드 규칙·AP isolation·cleartext HTTP·루프백 URL [2][6][10] |
| 시뮬레이터엔 그려지는데 실기 무출력 | REG-4 또는 REG-5 미통과 — 시뮬은 REG-3/4 게이트를 요구하지 않는다 |
| `node`/`npm` 명령 없음 | REG-1 — Node 설치 + PATH 재기동 [5] |

## 시·주의점

- `evenhub login`은 **대화형 터미널 필수**(`--json` 포함) — 에이전트가 대신 칠 수 없다. CI는 워크스테이션에서 1회 로그인 → `credentials.yaml`을 보호 시크릿으로 복사 [4][7].
- `credentials.yaml`에는 access+refresh 토큰이 들어 있다 — **존재 여부만 확인하고 내용은 절대 읽지 않는다** (guard 스크립트와 동일 규칙).
- developer 모드는 **폰 인스톨 단위** — 다른 폰/재설치면 앱 측 표시 단계(재기동)를 다시 해야 한다 [2].
- 스크립트의 `-DevPort` 인바운드 규칙 적용은 **USER_STEP**(관리자 PowerShell); 에이전트는 검증만 한다 [10].
- `127.0.0.1`/`localhost` QR payload는 폰에서 절대 도달 불가 — `-QrUrl`이 이를 FAIL 처리 [10].
- Dev Preview에서 수동 Link jump 실패는 공지된 known issue — 우회 = QR 재스캔 [2].

## repo 연결 (demo-1)

- guard: `scripts/g2/check_g2_devmode.ps1` — 이 문서의 REG-n step을 FAIL 라인에 직접 출력. 테스트: `node data/agent-handoff/devin-g2p-devmode-261103g2p/test_check_g2_devmode.mjs` (스텁 CLI·XDG로 11케이스).
- 현재 이 호스트 상태(2026-11-03 실측): node v24.13.0 PASS, **evenhub-cli 미설치 → REG-2 FAIL**, credentials.yaml 부재 → REG-3 FAIL — 즉 실기 attach 전제 미충족, 시뮬레이터 경로만 유효.
- 실기 브링업·도달성 3경로·방화벽 USER_STEP 초안: `.agents/skills/demo1-g2-real-device-bringup/SKILL.md` [11]; `evenhub qr`·Prototype mode 라벨: `docs/kb/evenhub-sdk-devqr.md` [10].

## 검증 상태

- 본문 확인(T1): hub.evenrealities.com docs/quickstart, /hardware, /sign-in, /cli/auth(Last updated 2026-10-20), /cli, /test/local-testing + npm @evenrealities/evenhub-cli — 전부 2026-11-03 웹 페치.
- 요약 기준: hermes-glass development.md, g2_helloworld README (T3).
- **NOT_RUN(실기)**: v2.4.x 앱에서 developer 섹션/Scan QR 실출현, self-check 실 출력, QR→렌즈 attach 자체 — 실기 확인은 사용자 육안 뿐.
- 모순 없음 — 공식 문서들이 같은 절차를 가리킴; 커뮤니티 표와도 일치.

웹: W3_TECH · 검색 3회 · 본문확인 7(T1) · 출처 11(T1 7, T3 2, repo 2) · 모순 없음
