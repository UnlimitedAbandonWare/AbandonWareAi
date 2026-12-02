---
title: Even Prototype-mode WebView origin 규칙 — http:// LAN 페이지 허용, app.json whitelist는 outbound fetch 전용(페이지 origin 아님), HTTPS는 프로덕션 fetch용, 호스트 로딩 오버레이 타임아웃 없음
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2
triggers: [prototype mode webview, 프로토타입 모드 WebView, cleartext http, http LAN, flutter_inappwebview, WKWebView, network whitelist, app.json whitelist 페이지, https required, loading timeout, 불러오는 중 멈춤, g2-hub qr url, LAN 5175, CORS same-origin, q17 webview]
sources:
  - url: https://hub.evenrealities.com/docs/test/local-testing
    note: 공식 Local Testing — `evenhub qr --url "http://<lan-ip>:5173"`가 정규 dev 플로우(Prototype/dev 섹션 스캔→~1초 렌더); "Packaging path ... all skipped", "Real permissions. Some permission prompts are skipped during dev"; 실패표에 timeout 행 없음 (Last updated 2026-06-04, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/build/networking
    note: 공식 Networking — 두 게이트(①app.json network whitelist=Even 측 권한 체크, WebView 밖으로 나가기 전 차단 ②브라우저 CORS); 항목=origin 전체 기술(bare host/와일드카드 불가); "HTTPS in production. Plain http:// is only useful for local dev against a LAN dev server"; WebView=Android Chromium/iOS WKWebView (Last updated 2026-06-11, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/get-started/quickstart/hardware
    note: 공식 Hardware — "QR sideloading points the phone at a dev server on your laptop (http://192.168.1.100:5173 or similar)"; 스캔 후 안 뜨면 방화벽/AP isolation이 단일 최다 원인 (검색 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/build/page-lifecycle
    note: 공식 Page Lifecycle — createStartUpPageContainer "Called exactly once at startup"; 메서드표·result code·best practice에 호스트 로딩 타임아웃 언급 없음 (Last updated 2026-08-25, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/reference/glossary
    note: 공식 Glossary — "Even Realities App = The Flutter phone app that hosts your plugin's WebView and relays SDK calls to the glasses over Bluetooth"; "Bridge = JavaScript-to-native interface EvenAppBridge injected into the WebView" (검색 본문 확인 2026-11-04, T1)
  - url: https://github.com/even-realities/everything-evenhub/issues/16
    note: 공식 이슈 트래커 #16(open, 2026-07-09 생성·2026-08-25 갱신) — iOS WKWebView content process가 백그라운드 jetsam으로 죽으면 플러그인 영구 백지, 호스트 reload 없음 → 호스트가 WebView 상태를 자기복구하지 않는다는 실증 (검색 본문 확인 2026-11-04, T1-ish 공식 트래커)
  - url: candidate-artifacts/g2-app-261103g2h/node_modules/@evenrealities/even_hub_sdk/dist/index.d.ts
    note: vendored SDK 0.0.10 — `waitForEvenAppBridge(): Promise<EvenAppBridge>`(L1290, timeout 파라미터 없음); postMessage가 `flutter_inappwebview`의 callHandler + `evenAppMessage` JavaScriptHandler로 호스트와 통신(L1062-1064) → SDK는 전송 무관, URL/스킴 정책 전부 호스트 소유 (본문 확인 2026-11-04, repo)
  - url: data/agent-handoff/devin-q16-handshake-261104q16/REPORT.md
    note: repo 실측 — bridge 부재 시 waitForEvenAppBridge가 timeout/reject 없이 영구 pending; QR 대상 페이지 SDK handshake 0건 → '프로토타입 모드, 불러오는 중' 영구 멈춤 H1 확정 (2026-11-04, repo)
  - url: docs/kb/2026-11-04-g2-appjson-manifest-versions.md
    note: repo KB — whitelist 항목 문법(origin 전체·포트 포함)·permissions 객체 배열·QR 사이드로드는 manifest 검증 미적용 (2026-11-04, repo)
---

# Even Prototype-mode WebView origin 규칙 (2026-11-04)

범위: **QR 사이드로드(Prototype/Dev Preview)로 여는 페이지의 origin·스킴 규칙**과
호스트 로딩 오버레이 수명. 패키징(.ehpk) 후 규칙과 구분해 기술 — `docs/kb/
2026-11-04-g2-appjson-manifest-versions.md`가 manifest 스키마 소유.

## 호스트 구조 (판정 전제)

- Even Realities App = **Flutter 폰 앱** — 플러그인 WebView를 호스팅하고 SDK 호출을
  BLE로 안경에 중계 [5]. vendored SDK의 bridge 채널은 **`flutter_inappwebview`의
  callHandler + `evenAppMessage` JavaScriptHandler** (d.ts:1062-1064) [7].
- WebView 엔진: Android = Chromium WebView, iOS = WKWebView [2].
- **URL/스킴/네트워크 정책은 전부 호스트(앱) 소유** — vendored SDK dist에
  http/origin/whitelist 로직 0건(grep 확인, repo) [7].

## Q1. http:// LAN URL을 Prototype WebView가 받는가 — **예(공식 정규 경로)**

- 공식 dev 루프 자체가 `evenhub qr --url "http://<lan-ip>:5173"` — local-testing·
  hardware·first-app·cli/project 문서 전부 http:// 예시, 스킴 플래그도 `--http`
  기본값이 `http` [1][3].
- Networking 문서 명문: **"HTTPS in production. Plain `http://` is only useful for
  local dev against a LAN dev server"** — cleartext는 dev 용도로 명시 허용 [2].
- 함의: 호스트의 dev WebView는 cleartext http를 차단하지 않는다(Android
  `usesCleartextTraffic`/iOS ATS류 게이트가 dev 경로에서 열려 있음 — 추정 레이블:
  문서가 플랫폼 예외를 적지 않으므로 양쪽 다 허용으로 읽음) [2][3].
- `127.0.0.1`/`localhost`만 금지 — 스킴이 아니라 **폰 도달성** 문제 [1][3].

## Q2. 페이지 origin을 app.json whitelist에 넣어야 하나 — **아니오(QR 사이드로드 기준)**

- whitelist는 **outbound fetch 대상 origin** 목록 — Even 측 권한 게이트로, 미등재
  도메인은 요청 자체를 차단(트래픽 0). 페이지를 로드하는 origin이 아니다 [2][9].
- QR 사이드로드는 **app.json이 폰에 전달되지 않는다** — QR payload는 URL 하나,
  manifest는 `evenhub pack` 단계에서만 소비. 공식도 "Packaging path ... all
  skipped", "Some permission prompts are skipped during dev" [1]. → Prototype
  모드에는 whitelist 게이트 자체가 없다(문서 명문은 없으나 manifest 미전달로
  직접 유도 — 추정 아닌 구조 사실로 취급, 단 실기 게이트 유무는 NOT_RUN).
- 패키지 앱(Private/Beta/Public)도 페이지 자체는 .ehpk 내부 번들 — 페이지 origin을
  whitelist에 넣는 개념이 없다. 필요한 것은 **API origin**(예:
  `https://abandonwareai.kro.kr`, 포트 포함 전체 origin) [2][9].

## Q3. HTTPS가 필요한가 — **dev 페이지 로드에는 불요, 프로덕션 fetch에는 사실상 필요**

- 페이지 로드: dev QR은 http://가 정규. https://(공개 Caddy·tailscale)도 임의 URL
  규칙상 당연히 가능 [1][3].
- outbound fetch: "HTTPS in production" [2]. 프로덕션에서 http:// whitelist는
  "local dev against a LAN dev server" 용도로만 의미 있음.

## Q4. 로딩 오버레이('프로토타입 모드, 불러오는 중') 타임아웃 — **없음(문서+실측 일치)**

- 오버레이 해제 트리거 = 첫 `createStartUpPageContainer` 성공 호출 [4][8].
- 공식 page-lifecycle·local-testing 실패표 어디에도 host-side timeout 없음 [1][4].
- SDK `waitForEvenAppBridge(): Promise<EvenAppBridge>` — 시그니처에 timeout 없고,
  bridge 부재 시 reject 없이 **영구 pending** (repo 실측 H1) [7][8].
- 호스트는 WebView 상태를 자기복구하지 않는다 — iOS jetsam 후 영구 백지 공식
  이슈 #16 (open) [6].
- 결론: SDK handshake 없는 페이지 = **영구 노란 화면**이 정상(?) 동작이며, 유일한
  탈출은 사용자 뒤로가기/재스캔. 16:00 사용자 증상과 일치 [8].

## demo-1 판정: g2-hub HTTPS 경로 vs LAN 5175 경로

| 축 | 공개 HTTPS (`https://abandonwareai.kro.kr/assets/g2-hub/`) | LAN `http://<ip>:5175` (vite preview) |
|---|---|---|
| 페이지 로드 | 허용(임의 URL) | 허용(공식 정규 경로) |
| 방화벽/AP | 추가 0, 네트워크 무관 | 인바운드 규칙 + 동일 AP/isolation 없음 필요 [1][3] |
| API fetch CORS | **same-origin → CORS 자체 무** (`/api/*` 동일 호스트) | cross-origin → ACAO 헤더 필요 [2] |
| whitelist(QR모드) | 해당 없음 | 해당 없음 |
| TLS | leaf 2027-01-09까지 유효 | n/a |
| 리스크 | dist 스테이징 apply만 남음 | preview 서버 상시 + IP 드리프트 |

**판정: g2-hub 공개 HTTPS 경로 유지를 권장.** LAN 5175도 합법 경로지만 demo-1
조건(방화벽 0·same-origin API·폰 위치 무관)에서 열위. 두 경로 모두 스킴/origin이
현재 멈춤의 원인이 아님 — 원인은 SDK handshake 부재(H1, 별도 레인).

## 검증 상태

- 본문 확인(T1): build/networking·test/local-testing·build/page-lifecycle —
  2026-11-04 직접 페치. 검색 본문 확인(T1): hardware·glossary·cli/project·
  first-app — 동일 일자 검색 결과 인용.
- repo 확인: vendored SDK d.ts L1290/L1062-1064 + dist grep(http/origin 0건);
  q16 handshake 실측.
- **NOT_RUN(실기)**: iOS에서 http:// QR 스캔 수용(ATS 실기), dev 모드 whitelist
  강제 유무, 오버레이가 수 시간 후에도 안 꺼지는지 여부 — 문서/코드 근거로는
  "영구"가 일치하나 실기 장시간 관측은 없음.

## Codex/DOT가 결정할 것

- g2-hub 스테이징(`devin-q16-distserve-261104q16/staging`)의 실제 apply 레인.
- .ehpk 경로로 갈 때 `network.whitelist`에 `https://abandonwareai.kro.kr` 추가
  시점 — QR 개발 단계에서는 불필요.

웹: W3_TECH · fetch 3 + 검색 2 · 본문확인 6(T1 5+공식트래커 1) · 출처 9(T1 6, repo 3) · 모순 없음
