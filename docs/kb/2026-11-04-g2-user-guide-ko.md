---
title: G2 우리 앱("G2 demo-1 App" v0.2.0) 사용자 가이드 — 설치·실행·조작·문제시 (안경에서 쓰는 법, 한국어)
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2
app: g2-app-261103g2h / live https://abandonwareai.kro.kr/assets/g2-hub/index.html
triggers: [g2 사용자 가이드, G2 사용법, g2 user guide, G2 앱 쓰는 법, G2 demo-1 App, g2-hub, 안경에서 앱, tap next, 2xtap exit, 더블탭 종료, AUTH LOGIN, SCAN TO LOGIN, HANGUL 페이지, ERROR tap to retry, kr.abandonware.g2hub, com.example.g2app261103g2h, Private builds 실행, G2 한국어 가이드]
sources:
  - url: https://hub.evenrealities.com/docs/test/private-testing
    note: 공식 Private Testing — Me→Apps→Private builds 설치·폰 앱에서만 실행·반복 ~10초·5분 잠금 미통과 (Last updated 2026-10-09, 본문 확인 2026-11-04 본 런, T1)
  - url: https://hub.evenrealities.com/docs/reference/faq
    note: 공식 FAQ — 576×288 모노 그린 4-bit·풀스크린 이미지 갱신 ~800ms·고정 시스템 폰트·이모지 불가 (Last updated 2026-10-09, 본문 확인 2026-11-04 본 런, T1)
  - url: https://hub.evenrealities.com/docs/cli/builds
    note: 공식 CLI Builds — 새 build는 항상 Private·owner만 설치 (자매 KB 2026-11-04 본문 확인, T1)
  - path: candidate-artifacts/g2-app-261103g2h/app.json
    note: repo 실물 매니페스트 — name/version/min_app_version/permissions (T1-local)
  - path: candidate-artifacts/g2-app-261103g2h/src/g2/g2-app.js
    note: 화면 상태·설정 키·푸터 문자열·에러 페이지 (T1-local)
  - path: candidate-artifacts/g2-app-261103g2h/src/main.ts
    note: 탭/더블탭 이벤트 핸들러·HANGUL 라벨 (T1-local)
---

# G2 우리 앱 사용자 가이드 — 안경에서 쓰는 법 (2026-11-04)

## TL;DR (Codex용, 한국어)

- 이 앱("G2 demo-1 App" v0.2.0)은 **폰 Even 앱 → Me → Apps → Private builds → Install**로 넣고, **실행도 항상 폰 앱에서** 한다 — 안경 메뉴엔 Beta부터 등재 [1][3].
- 안경 화면은 2개뿐: **QR 카드(시작 화면)** ↔ **답변 페이지**. 조작은 **탭=다음**, **더블탭=종료 확인** 2개만 — 뒤로 가기·스와이프 입력은 없다.
- 답변은 `/api/chat/sync`에서 가져오며 한글은 기본 **로마자 표기**(`hangul=bitmap` 설정 시 비트맵 페이지 `HANGUL p<n>/<N>`로 표시).
- 시작 화면 QR은 아직 **placeholder**(`…/login?via=g2`) — 실제 로그인 생산자 엔드포인트가 없을 때 `AUTH LOGIN` 표시; `/api/display/g2/auth`가 살아 있으면 `AUTH LIVE`로 바뀐다.
- 잠금 후 앱이 사라지는 건 정상(Private는 5분 잠금 테스트 미통과) — 폰 앱에서 다시 실행하면 된다 [1].

## 0. 무엇이 필요한가

- Even Realities **G2 안경** + 페어링된 폰 + **Even Realities 폰 앱**(버전 ≥ `2.2.10` — 낮으면 앱이 열리는 순간 차단된다).
- 폰 앱에서 **Developer Mode**가 켜져 있어야 Private builds 메뉴가 보인다 (개발자 계정 등록은 자매 KB 참조).
- 우리 앱 build가 dev 포털에 업로드돼 있어야 하고, **올린 사람 본인 계정**으로 로그인한 폰에서만 설치된다 — 다른 사람 폰엔 Beta 테스터 경로가 필요 [1][3].
- 답변 기능은 우리 서버 `https://abandonwareai.kro.kr`가 살아 있어야 한다 (`app.json` network whitelist 1순위, `app.json:14`).

## 1. 설치 (최초 1회 + 업데이트 때)

1. PC에서 `.ehpk`를 만들어 dev 포털/CLI로 업로드 (우리 산출물 `candidate-artifacts/g2-app-261103g2h/g2-app-261103g2h.ehpk`, 137,952B). 같은 version 재업로드는 거절 — version bump 필요 (자매 KB).
2. 폰: Even Realities 앱 → **Me → Apps → Private builds** → 목록에서 **"G2 demo-1 App"** → **Install** [1].
3. 몇 초 안에 안경으로 전달되고, 폰에서 실행하면 실제 부트 시퀀스로 뜬다. 1회 순환 약 10초 [1].
- 권한 프롬프트는 설치/실행 시점이 아니라 **network API 첫 호출 시점**(답변 가져오기 첫 탭)에 뜬다 [1].

