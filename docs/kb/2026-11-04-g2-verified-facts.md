---
title: G2 verified-facts ledger — q16/q17/kb wave 통합 SSOT (geometry·QR/serve·SDK 버전·auth API·Even Hub 업로드·Codex env)
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2
triggers: [g2 verified facts, g2 fact ledger, 576x288, g2-display preview, g2-hub, createStartUpPageContainer, waitForEvenAppBridge, /api/display/g2/auth, evenhub pack, sdk 0.0.10, sdk 0.0.16, os error 206, q16 q17 kb 통합]
sources:
  - url: docs/kb/2026-11-04-g2-agent-quickref.md
    note: 진입 필수 — 핵심 수치·SDK 호출 순서·QR 3줄·금지 목록·repo 앵커 (2026-11-04, repo)
  - url: docs/kb/g2-display-specs.md
    note: geometry SSOT — 576x288/4bit 모노 확정, 640x350 충돌 기록 (2026-11-03, repo)
  - url: data/agent-handoff/devin-q16-handshake-261104q16/HANDSHAKE.md
    note: SDK handshake 와이어 스펙 + H1 확정 근거 (2026-11-04, repo)
  - url: data/agent-handoff/devin-q17-applyhub-261104q17/REPORT.md
    note: g2-hub 라이브 적용 — 200 + sha256 6/6 + no-restart (2026-11-04, repo)
  - url: data/agent-handoff/devin-q17-authapi-261104q17/REPORT.md
    note: auth 엔드포인트 라이브 감사 — 0 missing (2026-11-04, repo)
  - url: data/agent-handoff/devin-g2y-memsync14-261104g2y/REPORT.md
    note: Codex 메모리 팩 갱신 증거 (2026-11-04, repo)
  - url: data/agent-handoff/DOT_MEMORY_LOG.md
    note: notify-206 적용·검증 기록 lines 13-14 (2026-10-31, repo)
---

# G2 verified-facts ledger (2026-11-04, wave g2k)

## TL;DR (Codex용 10줄)

1. 렌즈 캔버스 SSOT = **576×288 px/eye, 모노 그린 4-bit(16단계)** — 640×350(소비자 스펙)·640×400(구 레인 잔재) 둘 다 개발 기준으로 superseded.
2. QR 행 루트 원인 확정(H1): QR이 `assets/g2-display/index.html`(데스크톱 프리뷰, SDK 심볼 0개)을 열어 `createStartUpPageContainer`가 영원히 안 불림 → 노란 로딩 무한.
3. 수정도 라이브: q17이 SDK dist를 **`/assets/g2-hub/`**에 배포(200 local+public, 재기동 없음), 새 QR 발행 + smoke 7/7 GREEN. 실기 재스캔만 NOT_RUN.
4. `/api/display/g2/auth`는 **이미 200**(`awx.g2.auth-url.v1`, qrUrl→/chat 폴백) — "404"는 서버 없는 시뮬레이터 산출물; 브리프 컨텍스트의 404 주장은 stale.
5. 버전: npm latest SDK **0.0.16**/CLI **0.2.0**/sim **0.9.5**; vendored는 **0.0.10** — pin bump + `pack --sdk-ver`는 dot 소유(NOT_RUN).
6. app.json(g2h) 스키마는 유효 — `min_app_version 2.2.10`이 0.0.10 vendored 대비 과도 pin(2.2.5가 floor)이고 whitelist에 폰에서 못 닿는 loopback 6개 → 수정안 staged.
7. Codex env: `notify=` 줄의 os error 206은 **10-31 20:20 수정+0 재발**로 resolved; "Codex memory not saved since 11-01"은 built-in memories=false(확정)이지만 DOT_MEMORY_PACK 자체는 11-04에도 갱신됨 → 컨텍스트 주장 부분 stale.
8. `waitForEvenAppBridge`는 bridge 없으면 **timeout 없이 영구 pending**; smoke 마커는 minify 때문에 `evenAppBridgeReady`로 잡아야 함.
9. `app.json network` whitelist는 **outbound fetch 전용** — QR 사이드로드의 페이지 origin 게이트가 아님; LAN `http://` 페이지 로드는 공식 정규 dev 경로.
10. 아직 미검증: 실기 QR 재스캔→렌즈 렌더, Even Hub 업로드 완료, "model list order (OAuth last)" 인-트리 증거, iOS cleartext, 실기 한글 글리프 probe.

