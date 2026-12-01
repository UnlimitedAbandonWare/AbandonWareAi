---
title: G2 입력/이벤트 프로토콜 — 템플 터치·R1 링·폰 측 이벤트·OsEventTypeList/payload·구독해제·BACK 안전처리·디바운스 (2026-11-04)
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2
triggers: [g2 input events, even_hub_sdk onEvenHubEvent, OsEventTypeList, CLICK_EVENT, DOUBLE_CLICK_EVENT, SCROLL_TOP_EVENT, SCROLL_BOTTOM_EVENT, LONG_PRESS_EVENT, eventSource, RING, GLASSES_L, GLASSES_R, sysEvent, textEvent, listEvent, audioEvent, menuItemClickEvent, isEventCapture, shutDownPageContainer, G2 BACK 처리, g2 debounce, R1 ring input, Focus 페이지 넘김, evenhub temple touch]
sources:
  - url: https://hub.evenrealities.com/docs/build/device-apis
    note: 공식 Device APIs — 입력 3소스 표, OsEventTypeList 값 0~3·9/10, long-press 쌍=sysEvent 고정, 라우팅 표, audioEvent PCM 16kHz s16le mono, 위치/사진/IMU/getDeviceInfo, OS event models (Last updated 2026-08-29, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/build/page-lifecycle
    note: 공식 Page Lifecycle — shutDownPageContainer(1)=시스템 종료확인 대화상자(루트 페이지 필수, QA 체크), mode 0은 내부 페이지만, 결과 코드표 (Last updated 2026-08-25, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/build/contextual-menu
    note: 공식 Contextual Menu — OS가 tap+long-press를 선점, FOREGROUND_ENTER_EVENT=4/FOREGROUND_EXIT_EVENT=5, menuItemClickEvent(itemID만), 시스템 슬롯 Display off/Brightness/Close (Last updated 2026-08-25, 본문 확인 2026-11-04, T1)
  - url: https://github.com/even-realities/evenhub-templates
    note: 공식 템플릿 repo README — CLICK_EVENT=0이 wire에서 생략되는 protobuf 함정, eventTypeOf 패턴, sysEvent=text/click·lifecycle, textEvent=scroll, audioEvent=PCM (본문 확인 2026-11-04, T1)
  - url: https://github.com/even-realities/everything-evenhub/blob/main/harness/cases/handle-input.md
    note: 공식 에이전트 스킬 harness — onEvenHubEvent 구독·unsubscribe 반환, 라우팅 규칙, DOUBLE_CLICK→shutDownPageContainer (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/get-started/quickstart/first-app
    note: 공식 First App — waitForEvenAppBridge→createStartUpPageContainer→onEvenHubEvent 예제, isEventCapture:1, 루트 페이지 mode 1 요구 (검색 결과 인용 확인 2026-11-04, T1)
  - url: https://www.npmjs.com/package/@evenrealities/even_hub_sdk
    note: npm README — onEvenHubEvent 반환값=unsubscribe, onLaunchSource(appMenu/glassesMenu)·onDeviceStatusChanged·onAppLocationChanged 독립 콜백, IMU imuControl 예제 (본문 확인 2026-11-04, T1)
  - url: docs/wiki/even-r1-input-protocol.md
    note: 이 체크아웃 R1 프로토콜 정리 — 동일 제스처 세트, eventSource 구분, 직접 BLE 경로 B (repo doc)
---

# G2 입력/이벤트 프로토콜 (2026-11-04 스냅샷)

범위: Even Hub SDK(WebView 플러그인)의 입력·이벤트 표면. 기존 KB와 중복 최소화 — 버전 계약은
`g2-sdk-version-contract-2026-11-03.md`, 컨테이너/표시는 `EVEN-G2-SDK-20261104.md` 참조.

## 1. 입력 소스 3종 (공식 표)

| 소스 | 제스처/데이터 | 비고 |
|---|---|---|
| G2 템플 터치패드 | press, double press, swipe up, swipe down, long press + release | 안경 프레임 주 입력 |
| R1 링 터치패드 | **G2와 동일 제스처 세트** | `eventSource`로 구분 |
| IMU(가속도+자이로) | 헤드 방향/모션 | `imuControl`로 스트림 개시 |

## 2. `OsEventTypeList` 값 (사실)

| 값 | 이름 | 의미 |
|---|---|---|
| 0 | CLICK_EVENT | 단일 누름(G2/R1 공통). **protobuf zero → wire에서 `eventType` 필드 생략** |
| 1 | SCROLL_TOP_EVENT | 위로 스와이프 / 스크롤 상단 도달 |
| 2 | SCROLL_BOTTOM_EVENT | 아래로 스와이프 / 하단 도달 |
| 3 | DOUBLE_CLICK_EVENT | 더블 누름 |
| 4 | FOREGROUND_ENTER_EVENT | 컨텍스트 메뉴 오픈 등 포그라운드 진입 |
| 5 | FOREGROUND_EXIT_EVENT | 오버레이 닫힘 — **앱 teardown 아님**, 페이지는 그대로 |
| 6 | ABNORMAL_EXIT_EVENT | 비정상 종료 |
| 7 | SYSTEM_EXIT_EVENT | 정상 종료 |
| 8 | IMU_DATA_REPORT | `imuControl(true, pace)` 후 `sysEvent.imuData{x,y,z}` 연속 푸시 |
| 9 | LONG_PRESS_EVENT | 길게 누름 시작 (SDK 0.0.14+, Even App 2.2.9+) |
| 10 | LONG_PRESS_RELEASE_EVENT | 길게 누름 해제 (SDK 0.0.14+, Even App 2.2.9+) |

근거: 0~7 = vendored SDK 0.0.10 `index.d.ts`
(`candidate-artifacts/g2-app-261103g2g/node_modules/@evenrealities/even_hub_sdk/dist/index.d.ts:708-715`);
8 = 우리 shim fallback 표(`candidate-artifacts/g2-top10-261103g2q/sdk/shim.js:125`) + npm README
`sysEvent.eventType === IMU_DATA_REPORT` 예제; 9/10 = 공식 device-apis 표 + shim.js:126-127.

`EventSourceType` (vendored d.ts:733-737): `0=DUMMY_NULL`, `1=GLASSES_R`, `2=RING`, `3=GLASSES_L`.
staged 분류기도 같은 매핑(`candidate-artifacts/g2-top10-261103g2q/input/candidate.js:11`).
**시뮬레이터는 eventSource가 항상 1로 하드코딩**(`docs/kb/g2-sim-vs-device-latency-2026-11-03.md:101`) — 소스 분기는 실기에서만 판정.

## 3. 이벤트 봉투·라우팅

- 단일 구독: `const unsub = bridge.onEvenHubEvent(event => {...})` — 반환값이 해제 함수.
  봉투 top-level 필드: `sysEvent` / `textEvent` / `listEvent` / `audioEvent` / `menuItemClickEvent`.
- 라우팅 = 페이지에서 **`isEventCapture: 1`인 단 1개 컨테이너**가 결정:
  텍스트 캡처 → `event.textEvent`, 리스트 캡처 → `event.listEvent`
  (`listEvent.currentSelectItemName`으로 선택 항목).
- 라우팅을 우회해 항상 도착: `menuItemClickEvent`(itemID만)와 **long-press 쌍(9/10)은 무조건
  `event.sysEvent`**로 온다 — 어느 컨테이너가 캡처 중이든 동일.
- long-press `eventSource`: 공식 문서(2026-08-29)는 "absent"라고 적으나, SDK 0.0.15(2026-09-07)
  changelog는 "보존"이라 명시 → **문서가 changelog보다 낡음(drift). 0.0.15+에서는 보존된다고
  보는 게 정확하나 probe 불가** → 우리 shim처럼 "지원 주장 금지"가 안전
  (`docs/kb/g2-sdk-version-contract-2026-11-03.md:41`).
- 함정(템플릿 README 강조): `event.sysEvent?.eventType ?? CLICK_EVENT`로 평탄화 금지 —
  sysEvent가 없는 이벤트(스크롤·오디오·lifecycle)에서 오탐. 봉투 존재 확인 후 내부에서
  디폴트 적용하는 `eventTypeOf()` 패턴을 쓴다. 명시 값(1,2,3)을 먼저 매치하고 CLICK은 마지막.

repo 구현 사실:
- staged 앱 핸들러 `candidate-artifacts/g2-app-261103g2h/src/main.ts:215-241` —
  `eventTypeOf` + `onEvenHubEvent` + `DOUBLE_CLICK→shutDownPageContainer(1)` +
  `SYSTEM_EXIT/ABNORMAL_EXIT→unsubscribe()`.
- 입력 사전 `main/resources/static/assets/g2-display/g2-input-map.js:19-26` —
  0→SELECT, 1→SCROLL_UP, 2→SCROLL_DOWN, 3→BACK, 9→LONG_ACTION, 10→null(신호 전용).
- 중재기 `main/resources/static/assets/display/display-input-arbiter.js:12,23` —
  VALID_ACTIONS 5종과 `HUB_EVENT_ACTION` 동일 매핑; release(10)는 signal-only(:264).

## 4. 구독/해제·라이프사이클 API

| API | 이벤트 | 비고 |
|---|---|---|
| `onEvenHubEvent(cb)` | list/text/sys/audio/menuItemClick | 반환값 = unsubscribe 함수. 종료 시 호출 |
| `onLaunchSource(cb)` | `appMenu`/`glassesMenu` (LAUNCH_SOURCE_*) | 앱이 어디서 열렸는지 |
| `onDeviceStatusChanged(cb)` | 배터리/착용/충전 | `getDeviceInfo` 일회성 버전과 별개 |
| `onAppLocationChanged(cb)` | 위치 push | `startAppLocationUpdates` 선행, `distanceFilter`로 진동 억제 |
| `imuControl(bool, pace)` | `sysEvent` + `IMU_DATA_REPORT(8)` | pace = 프로토콜 코드 100~1000(Hz 아님) |
| `audioControl(bool, src)` | `audioEvent` | `AudioInputSource.Glasses`(4-mic, 시작페이지 생성 선행)/`.Phone` |

- 폰 측 이벤트·소스 요약: 오디오 PCM 16kHz·s16le·mono(`audioEvent.audioPcm`), 위치(폰 위치
  서비스), 사진 앨범/폰 카메라(`pickImageFromAlbum`/`captureImageFromCamera` — G2 자체 카메라
  없음), `getUserInfo`, `set/getLocalStorage`.
- 정리 패턴(사실, harness+staged): `SYSTEM_EXIT_EVENT(7)`/`ABNORMAL_EXIT_EVENT(6)` 수신 시
  `unsubscribe()` 호출(main.ts:238-240). `FOREGROUND_EXIT_EVENT(5)`는 메뉴 오버레이가 닫힌
  것일 뿐이라 여기서 정리 작업을 하면 메뉴를 열 때마다 실행됨 → 핸들러를 idempotent하게.

## 5. OS 선점 제스처 (BACK 안전처리의 전제)

- **전용 BACK 이벤트는 없다.** 백 동작은 앱이 제스처에 매핑하는 것(우리 사전: 더블탭→BACK).
- OS 선점: **tap 후 long-press = 컨텍스트 메뉴** — 프레스가 앱에 안 올 수 있음. long-press
  쌍은 "enhancement" 취급, 유일 경로로 쓰지 말 것(공식).
- 메뉴 시스템 슬롯(Display off / Brightness / Close[app])은 SDK에 안 보임 — 항상 존재한다고
  가정. `menuObject` 미선언 시 기본 메뉴만.
- 종료 규칙(공식, QA 체크 대상): 루트 페이지에서 종료는 반드시
  `shutDownPageContainer(1)`(시스템 종료확인 대화상자). `0`(무음 종료)은 내부 페이지에서
  사용자가 이미 확인한 뒤에만 허용 — 루트에서 0 또는 자체 종료 UI = 리젝.

## 6. 디바운스

- **공식 디바운스 지침 없음 — 확인 필요.** SDK/문서에 이벤트 디바운스 파라미터·권장창 없음
  (확인 범위: device-apis/contextual-menu/page-lifecycle/first-app/templates/npm README).
- 사실상의 완충: 입력은 폰 WebView 경유 BLE라 지터가 있고, `updateImageRawData`의 100ms
  pacing·~800ms 전체 갱신은 출력 측 한계(`EVEN-G2-SDK-20261104.md` §5).
- 권장(추정): 앱 레벨에서 ①같은 `eventType`+`containerID` 연속 입력을 타임스탬프 창
  (예: 250~400ms, 실측 후 확정)으로 dedupe ②페이지 전환 중 도착한 CLICK은 큐잉보다 drop이
  안전(리빌드 중 `isEventCapture` 목표가 바뀜) ③스크롤 이벤트는 경계 도달 시 펌웨어가
  재발생시킬 수 있어 상태 비교 후 무시.

## 7. R1 프로토콜 문서와 대조

- 동일점(사실): 제스처 세트·이벤트 값 0/1/2/3/9/10이 R1과 G2 템플에서 동일 —
  `docs/wiki/even-r1-input-protocol.md:27-28`과 공식 표 일치.
- 차이점: R1은 `even_hub_sdk` 경로 A 외에 **직접 BLE 경로 B**(바이트 해석,
  `display-remote-r1.js:35`)가 있으나 G2 템플은 Even Hub 경유만. 경로 B 바이트값
  (0x03/0x04/0x05 계열)은 EvenHub ordinal과 다르므로 봉투 밖에서 섞지 말 것.
- 소스 구분: 경로 A에서는 `sysEvent.eventSource=2(RING)`로 링 입력 분리 가능(문서:30).
  우리 priorityG2 = `['even_g2_touch','even_r1','hid_remote']`(g2-input-map.js:27-28).

## 8. Focus 페이지 넘김/BACK 매핑 표 (제안 — 우선순위 1~4는 사용자 확정 전 추정)

repo 사전(`g2-input-map.js` featureMap + `display-input-arbiter.js`) 기준:

| 우선 | Focus 기능 | G2 입력 | wire 코드 | repo 근거 |
|---|---|---|---|---|
| 1 | 다음 페이지 | 템플/링 아래로 스와이프 | SCROLL_BOTTOM_EVENT(2)→SCROLL_DOWN | g2-input-map.js:22, arbiter:23 |
| 2 | 이전 페이지 | 위로 스와이프 | SCROLL_TOP_EVENT(1)→SCROLL_UP | g2-input-map.js:21, arbiter:23 |
| 3 | 선택/리스트 픽 | 단일 누름 | CLICK_EVENT(0, 생략)→SELECT | g2-input-map.js:20, main.ts:229 |
| 4 | BACK/닫기 | 더블 누름 | DOUBLE_CLICK_EVENT(3)→BACK | g2-input-map.js:23, arbiter:23 |
| 별도 | PTT 음성 | 길게 누름/뗌 | 9→LONG_ACTION, 10→신호 | g2-input-map.js:24-25,30 |

BACK 안전 규칙(§5 합성): Focus 루트에서 BACK(더블탭)= `shutDownPageContainer(1)`;
내부 페이지에서 BACK = 이전 페이지로 복귀(무음 0 금지). FOREGROUND_EXIT(5)에서
답변/구독 정리 금지 — 메뉴 오버레이 닫힘과 사용자 이탈을 구분.

## 9. NOT_RUN / 확인 필요

- 실기/시뮬레이터 미실행 — 문서+repo 코드 대조만.
- 공식 디바운스 창: 문서 어디에도 명시 없음 → §6 권장값은 추정.
- 더블탭 판정 창(두 탭 간 ms)과 스와이프 임계값: 공개 문서 없음 → 확인 필요.
- R1 링도 9/10이 `sysEvent`로 오는지(문서는 "temple or ring touchpad"라고 적지만
  sysEvent 고정 문장은 템플만 확인) → 실기 확인 필요.
- 우선순위 1~4 배정은 repo 사전+관례로 추정 — 사용자 확정 순서로 재배열 가능.

## Codex/DOT가 결정할 것

- Focus 매핑 우선순위 1~4 최종 순서(위 표는 추정)와 long-press=PTT 채택 여부.
- 디바운스 창·중복 입력 정책(§6)을 입력 중재기에 넣을지, 값 확정은 실기 측정 후.
- 루트 BACK = mode-1 종료확인을 제품 동작으로 확정할지(공식 QA 요구와 일치).

웹: W3_TECH · 검색 2회+fetch 2 · 본문확인 5(T1) · 출처 8(T1 6+repo doc 1) · 모순 있음(long-press eventSource 문서-vs-changelog)
