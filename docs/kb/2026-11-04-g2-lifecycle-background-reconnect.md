---
title: G2 앱 수명주기 — 폰 백그라운드/잠금 → WebView suspend·회수 → 재연결(재기동) 시 우리 앱(kr.abandonware.g2hub v0.2.0)이 할 일
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2
triggers: [g2 lifecycle, g2 background, 폰 잠금, 백그라운드 WebView, WKWebView jetsam, Android suspend, WebView 회수, 재연결, relaunch, cold start, localStorage persist, 5분 잠금 테스트, QR 재스캔, lock screen, app relaunch, g2hub, sessionId 소실]
sources:
  - url: https://hub.evenrealities.com/docs/build/background-lifecycle
    note: 공식 Background & Lifecycle — iOS WKWebView 생존 vs Android suspend·프로세스 회수 표, localStorage만 항상 생존, "Android suspend = cold start 취급" WARNING, Beta 잠금 테스트의 존재 이유 (Last updated 2026-06-22, 본문 fetch 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/test/beta-testing
    note: 공식 Beta Testing — 5분 잠금 테스트가 QA 5점 체크 #1, Private은 잠깐 생존하나 5분 못 버팀, Local Testing은 잠금 즉시 사망 (검색 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/test/local-testing
    note: 공식 Local Testing — 폰 백그라운드 즉시 WebView suspend + dev WebSocket 사망 + 복귀 blank → QR 재스캔이 정상 복구, "Even 버그 아님" 명시 (검색 본문 확인 2026-11-04, T1)
  - url: https://github.com/even-realities/everything-evenhub/issues/16
    note: 공식 이슈 트래커(open, 2026-07-09 생성) — iOS 백그라운드 메모리 압력 시 WKWebView content process jetsam → 영구 백지 + host reload 부재, 문서 "iOS clean" 주장과의 모순이 이슈 본문에 지적됨 (검색 본문 확인 2026-11-04)
  - url: https://support.evenrealities.com/hc/en-us/articles/14309475255183-Known-Issues
    note: 공식 Support Known Issues #013(Fixed) — Android 백그라운드 프로세스 종료: 재오픈 시 resume 아닌 reload + 안경 연결 끊김; 사용자 조치 = Even App 백그라운드 잠금 + 배터리 "background usage 허용" (검색 본문 확인 2026-11-04)
  - url: https://hub.evenrealities.com/docs/build/page-lifecycle
    note: 공식 Page Lifecycle — create 1·update 2·shutdown 1 메서드 표, create 결과코드 0~3, root는 shutDownPageContainer(1) 필수 (Last updated 2026-08-25, 본문 fetch 확인 2026-11-04, T1)
---

# G2 수명주기 — 폰 백그라운드/잠금 → WebView 죽음 → 재연결

범위: **앱(호스티드 WebView) 수준의 수명주기**만. SDK 호출 순서·이벤트 enum·페이지 컨테이너
계약은 `docs/kb/2026-11-04-g2-evenhub-sdk-api-lifecycle.md`가 이미 커버 — 링크만.

## TL;DR (Codex용, 한국어)

1. 우리 앱 = Even 폰앱이 호스팅하는 WebView — 폰 잠금/앱 전환 시 OS가 suspend·회수하고, 회수되면 **JS 인메모리 전부 소실 = cold start**; `localStorage`만 항상 생존 [1].
2. 생존 여부는 빌드 모드가 가른다: Local Testing(QR) = 잠금 즉사, **Private(현재 우리 빌드) = 5분 못 버팀**, Beta/정식만 5분 잠금 생존이 통과 기준 [2][3].
3. iOS는 문서상 "clean"이나 공식 이슈 #16이 jetsam → 영구 백지 + host 무reload를 실증 — 백지 복구는 **글라스 메뉴/앱 메뉴에서 수동 재실행뿐**(앱이 스스로 못 고침) [4].
4. 재연결 = 매 페이지 로드와 동일: `main.ts:32` bridge 재attach → `main.ts:37` localStorage 설정 복원 → `main.ts:212` 항상 auth 화면부터 — sessionId·답변 페이지·비트맵은 전부 인메모리라 소실(계약 위반 아님, UX 격차로 기록).
5. 우리 앱은 WebSocket·`audioControl`·location 미사용(fetch만) → 재연결 전용 코드 불필요; in-flight fetch 실패는 ERROR → tap 재시도로 커버 (`g2-core.js:194-195,272`).

## 1. 상태 전이 표 (호스트·빌드 모드별)

| # | 트리거 | 호스트 동작 | 우리 앱 관측 결과 | 근거 |
|---|---|---|---|---|
| S1 | 폰 잠금/앱 전환 — Local Testing(QR dev) | WebView 즉시 suspend, dev WebSocket 사망 | 복귀 시 blank → **QR 재스캔이 정상 복구**(Even 버그 아님) | [3], KB QR-14 |
| S2 | 폰 잠금 — Private build(**현재 우리**) | 잠깐 생존하나 5분 미달 → 죽음 | 잠금 5분 테스트 통과 불가 = 알려진 리밋 | [2] |
| S3 | 폰 잠금 — Beta/published | 5분 잠금 생존이 QA 게이트 #1 | 언락 시 상태·화면 유지 기대 | [2] |
| S4 | Android 백그라운드 + 메모리 압력 | Chromium WebView 프로세스 회수 | 인메모리 전소실 → 재기동 = cold start; 재오픈은 resume 아닌 **reload** | [1][5] |
| S5 | iOS 백그라운드 + 메모리 압력 | WKWebView content process jetsam; host reload 없음(open) | **영구 백지**, 템플 탭은 내장 대시보드로 — 수동 재실행만 복구 | [4] |
| S6 | 재실행(앱 메뉴/글라스 메뉴) | 새 WebView 로드 → SDK init부터 재개, `evenAppLaunchSource` 1회 푸시 | `main.ts` 전체 재평가 → auth 화면 cold start | [1] + `main.ts:32,212` |
| S7 | 루트 더블탭 | `shutDownPageContainer(1)` → 시스템 종료 확인 다이얼로그 | 우리 구현 정상 (`main.ts:224-226`) | [6] + main.ts |
| S8 | 호스트 측 종료 통지 | SYSTEM_EXIT(7)/ABNORMAL_EXIT(6) sysEvent | `unsubscribe()` 후 종료 (`main.ts:238-239`) | SDK KB + main.ts |
| S9 | FOREGROUND_ENTER(4)/EXIT(5) | **컨텍스트 메뉴** 오픈/클로즈 — 앱 teardown 아님 | 우리는 무시 = 정답(teardown 금지) | input-events KB |

## 2. 백그라운드/잠금에서 살아남는 것 vs 죽는 것 (공식 표 [1])

| 자원 | 백그라운드/잠금 시 | 비고 |
|---|---|---|
| `localStorage` | **항상 생존**(디스크 영속) | 잃으면 안 되는 상태는 여기로 |
| 인메모리 JS 상태 | iOS 생존(문서 기준) / Android suspend 시 소실 | 재기동 시 localStorage에서 재도출 |
| 열린 WebSocket | iOS 대체로 유지 / Android suspend 시 대체로 단절 | close 이벤트 처리 + 재기동 시 재접속 |
| `audioControl(true,…)` 캡처 | suspend 시 정지 | 포그라운드에서 같은 `AudioInputSource`로 재개 |
| `startAppLocationUpdates` | suspend 시 정지 | 포그라운드 재무장; 캐시 좌표는 localStorage 활용 |

공식 WARNING: **Android suspend는 "앱이 cold start"로 취급** — 중요 상태는 localStorage에
즉시 persist하고 relaunch에서 인메모리를 재구성하라 [1]. iOS "clean" 주장은 이슈 #16과
모순(§4)이므로 양쪽 다 견디는 코드가 안전 [4].

## 3. 재연결(릴리치) 시 우리 앱이 해야 할 것 — 현재 상태 대조

| 항목 | 공식 권고 | 우리 앱 현재 | 판정 |
|---|---|---|---|
| bridge 재attach | 매 페이지 로드마다 `waitForEvenAppBridge` → `createStartUpPageContainer` 정확히 1회 | `main.ts:32` `attachWithGuard(waitForEvenAppBridge(),…)` → `main.ts:119` create, `main.ts:212` 로드마다 실행 | **충족** |
| silent blank 방어 | bridge 영구 pending 대비 가이드 | `g2-devguard.js:100-127` 3s 타임아웃→한국어 가이드, 늦은 attach 시 가이드 제거 | **충족** |
| 설정 persist | 중요 상태 localStorage | `g2-app.js:19-36` `awx.g2.apiBase/loginUrl/question/authLabel/authBase/hangul` 6키 영속, `main.ts:37` 매 로드 복원 | **충족** |
| 런타임 상태 persist | 세션·페이지 등도 localStorage 후보 | `g2-app.js:72-83` screen/pages/page/sessionId/rawAnswer/bitmap 전부 인메모리; `g2-core.js:206-214` client phase·sessionId·submittedMessage 인메모리 | **격차** — 재기동 시 항상 auth 화면·세션 새로 시작. QR-로그인 앱 특성상 치명 아님, Beta 전 개선 후보 |
| WebSocket 재접속 | close 처리 + relaunch 재접속 | **해당 없음** — 통신은 `fetch` 1회성 (`g2-core.js:194-195,272`); in-flight 실패 → phase ERROR → tap 재시도 (`main.ts:229-234`, `g2-app.js:148`) | **해당 없음** |
| audioControl 재무장 | 포그라운드 복귀 시 재개 | 미사용 | 해당 없음 |
| location 재무장 | 포그라운드 복귀 시 재무장 | 미사용 | 해당 없음 |
| iOS 백지 복구 | 플러그인 자가복구 불가(프로세스 사망) → 수동 재실행 | 동일 — devGuard 가이드가 no-bridge 상황은 커버 | **앱 범위 밖**(host 이슈) |
| 종료 경로 | root는 `shutDownPageContainer(1)` + 리스너 정리 | `main.ts:224-226` (1) 호출, `main.ts:238-239` SYSTEM/ABNORMAL 수신 시 unsubscribe | **충족** |
| FOREGROUND 이벤트 | teardown 아님 — 메뉴 오픈/클로즈 | 미처리 = 올바른 무시 (`main.ts:220-241`에 해당 case 부재) | **충족** |

## 4. 플랫폼 차이 + 문서-실측 모순

- **iOS**: 공식 문서는 "WebView keeps running, 인메모리 생존, 특별 처리 불필요" [1].
  그러나 공식 트래커 #16(open)이 메모리 압력 하 jetsam으로 content process가 죽고
  host가 `webViewWebContentProcessDidTerminate`에서 reload하지 않아 **영구 백지**가
  됨을 실증 — 안경은 내장 대시보드로 돌아가고 복구는 앱/글라스 메뉴 수동 재실행뿐 [4].
  → "iOS는 무시해도 된다"로 코딩하면 안 됨. localStorage persist는 iOS에서도 유효한 보험.
- **Android**: suspend 시 프로세스 회수 → cold start [1]. Support Known Issue #013(Fixed)은
  Even 앱 자체가 백그라운드에서 죽어 안경 연결이 끊기고 재오픈이 reload가 되는 사례 —
  사용자 조치 = Even App을 백그라운드 프로세스 관리에서 잠금 + 배터리 설정 "background
  usage 허용" [5]. 우리 폰(Fold6)에서 장시간 테스트 시 이 설정 권장.
- **공통**: 폰앱이 살아도 WebView만 죽는 경우(S5)와 폰앱 자체가 죽는 경우(S4/#013)를
  구분 — 후자는 BLE 자체가 끊겨 안경이 내장 대시보드로 복귀.

## 5. 우리 앱 증거 (file:line — 이 체크아웃)

- `candidate-artifacts/g2-app-261103g2h/src/main.ts:32-35` — `attachWithGuard(waitForEvenAppBridge(), …)` 모듈 최상위: **페이지 로드 = 앱 기동**, WebView 회수 후 재로드 시 전체 재실행.
- `candidate-artifacts/g2-app-261103g2h/src/main.ts:37` — `APP.resolveConfig({search, store: localStorage})`: localStorage 설정 매 로드 복원.
- `candidate-artifacts/g2-app-261103g2h/src/main.ts:119-125,212` — 로드마다 `showAuthScreen(true)` → `createStartUpPageContainer` (startup=1회 계약 충족, 항상 auth 화면 cold start).
- `candidate-artifacts/g2-app-261103g2h/src/main.ts:224-226` — DOUBLE_CLICK → `shutDownPageContainer(1)` (root 시스템 종료 다이얼로그).
- `candidate-artifacts/g2-app-261103g2h/src/main.ts:238-239` — SYSTEM_EXIT(7)/ABNORMAL_EXIT(6) → `unsubscribe()`.
- `candidate-artifacts/g2-app-261103g2h/src/g2/g2-app.js:19-36` — localStorage 키 6개(`awx.g2.*`) 설정 영속; `:72-83` `initialState` — screen/pages/sessionId/rawAnswer/bitmap 전부 인메모리.
- `candidate-artifacts/g2-app-261103g2h/src/g2/g2-core.js:194-195,272` — 통신은 `fetch` 1회성(WebSocket 없음); `:93,:241` sessionId는 응답에서 받아 인메모리 보관 → 재기동 시 소실.
- `candidate-artifacts/g2-app-261103g2h/src/g2/g2-devguard.js:96-127` — `attachWithGuard`: 3s 미attach 시 no-bridge 가이드, reject 시에도 가이드 유지(never-reject 방어).

## 6. NOT_RUN / 확인 필요

- Private(현재) 빌드로 실제 폰 잠금 생존 시간 실측 — "5분 못 버팀"은 공식 문서 주장이지 우리 실측 아님 (NOT_RUN).
- iOS 기기 보유 여부 — jetsam 백지는 iOS 전용 시나리오, 우리 테스트는 Android/Fold6 기준 (확인 필요).
- Android에서 Even 앱 백그라운드 잠금+배터리 예외 적용 시 우리 Private 빌드 생존이 늘어나는지 (NOT_RUN — #013은 호스트 앱 사례, WebView 회수와 별개일 수 있음).
- Beta 승격 후 5분 잠금 테스트 + 언락 상태 복원 실기 검증 (NOT_RUN — 업로드 KB §4 5점 체크 #1).
- 재기동 시 auth 화면 복귀가 사용자 경험상 허용 가능한지, sessionId persist 가치 판단 — dot/사용자 결정 사항.

웹: 검색 1회+fetch 2 · 공식 5+트래커 1(T1) · repo 앵커 7파일 · 모순 = 문서 "iOS clean" vs 이슈 #16 실측(본문 §4에 표기, 승자 미판정)
