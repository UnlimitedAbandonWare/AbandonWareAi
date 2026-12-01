---
title: Even G2 개발자 등록 스냅샷 2026-11-04 — 계정 등록(폰 앱 전용)·Developer Mode 해금·evenhub-cli 로그인·QR 사이드로드 공식 현행 확인
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
triggers: [developer mode, 개발자 모드, account registration, 계정 등록, evenapp.evenrealities.com, hub.evenrealities.com/login, evenhub login, evenhub self-check, credentials.yaml, QR sideload, Scan QR, evenhub qr, developer section, Dev Preview Link jump, role 0, role 1, role 42, exit 2, G2 개발자 등록]
sources:
  - url: https://hub.evenrealities.com/docs/get-started/quickstart
    note: 공식 Quickstart — 계정 등록(폰 앱) → 웹 hub 로그인 → shipping mode 해제 → 페어링·펌웨어 → Developer Mode → tooling → QR sideload 전체 8단계 (Last updated 2026-06-04, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/get-started/quickstart/sign-in
    note: 공식 Sign in — 계정은 폰 앱에서만 생성, 웹 hub에 sign-up 없음; 같은 자격이 Developer portal/Developer Mode/CLI `evenhub login`에 공통 (Last updated 2026-06-08, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/get-started/quickstart/hardware
    note: 공식 Hardware — "There is no toggle. Signing in to the web hub flips your account to developer"; force-quit 재기동 → Even Hub 탭 우상단 developer 섹션(Scan QR); Dev Preview Link jump known issue=QR 재스캔; 방화벽/AP isolation 진단표 (Last updated 2026-06-04, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/cli/auth
    note: 공식 CLI Accounts — `evenhub login`(대화형 필수, "enables developer access on login"), `self-check` role 0/1/42, credentials.yaml 위치·자동 refresh·exit 2, CI 패턴, `logout` 서버 무효화 (Last updated 2026-10-20, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/test/local-testing
    note: 공식 Local Testing — `evenhub qr --url http://<lan-ip>:5173` → Even Hub 탭 Scan QR → ~1초 실기 렌더+HMR; 미커버(백그라운딩/패키징/권한/reviewer parity)·실패 모드 표 (Last updated 2026-06-04, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/cli
    note: 공식 CLI — Node 20.17+/22.13+/23.5+, `npm i -g @evenrealities/evenhub-cli`, `evenhub`/`eh` 동일 바이너리 (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/reference/changelog
    note: 공식 Changelog — SDK 0.0.16(2026-09-24)·CLI 0.2.0(2026-10-20)·sim 0.9.5(2026-09-01); CLI 0.2.0 = 10개 신규 커맨드+전 커맨드 --json+self-check --json (Last updated 2026-10-20, 본문 확인 2026-11-04, T1)
  - url: https://www.npmjs.com/package/@evenrealities/evenhub-cli
    note: npm — v0.2.0(2026-10-20), "Log in first" 대화형 1회, credentials 경로·자동 refresh·exit 2·logout 동작 일치 (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/reference/glossary
    note: 공식 Glossary — Developer Mode 정의(토글 없음, hub 로그인→앱 재기동→Even Hub 탭 우상단), QR sideload·Private/Beta build 정의 (본문 확인 2026-11-04, T1)
  - url: docs/kb/g2-devmode-registration-checklist-2026-11-03.md
    note: 자매 KB — REG-1..6 가드 체크리스트·check_g2_devmode.ps1 매핑·증상→step 역조회 (2026-11-03, repo)
  - url: docs/kb/evenhub-sdk-devqr.md
    note: 자매 KB — `evenhub qr` 전체 옵션·qr.yaml 캐시·Prototype mode 라벨 뎁스·실패 모드 (2026-11-03, repo)
---

# Even G2 개발자 등록 — 2026-11-04 공식 문서 재확인 스냅샷

범위: Even Realities 공식 문서(hub.evenrealities.com/docs)와 npm 패키지에서
**계정 등록 → Developer Mode 해금 → evenhub-cli 로그인 → QR 사이드로드** 네
구간의 현행 절차. 2026-11-03 자매 KB들과 대조해 **드리프트 없음**을 확인 —
이 문서는 11-04 시점 재검증 스냅샷이다(체크리스트 실행은 자매 KB 참조).

## 1. 계정 등록 — 폰 앱 전용 [2]

- 계정 생성은 **Even Realities 폰 앱 안에서만** 가능 — 웹 hub에는 sign-up
  플로우가 없다 [2].
- 설치 경로: 폰 브라우저에서 `evenapp.evenrealities.com` → 앱 설치 → 앱 안에서
  계정 등록 [1].
- 이 계정 하나가 4개 표면에 공통: **developer portal**(hub.evenrealities.com) ·
  **Developer Mode**(폰 앱) · **CLI `evenhub login`** · 테스터 초대 수신 [2].

## 2. Developer Mode 해금 — 토글 없음 [1][3][9]

> "There is no toggle. Signing in to the web hub flips your account to
> developer; the next restart of the phone app surfaces the developer
> section." [3]

1. `hub.evenrealities.com/login`에 **폰 앱과 동일 계정**으로 로그인 [1][3].
2. 폰 앱을 **force-quit(완전 종료) 후 재기동** — 백그라운드 전환으로는 안 된다
   [3].
3. **Even Hub 탭 우상단에 developer 섹션** 출현 — **Scan QR** 버튼이 여기 있다
   [1][3].
- 제2 해금 경로: `evenhub login`도 "enables developer access on login" — 같은
  계정 플래그를 건드린다 [4].
- Scan QR이 안 보이면 = Developer Mode 미해금 또는 웹 로그인 후 앱 미재기동
  (공식 stuck 표 1순위) [1].
- Known issue(2026-11-04 시점 유효): Dev Preview의 수동 Link jump 실패 —
  우회는 in-app Link 대신 **QR 재스캔** [3].

## 3. evenhub-cli 로그인·자격 [4][6][8]

- 설치: `npm i -g @evenrealities/evenhub-cli` (현재 **0.2.0**, 2026-10-20).
  `evenhub`/`eh` 동일 바이너리. Node **20.17+ / 22.13+ / 23.5+** [6][7][8].
- `evenhub login [--email <addr>]` — **대화형 터미널 필수**(`--json` 포함해
  예외 없음). 계정 존재 확인 후 비밀번호 프롬프트; 알 수 없는 계정/비밀번호
  거부는 **exit 2** [4].
- `evenhub self-check [--json]` — 계정·**role**(0=일반 / 1=developer /
  42=admin)·namespace 출력 [4].
- 자격 위치: 기본 `~/.config/evenhub/`(XDG_CONFIG_HOME 우선), Windows는
  `%APPDATA%\evenhub\`. `credentials.yaml`(access+refresh, owner-only 권한) ·
  `qr.yaml`(마지막 dev URL) · `state.yaml`(업로드 드래프트 캐시) [4].
  **디바이스마다 별도 자격** — PC 옮기면 재로그인 [4].
- 갱신: access token 만료는 자동 refresh; refresh도 만료면 인증 커맨드가
  **exit 2** → 재로그인 [4][8].
- `evenhub logout` — refresh token을 **서버에서 무효화**하고 로컬 자격 삭제
  (서버 실패 시에도 로컬 삭제 시도). CI에서 공유 자격 쓰면 logout이 CI 시크릿의
  refresh까지 죽인다 [4].
- CI 패턴: 워크스테이션에서 `evenhub login` 1회 → `credentials.yaml`을 보호
  파일 시크릿으로 저장 → 잡에서 `XDG_CONFIG_HOME` 지정 디렉터리에 owner-only
  권한으로 복원 [4].
- **자격 값 자체는 절대 읽지 않는다** — 존재 여부·mtime만 확인 (repo 규칙).

## 4. QR 사이드로드 (Local Testing) [5]

```
# Terminal 1 — Vite dev 서버 (0.0.0.0 바인딩)
npm run dev
# Terminal 2 — LAN IP를 가리키는 QR (로그인 불필요)
evenhub qr --url "http://<lan-ip>:5173"
```

- 폰: Even Hub 탭 developer 섹션 → **Scan QR** → 터미널 QR 촬영 → **~1초 뒤
  실기 렌더**, 이후 HMR 라이브(저장 시 재스캔 불필요) [5].
- QR payload는 반드시 **LAN IP** — `localhost`/`127.0.0.1`은 폰에서 도달 불가
  [3][5].
- 덮지 않는 것(공식): 백그라운딩(WebView suspend → 복귀 시 blank → QR 재스캔),
  `.ehpk` 패키징·manifest 검증, 실 permission 프롬프트, reviewer parity
  (locked-phone은 Beta Testing 단계) [5].
- 실패 표(공식) [3][5]: "Couldn't connect"=방화벽 인바운드 → dev 포트 TCP
  허용(Windows: Private 프로파일) · 스캔되나 무응답=AP/client isolation → 폰
  핫스팟/다른 네트워크/Tailscale · 페이지 로드되나 blank=
  `waitForEvenAppBridge()` 누락 · 클릭 무반응=`isEventCapture:1` 누락 · 한 번
  되고 다음 변경에 blank=HMR WebSocket 사망 → QR 재스캔.
- 진단 1순위: **폰 브라우저에서 `http://<lan-ip>:<port>` 직접 오픈** — 안
  열리면 도달성 문제(방화벽/isolation), 앱 문제가 아니다 [3].

## 5. 버전 앵커 (changelog/npm, 2026-11-04 확인) [7][8]

| 패키지 | 버전 | shipped |
|---|---|---|
| `@evenrealities/even_hub_sdk` | 0.0.16 | 2026-09-24 |
| `@evenrealities/evenhub-cli` | 0.2.0 | 2026-10-20 |
| `@evenrealities/evenhub-simulator` | 0.9.5 | 2026-09-01 |

- CLI 0.2.0이 계정 표면을 넓힘: `create/upload/update/ls/promote/delist/
  testers/rm/download/logout` 10개 신규 + **전 커맨드 --json**(stdout 1오브젝트,
  진단은 stderr) + `self-check --json` + 실패 유형별 exit code [7].
- 문서 페이지 Last updated: quickstart 2026-06-04 · hardware 2026-06-04 ·
  local-testing 2026-06-04 · sign-in 2026-06-08 · cli/auth 2026-10-20 ·
  changelog 2026-10-20 — 절차 페이지는 6월판이지만 **현행 라이브 문서이며
  10-20 CLI 개정과 모순 없음** [1][3][5][2][4][7].

## 6. 11-03 자매 KB 대비 드리프트

- **드리프트 없음** — 계정 폰 앱 전용·토글 없는 Developer Mode·우상단 developer
  섹션·role 0/1/42·credentials 경로·exit 2·QR sideload 절차·실패 표 전부
  g2-devmode-registration-checklist-2026-11-03.md·evenhub-sdk-devqr.md와 일치.
- 보강 메모(신규 기술 아님, 문서 원문 확인분): 각 디바이스 별도 자격 · logout의
  서버측 refresh 무효화(CI 주의) · `qr.yaml`/`state.yaml` 캐시 파일 명명 ·
  sign-in 페이지의 표면 표(portal/Developer Mode/Terminal 3행) [4][2].
- **NOT_RUN(실기)**: v2.4.x 앱에서 developer 섹션/Scan QR 실출현·self-check
  실출력·QR→렌즈 attach 자체 — 사용자 육안만 증거. 이 호스트는 evenhub-cli
  미설치·credentials 부재로 실기 attach 전제 미충족(자매 KB §repo 연결과 동일).

## repo 연결 (demo-1)

- 실행 가드: `scripts/g2/check_g2_devmode.ps1` — REG-1..6 매핑은
  `docs/kb/g2-devmode-registration-checklist-2026-11-03.md` 참조.
- QR 옵션 전체표·Prototype mode 라벨 뎁스: `docs/kb/evenhub-sdk-devqr.md`.
- 실기 브링업 SSOT·도달성 3경로: `.agents/skills/demo1-g2-real-device-bringup/SKILL.md`.

웹: W3_TECH · 검색 2회+fetch 4 · 본문확인 7(T1) · 출처 11(T1 9, repo 2) · 모순 없음
