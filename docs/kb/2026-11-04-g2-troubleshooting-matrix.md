---
title: G2 실사용 트러블슈팅 매트릭스 — 노란 로딩·빈 화면·test version expired·404 증상→원인→확인→조치 (G2 demo-1 App v0.2.0, live g2-hub)
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2
triggers: [g2 troubleshooting, G2 노란 화면, 노란 로딩, 프로토타입 모드 불러오는 중, g2 blank screen, 빈 화면, test version expired, g2 404, g2-hub 안 뜸, private build 설치 안 됨, G2 demo-1 App 문제, even hub 트러블슈팅, g2 앱 멈춤]
sources:
  - url: https://hub.evenrealities.com/docs/test/beta-testing
    note: 공식 Beta Testing — "test version expired" = Beta 태그 + Active tester 2조건 중 하나만 된 상태 (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/test/private-testing
    note: 공식 Private Testing — Private build는 owner 폰 Me→Apps→Private builds에서만 설치·실행, ~10초/iter (기존 KB 인용, T1)
  - url: https://hub.evenrealities.com/docs/test/local-testing
    note: 공식 Local Testing — dev QR 스캔 실패표(Couldn't connect=방화벽, 백그라운드 사망=재스캔 정상) (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/build/page-lifecycle
    note: 공식 Page Lifecycle — createStartUpPageContainer "Called exactly once at startup", 호스트 로딩 타임아웃 명시 없음 (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/cli/builds
    note: 공식 CLI Builds — upload 동일 version exit 4, 채널 배정 버전 rm exit 5, draft 캐시 30분 (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/reference/versioning
    note: 공식 Versioning — min_app_version은 오픈 시점 로컬 체크(설치/다운로드 시점 체크 없음), 폰앱 미달 시 오픈 차단 (기존 KB 인용, T1)
  - url: https://github.com/even-realities/everything-evenhub/issues/16
    note: 공식 이슈 트래커 #16(open) — iOS WKWebView jetsam 후 플러그인 영구 백지, 호스트 자기복구 없음 (T1-ish 공식 트래커)
  - path: candidate-artifacts/g2-app-261103g2h/src/main.ts
    note: 우리 앱 엔트리 — :32 attachWithGuard(waitForEvenAppBridge), :119 createStartUpPageContainer (repo)
  - path: data/agent-handoff/devin-q16-handshake-261104q16/HANDSHAKE.md
    note: repo 실측 — handshake 부재 페이지 = 노란 로딩 영구 H1 확정 (repo)
---

# G2 실사용 트러블슈팅 매트릭스 (2026-11-04)

대상 = 실기 Even Realities G2에서 **우리 앱**(Even Hub private build, `G2 demo-1 App` v0.2.0,
live `https://abandonwareai.kro.kr/assets/g2-hub/index.html`)을 실제로 쓸 때의 증상별
원인→확인→조치. SDK 옵션표·manifest 스키마·geometry 같은 상세는 자매 KB 링크로만 — 중복 금지.

## TL;DR (Codex용, 한국어)

- **노란 로딩 무한** = 페이지가 `createStartUpPageContainer`를 안 불러서 호스트 오버레이가 영구 지속(타임아웃 없음). 우리 라이브 번들엔 handshake 내장 확인됨 → URL이 `g2-hub`인지(구 `g2-display`는 SDK 0개 프리뷰) 먼저 확인, 재스캔.
- **빈 화면** = bridge 영구 pending(우리 앱은 3초 후 한국어 가이드 표시됨) 또는 백그라운드 WebView 사망 → **재스캔이 정상 복구**(공식).
- **"test version expired"** = Beta 설치 2조건(빌드 `Beta` 태그 + 테스터 `Active`) 중 하나만 된 것 — owner 본인이면 Beta가 아니라 **Me→Apps→Private builds**로 설치.
- **404** = 페이지면 URL/경로 문제(라이브 index·auth API 둘 다 본 런 GET 200), API면 서버 다운/재기동 중단 — 시뮬레이터 콘솔의 auth 404는 예정된 오프라인 폴백이므로 무시.
- 그 외 다수 = "Couldn't connect"→방화벽/AP isolation(공개 HTTPS QR로 우회), 클릭 무반응→`isEventCapture:1` 누락, API 무응답→apiBase 오버라이드로 cross-origin이 된 경우(서버 CORS 미허용, same-origin 유지).

## 0. 우리 앱 식별 — 이 매트릭스가 가리키는 것

| 항목 | 값 | 근거 |
|---|---|---|
| 표시명 / version | `G2 demo-1 App` / `0.2.0` | `candidate-artifacts/g2-app-261103g2h/app.json:4-5`, `main/resources/static/assets/g2-hub/index.html:6` |
| package_id | repo `com.example.g2app261103g2h` vs 지시서 `kr.abandonware.g2hub` — 포털 등록값 **확인 필요** | `app.json:2` |
| 라이브 dev URL | `https://abandonwareai.kro.kr/assets/g2-hub/index.html` → **GET 200, 1135B**(본 런 실측) | `main/resources/static/assets/g2-hub/index.html:30` |
| 라이브 번들 | `assets/index-sFCu3iSu.js` 553,231B — `evenAppBridgeReady`·devguard 마커 grep 7건(본 런), SDK handshake 내장 | q17 적용 증거 `data/agent-handoff/devin-q17-applyhub-261104q17/REPORT.md` |
| 앱이 치는 API | `POST /api/chat/sync`(답변), `GET /api/display/g2/auth`(로그인 QR 카드) | `src/g2/g2-core.js:272-281`, `src/auth-endpoint.js:36-39` |
| auth API 라이브 | **GET 200** `awx.g2.auth-url.v1`, `phase=UNAVAILABLE`+`surfaceUrl=/chat` 폴백(본 런 실측) | `data/agent-handoff/devin-q17-authapi-261104q17/REPORT.md` |
| 설치 채널 | Private build — 폰 **Me → Apps → Private builds**, owner 계정만 | 공식 private-testing [2] |

## 1. 증상 → 원인 → 확인 → 조치 매트릭스

| # | 증상(폰/렌즈에서 보이는 것) | 가장 흔한 원인 | 확인 방법 | 조치 | 우리 증거 |
|---|---|---|---|---|---|
| 1 | 노란 로딩 '프로토타입 모드, 불러오는 중'이 영원히 안 꺼짐 | 페이지가 `createStartUpPageContainer`를 안 부름 — 호스트 오버레이 해제 트리거는 이 호출뿐, **호스트 타임아웃 없음** | 스캔한 URL이 `…/assets/g2-hub/index.html`인지 확인(구 `assets/g2-display/`는 SDK 0개 데스크톱 프리뷰 — 본 checkout 확정 H1). 번들 진단: minify 때문에 `waitForEvenAppBridge` 리터럴은 rename됨 → `evenAppBridgeReady` 마커로 grep | g2-hub URL로 재스캔 → 그래도면 폰 앱 force-quit 후 재스캔 | `HANDSHAKE.md` §4·H1, `2026-11-04-g2-webview-origin-rules.md` Q4, verified-facts QR-02/03/04/10, 라이브 번들 grep 7건(본 런) |
| 2 | 화면(폰 또는 렌즈)이 빈/검은 상태 | (a) `waitForEvenAppBridge` 영구 pending — bridge 없는 환경(일반 브라우저·dev 게이트 미해금)에서 조용한 blank. (b) 백그라운드 전환으로 WebView 사망 — iOS WKWebView jetsam, **호스트 자기복구 없음**(공식 이슈 #16). (c) createStartUpPageContainer 실패 코드(1 invalid/2 oversize/3 outOfMemory) | (a) 우리 앱은 devguard가 **3초 후 한국어 가이드 카드**를 띄움 — 'AWX G2 — SDK 미연결'이 보이면 bridge 없음 확정. (b) 직전에 폰 잠금/앱 전환했으면 사망이 정상. (c) 폰 Developer Mode 콘솔 로그 | 재스캔(공식 정상 복구) → 가이드 문구대로 dev 섹션·계정·재기동 확인 → 콘솔에서 result code 확인 | `src/g2/g2-devguard.js:14,22-47,96-127`, `index.html:33`('Companion app is running'), issue #16, verified-facts QR-14/MISC-01 |
| 3 | 폰이 "test version expired" 표시 | **Beta 2조건 중 하나만 성립**(공식): ① build가 `Beta` 태그가 아님(Private 태그 클릭→Beta→Promote to Beta가 승격 절차, 별도 distribute 버튼 없음) ② 테스터 행 `Status=Active`가 아님(`Invited`는 설치 불가, 초대 메일 수락 필요). 포털이 한쪽만 해도 진행시켜서 이 메시지가 나옴 | 우리 앱은 Private build — owner는 **Me→Apps→Private builds** 경로라 이 메시지가 뜨면 Beta tester 경로를 탔거나 계정 불일치. `evenhub ls <pkg>`로 채널, portal Testing 탭에서 Active 여부 확인 | owner 본인 = Private builds에서 설치. 동료 = build promote Beta + 초대 수락(Active) 후 Me→Beta tester. `min_app_version` 오픈 차단(짧은 메시지+폰앱 업데이트 요구)과는 다른 증상 — §2.4 | 공식 beta-testing 본문(본 런 웹 확인), `2026-11-04-g2-evenhub-upload.md` §4, `2026-11-04-g2-private-build-install-update.md` §2-4 |
| 4 | 404 — 페이지 또는 API | 4a 페이지: URL 오타·구 경로·경로 끝 `index.html` 누락. 4b API: 서버 다운/재기동 중단(과거 elevated PID restart-block → 404 전력 있음). 4c 시뮬레이터 콘솔의 `/api/display/g2/auth` 404 = **서버 없는 환경의 예정된 placeholder 폴백**(정상, 무시) | 폰 브라우저로 동일 URL 직접 GET. 라이브 실측(본 런): `g2-hub/index.html` 200, `api/display/g2/auth` 200 — 둘 다 현재 살아 있음. 서버 의심 시 `http://127.0.0.1:18180`과 공개 도메인 양쪽 확인 | 페이지 404 → URL 철자·`index.html` 포함 확인. API 404 → 서버 프로세스 상태 확인 후 recover/재기동(에이전트는 18180 재시작 자유). 시뮬레이터 404 → 조치 불요 | `devin-q17-authapi-261104q17/REPORT.md`(AUTH-01/05/06), verified-facts ENV-05, 본 런 GET 2건 |
| 5 | 스캔 시 "Couldn't connect" | 폰이 dev 서버에 도달 못함 — 인바운드 방화벽(LAN dev), AP/client isolation, 또는 `127.0.0.1`을 QR payload에 넣음 | 폰 브라우저로 같은 URL 열기 → 실패면 네트워크 계층. 다른 기기에서 `Test-NetConnection <ip> -Port <port>` | 공개 HTTPS QR(`abandonwareai.kro.kr`)로 우회 — 방화벽·isolation 무관. LAN 경로면 방화벽 규칙(USER_STEP)·동일 AP 확인 | `2026-11-04-g2-qr-devserve-packaging.md` 실패표, verified-facts QR-11/16 |
| 6 | 렌즈는 뜨는데 답변/데이터가 안 옴 | apiBase 오버라이드(`?api=`·localStorage `awx.g2.apiBase`)로 cross-origin이 됨 → 현재 공개 서버는 **외부 origin 전부 CORS 미허용**(preflight 403+무ACAO 실측). 또는 네트워크 자체 | 앱에 `?api=` 붙였는지, localStorage에 `awx.g2.apiBase` 남았는지 확인. same-origin이면 CORS 자체가 발생 안 함 | `apiBase=''`(same-origin)로 복귀 — 페이지와 API가 같은 `abandonwareai.kro.kr`. cross-origin이 정말 필요하면 서버 `LMS_CORS_ALLOWED_ORIGINS`+preflight 별도 결정 | `2026-11-04-g2-network-whitelist-cors.md` §1-4(실측 3건), `src/g2/g2-app.js:19,26` |
| 7 | 설치는 됐는데 열 때 차단 + 폰 앱 업데이트 요구 | `min_app_version` 오픈 게이트 — 폰 Even 앱 버전이 build floor 미달이면 **오픈 시점에만** 차단(설치/다운로드 시점엔 체크 없음) | 폰 Even Realities App 버전 확인. 우리 build는 app.json 선언 `2.2.10` — 단 vendored SDK 0.0.10 실floor는 2.2.5라 과도 pin(staged 수정안 있음) | 폰 앱 스토어 업데이트 → 재오픈. 재발 시 pin 정정 레인 | 공식 versioning, `app.json:6`, verified-facts SDK-04 |
| 8 | 새 버전 올렸는데 폰에 갱신이 안 뜸 | 업로드가 draft로만 남음 / 폰 앱 리스트 미갱신 / package_id 불일치로 별개 앱 취급 | `evenhub ls <pkg>` — 새 version이 Private 태그로 착지했는지. 동일 version 재업로드는 exit 4로 실패했을 수 있음 | 폰 앱 force-quit→재기동→Private builds 재확인 → 그래도면 uninstall 후 재설치(**localStorage 소실** 주의) | 공식 cli/builds exit 4·draft 캐시, `2026-11-04-g2-private-build-install-update.md` §5 |
| 9 | 클릭/탭 입력 무반응 | 컨테이너에 `isEventCapture:1` 지정 누락(또는 2개 이상) — 정확히 1개여야 펌웨어가 이벤트를 라우팅 | 번들/소스의 컨테이너 JSON에서 `isEventCapture` 개수 확인 | 캡처 컨테이너 1개 지정 후 재빌드/재스캔 | `2026-11-04-g2-agent-quickref.md` §1,`2026-11-04-g2-input-events.md` |
| 10 | evenhub CLI 자체 실패 | exit 1=비대화형 인자 부족, exit 2=자격 만료(`evenhub login` 재실행), exit 4=동일 version 재업로드, exit 5=채널 배정된 버전 rm 시도, exit 9=LAN 자동탐지 실패→`--url` 명시 / pack 로컬 검증 실패 | `evenhub self-check --json`(role), `--verbose` 메시지 | 코드별 조치 — 인증이면 재로그인(401/403 재시도 금지와 무관, CLI 로그인은 USER STEP) | 공식 cli/project·cli/builds, `2026-11-04-g2-qr-devserve-packaging.md` 실패표 |

## 2. 증상별 상세

### 2.1 노란 로딩 화면 (호스트 오버레이)

- 메커니즘: Prototype/dev WebView를 호스트가 열며 노란 로딩 오버레이를 띄우고, **첫 `createStartUpPageContainer` 성공 호출**로만 해제. 공식 어디에도 host-side timeout 없음 [4][8].
- 우리 checkout 확정 원인(H1): QR이 SDK 심볼 0개인 `assets/g2-display/index.html`을 열어 영구 멈췄음 — 수정은 q17이 SDK dist를 `assets/g2-hub/`로 배포(sha256 6/6, 200 local+public, 재기동 없음) + 새 QR 발행(smoke 7/7).
- **실사용 함정**: 사용자가 구 QR/구 URL을 저장해 재방문하면 동일 증상 재현. 진단 순서 = URL 확인 → 번들 마커(`evenAppBridgeReady`) 확인 → 재스캔.
- `waitForEvenAppBridge()`는 bridge 부재 시 **reject도 timeout도 없이 영구 pending** — 페이지 자체는 로드되어도 진행이 멈추므로 "로딩이 안 끝남"과 "빈 화면"이 같은 근본 원인을 공유한다.

### 2.2 빈 화면

- 우리 앱의 차별점: `g2-devguard`가 bridge 3초 미도착 시 **576×288 한국어 가이드 카드**를 DOM에 그림(`g2-devguard.js:22-47`) — 'AWX G2 — SDK 미연결 (개발자 모드 필요)' + 계정/스캔 절차. 이 카드가 보이면 페이지·번들은 살아 있고 bridge만 없는 것으로 확정 분기.
- 백그라운드 경로: iOS jetsam으로 WebView content process가 죽으면 **영구 백지, 호스트 복구 없음**(공식 이슈 #16, open) — 재스캔이 유일 복구이며 공식 문서도 "재스캔이 정상 복구"로 명시.
- 리뷰어 루브릭상 '첫 실행 블랙스크린'은 자동리젝 항목 — 우리 앱의 noscript 텍스트('Companion app is running. Check the glasses display.', `index.html:33`)는 안내 문구로 존재.

### 2.3 "test version expired"

- 공식 정의(beta-testing 본문, 본 런 확인): Beta install이 두 조건을 동시에 못 채울 때 폰이 이 메시지를 띄움 — ① build `Beta` 태그(Builds 탭에서 회색 `Private` 태그 자체를 클릭→Beta→**Promote to Beta**) ② 테스터 `Active`(초대 메일 수락 완료; `Invited`는 설치 불가).
- 우리 맥락: private build v0.2.0은 owner 계정의 **Me→Apps→Private builds**에서 설치 — 이 경로에선 이 메시지가 안 뜬다. 떴다면 (a) Beta tester 경로를 시도했는데 promote/Active 미완, (b) 폰 로그인 계정 ≠ 업로드 owner.
- 혼동 주의: `min_app_version` 오픈 차단(§1.7)과 Beta 만료 메시지는 별개 — 전자는 폰 앱 업데이트를 요구한다.

### 2.4 404

- 페이지 404와 API 404를 반드시 구분. 라이브 실측(본 런, GET 2회 예산 내): `https://abandonwareai.kro.kr/assets/g2-hub/index.html` → **200**; `https://abandonwareai.kro.kr/api/display/g2/auth` → **200** `awx.g2.auth-url.v1`.
- 과거 404 기록은 stale: 브리프 컨텍스트의 "auth = 404"는 시뮬레이터(서버 없음) 산출물, elevated PID restart-block의 404는 recover18180 재기동으로 해소(ENV-05).
- 시뮬레이터 콘솔의 auth 404는 **예정된 placeholder 폴백**(오프라인 안전, throw 없음) — 실기 404로 오인 금지.
- Even Hub CLI exit 코드는 HTTP 404와 무관(exit 4=version 충돌 등, §1.10 표).

## 3. 우리 앱 증거 앵커 (file:line)

| 증거 | 경로 |
|---|---|
| SDK attach + 첫 컨테이너 | `candidate-artifacts/g2-app-261103g2h/src/main.ts:32`, `:119` |
| bridge 타임아웃 가이드(3초, 한국어 카드) | `candidate-artifacts/g2-app-261103g2h/src/g2/g2-devguard.js:14`, `:22-47`, `:96-127` |
| apiBase 해소(`?api=`>localStorage>same-origin) | `candidate-artifacts/g2-app-261103g2h/src/g2/g2-app.js:19`, `:26` |
| 답변 API `POST /api/chat/sync` | `candidate-artifacts/g2-app-261103g2h/src/g2/g2-core.js:272-281` |
| 인증 QR `GET /api/display/g2/auth` | `candidate-artifacts/g2-app-261103g2h/src/auth-endpoint.js:36-39` |
| manifest(package_id·version·min_app_version·whitelist) | `candidate-artifacts/g2-app-261103g2h/app.json:2,5-6,14` |
| 라이브 엔트리·noscript 문구 | `main/resources/static/assets/g2-hub/index.html:30`, `:33` |
| handshake H1·와이어 스펙 | `data/agent-handoff/devin-q16-handshake-261104q16/HANDSHAKE.md` |
| g2-hub 라이브 배포(200+sha256 6/6) | `data/agent-handoff/devin-q17-applyhub-261104q17/REPORT.md` |
| QR 발행+smoke 7/7·마커 보정 | `data/agent-handoff/devin-q17-qrlive-261104q17/REPORT.md` |
| auth API 라이브 감사 | `data/agent-handoff/devin-q17-authapi-261104q17/REPORT.md` |
| CORS/preflight 실측 | `data/agent-handoff/devin-q16-cors-261104q16/REPORT.md` |
| 시뮬레이터 404 placeholder·렌더 | `data/agent-handoff/devin-q16-render576-261104q16/REPORT.md` |

## 4. 확인 필요 / NOT_RUN

- 실기(폰+G2)에서 QR 재스캔→렌즈 렌더 자체 = 전 레인 공통 NOT_RUN.
- 포털 등록 package_id(`kr.abandonware.g2hub` vs repo `com.example.g2app261103g2h`) — `evenhub ls` 로그인 필요, NOT_RUN.
- .ehpk/Private build에서 WebView origin 값과 cross-origin fetch 강제 여부 — 실기 관측 없음.
- "test version expired"가 Private 경로에서도 뜨는 edge(계정/기기 캐시) — 공식 문서는 Beta 2조건만 명시, 그 외 사유는 **확인 필요**.
- iOS에서 http:// QR 수용 여부(ATS) — 문서상 허용, 실기 미확인.

## 5. 자매 KB (중복 기술 금지 — 상세는 링크)

- `docs/kb/2026-11-04-g2-agent-quickref.md` — 핵심 수치·SDK 호출 순서·금지 목록.
- `docs/kb/2026-11-04-g2-webview-origin-rules.md` — 오버레이 수명·origin/스킴 규칙(§2.1 근거).
- `docs/kb/2026-11-04-g2-qr-devserve-packaging.md` — 단계별 런북+실패→확인 명령(§1.5,10 근거).
- `docs/kb/2026-11-04-g2-private-build-install-update.md` — 설치·업데이트·재설치·캐시(§1.3,8 근거).
- `docs/kb/2026-11-04-g2-evenhub-upload.md` — CLI exit 코드·Beta 2조건·리뷰 루브릭(§1.3,10 근거).
- `docs/kb/2026-11-04-g2-network-whitelist-cors.md` — whitelist+CORS 두 게이트·실측(§1.6 근거).
- `docs/kb/2026-11-04-g2-verified-facts.md` — q16/q17 전체 팩트 렛저.
- `.agents/skills/demo1-g2-real-device-bringup/SKILL.md` — 실기 브링업·도달성 3경로.

웹: W3_TECH · 검색 1(공식 beta-testing 본문 확보) · 라이브 GET 2/3(index+auth, 둘 다 200) · 출처 13(T1 7, repo 6) · 모순 없음