## 2. 실행 — 폰에서만

- **Private build는 안경 메뉴에 등재되지 않는다** — 실행은 매번 폰 앱의 Private builds에서 연다 [1]. 안경에서 직접 켜려면 Beta 승격 필요.
- 폰 화면엔 `Companion app is running. Check the glasses display.` 한 줄만 보인다 — 실제 화면은 안경 쪽 (`main/resources/static/assets/g2-hub/index.html:33`).
- 폰이 백그라운드/잠금으로 가면 WebView가 suspend되어 화면이 얼 수 있다 — Private는 5분 잠금 테스트를 통과하지 못하며 이는 **정상 거동**. 폰 앱에서 다시 실행 [1].

## 3. 화면과 조작 (전부 — 2버튼이 다임)

화면은 `auth`(QR 카드)와 `answer`(답변 페이지) 두 상태뿐 (`g2-app.js:74`).

| 지금 화면 | 보이는 것 | 탭 1회 | 더블탭 |
|---|---|---|---|
| auth | QR 카드 + 상태줄 `AUTH LOGIN - tap for answer - 2xtap exit` (`g2-app.js:94`) | `/api/chat/sync`로 질문 전송 → 답변 첫 페이지 (`g2-app.js:122-125`) | 시스템 종료확인 대화상자 (`main.ts:224-227`) |
| answer 중간 | 본문 + 푸터 `- p<n>/<N> tap=next 2xtap=exit` (`g2-app.js:115-116`) | 다음 페이지 (`g2-app.js:127-130`) | 종료확인 대화상자 |
| answer 마지막 | 본문 + 푸터 | auth 화면으로 복귀, page=0 (`g2-app.js:131-133`) | 종료확인 대화상자 |

- **뒤로 가기 없음**: 스와이프·길게 누름·R1 링 소스 구분 모두 미처리 — 연타하면 페이지가 그대로 여러 장 넘어간다 (자매 input-mapping KB).
- 답변에 한글이 있으면 기본은 **로마자 변환 텍스트**(`hangul` 기본 `romanize`, `g2-app.js:36-37`); `hangul=bitmap`이면 비트맵 이미지 페이지 + 라벨 `HANGUL p<n>/<N> tap=next 2xtap=exit` (`main.ts:170`).
- 에러 시 답변 자리에 `ERROR <code> - tap to retry` 페이지 — 탭이 재시도 (`g2-app.js:148`).
- 안경 표시는 576×288 모노 그린, 고정 시스템 폰트, 이모지/컬러 불가 — 글자가 단순해 보이는 건 하드웨어 사양이다 [2].

## 4. 화면 글자 해석 (상태줄/카드 라벨)

| 표시 | 뜻 | 근거 |
|---|---|---|
| `AUTH LOGIN - tap for answer - 2xtap exit` | 로그인 생산자 엔드포인트 미응답 — QR은 placeholder `https://abandonwareai.kro.kr/login?via=g2` | `g2-app.js:16-17,94` |
| `AUTH LIVE <code> - tap for answer - 2xtap exit` | `/api/display/g2/auth` 응답 성공 — 진짜 로그인 QR 카드 표시 중 | `auth-endpoint.js:69` |
| `SCAN TO LOGIN` / `EXPIRES mm:ss` | live 카드: QR 스캔 유도 + 남은 유효시간 | `auth-endpoint.js:28-32` |
| `OPEN TO LOGIN` / `NO OPERATION` | 엔드포인트는 살았는데 operationId 없음 | `auth-endpoint.js:25` |
| `- p<n>/<N> tap=next 2xtap=exit` | 텍스트 답변 페이지 n/N | `g2-app.js:115-116` |
| `HANGUL p<n>/<N>` | 한글 비트맵 페이지 | `main.ts:170` |
| `ERROR <code> - tap to retry` | 서버 응답 실패 — 코드별 원인 §6 | `g2-app.js:148` |

## 5. 설정 바꾸기 (개발용 — URL 파라미터/localStorage)

dev QR로 여는 페이지라면 주소 뒤에 붙인다; 설치된 build에선 localStorage 키가 우선순위를 가진다
(`?api=` > `awx.g2.apiBase` > same-origin) (`g2-app.js:21-48`).

