---
title: G2 QR/dev-serve/패키징 단계별 런북 — vite LAN dev → evenhub qr → 폰 스캔 → 사이드로드 → .ehpk 빌드·업로드 → Beta, 실패별 확인 명령 포함
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2
triggers: [qr devserve runbook, vite host 0.0.0.0, evenhub qr, evenhub pack, ehpk, evenhub upload, evenhub create, evenhub promote, testers add, Beta Testing, Private build, QR sideload, CORS, AP isolation, handshake, createStartUpPageContainer, waitForEvenAppBridge, mixed content, Test-NetConnection, New-NetFirewallRule, exit 9, exit 1, exit 2, G2 패키징]
sources:
  - url: https://vite.dev/config/server-options
    note: 공식 Vite Server Options — server.host(기본 localhost, 0.0.0.0/true=LAN), server.port 기본 5173·strictPort, allowedHosts DNS-rebinding 경고, server.ws(clientPort 등 HMR WebSocket 옵션) (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/cli/project
    note: 공식 CLI>Project — evenhub init/qr 전체 옵션·URL 조립 우선순위·qr.yaml 캐시·LAN 탐지 실패 exit 9·비대화형 exit 1 (Last updated 2026-10-20, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/test/local-testing
    note: 공식 Local Testing — dev QR 스캔→~1초 실기 렌더+HMR·미커버 범위·실패표 (Last updated 2026-06-04, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/cli/builds
    note: 공식 CLI>Builds — `evenhub pack app.json dist -o app.ehpk` 옵션표(--sdk-ver/--enforce-manual-version/--check), `upload <ehpk> -m <changelog>`, create=첫 빌드·upload=이후 버전 (검색 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/ship/packaging
    note: 공식 Ship>Packaging — .ehpk=manifest 검증+에셋 번들, entrypoint가 빌드 폴더에 없으면 "Entrypoint file not found" 실패 (검색 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/test/beta-testing
    note: 공식 Beta Testing — Private→Beta promote(태그 클릭) + Active 테스터 두 조건 모두 필요, 유일하게 출시앱과 동일 동작 (검색 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/ship/app-submission
    note: 공식 Submission — 빌드 태그 상태기계 Private/Beta/Public/In Review/Approved/Rejected/Published, promote/delist CLI 매핑 (검색 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/cli
    note: 공식 CLI 인덱스 — build/pack/create 예시, beta 공유 두 트랙(promote --to beta + testers add), ls/testers 확인 명령 (검색 본문 확인 2026-11-04, T1)
  - url: .agents/skills/demo1-g2-real-device-bringup/SKILL.md
    note: repo SSOT — 도달성 3경로(LAN 직결/tailnet HTTPS/public Caddy), G2 포트 18790·r2 런처 127.0.0.1 한계, 방화벽 USER_STEP 초안 L68 (repo)
  - url: data/agent-handoff/devin-q16-handshake-261104q16/REPORT.md
    note: repo 실측 — QR 대상 페이지(index.html+g2-boot.js)에 SDK handshake 0건 → '프로토타입 모드, 불러오는 중' 멈춤 H1 확정; waitForEvenAppBridge는 bridge 부재 시 timeout 없이 영구 pending (2026-11-04, repo)
  - url: data/agent-handoff/devin-q16-cors-261104q16/REPORT.md
    note: repo 실측 — public https 경로 TLS/HSTS/mixed-content 전부 PASS; OPTIONS Origin:null만 403(조건부), 동일 origin fetch는 ACAO 없어도 무관 (2026-11-04, repo)
  - url: data/agent-handoff/devin-q16-vitedev-261104q16/REPORT.md
    note: repo 실측 — `vite preview --host 0.0.0.0 --port 5175 --strictPort` LAN bind 3×HTTP200 셀프체크, 방화벽 초안, qr --url 예시 (2026-11-04, repo)
---

# G2 QR → dev-serve → 패키징·배포 런북 (2026-11-04)

대상: Even Realities G2 앱(= 폰 WebView에서 도는 웹앱, 렌즈는 폰→BLE).
이 문서는 **단계별 실행 순서 + 실패 시 확인 명령**만 담는다. 옵션표·Developer
Mode 해금·CLI 설치/로그인·CORS/컨테이너 한도 같은 상세는 자매 KB 링크로
대체 — 중복 기술 금지:

- `docs/kb/evenhub-sdk-devqr.md` — `evenhub qr` 전체 옵션표·qr.yaml 캐시·Prototype mode 뎁스
- `docs/kb/EVEN-G2-DEVMODE-REG-20261104.md` — 계정 등록→Developer Mode→evenhub login→role
- `docs/kb/g2-evenhub-local-testing-2026-11-04.md` — 화이트리스트≠CORS 면제·컨테이너 한도
- `docs/kb/evenhub-cli-20261104.md` — CLI 0.2.0 설치 실측·전체 하위명령 목록
- `.agents/skills/demo1-g2-real-device-bringup/SKILL.md` — repo 실기 브링업 SSOT

## 단계 0 — 사전 조건 (1회)

1. 폰 앱 계정 등록 → `hub.evenrealities.com/login` 동일 계정 → 앱 force-quit
   재기동 → Even Hub 탭 우상단 developer 섹션(Scan QR). 상세: DEVMODE-REG KB.
2. `npm i -g @evenrealities/evenhub-cli` (0.2.0). 로그인은 **pack/upload/배포
   단계에서만** 필요(`evenhub login` 대화형 → `self-check --json` role≥1).
   `qr`·`init`·`pack`은 로그인 없이 동작한다. [2][4]

## 단계 1 — vite dev 서버를 LAN에 바인딩

폰이 PC 개발 서버를 열어야 하므로 **localhost 바인딩은 불가** — Vite 기본값이
`server.host: 'localhost'`라서 명시적으로 열어야 한다. [1]

```bash
npm run dev -- --host 0.0.0.0 --port 5173 --strictPort
# 또는 vite.config: server: { host: '0.0.0.0', port: 5173, strictPort: true }
```

- `server.port` 기본값은 이미 **5173**; 점유 시 자동 증가하므로 QR URL과의
  불일치를 막으려면 `--strictPort`를 켠다. [1]
- LAN IP 확인: `ipconfig` → 활성 어댑터의 IPv4 (이 호스트 예: 182.228.190.57,
  SKILL.md:49).
- `allowedHosts`는 기본적으로 IP 주소 전부 허용 — 도메인 커스텀 호스트를 쓸
  때만 명시하고 `true` 전체 개방은 DNS rebinding 위험으로 금지. [1]
- HMR이 프록시/Tailscale 뒤에서 끊기면 `server.ws.clientPort`/`host`로
  클라이언트 접속점을 맞춘다(vite 6+; 구 `server.hmr.*` 옵션은 deprecated). [1]
- 방화벽(USER_STEP, 에이전트가 직접 적용하지 않음 — SKILL.md:68):
  `New-NetFirewallRule -DisplayName "G2 vite dev <port>" -Direction Inbound -Protocol TCP -LocalPort <port> -Action Allow -Profile Private`

## 단계 2 — dev QR 생성

```bash
evenhub qr --url "http://<LAN-IP>:5173"
```

- payload는 **폰이 도달 가능한 임의 URL** — LAN IP, tailnet HTTPS, public
  Caddy(`https://abandonwareai.kro.kr/assets/g2-display/index.html`) 모두
  가능. `127.0.0.1`/`localhost` 금지. 옵션표·qr.yaml·exit 9/1은 devqr KB [2].
- repo 권장 포트 18790은 repo 자체 프리뷰용 — r2 런처는 127.0.0.1 바인딩이라
  폰 도달 불가 (SKILL.md:22). vite dev/preview 포트는 위와 별개로 자유 선택.

## 단계 3 — 폰 앱 스캔 → 사이드로드

Even Hub 탭 developer 섹션/Prototype mode → **Scan QR** → 터미널 QR 촬영 →
**~1초 후 실기 렌더**. 이후 파일 저장 시 재스캔 없이 HMR로 다시 그려진다. [3]
백그라운드 전환(잠금·앱 전환)으로 WebView가 죽으면 **QR 재스캔이 정상 복구**. [3]

## 단계 4 — 사이드로드 검증 체크

스캔 후 렌즈에 페이지가 떠야 정상. '프로토타입 모드, 불러오는 중'에서 멈추면
**페이지에 SDK handshake가 없는 것**이 이 체크아웃에서 확정된 원인(H1) —

- 호스트 해제 트리거 = 첫 `createStartUpPageContainer` 호출(필수·1회만) [10].
- `waitForEvenAppBridge()`는 bridge 부재 시 **timeout/reject 없이 영구
  pending** — 페이지가 로드돼도 진행이 멈춘다 [10].
- 확인 명령(빌드 산출물에 SDK 심볼이 있는지):
  `Select-String -Path dist\assets\*.js -Pattern 'EvenAppBridge|createStartUpPageContainer'` → 0건이면 handshake 누락.
- 실측: 배포된 `main/resources/static/assets/g2-display/index.html`+
  `g2-boot.js`는 SDK 참조 0건의 데스크톱 프리뷰라 QR 호스트가 멈췄다 [10][11].

## 단계 5 — 빌드 → .ehpk 패키징 → 업로드 → Beta 배포

```bash
npm run build                                     # → dist/
evenhub pack app.json dist -o myapp.ehpk          # .ehpk = manifest 검증+에셋 번들
evenhub create myapp.ehpk --name "My App"         # 신규 앱=첫 빌드(로그인 필요)
evenhub upload myapp.ehpk -m "변경 내용"            # 기존 앱=새 버전(changelog 필수 ≤500자)
evenhub promote 1.0.0 --to beta                   # Private→Beta
evenhub testers add tester@example.com            # 테스터 초대 → 상대가 메일 수락 → Active
evenhub ls com.example.myapp ; evenhub testers    # CHANNEL=beta + status=Active 확인
```

- `version`은 `app.json`에서 올린 뒤 다시 build→pack→upload [4][8].
- pack 전제: `app.json`의 `entrypoint` 파일이 빌드 폴더에 실재해야 함 — 없으면
  `Entrypoint file not found: dist/index.html`로 실패 [5].
- `--sdk-ver`로 빌드한 SDK의 `minAppVersion`을 .ehpk 바닥값으로 각인;
  `--enforce-manual-version`은 로컬 테스트 전용(제출 불가) [4][5].
- **Beta = 유일하게 출시 앱과 동일한 동작**(수명주기·잠금화면·종료 대화·글래스
  메뉴 등재) — QR 사이드로드로는 검증 불가인 reviewer parity를 커버 [6].
- 태그 상태기계: Private(본인 dev 섹션 설치) → Beta(Active 테스터) → Public
  (제출→In Review→Approved→Published). promote/delist는 CLI·포털 양쪽,
  제출/게시는 포털 전용 [7].
- 폰 설치 위치: Private = 앱 Me→Apps→Private builds / Beta = Me→Beta tester [6][8].

## 실패 → 확인 명령 매트릭스

| 증상 | 확인 명령 | 원인·처치 |
|---|---|---|
| 스캔 후 "Couldn't connect" | 폰 브라우저에서 `http://<LAN-IP>:<port>` 직접 오픈; 다른 PC에서 `Test-NetConnection <ip> -Port <port>` | 인바운드 방화벽 → USER_STEP 규칙(단계 1) [3] |
| 스캔은 되나 무응답 | 폰 브라우저 오픈 실패 + 같은 AP인데도 불통 | AP/client isolation → 폰 핫스팟·다른 네트워크·Tailscale [3] |
| '불러오는 중' 멈춤 | `Select-String 'EvenAppBridge|createStartUpPageContainer'` on 번들 → 0건 | SDK handshake 누락(본 checkout 확정 H1) → bridge await + createStartUpPageContainer 추가 [10] |
| 페이지 로드 후 백지 | 번들에 `waitForEvenAppBridge` 호출 있는지 확인 | bridge await 누락 [3] |
| 클릭 무반응 | container JSON에 `isEventCapture:1` 정확히 1개? | 이벤트 캡처 지정 누락 [3] |
| 한 번 되고 저장 후 백지 | 폰 잠금/앱 전환 여부 | HMR WebSocket 사망(정상) → QR 재스캔 [3] |
| localhost는 되는데 WebView fetch만 실패 | `Invoke-WebRequest -Uri <api> -Method OPTIONS -Headers @{Origin='https://<page-origin>'}` → `Access-Control-Allow-Origin` 부재 | `app.json network` 화이트리스트는 권한 체크일 뿐 — 원격 API의 CORS 헤더도 필요(둘 다) [11] |
| https 페이지가 http API 호출 실패 | 페이지 JS에서 `http://`·`ws://` 리터럴 grep | mixed content → 엔드포인트를 same-origin 상대경로로 (repo 실측: 상대경로+http 참조 0건 = PASS 패턴) [11] |
| `evenhub qr` exit 9 | — | LAN 주소 자동탐지 실패 → `--url`/`--ip` 명시 [2] |
| `evenhub qr` exit 1 (비대화형) | — | port/path 미지정 → `--url` 또는 `--port`+`--path` 둘 다 [2] |
| 인증 명령 exit 2 | `evenhub self-check --json` | 자격 만료/거부 → `evenhub login` 재실행 [4] |
| `evenhub pack` 실패: Entrypoint not found | `Test-Path dist\<entrypoint>` | app.json entrypoint ≠ 빌드 산출물 [5] |
| Beta 설치 버튼 안 뜸 | `evenhub ls <pkg>`(CHANNEL=beta) + `evenhub testers`(Active) | build beta 승격 AND 테스터 Active 두 조건 [6][8] |

## repo 연결 (demo-1)

- 도달성 3경로 비교(LAN 직결·tailnet serve :8443·public Caddy — 방화벽 추가
  0건으로 최단): SKILL.md §도달성 L49-55.
- G2 네임스페이스는 `assets/g2-display/`(구 `display/g2` 폐기, SKILL.md:102).
- 현재 QR 대상 페이지의 handshake 부재 상태와 수정 후보:
  `data/agent-handoff/devin-q16-handshake-261104q16/`(HANDSHAKE.md+probe
  설계), `devin-q16-vitedev-261104q16/`(dist 빌드+LAN 프리뷰 셀프체크).

## 검증 상태

- T1 본문 확인: vite server-options·cli/project — 2026-11-04 페치.
- T1 검색 본문 확인: cli/builds·ship/packaging·test/beta-testing·
  ship/app-submission·cli 인덱스 — 2026-11-04 검색 결과 본문 인용.
- repo 사실: 위 file:line/handoff 경로 그대로 (SKILL.md:22,49-55,68,102;
  q16 REPORT.md 각 인용행).
- **NOT_RUN(실기)**: 폰 스캔→렌즈 렌더 자체·`.ehpk` pack/upload/promote 실행·
  Even WebView의 cleartext-http 수용 여부(문서상 폴백 = HTTPS 경로).
- 확인 필요: `vite preview --host`의 HMR 부재(preview는 HMR 없음 — dev 서버
  전용이므로 QR 루프에는 `vite dev` 사용 권장).

## Codex/DOT가 결정할 것

- QR 대상으로 LAN dev 서버 vs public Caddy(`assets/g2-display/`) 어느 쪽을
  기본 경로로 둘지 — dot apply 상태에 의존.
- handshake 수정(proposal.patch 계열)을 어느 seam에 적용할지는 DOT 판정.

웹: W3_TECH · fetch 2 + 검색 1 · 본문확인 8(T1) · 출처 12(T1 8, repo 4) · 모순 없음
