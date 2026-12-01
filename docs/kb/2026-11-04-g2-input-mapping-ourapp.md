---
title: G2 입력→우리 앱("G2 demo-1 App" v0.2.0, g2-hub) 동작 매핑 (2026-11-04)
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2
app: g2-app-261103g2h / live https://abandonwareai.kro.kr/assets/g2-hub/index.html
triggers: [g2 우리앱 입력 매핑, g2-hub tap, 더블탭 종료, 스와이프 미처리, R1 링, G2App onTap, shutDownPageContainer, g2-app-261103g2h, kr.abandonware.g2hub, Even Hub isEventCapture]
sources:
  - url: https://hub.evenrealities.com/docs/build/device-apis
    note: 공식 Device APIs — 입력 3소스 표·OsEventTypeList 0/1/2/3/9/10·텍스트 컨테이너 캡처→textEvent 라우팅·long-press 쌍은 항상 sysEvent+eventSource 부재 (Last updated 2026-08-29, 본문 확인 2026-11-04 이 런)
  - url: https://hub.evenrealities.com/docs/build/contextual-menu
    note: 공식 Contextual Menu — OS가 tap+long-press를 메뉴로 선점 (동일일자 input-events KB 확인 인용)
  - url: https://hub.evenrealities.com/docs/build/page-lifecycle
    note: 공식 Page Lifecycle — shutDownPageContainer(1)=시스템 종료확인 대화상자 (동일일자 input-events KB 확인 인용)
  - url: https://www.npmjs.com/package/@evenrealities/even_hub_sdk
    note: npm README — onEvenHubEvent 반환값=unsubscribe (직접 fetch는 403 거부 → 동일일자 input-events KB 확인 인용)
---

# G2 입력→우리 앱 동작 매핑 (2026-11-04)

## TL;DR (Codex용, 한국어)

- 우리 앱("G2 demo-1 App" v0.2.0)이 반응하는 제스처는 딱 2개: **단일 탭=다음(답변 가져오기/다음 페이지)**, **더블 탭=종료 확인 대화상자**.
- 스와이프 위/아래·길게 누름·IMU·메뉴클릭·오디오·listEvent는 **전부 미처리**(핸들러에 분기 없음) — 이전 페이지로 돌아가는 입력은 없다.
- R1 링 입력은 `eventSource`를 읽지 않아 **템플 터치와 동일하게** 처리된다.
- 더블탭 → `shutDownPageContainer(1)`(시스템 종료확인) — 루트 페이지 종료 규칙(공식 QA)과 일치.
- 제스처/이벤트 프로토콜 상세·디바운스·타임아웃은 `docs/kb/2026-11-04-g2-input-events.md` 참조 — 여기서는 재기술하지 않는다.

## 0. 대상 앱 식별

- 이름/버전: `G2 demo-1 App` v0.2.0 (`candidate-artifacts/g2-app-261103g2h/app.json:4-5`,
  `main/resources/static/assets/g2-hub/index.html:6`).
- package_id는 `com.example.g2app261103g2h` (`app.json:2`) — 브리프 상의 `kr.abandonware.g2hub`와
  불일치, 실기 등록 패키지 ID **확인 필요**.
- 진입점/배포: `entrypoint=index.html`, 라이브 `https://abandonwareai.kro.kr/assets/g2-hub/index.html`;
  서빙 번들 `assets/index-sFCu3iSu.js`에 `onEvenHubEvent`/`shutDownPageContainer`/`DOUBLE_CLICK`/
  `onTap`/`tap=next 2xtap=exit` 심볼 존재 확인(소스와 동일 로직, minify로 변수명만 난독화).
- SDK: `@evenrealities/even_hub_sdk ^0.0.10` (`package.json:16`) — `min_sdk_version 0.0.10`,
  `min_app_version 2.2.10` (`app.json:6-7`).

## 1. 화면 상태머신 (입력이 바꾸는 것)

`screen`은 `auth`와 `answer` 두 상태뿐 (`g2-app.js:72-83` initialState).

| 현재 화면 | 탭 1회 결과 | 근거 |
|---|---|---|
| `auth` (QR+상태줄) | `screen→answer`, `/api/chat/sync` fetch 후 답변 p1 렌더 | `g2-app.js:122-125`, `main.ts:141-150,232` |
| `answer` (p<N 마지막 아님) | `page+=1`, 다음 페이지 리빌드 | `g2-app.js:126-130`, `main.ts:233-234` |
| `answer` (마지막 페이지) | `screen→auth`, `page=0`, auth 화면으로 복귀 | `g2-app.js:131-133`, `main.ts:231` |

- fetch 실패 시 답변 자리에 `ERROR <code> - tap to retry` 페이지(`g2-app.js:146-150`) — 탭이 재시도 역할.
- 한글이 포함된 답변은 `hangul=bitmap`일 때 비트맵 페이지(4분면 이미지)로 표시되며,
  라벨 `HANGUL p<n>/<N>`(`main.ts:151-178`); 기본은 romanize 텍스트(`g2-app.js:36-37`).

## 2. 이벤트 → 우리 앱 동작 (사실)

핸들러는 `main.ts:220-241`의 `bridge.onEvenHubEvent` 한 곳. 캡처 컨테이너는
`isEventCapture: 1`인 텍스트 `g2-main` 단 1개(`main.ts:115,171,195`).