범례 — status: **VERIFIED**(이 체크아웃/라이브에서 근거 확인) / **HYPOTHESIS**(근거 일부·미확정) / **NOT_RUN**(미실행·증거 없음). superseded-by: 더 최신·정확한 사실 id. 날짜는 근거의 관측일.

## 1. geometry

| id | fact | status | evidence | date | superseded-by |
|---|---|---|---|---|---|
| GEO-01 | Even Hub dev 캔버스 = 576×288 px/eye (SDK 좌표 0–576/0–288이 검증) | VERIFIED | docs/kb/g2-display-specs.md:42,48,55,72; docs/kb/EVEN-G2-SDK-20261104.md §8; docs/kb/2026-11-04-g2-agent-quickref.md:35 | 2026-11-03/04 | — |
| GEO-02 | 소비자 지원 스펙 "640×350"은 같은 기기의 두 번째 공식 수치(FoV 27.5°·60Hz·1200nits와 게시) — 개발 캔버스 기준 아님 | VERIFIED | docs/kb/g2-display-specs.md:49,52,54,135 | 2026-11-03 | GEO-01(개발 SSOT); 물리 패널 추정치로만 인용 |
| GEO-03 | 모노 그린 4-bit=16단계 — 시뮬레이터 프레임버퍼 샘플이 rgb(0,0,0)/rgb(0,255,0) 뿐 | VERIFIED | data/agent-handoff/devin-q16-render576-261104q16/REPORT.md(§verdict·glasses_sim.png 576x288, 2 colors) | 2026-11-04 | — |
| GEO-04 | 번들·소스에 640×400 geometry 잔재 0 (13개 '640' 리터럴은 전부 상태맵/코드포인트/주석) | VERIFIED | data/agent-handoff/devin-q16-render576-261104q16/REPORT.md(before→after 표), FOR_GROK.md | 2026-11-04 | GEO-01; 구 640×400 레인 전부 폐기(data/agent-handoff/DOT_MEMORY_PACK.md wave-x 줄) |
| GEO-05 | Meta Display 600×600 컬러는 별도 표면 — G2 수치·코드 경로 혼합 금지 | VERIFIED | docs/kb/2026-11-04-g2-agent-quickref.md:29; docs/kb/2026-11-04-g2-vs-metadisplay-separation-guide.md; data/agent-handoff/devin-kb-metadisplay-spec-261104kb/EVIDENCE.md | 2026-11-04 | — |
| GEO-06 | 라인 높이 27px 고정→~10줄/화면; ~59자/줄(커뮤니티 실측, 라틴 기준) | VERIFIED(27px·10줄)/HYPOTHESIS(59자, T3) | docs/kb/g2-display-specs.md:78,105; data/agent-handoff/devin-kb-g2-render-261104kb/EVIDENCE.md(~28–29자 CJK 추정, pretext 실측·실기 probe = NOT_RUN 명기) | 2026-11-03/04 | — |
| GEO-07 | 하드웨어 safe-area 없음 — 공식 "The whole canvas is renderable", 여백은 자유 선택 | VERIFIED | data/agent-handoff/devin-kb-g2-render-261104kb/FOR_GROK.md+REPORT.md(§0); docs/kb/2026-11-04-g2-render-guidelines.md | 2026-11-04 | — |
| GEO-08 | 비공식 패치 주장 "실물 640×480, 노출 576×288" — 단일 커뮤니티, 미검증 | HYPOTHESIS | docs/kb/g2-display-specs.md:50,52(T3); docs/kb/EVEN-G2-SDK-20261104.md §8 | 2026-11-03/04 | — |
| GEO-09 | 문자 상한: create/rebuild 1,000자·textContainerUpgrade 2,000자; isEventCapture 정확히 1개; 이미지 ≤288×144·페이지당 ≤4 | VERIFIED | docs/kb/g2-display-specs.md:103,68,112; docs/kb/2026-11-04-g2-agent-quickref.md:37-40; g2-text-budget.js:26-27 | 2026-11-03/04 | — |