| 키 (쿼리 / localStorage) | 기본값 | 하는 일 |
|---|---|---|
| `?api=` / `awx.g2.apiBase` | same-origin | API 베이스 — 답변은 `<api>/api/chat/sync`, auth는 `<authbase>/api/display/g2/auth` (`g2-app.js:40,42`) |
| `?q=` / `awx.g2.question` | `G2 status: give me the latest answer summary.` (`g2-app.js:15`) | 안경에서 보내는 질문 문구 |
| `?hangul=` / `awx.g2.hangul` | `romanize` | `bitmap`이면 한글 비트맵 렌더 (`g2-app.js:36-37`) |
| `?login=` / `awx.g2.loginUrl` | `<origin>/login?via=g2` | QR payload URL |
| `?auth=` / `awx.g2.authLabel` | `LOGIN` | 상태줄 라벨 |
| `?authbase=` / `awx.g2.authBase` | apiBase | auth 엔드포인트 베이스 |

- localStorage는 업데이트를 살아남고 **앱 uninstall 시에만 삭제** — 설정 초기화가 목적이면 재설치 (자매 KB).

## 6. 문제시 — 증상별

| 증상 | 원인·조치 | 근거 |
|---|---|---|
| Private builds에 앱이 없음 | 업로드한 계정과 폰 로그인 계정 불일치(owner 귀속), Developer Mode 미해금, 폰 앱 구버전 → 앱 재기동·계정 확인 | [1][3] |
| 앱이 안 열리고 업데이트 요구 | 폰 Even 앱 버전 < `min_app_version 2.2.10` (`app.json:6`) → 폰 앱 업데이트 | 자매 KB |
| Install했는데 안경이 검은 화면 | bridge handshake 문제 — 공식 실패표 1순위; 우리 코드는 `await waitForEvenAppBridge()` 정상(`main.ts:32`) → 재실행, 반복되면 개발 로그 | [1] |
| QR을 찍어도 로그인이 안 됨 | `AUTH LOGIN` 상태면 QR이 **placeholder** — 로그인 생산자 엔드포인트 미구현 시 정상. `AUTH LIVE`가 떠야 진짜 QR | `g2-app.js:16`, `auth-endpoint.js:69` |
| `ERROR <code>` + tap to retry | `/api/chat/sync` 실패 — `no-result`/`auth-blocked`/네트워크 계열. whitelist 확인(`app.json:13-23`), 서버 live 여부, 탭으로 재시도 | `g2-app.js:40,148` |
| 답변이 영어/로마자로 나옴 | 한글 기본 정책 `romanize` — `hangul=bitmap`이면 비트맵으로 표시 가능 | `g2-app.js:36-37` |
| 탭해도 페이지가 안 넘어감/확 넘어감 | 디바운스 없음 — 천천히 한 번씩 탭. BLE 지터 시 이중 해석 가능(실기 확인 필요) | input-mapping KB |
| 폰 잠금/다른 앱 갔다 오면 화면 없음 | WebView suspend 정상 — 폰 앱에서 재실행 | [1] |
| 새 버전을 올렸는데 목록이 옛날 | 같은 version 재업로드 거절(exit 4) 또는 draft 캐시 — version bump + `--new-draft`, 폰 앱 재기동 | 자매 KB |

## 7. NOT_RUN / 확인 필요

- 실기 G2에서의 설치→실행→탭 순환 전체 **NOT_RUN** (리서치 문서 작업, 실기 미보유).
- repo `package_id com.example.g2app261103g2h` (`app.json:2`) vs 배포 명칭 `kr.abandonware.g2hub` 불일치 — 설치 목록에 보이는 실제 ID **확인 필요**.
- `/api/display/g2/auth` live 상태(`AUTH LIVE` 전환) 실기 미검증.
- 연타 디바운스 없음 → 실기 BLE 지터에서 페이지 스킵 여부 실측 필요.

## 8. 자매 KB (중복 기술 금지 — 상세는 링크)

- `docs/kb/2026-11-04-g2-private-build-install-update.md` — 설치/업데이트/재설치/캐시 전체.
- `docs/kb/2026-11-04-g2-input-mapping-ourapp.md` — 입력→동작 매핑 전체 표·미처리 이벤트.
- `docs/kb/2026-11-04-g2-beta-testers.md` — 남의 폰에 깔아주려면(Beta 테스터).
- `docs/kb/2026-11-04-g2-network-whitelist-cors.md` — whitelist/CORS 요구사항.
- `docs/kb/2026-11-04-g2-display-battery-latency-limits.md` — 배터리·지연·타임아웃 운영 한계.
- `docs/kb/g2-evenhub-local-testing-2026-11-04.md` — dev QR 사이드로드(설치 없이 시험).
- `docs/kb/2026-11-04-g2-sdk-cheatsheet-ourapp.md` — 우리 앱이 부르는 SDK 호출 표.

웹: fetch 2(T1 공식 2 본문확인 본 런) · 출처 6(URL 3 + repo 3) · 라이브 API 호출 0회 · 모순 1건(package_id repo vs 배포 명칭 — 확인 필요 표기)