| 입력 (템플/R1 동일) | wire 이벤트 | 우리 앱 동작 | 근거 |
|---|---|---|---|
| 단일 누름(탭) | `CLICK_EVENT`(0, wire 생략) — `textEvent` 또는 `sysEvent` | `APP.onTap(state)` → §1 상태머신(가져오기/다음페이지/auth 복귀) | `main.ts:229-235`, `g2-app.js:121-134` |
| 더블 누름(더블탭) | `DOUBLE_CLICK_EVENT`(3) — `textEvent` 또는 `sysEvent` | `bridge.shutDownPageContainer(1)` → 시스템 종료확인 대화상자 | `main.ts:224-227` |
| 시스템 종료/비정상 종료 통지 | `SYSTEM_EXIT_EVENT`(7)/`ABNORMAL_EXIT_EVENT`(6) — `sysEvent` | `unsubscribe()`로 이벤트 구독 해제 | `main.ts:238-240` |
| 위/아래 스와이프 | `SCROLL_TOP_EVENT`(1)/`SCROLL_BOTTOM_EVENT`(2) | **무시** — 분기 없음 | `main.ts:220-241` (해당 case 부재) |
| 길게 누름 시작/해제 | `LONG_PRESS_EVENT`(9)/`LONG_PRESS_RELEASE_EVENT`(10) — 항상 `sysEvent` | **무시** — 분기 없음 | `main.ts:220-241` (해당 case 부재) |
| 컨텍스트 메뉴 진입/이탈 | `FOREGROUND_ENTER`(4)/`FOREGROUND_EXIT`(5) | **무시** — teardown/정리 없음 | `main.ts:220-241` (해당 case 부재) |
| 메뉴 항목 클릭 | `menuItemClickEvent` | **무시** — `menuObject` 미선언, 시스템 기본 메뉴만 | `main.ts` 전체에 menuObject 부재 |
| 오디오/리스트/IMU | `audioEvent`/`listEvent`/`IMU_DATA_REPORT`(8) | **무시** — `audioControl`/`imuControl` 미호출 | `main.ts` 전체에 해당 API 부재 |

## 3. 미처리 이벤트 목록 (명시)

- 스와이프 up/down → 이전/다음 페이지로 쓰이지 않음. **페이지 역방향 이동 입력이 존재하지 않는다.**
- long-press 9/10 → 미처리. 게다가 앱 SDK가 `0.0.10`(`package.json:16`)이라 0.0.14+/Even App
  2.2.9+에서만 도착하는 이 이벤트는 현 빌드에선 도착 자체가 불확실 — **확인 필요**(실기).
- R1 링 → `eventSource` 분기 없음(`main.ts:220-241`에 참조 없음). 링 탭=템플 탭, 링 더블탭=종료.
- `FOREGROUND_EXIT_EVENT(5)`에서 정리 작업 없음 → 메뉴 오버레이 닫힘과 앱 이탈을 혼동하지 않는
  올바른 패턴(input-events KB §4와 일치).
- 디바운스/중복입력 억제 없음 — 연속 탭은 그대로 `onTap` 연쇄 실행(빠른 연타 시 페이지 여러 장
  건너뜀 가능).

## 4. 구현 메모 / 함정

- `eventTypeOf`(`main.ts:215-218`): 봉투가 있고 `eventType`이 undefined면 `CLICK_EVENT`로
  간주 — 공식 문서도 "SDK normalizes 0 to undefined in some cases"를 인정(device-apis).
  봉투 자체가 없는 이벤트는 `null` → 어느 분기에도 안 걸려 무시.
- CLICK 판정이 `sysType || textType` 양쪽 봉투를 검사(`main.ts:229`) — 라우팅이 textEvent로
  가도, lifecycle이 sysEvent로 와도 탭/더블탭은 동일 처리.
- 더블탭은 `return`으로 즉시 종료 경로 — 같은 이벤트가 탭으로 이중 해석되지 않음(`main.ts:224-227`).
- 템플릿 README 함정(`sysEvent?.eventType ?? CLICK` 평탄화로 스크롤/라이프사이클 오탐)과 달리
  우리 코드는 봉투별 `eventTypeOf`를 써서 그 오탐이 없다.

## 5. NOT_RUN / 확인 필요

- 실기 G2·시뮬레이터 미실행 — repo 소스+배포 번들 심볼+공식 문서 대조만.
- package_id(`com.example.g2app261103g2h`) vs 브리프 명칭(`kr.abandonware.g2hub`) 불일치 → 실기
  설치본의 실제 ID 확인 필요.
- 스와이프 미처리가 의도인지 미구현인지 제품 결정 필요(역방향 페이지 요구 시 소스 변경 필요).
- 연타 디바운스 없음 → 실기 BLE 지터에서 이중 탭 오인/페이지 스킵 여부 실측 필요.
- `hangul=bitmap` 경로에서도 동일 탭/더블탭 매핑이나, 비트맵 리빌드 시간(~수백ms) 중 도착 탭의
  큐잉/드롭 동작 미검증.

## 6. 관련 KB (중복 기술 금지 — 링크만)

- `docs/kb/2026-11-04-g2-input-events.md` — 이벤트 값 표·라우팅·OS 선점·디바운스·R1 대조.
- `docs/kb/2026-11-04-g2-evenhub-sdk-api-lifecycle.md` — 페이지 컨테이너/종료 라이프사이클.
- `docs/kb/2026-11-04-g2-render-guidelines.md` / `docs/kb/g2-display-specs.md` — 렌즈 렌더링 제약.
- `docs/kb/g2-sdk-version-contract-2026-11-03.md` — SDK/앱 버전 계약(long-press 0.0.14+ 등).
