---
title: G2 Even Hub 네트워크 whitelist + CORS — 우리 앱(kr.abandonware.g2hub 후보, live https://abandonwareai.kro.kr/assets/g2-hub/)의 실제 요구사항과 라이브 실측
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2
triggers: [g2 network whitelist, app.json network permission, CORS Even Hub, Access-Control-Allow-Origin, preflight OPTIONS, /api/chat/sync g2, /api/display/g2/auth, LMS_CORS_ALLOWED_ORIGINS, same-origin g2-hub, abandonwareai.kro.kr cors, g2hub ehpk network]
sources:
  - url: https://hub.evenrealities.com/docs/build/networking
    note: 공식 Networking — 두 게이트(①app.json network whitelist=Even측 권한, 미등재 도메인은 WebView 밖으로 나가기 전 차단 ②브라우저 CORS=WebView 엔진 표준 CORS); "The whitelist is not a CORS bypass"; 항목=origin 하나씩 전체 기술(bare host/와일드카드 불가); "HTTPS in production"; preflight는 custom header/JSON/non-GET 시 필요, 최소 ACAO (+Allow-Methods/Allow-Headers/Max-Age); 디버그 체크리스트 whitelist→ACAO→preflight→curl (Last updated 2026-06-11, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/ship/packaging
    note: 공식 Packaging — permissions 객체 배열 스키마(name/desc/whitelist는 network 객체 내부 키) (기존 KB 2026-11-04-g2-appjson-manifest-versions.md §2 인용, T1)
  - url: https://hub.evenrealities.com/docs/test/local-testing
    note: 공식 Local Testing — QR 사이드로드 dev는 URL 하나만 전달, manifest 검증·권한 프롬프트 skip → dev 모드 whitelist 게이트 없음 (기존 KB 2026-11-04-g2-webview-origin-rules.md 인용, T1)
  - url: candidate-artifacts/g2-app-261103g2h/app.json
    note: repo — network permission 객체 + whitelist 10개 origin (lines 9-24), https://abandonwareai.kro.kr = line 14 (본문 확인 2026-11-04, repo)
  - url: candidate-artifacts/g2-app-261103g2h/src/g2/g2-app.js
    note: repo — apiBase 해소 순서 ?api>localStorage>same-origin('')(L26), syncEndpoint(L40), authEndpoint(L42), DEFAULT_PUBLIC_ORIGIN(L17) (본문 확인 2026-11-04, repo)
  - url: candidate-artifacts/g2-app-261103g2h/src/g2/g2-core.js
    note: repo — /api/chat/sync POST, JSON body + X-Budget-Ms + Idempotency-Key + credentials:'same-origin' (L272-281) → cross-origin이면 non-simple → preflight 필수 (본문 확인 2026-11-04, repo)
  - url: candidate-artifacts/g2-app-261103g2h/src/auth-endpoint.js
    note: repo — /api/display/g2/auth GET, Accept:application/json + credentials:'same-origin' (L36-39) → simple request, preflight 불필요하나 ACAO 필요 (본문 확인 2026-11-04, repo)
  - url: main/java/com/example/lms/security/ChatOpenSecurityConfig.java
    note: repo — CORS bean: allowedOrigins=LMS_CORS_ALLOWED_ORIGINS 기본 빈값(L150-154,263-277), allowedHeader/Method="*"·credentials 기본 false; main/resources에 기본값 0건 (본문 확인 2026-11-04, repo)
  - url: main/java/com/example/lms/display/g2/G2AuthQrController.java
    note: repo — checkMutation: 변경 요청은 Origin same-origin 강제 + CSRF 토큰 필수(L118-138) → cross-origin mutation 구조적 불가 (본문 확인 2026-11-04, repo)
---

# G2 네트워크 whitelist + CORS (우리 앱 기준, 2026-11-04)

## TL;DR (Codex용, 한국어)

- G2 outbound fetch는 **두 게이트 전부** 통과해야 함: ① app.json `network.whitelist`(Even측, 미등재 도메인은 요청 자체 차단) ② 서버 CORS `Access-Control-Allow-Origin`(WebView가 응답을 버림) — whitelist는 CORS 면제가 아님 [1].
- 우리 앱이 치는 API 2개: `POST /api/chat/sync`(JSON+X-Budget-Ms+Idempotency-Key → cross-origin이면 **preflight 필수**), `GET /api/display/g2/auth`(simple GET → ACAO만 필요) [5][6][7].
- **라이브 실측(2026-11-04)**: 외부 origin preflight → **403+ACAO 없음**, GET auth → 200이나 ACAO 없음 → 오늘 기준 cross-origin은 불가, **same-origin만 확실**(페이지도 abandonwareai.kro.kr 서빙, 이미 live).
- `https://abandonwareai.kro.kr`는 whitelist에 이미 등재(app.json:14) → .ehpk에서도 Even측 게이트는 통과. 남는 게이트는 서버 CORS뿐(env `LMS_CORS_ALLOWED_ORIGINS` 기본 빈값).
- QR 사이드로드 dev는 manifest 미전달 → whitelist 게이트 없음 [3]. cross-origin 모드가 정말 필요하면 서버 CORS+preflight 경로를 별도 결정해야 함(§5).

## 1. 우리 앱이 실제로 치는 요청 (file:line)

| 요청 | 메서드·헤더 | 근거 | CORS 분류 |
|---|---|---|---|
| `POST {apiBase}/api/chat/sync` | `Content-Type: application/json`, `X-Budget-Ms`, `Idempotency-Key`, `credentials:'same-origin'` | `src/g2/g2-core.js:272-281`, endpoint 해소 `src/g2/g2-app.js:40` | **non-simple** → cross-origin이면 OPTIONS preflight 필수 [1] |
| `GET {authBase}/api/display/g2/auth` | `Accept: application/json`, `credentials:'same-origin'` | `src/auth-endpoint.js:36-39`, endpoint `g2-app.js:42` | simple request → preflight 없지만 응답에 ACAO 필요 |
| 페이지 자체 | — | `main/resources/static/assets/g2-hub/index.html:30` (live 번들) | 페이지 로드는 whitelist 대상 아님 [4] |

- `apiBase` 기본값 = `''` = **same-origin** (`?api=` > localStorage `awx.g2.apiBase` > `''`, `g2-app.js:19,26`). 라이브 페이지(`https://abandonwareai.kro.kr/assets/g2-hub/index.html`)에서 실행되면 두 API 모두 same-origin → CORS 자체가 발생하지 않는다.
- `credentials:'same-origin'` → cross-origin에서는 쿠키를 아예 안 보낸다. `LMS_CORS_ALLOW_CREDENTIALS`와 무관.
- 로그인 QR용 `DEFAULT_PUBLIC_ORIGIN='https://abandonwareai.kro.kr'`는 QR payload 전용이며 fetch 대상이 아니다 (`g2-app.js:17,30-31`).

## 2. 게이트 ① — app.json network whitelist (Even측) [1][2]

- 형식: origin 하나씩 전체 기술(`https://api.example.com`), bare hostname·와일드카드 불가. 프로덕션은 HTTPS.
- 현재 후보 상태 — `candidate-artifacts/g2-app-261103g2h/app.json:9-24`:
  - `"name":"network"`, `desc` 있음, `whitelist` 10개 origin (lines 13-23).
  - **`https://abandonwareai.kro.kr` = line 14** → 공개 API origin 이미 등재됨.
  - 나머지 8개 = `127.0.0.1`/`localhost`/`182.228.190.57` + 포트 18180/5173/5175 — 폰에서 도달 불가한 loopback·LAN http 항목 (정리 필요 여부는 기존 KB `2026-11-04-g2-appjson-manifest-versions.md` §6·§8이 이미 지적 — 여기서는 링크만).
- **QR 사이드로드(dev/Prototype)는 manifest가 폰에 안 간다** → whitelist 게이트 자체가 없다. whitelist는 `evenhub pack` 이후(.ehpk/Private/Beta)부터 실효 [3].
- 주의: 지시서의 package_id `kr.abandonware.g2hub`와 실제 `app.json:2`(`com.example.g2app261103g2h`)가 다름 — name "G2 demo-1 App"·version 0.2.0은 일치. **package_id 정정은 확인 필요**(이 문서 범위 밖).

## 3. 게이트 ② — 서버 CORS (코드 + 라이브 실측)

### 코드 상태

- `ChatOpenSecurityConfig.java:263-277`: `corsConfigurationSource()` — `addAllowedHeader("*")`, `addAllowedMethod("*")`, `allowCredentials` 기본 **false**, allowedOrigins = `lms.cors.allowed-origins`/`LMS_CORS_ALLOWED_ORIGINS` + patterns `LMS_CORS_ALLOWED_ORIGIN_PATTERNS` (L147-154). `main/resources`에 기본값 없음(grep 0건) → **env 미설정이면 허용 origin 0개 = 사실상 same-origin 전용**.
- `G2AuthQrController.java:118-138` `checkMutation`: 변경성 요청은 ①`Sec-Fetch-Site: cross-site` 거부 ②`Origin`이 있으면 scheme+host+port 동일 강제 ③CSRF 토큰 필수 → **cross-origin mutation은 설계상 불가**(CORS와 무관).
- `ChatOpenSecurityConfig.java:129-144` `sameOrigin()`(InterviewDemoFilter 내부, demo.interview.enabled 시 로컬 대역 전용): non-read 요청에 cross-site Origin → 403.

### 라이브 실측 (2026-11-04 ~19:05 KST, GET·HEAD 포함 총 3회)

| probe | 결과 |
|---|---|
| `OPTIONS https://abandonwareai.kro.kr/api/chat/sync` (Origin `http://192.168.50.10:5175`, ACRM POST, ACRH `content-type,x-budget-ms,idempotency-key`) | **403 Forbidden**, `Vary: Origin/ACRM/ACRH`, **ACAO 없음** — Spring `DefaultCorsProcessor`가 허용 origin 불일치 preflight를 거절한 시그니처 |
| `GET https://abandonwareai.kro.kr/api/display/g2/auth` (동일 Origin) | **200 OK** `application/json`, **ACAO 없음** → WebView cross-origin fetch는 응답 본문을 JS에 넘기지 못함 |
| `HEAD https://abandonwareai.kro.kr/assets/g2-hub/index.html` | **200 OK**, 1135B, Caddy 경유, Last-Modified 당일 — same-origin 페이지 이미 서빙 중 |

판정: **공개 서버는 현재 어떤 외부 origin도 CORS 허용하지 않는다**(preflight 403 + 응답 ACAO 부재). same-origin 배포만 동작.

## 4. 경로별 판정

| 경로 | 페이지 origin → API | whitelist 필요 | CORS 필요 | 오늘 동작 |
|---|---|---|---|---|
| QR dev → 공개 페이지 (`https://abandonwareai.kro.kr/assets/g2-hub/`) | same-origin | 해당 없음(dev) | 불요 | **예(권장)** |
| QR dev → LAN vite (`http://<pc-ip>:5175`), apiBase=`https://abandonwareai.kro.kr` | cross-origin | 해당 없음(dev) | 필요(현재 403/무ACAO) | 아니오 |
| .ehpk 패키지(`app.json` 실효) → `https://abandonwareai.kro.kr` | (WebView origin 불명 — 확인 필요) | 등재됨(line 14) | 페이지가 non-same-origin이면 필요 | whitelist PASS, CORS 실기 NOT_RUN |
| 패키지 → loopback/LAN 항목 | — | 등재됐으나 폰 도달 불가 | — | 불가(항목 무의미) |

## 5. cross-origin이 정말 필요하면 (결정 사항 — 이 문서는 변경 없음)

`?api=https://abandonwareai.kro.kr`나 별도 API 호스트로 가려면 서버에 둘 다 필요:
1. `LMS_CORS_ALLOWED_ORIGINS`(또는 patterns)에 페이지 origin 등록 — ACAO·preflight 허용. `allowedHeader/Method`는 이미 `"*"`라 별도 조정 불필요.
2. `POST /api/chat/sync` preflight(OPTIONS)가 CORS processor를 통과하면 됨 — 단 controller급 mutation 게이트(`checkMutation` 계열, CSRF+same-origin Origin)가 붙은 경로는 CORS를 열어도 cross-origin POST는 구조상 차단될 수 있음 → 대상 엔드포인트별 실기 확인 필요.

권장(기존 KB 판정과 동일): **same-origin 유지** — 방화벽 0·CORS 0·whitelist 무관, 이미 live로 검증됨.

## 6. 확인 필요 / NOT_RUN

- .ehpk 내부 페이지의 WebView origin 값(스킴/host) — 공식 문서에 명문 없음, 실기/시뮬레이터 관측 NOT_RUN.
- package_id 정정(`kr.abandonware.g2hub` 지시 vs `com.example.g2app261103g2h` 실제).
- `POST /api/chat/sync`에 cross-origin 경로를 열 경우 CSRF/mutation 게이트 통과 여부 — 코드상 추가 게이트 존재, 실측 NOT_RUN.
- 실기(폰+안경)에서 QR dev 모드 whitelist 강제 유무 — 문서 구조상 없음으로 읽으나 실기 미확인(기존 KB와 동일 NOT_RUN).

## 관련 KB (중복 기술 안 함 — 링크만)

- `docs/kb/2026-11-04-g2-webview-origin-rules.md` — QR dev origin 규칙·로딩 오버레이.
- `docs/kb/2026-11-04-g2-appjson-manifest-versions.md` — permissions 스키마·pack 검증·whitelist 문법.
- `docs/kb/2026-11-04-g2-evenhub-upload.md`, `docs/kb/g2-evenhub-local-testing-2026-11-04.md` — 업로드·로컬 테스트 플로우.

웹: W3_TECH · webfetch 1(networking 본문 재확인) · 라이브 probe 3(OPTIONS 1+GET 1+HEAD 1, 401/403 재시도 없음) · 출처 9(T1 3, repo 6) · 모순 없음(지시서 package_id 불일치 1건 기록)