## 2. QR / serve

| id | fact | status | evidence | date | superseded-by |
|---|---|---|---|---|---|
| QR-01 | QR 대상 `https://abandonwareai.kro.kr/assets/g2-display/index.html` = 200(3,001B), http→308 https | VERIFIED | data/agent-handoff/devin-q16-qrurl-261104q16/REPORT.md(live fetch 표); devin-q16-cors-261104q16/evidence.log | 2026-11-04 | — |
| QR-02 | 그 페이지는 SDK handshake 0건(index.html:32-38 + g2-boot.js:1-117에 EvenAppBridge/waitForEvenAppBridge/createStartUpPageContainer 없음) → 호스트 '불러오는 중' 영구 = H1 확정 원인 | VERIFIED | data/agent-handoff/devin-q16-handshake-261104q16/HANDSHAKE.md §4 + REPORT.md; devin-q16-qrurl-261104q16/REPORT.md(grep 0 real calls); devin-q16-codexrev-261104q16/FOR_GROK.md | 2026-11-04 | — (g2-display preview ≠ SDK app: 명시 분리) |
| QR-03 | `waitForEvenAppBridge()`는 bridge 부재 시 timeout/reject 없이 영구 pending(d.ts:1290에 타임아웃 파라미터 없음) | VERIFIED | data/agent-handoff/devin-q16-handshake-261104q16/REPORT.md(key facts), HANDSHAKE.md; docs/kb/2026-11-04-g2-webview-origin-rules.md(Q4); candidate-artifacts/g2-app-261103g2h/node_modules/@evenrealities/even_hub_sdk/dist/index.d.ts:1290 | 2026-11-04 | — |
| QR-04 | `createStartUpPageContainer` = 필수 첫 UI op·정확히 1회; 이 호출이 노란 로딩 오버레이 해제(호스트 측 해제 트리거는 SDK-계약 추론, 페이지 측 전제는 실측) | VERIFIED | data/agent-handoff/devin-q16-handshake-261104q16/REPORT.md+H1 caveat; README:138,515 인용; index.d.ts:552-578; docs/kb/2026-11-04-g2-evenhub-sdk-api-lifecycle.md | 2026-11-04 | — |
| QR-05 | 행은 HTTPS/CORS/mixed-content 문제가 아님 — 헤더 12 PASS(HSTS·TLS 체인 2027-01-09·nosniff·mixed 0건), 동일 origin fetch는 ACAO 불필요 | VERIFIED | data/agent-handoff/devin-q16-cors-261104q16/REPORT.md+evidence.log(15 checks) | 2026-11-04 | — |
| QR-06 | 잔여 조건부 리스크: OPTIONS /api/chat/sync에 Origin:null이면 403·ACAO 없음 — QR 톱레벨 https 로드에서는 발생 안 함 | VERIFIED(조건부) | data/agent-handoff/devin-q16-cors-261104q16/REPORT.md(checks 9-12) | 2026-11-04 | — |
| QR-07 | 행의 코드 원인 = `candidate-artifacts/g2-app-261103g2h/package.json:12` "qr" 스크립트가 SDK 앱이 아닌 프리뷰 URL을 가리킴 | VERIFIED | data/agent-handoff/devin-q16-qrurl-261104q16/REPORT.md(root cause); devin-q16-userfix-261104q16/REPORT.md | 2026-11-04 | QR-09(qr는 g2-hub로 재발행; package.json repoint는 아직 dot 결정) |
| QR-08 | 수정 경로 적용 완료: SDK dist를 `/assets/g2-hub/`(신규 디렉터리 2파일, sha256 6/6)로 배포 → 18180+public 모두 200, 재기동 없이 서빙(디렉터리 classpath 룩업) | VERIFIED | data/agent-handoff/devin-q17-applyhub-261104q17/REPORT.md+green.log | 2026-11-04 | "SDK dist가 서빙되는 곳 없음"(q16 상태) — 해소됨 |
| QR-09 | 새 QR(`https://abandonwareai.kro.kr/assets/g2-hub/index.html`) 발행 + 보정 smoke 7/7 GREEN; 구 g2-display QR은 폐기 | VERIFIED | data/agent-handoff/devin-q17-qrlive-261104q17/REPORT.md, qr_g2hub.png, smoke_min.log | 2026-11-04 | QR-07 구 QR |
| QR-10 | smoke 마커 caveat: esbuild minify가 `waitForEvenAppBridge` 바인딩을 rename → 리터럴 grep 0은 오탐; `evenAppBridgeReady` 마커로 보정(원본 exit1→보정 exit0) | VERIFIED | data/agent-handoff/devin-q17-qrlive-261104q17/REPORT.md §2; devin-q16-smoke-261104q16/REPORT.md | 2026-11-04 | — |
| QR-11 | LAN dev 경로 `vite --host 0.0.0.0` + `evenhub qr --url http://<LAN-IP>:<port>` = 공식 정규 dev 루프; localhost 바인딩 불가, 방화벽 규칙은 USER_STEP | VERIFIED(문서+셀프체크)/NOT_RUN(실기) | docs/kb/2026-11-04-g2-qr-devserve-packaging.md 단계1-3; data/agent-handoff/devin-q16-vitedev-261104q16/REPORT.md(5175 3×200 셀프체크) | 2026-11-04 | — |
| QR-12 | Prototype WebView는 `http://` LAN 페이지 로드를 허용(공식 dev 경로, cleartext는 dev 한정 명시) | VERIFIED | docs/kb/2026-11-04-g2-webview-origin-rules.md Q1; data/agent-handoff/devin-q17-webview-261104q17/REPORT.md | 2026-11-04 | — |
| QR-13 | QR 사이드로드는 app.json 미전달 → 페이지 origin은 whitelist 게이트 대상 아님(whitelist는 outbound fetch 전용 origin 게이트) | VERIFIED | docs/kb/2026-11-04-g2-webview-origin-rules.md Q2; docs/kb/2026-11-04-g2-appjson-manifest-versions.md | 2026-11-04 | — |
| QR-14 | 호스트 로딩 화면엔 타임아웃 없음; iOS WKWebView jetsam 백그라운드 사망 → 재스캔이 정상 복구(공식 이슈 everything-evenhub#16 open) | VERIFIED | docs/kb/2026-11-04-g2-webview-origin-rules.md Q4; data/agent-handoff/devin-q17-webview-261104q17/REPORT.md | 2026-11-04 | — |
| QR-15 | 실기 재스캔 → 렌즈 렌더 = 전 레인 공통 미실행 | NOT_RUN | data/agent-handoff/devin-q17-applyhub-261104q17/REPORT.md(NOT_RUN); devin-q17-qrlive-261104q17/REPORT.md §5; devin-q16-vitedev-261104q16/REPORT.md | 2026-11-04 | — |
| QR-16 | QR payload에 127.0.0.1/localhost 금지 — 폰에서 도달 불가 | VERIFIED | docs/kb/2026-11-04-g2-qr-devserve-packaging.md 단계2; docs/kb/2026-11-04-g2-agent-quickref.md:70 | 2026-11-04 | — |

## 3. SDK / packer 버전

| id | fact | status | evidence | date | superseded-by |
|---|---|---|---|---|---|
| SDK-01 | npm latest = SDK 0.0.16(2026-09-24, floor Even App 2.2.10, node ^20‖>=22)·CLI 0.2.0(10-20)·sim 0.9.5(09-01) | VERIFIED | docs/kb/g2-sdk-version-contract-2026-11-03.md:27-30; docs/kb/g2-last30d-delta-2026-11-03.md:48-55; docs/kb/2026-11-04-g2-agent-quickref.md:44 | 2026-11-03/04 | — |
| SDK-02 | 이 체크아웃 vendored SDK = 0.0.10(`node_modules/.../even_hub_sdk/package.json:3`), candidate는 `^0.0.10` 선언 | VERIFIED | data/agent-handoff/devin-q16-handshake-261104q16/REPORT.md; docs/kb/2026-11-04-g2-agent-quickref.md:80 | 2026-11-04 | SDK-03(pin 권장, 미적용) |
| SDK-03 | 권장 pin = 0.0.16(+CLI 0.2.0·sim 0.9.5): 0.0.16의 setTimeout/setInterval 중복콜백 수정이 pacing/frame-gate 경로에 해당; apply(bump+재벤더+`pack --sdk-ver 0.0.16`)는 dot 소유 | VERIFIED(결정 문서)/NOT_RUN(apply) | docs/kb/g2-sdk-version-contract-2026-11-03.md:28-31,62; docs/kb/g2-evenhub-sdk-delta-20261103.md:88-91 | 2026-11-03 | — |
| SDK-04 | g2h `app.json` min_app_version 2.2.10 = SDK 0.0.15+ floor; vendored 0.0.10 floor는 2.2.5 → 과도 pin(2.2.10 미만 폰 앱 차단); 수정안 staged(필드 제거 + `--sdk-ver 0.0.10`) | VERIFIED | data/agent-handoff/devin-q16-manifest-261104q16/REPORT.md(pack 재현 orig 137,952B==checked-in, proposed 137,920B); candidate-artifacts/g2-app-261103g2h/app.json:6 | 2026-11-04 | — |
| SDK-05 | g2h app.json 필드 전체 스키마 유효, whitelist 10 origins 중 6개 loopback/미사용 포트(폰 도달 불가) → whitelist를 https+kro.kr·LAN 18180·5173으로 축소 제안 | VERIFIED | data/agent-handoff/devin-q16-manifest-261104q16/REPORT.md(10/10 audit); candidate-artifacts/g2-app-261103g2h/app.json:9-25 | 2026-11-04 | — |
| SDK-06 | 구 candidate g2g `app.json:9`의 `"permissions": ["network"]` 문자열 배열 = 공식 객체 스키마 위반(pack 실패 조건) | VERIFIED | data/agent-handoff/devin-kb-g2-manifest-261104kb/EVIDENCE.md(repo facts); docs/kb/2026-11-04-g2-appjson-manifest-versions.md | 2026-11-04 | g2h 객체 형태로 이미 이행 |
| SDK-07 | 공식 install-tools 페이지의 "current 0.0.14/floor 2.2.9"는 npm latest보다 오래됨 → pin 근거로 금지, npm latest가 SSOT | VERIFIED | docs/kb/g2-evenhub-local-testing-2026-11-04.md:17,68-72; docs/kb/EVEN-G2-SDK-20261104.md §7; docs/kb/2026-11-04-g2-agent-quickref.md:74 | 2026-11-04 | — |
| SDK-08 | 0.0.10의 toJson은 모르는 키도 그대로 통과 → wire에 키 존재≠지원; shim(G2SdkShim.normalize*)이 strip해야 함 | VERIFIED | docs/kb/g2-sdk-version-contract-2026-11-03.md:45-56(shim.test 9/9) | 2026-11-03 | — |
| SDK-09 | `tsc --noEmit`이 main.ts:220 TS7006(event implicit any)으로 실패 → `npm run build` 실패; devin-g2y staged 2줄 수정(미적용 당시) — vitedev/distserve 빌드는 그 수정 적용 사본에서 green | VERIFIED | data/agent-handoff/devin-q16-render576-261104q16/REPORT.md(finding 3); devin-q16-vitedev-261104q16/REPORT.md(§done1); devin-q16-smoke-261104q16/REPORT.md | 2026-11-04 | 빌드 산출물 index-sFCu3iSu.js(553,231B)는 수정 적용본으로 확정·라이브 |
| SDK-10 | vendored evenhub CLI = login/init/pack/qr만 — 기기 로그는 `adb logcat` 필요(CLI에 logs 명령 없음, --help 실측) | VERIFIED | data/agent-handoff/devin-q16-userfix-261104q16/REPORT.md(실측 표) | 2026-11-04 | — |
| SDK-11 | 설치된 시뮬레이터 = 0.7.3(candidate node_modules); 최신 계약은 0.9.5 — 자동화 API 9898로 576×288 캡처 성공 | VERIFIED | data/agent-handoff/devin-q16-render576-261104q16/REPORT.md(sim section); memsync14 REPORT(sim 0.9.5 shots OK @g2x) | 2026-11-04 | — |
| SDK-12 | `package.json "type":"module"` 때문에 vendored UMD `src/g2/*.js`를 bare `node require`로 못 읽음 → 글로벌 로드 방식 필요(Vite에선 무해) | VERIFIED | data/agent-handoff/devin-q16-render576-261104q16/REPORT.md(headless note) | 2026-11-04 | — |

## 4. auth API

| id | fact | status | evidence | date | superseded-by |
|---|---|---|---|---|---|
| AUTH-01 | `GET /api/display/g2/auth` = 18180 라이브 200, 계약 `awx.g2.auth-url.v1` — "엔드포인트 없음/404"는 서버 없는 시뮬레이터 산출물 | VERIFIED | data/agent-handoff/devin-q17-authapi-261104q17/REPORT.md(endpoint table); main/java G2AuthQrController.java:37,69 | 2026-11-04 | g2k 브리프 CONTEXT의 "auth = 404" 주장(stale) |
| AUTH-02 | 응답 `phase=UNAVAILABLE`/`operationId=null`, `qrUrl=https://abandonwareai.kro.kr/chat` 폴백 — 로그인 QR 카드는 지금 동작; deep operation QR은 ApprovedManagementBinding 부트스트랩 게이트(의도된 ops 결정) | VERIFIED | data/agent-handoff/devin-q17-authapi-261104q17/REPORT.md(conclusion); ChatGptOAuthRecoveryConfiguration.java:19; ChatGptOAuthCliLoginFlow.java:26 | 2026-11-04 | — |
| AUTH-03 | `POST /api/chat/sync` 존재(GET=405 Method Not Allowed → POST 매핑 확정) | VERIFIED | data/agent-handoff/devin-q17-authapi-261104q17/REPORT.md; ChatApiController.java:1500; ChatOpenSecurityConfig.java:120 | 2026-11-04 | — |
| AUTH-04 | 클라이언트 카드 copy 결함: qrUrl 있으나 operationId null이면 "NO OPERATION" 표시 → 'SCAN TO LOGIN/OPEN CHAT LOGIN'으로 고치는 proposal.patch staged(미적용, dot 결정) | VERIFIED(설계+staged) | data/agent-handoff/devin-q17-authapi-261104q17/REPORT.md+proposal.patch(candidate-artifacts/g2-app-261103g2h/src/auth-endpoint.js cardLines) | 2026-11-04 | — |
| AUTH-05 | `/api/display/g2/auth/operations/{id}`는 라우트 존재 + 앱 레벨 404 `operation_not_found`(awx.g2.auth-url-error.v1) — missing route 아님 | VERIFIED | data/agent-handoff/devin-q17-authapi-261104q17/REPORT.md(endpoint table) | 2026-11-04 | — |
| AUTH-06 | 시뮬레이터 콘솔의 `404 /api/display/g2/auth`는 예정된 placeholder 폴백(throw 없음, 오프라인-안전) | VERIFIED | data/agent-handoff/devin-q16-render576-261104q16/REPORT.md(console 8 entries) | 2026-11-04 | — |
| AUTH-07 | `g2-auth-qr.js`(19,045B)는 서버에 존재하나 index.html이 로드하지 않음 = 서빙 경로상 dead code | VERIFIED | data/agent-handoff/devin-q16-codexrev-261104q16/REPORT.md(§A.2) | 2026-11-04 | — |

## 5. Even Hub 업로드 (.ehpk)

| id | fact | status | evidence | date | superseded-by |
|---|---|---|---|---|---|
| HUB-01 | `evenhub pack` 재현 성공: 원본 app.json → .ehpk 137,952B(check-in과 동일 크기), 수정안 → 137,920B — "min_app_version 2.2.10 kept (stricter than 2.2.5 floor)" 로그 확인 | VERIFIED | data/agent-handoff/devin-q16-manifest-261104q16/REPORT.md(verification) | 2026-11-04 | — |
| HUB-02 | create(신규 첫 빌드)·upload(이후 버전, changelog ≤500자)·promote --to beta·testers add 플로우 = 공식 문서 확인; Beta만 출시앱과 동일 동작 | VERIFIED(문서) | docs/kb/2026-11-04-g2-qr-devserve-packaging.md 단계5+실패표; data/agent-handoff/devin-kb-g2-qrflow-261104kb/EVIDENCE.md | 2026-11-04 | — |
| HUB-03 | "Codex가 G2 앱을 Even Hub에 업로드 중" — 브리프 컨텍스트 주장; 핸드오프 증거 없음 | NOT_RUN | dispatch brief CONTEXT(C:\Users\nninn\grokbot-tools\devin-dispatch\runs\20261104-170157_PASTE_DEVIN_g2k-g2-facts-ledger-261104g2k_20261104-1700_528f96e0\PROMPT.txt CONTEXT 줄); 완료 증거 미관측 | 2026-11-04 | — |
| HUB-04 | evenhub CLI 설치+로그인은 USER STEP 게이트(이전 devicelat REG 게이트 FAIL 기록: cli+credentials 부재) | VERIFIED | data/agent-handoff/DOT_MEMORY_PACK.md wave-x 줄(devicelat REG gate FAIL); docs/kb/2026-11-04-g2-qr-devserve-packaging.md 단계0 | 2026-11-04 | — |
| HUB-05 | pack 전제: app.json `entrypoint`가 빌드 폴더에 실재해야 함 — 없으면 `Entrypoint file not found` | VERIFIED(문서) | docs/kb/2026-11-04-g2-qr-devserve-packaging.md 단계5 | 2026-11-04 | — |

## 6. Codex env bugs

| id | fact | status | evidence | date | superseded-by |
|---|---|---|---|---|---|
| ENV-01 | `.codex/config.toml`의 legacy `notify=` 줄 → turn-end JSON argv >32,767 → os error 206(5h 주기 ×4 관측) — 10-31 20:20 주석 처리 적용, 이후 0건 | VERIFIED(수정+검증 완료) | data/agent-handoff/DOT_MEMORY_LOG.md:13-14(notify-206 APPLIED+verify DONE) | 2026-10-31 | "현재 버그"로는 resolved — fix로 superseded |
| ENV-02 | Codex built-in memories = OFF 확정(config.toml:184 features.memories=false, :196-199 generate/use=false, 11-01 21:10 검증) — "Codex memory not saved"의 구조적 원인 | VERIFIED | data/agent-handoff/DOT_MEMORY_PACK.md:28(memory-sync-2215 항목) | 2026-11-01 | — |
| ENV-03 | "Codex memory not saved since 11-01" 주장은 팩 파일 기준으론 stale — DOT_MEMORY_PACK.md는 11-04에도 memsync10-14 레인으로 갱신(최신 14:18/15:25) | VERIFIED | data/agent-handoff/devin-g2y-memsync14-261104g2y/REPORT.md(sha256 before/after, anchors 6/6); DOT_MEMORY_PACK.md mtime 2026-11-04 15:25 | 2026-11-04 | g2k 브리프 CONTEXT의 "since 11-01" 주장(부분 stale: built-in memories=false는 여전히 ENV-02로 참) |
| ENV-04 | "model list order bug (OAuth last)" — 인-트리 증거 이번 런에서 미발견 | NOT_RUN | dispatch brief CONTEXT(동 PROMPT.txt); data/agent-handoff·docs/kb grep 0건(2026-11-04) | 2026-11-04 | — |
| ENV-05 | 18180 elevated PID 33568 restart-block(→404)는 recover18180 재기동(15:31, PID 20792)으로 해소, v7 페이지 라이브 | VERIFIED | data/agent-handoff/devin-q16-codexrev-261104q16/REPORT.md(§A timeline); devin-q17-applyhub-261104q17/REPORT.md(live probes) | 2026-11-04 | DOT_MEMORY_PACK의 PID 33568/404 줄(그 시점 기록, 이후 해소) |
| ENV-06 | devguard merge(08:21, candidate-only)·g2-auth-qr.js(미참조)·G2AuthQrController(서버 엔드포인트)는 행 원인 아님 — 구조적 갭(배포 대상)이 원인 | VERIFIED | data/agent-handoff/devin-q16-codexrev-261104q16/REPORT.md(§not-the-cause) | 2026-11-04 | — |

## 7. 기타 관측 (보조)

| id | fact | status | evidence | date | superseded-by |
|---|---|---|---|---|---|
| MISC-01 | 빌드된 SDK 앱 자체는 정상: bridge init→createStartUpPageContainer→4분할 이미지 push, 첫 화면 QR 카드 576×288 모노로 시뮬레이터 렌더 | VERIFIED | data/agent-handoff/devin-q16-render576-261104q16/REPORT.md+glasses_sim.png+headless_stats.json | 2026-11-04 | — |
| MISC-02 | 공개 사이트 TLS leaf 만료 = 2027-01-09(이전 브리프의 "11-21"은 stale) | VERIFIED | data/agent-handoff/devin-q16-cors-261104q16/REPORT.md(check 3)+evidence.log | 2026-11-04 | "expires 11-21" 주장 |
| MISC-03 | 머신 IP = LAN 182.228.190.57 / Tailscale 100.121.237.121(둘 다 whitelist 후보 기록); 5173/5175에 상주 리스너 없었음(q16 시점) | VERIFIED | data/agent-handoff/devin-q16-userfix-261104q16/REPORT.md; devin-q16-codexrev-261104q16/REPORT.md(port probes) | 2026-11-04 | — |
| MISC-04 | `docs/kb/INDEX.md`에 g2 KB 8행 추가(27-34행) + 본 원칙 문서들 신규 — quickref 레인이 반영 | VERIFIED | data/agent-handoff/devin-kb-quickref-261104kb/REPORT.md+EVIDENCE.md | 2026-11-04 | — |
| MISC-05 | g2-route.json:17 자체 기술 "devin-g2d-webseam STAGE ONLY 프리뷰 seam" — preview 성격 문서화 확인 | VERIFIED | data/agent-handoff/devin-q16-qrurl-261104q16/REPORT.md(what page does) | 2026-11-04 | — |
| MISC-06 | `textContainerUpgrade` ID/name 불일치 = 무음 no-op; rebuild는 menuObject 생략 시 메뉴 클리어; shutDownPageContainer(1)는 root에서 필수(QA 거절) | VERIFIED(문서) | data/agent-handoff/devin-kb-g2-sdkapi-261104kb/EVIDENCE.md(key claims); docs/kb/2026-11-04-g2-evenhub-sdk-api-lifecycle.md | 2026-11-04 | — |
| MISC-07 | 실기 한글 렌더(글리프 범위) = 공식 "한국어 지원" 선언만, 글리프 표 없음 → 실기 probe 필요 | NOT_RUN | docs/kb/g2-display-specs.md:95,134 | 2026-11-03 | — |
| MISC-08 | 디바운스/더블탭 윈도·스와이프 임계 공식 스펙 없음 → 앱 레벨 권장치로 표기 | HYPOTHESIS | data/agent-handoff/devin-kb-g2-input-261104kb/EVIDENCE.md(NOT_RUN); docs/kb/2026-11-04-g2-input-events.md | 2026-11-04 | — |

## 검증 상태·독서 범위

- 읽은 핸드오프: `data/agent-handoff/devin-q16-*` 9개(codexrev·cors·distserve·handshake·manifest·qrurl·render576·smoke·userfix·vitedev 중 REPORT/FOR_GROK 전부), `devin-q17-*` 4개, `devin-kb-*` 9개(FOR_GROK/REPORT/EVIDENCE/STATUS), 보조 `devin-g2y-memsync14`(팩 갱신 증거).
- 읽은 KB: `docs/kb/*g2*` 19파일 + `g2-display-specs.md`·`EVEN-G2-SDK-20261104.md` 등 자매 문서 — 본 표는 fact 행당 ≥1개 근거 경로.
- 이 ledger 자체의 신규 라이브 호출: 0 (문서 통합 작업). NOT_RUN 행은 명시.
- 모순 표기 관례: 576×288(개발 문서·SDK 좌표, SSOT) vs 640×350(지원 스펙, 물리 패널 추정) — dev 표면에선 GEO-01이 SSOT.
