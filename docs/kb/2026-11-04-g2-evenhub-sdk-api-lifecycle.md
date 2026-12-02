---
title: Even Hub SDK / EvenAppBridge API·생명주기 레퍼런스 — 초기화→bridge ready→createStartUpPageContainer→컨테이너 갱신→종료, 함수 시그니처·필수 호출·실패 증상
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2
triggers: [even_hub_sdk api, EvenAppBridge, waitForEvenAppBridge, createStartUpPageContainer, rebuildPageContainer, textContainerUpgrade, updateImageRawData, shutDownPageContainer, onEvenHubEvent, OsEventTypeList, bridge ready, evenAppBridgeReady, startup handshake, G2 멈춤, QR 멈춤, loading hang, page lifecycle, exitMode, callEvenApp, sdk 함수 시그니처, G2 SDK 생명주기]
sources:
  - url: https://hub.evenrealities.com/docs/build/page-lifecycle
    note: 공식 Page Lifecycle — 메서드 표(creation 1·update 2·shutdown 1), create 결과코드 0~3, root 페이지 shutDownPageContainer(1) QA 필수, textContainerUpgrade ID+name 불일치 시 silent no-op, rebuild에서 menuObject 생략=메뉴 제거 (Last updated 2026-08-25, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/get-started/quickstart/first-app
    note: 공식 Your First App — canonical 순서 waitForEvenAppBridge→createStartUpPageContainer→onEvenHubEvent 라우팅, result!==0 에러 주석(1 invalid/2 oversize/3 oom) (검색결과 전문 확인 2026-11-04, T1)
  - url: https://unpkg.com/@evenrealities/even_hub_sdk@0.0.16/dist/index.d.ts
    note: 0.0.16 타입 표면 전체 — EvenAppMethod 17종, EvenAppBridge 메서드 시그니처, BridgeEvent 5종, OsEventTypeList 0~10, StartUpPageCreateResult/ImageRawDataUpdateResult, 로컬 검증 에러코드 (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/get-started/architecture
    note: 공식 Architecture — WebView가 JS bridge(EvenAppBridge)를 주입, Web→Glasses = callEvenApp→WebView bridge→Even App→BLE→glasses, Glasses→Web = window._listenEvenAppMessage (검색결과 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/build/contextual-menu
    note: 공식 Contextual Menu — menuObject는 페이지와 함께 선언, SDK 로컬 검증 실패 시 create=invalid/rebuild=false (검색결과 확인 2026-11-04, T1)
  - url: https://www.npmjs.com/package/@evenrealities/even_hub_sdk
    note: npm README — "must call createStartUpPageContainer first before any other UI operations", "only once when first starting… subsequent updates must use rebuildPageContainer", image container는 raw data 전 전까지 placeholder (vendored 0.0.10 README 본문 = repo file:line 인용, T1)
  - url: https://hub.evenrealities.com/docs/build/display
    note: 공식 Display&UI — 컨테이너 수/크기 한도·zOrderIndex all-or-nothing (기존 KB 인용 페이지, 본문 확인 2026-11-04, T1)
---

# Even Hub SDK / EvenAppBridge API·생명주기 레퍼런스 (SDK 0.0.16 기준)

범위: **호출 순서·시그니처·필수 호출·실패 증상**만 다룬다. 컨테이너 한도 표·버전 계약·
QR/개발자모드·BLE 처리량은 이미 KB에 있으므로 링크만:
`EVEN-G2-SDK-20261104.md`, `g2-evenhub-sdk-delta-20261103.md`,
`g2-sdk-version-contract-2026-11-03.md`, `evenhub-sdk-devqr.md`,
`g2-evenhub-local-testing-2026-11-04.md`, `g2-first-screen-canvas-2026-11-03.md`,
`g2-ble-throughput-render-2026-11-03.md`, `EVEN-G2-DEVMODE-REG-20261104.md`.

## 1. 생명주기 — 순서 고정

```
[import SDK] ──side-effect──> EvenAppBridge.getInstance().init()
    : window.EvenAppBridge 노출 + window._listenEvenAppMessage 설치
    : DOMContentLoaded(또는 readyState>=interactive) → 'evenAppBridgeReady' dispatch
      │
      ▼
const bridge = await waitForEvenAppBridge()          ← bridge ready 대기 (필수 1)
      │  (host → web 1회: evenAppLaunchSource = appMenu|glassesMenu → onLaunchSource)
      ▼
bridge.createStartUpPageContainer(CreateStartUpPageContainer)  ← 첫 UI op (필수 2, 정확히 1회)
      │  ← 이 시점에 host 로딩 오버레이 해제 (host 측 추정 — §6 H1)
      ▼
bridge.onEvenHubEvent(cb) + 갱신 루프:
    textContainerUpgrade   (인플레이스 텍스트, 무깜빡임)
    updateImageRawData     (이미지 푸시, 직렬 전용)
    rebuildPageContainer   (레이아웃 변경 전체 리드로)
      │
      ▼
bridge.shutDownPageContainer(1|0) → 종료   (+ 리스너 unsubscribe)
```

필수 호출 2개: ① `waitForEvenAppBridge()` — 이전에 그 어떤 bridge 호출도 안전하지 않다.
② `createStartUpPageContainer` — "첫 UI op이어야 하며, 다른 UI 오퍼레이션 전에 반드시
호출"하고 "시작 시 정확히 1회"만 (README:138, :515 — vendored 0.0.10;
0.0.16 d.ts 주석 "启动自定义APP时必须调用" 동일). 둘 다 빠지면 렌즈에는 **아무것도 안 뜬다**(§6).

## 2. 초기화 — import → bridge ready (와이어 계약)

- SDK import 자체가 `getInstance().init()`을 트리거(side-effect). init이
  `window.EvenAppBridge = this`를 심고, host가 호출하는 진입점
  `window._listenEvenAppMessage({method,data})`를 설치하고, DOM 로드 완료 시
  `window.dispatchEvent(new Event('evenAppBridgeReady'))`를 쏜다.
  (해독 근거: `data/agent-handoff/devin-q16-handshake-261104q16/HANDSHAKE.md` §1~2 —
  vendored 0.0.10 dist 오프셋 + `index.d.ts:1040,:1057-1066`; 공식 구조 확인 [4])
- Web→host 봉투: `window.flutter_inappwebview.callHandler('evenAppMessage',
  {type:'call_even_app_method', method, data})` — host는 `evenAppMessage`
  JavaScriptHandler를 등록하고 return으로 결과를 돌려준다(추가 response 메시지 없음).
- `waitForEvenAppBridge()` resolve 규칙 (해독, `HANDSHAKE.md` §2.3 + d.ts 주석):
  1. `window.EvenAppBridge` 존재 && `_ready` → 즉시 resolve.
  2. bridge 존재 && `!_ready` → `evenAppBridgeReady` 리스너 대기, **100ms 폴백**으로
     `_ready` 강제 후 resolve.
  3. **`window.EvenAppBridge` 부재(일반 브라우저/무SDK 페이지) → 타임아웃 없이
     영원 pending. reject도 없음** — 조용한 blank의 제1 원인
     (`candidate-artifacts/g2-app-261103g2h/src/g2/g2-devguard.js:2,96-98`).
- `postMessage` 경로 자체도 타임아웃 없음: `flutter_inappwebview.callHandler`가
  없으면 `console.warn` + `Promise.resolve(undefined)` = **silent no-op**
  (`HANDSHAKE.md` §3 표).

## 3. 함수 시그니처 (0.0.16 d.ts [3], 전부 Promise)

| 호출 | 시그니처 | 반환 | 필수/타이밍 |
|---|---|---|---|
| bridge 대기 | `waitForEvenAppBridge(): Promise<EvenAppBridge>` | bridge | **필수, 모든 호출 전** |
| 인스턴스 | `EvenAppBridge.getInstance(): EvenAppBridge`, `.ready: boolean` | — | waitFor…가 감싸줌 |
| 시작 페이지 | `createStartUpPageContainer(c: CreateStartUpPageContainer): Promise<StartUpPageCreateResult>` | int 0~3 | **정확히 1회, 첫 UI op** |
| 전체 리드로 | `rebuildPageContainer(c: RebuildPageContainer): Promise<boolean>` | bool | 레이아웃 변경 시만 |
| 텍스트 갱신 | `textContainerUpgrade(c: TextContainerUpgrade): Promise<boolean>` | bool | 잦은 텍스트 변경 우선 |
| 이미지 푸시 | `updateImageRawData(d: ImageRawDataUpdate): Promise<ImageRawDataUpdateResult>` | status string | 직렬 전용(§6) |
| 종료 | `shutDownPageContainer(exitMode?: number): Promise<boolean>` | bool | root=1 / 내부=0 (§7) |
| 마이크 | `audioControl(isOpen: boolean, source?: AudioInputSource): Promise<boolean>` | bool | Glasses|Phone |
| IMU | `imuControl(isOpen: boolean, reportFrq?: ImuReportPace): Promise<boolean>` | bool | 100~1000 step100 |
| 탈출구 | `callEvenApp(method: EvenAppMethod\|string, params?): Promise<any>` | host 결과 | 모든 typed 메서드의 원형 |
| 이벤트 | `onEvenHubEvent(cb): () => void` | unsubscribe | 이벤트 유일 진입점 |
| 기타 구독 | `onLaunchSource` / `onDeviceStatusChanged` / `onAppLocationChanged` | unsubscribe | 선택 |
| 기기/유저 | `getDeviceInfo()`, `getUserInfo()`, `get/setLocalStorage(k[,v])`, `getAppLocation()`, `start/stopAppLocationUpdates()`, `pickImageFromAlbum()`, `captureImageFromCamera()` | 모델/null | UI 무관, 권한 필요 일부 |

페이로드 모델(전부 `toJson()` 패스스루, camelCase↔protoName 양방향 파서 보유):
- `CreateStartUpPageContainer{containerTotalNum 1~12, listObject?, textObject? ≤8, imageObject? ≤4, menuObject?, widgetId?}` — widgetId는 bridge 자동 주입.
- `RebuildPageContainer` — 동일 필드(widgetId 없음); `menuObject` 생략 = 커스텀 메뉴 **제거**.
- `TextContainerProperty` — xPosition/yPosition/width/height + border(Width 0~5·Color·Radius 0~10·paddingLength 0~32) + containerID/containerName/isEventCapture/zOrderIndex + `content` + `textColor` 0~4(0.0.14+). `ImageContainerProperty` — content 없음(placeholder), width 20~288·height 20~144. `ListContainerProperty` — +`itemContainer{itemCount,itemWidth,isItemSelectBorderEn,itemName[]}`.
- `TextContainerUpgrade{containerID,containerName,contentOffset?,contentLength?,content,textColor?}` — offset/length로 부분 갱신 가능. `ImageRawDataUpdate{containerID,containerName,imageData:number[]|base64|Uint8Array|ArrayBuffer}`.
- `MenuContainerProperty{menuItems ≤10}`, `MenuItemProperty{itemName ≤32 UTF-8 bytes, itemID ≠0 uint32 unique}`.
- `ShutDownContaniner{exitMode}`(PB 표기 그대로 오타 철자 유지).

## 4. 이벤트 — 단일 진입점 `onEvenHubEvent`

- 구독 1개로 전부: `bridge.onEvenHubEvent(event => …)` → 반환값이 unsubscribe 함수.
  `event = {listEvent?, textEvent?, sysEvent?, audioEvent?, menuItemClickEvent?, jsonData?}`
  — 비어있지 않은 속성으로 라우팅 (우리 실사용: `main.ts:220`).
- `OsEventTypeList` (wire ordinal 고정): CLICK=0, SCROLL_TOP=1, SCROLL_BOTTOM=2,
  DOUBLE_CLICK=3, FOREGROUND_ENTER=4, FOREGROUND_EXIT=5, ABNORMAL_EXIT=6,
  SYSTEM_EXIT=7, IMU_DATA_REPORT=8, LONG_PRESS=9, LONG_PRESS_RELEASE=10.
  CLICK(0)은 wire에서 생략될 수 있어 `eventType ?? CLICK_EVENT` 처리 필요(`main.ts:215-218`).
- `sysEvent.eventSource` (0.0.15+ 보존): TOUCH_EVENT_FROM_GLASSES_R=1 / RING=2 /
  GLASSES_L=3 — long-press 출처 구분은 이걸로.
- `BridgeEvent` 이름표: `evenAppBridgeReady`, `deviceStatusChanged`, `evenHubEvent`,
  `evenAppLaunchSource`, `appLocationChanged`. LaunchSource = `'appMenu'|'glassesMenu'`
  (로드 완료 후 host가 정확히 1회 푸시 — reload 재발화 없음).
- `DeviceStatus{sn, connectType: none|connecting|connected|disconnected|connectionFailed,
  isWearing?, batteryLevel?, isCharging?, isInCase?}` → `onDeviceStatusChanged`.

## 5. 결과 코드

- `createStartUpPageContainer` → `StartUpPageCreateResult`: **0 success / 1 invalid /
  2 oversize / 3 outOfMemory** (host int; string 수치도 normalize). 반드시 `!== 0` 체크
  (first-app 예제도 동일 [2]).
- `updateImageRawData` → string: `success | imageException | imageSizeInvalid |
  imageToGray4Failed | sendFailed` (host int 0~3 매핑; 2는 sizeInvalid/toGray4Failed 겸용).
  "success"=전송 수락이지 픽셀 점등 확인 아님.
- `rebuildPageContainer`/`textContainerUpgrade`/`shutDownPageContainer`/`audioControl`/
  `imuControl` → boolean.
- **로컬 검증(native 미도달 차단)** `EvenHubPageContainerValidationErrorCode`:
  MISSING/INVALID/DUPLICATE_Z_ORDER_INDEX, TOO_MANY_MENU_ITEMS(>10),
  INVALID/DUPLICATE_MENU_ITEM_ID, INVALID_MENU_ITEM_NAME(>32B),
  INVALID_TEXT_BRIGHTNESS(0~4 밖). 위반 시 create=invalid, rebuild=false.
- 호스트 PB 에러명 `EvenHubErrorCodeName`: `APP_REQUEST_CREATE_PAGE_SUCCESS`,
  `…_INVAILD_CONTAINER`, `…_OVERSIZE_RESPONSE_CONTAINER`, `…_OUTOFMEMORY_CONTAINER`,
  `…_UPGRADE_IMAGE_RAW_DATA_*`, `…_REBUILD_PAGE_*`, `…_UPGRADE_TEXT_DATA_*`,
  `…_UPGRADE_SHUTDOWN_*`, `…_UPGRADE_HEARTBEAT_PACKET_SUCCESS`, `…_AUDIO_CTR_*`
  (name 또는 number 형태로 올 수 있음). `HEARTBEAT_PACKET`은 wire 수준에 존재하나
  SDK 0.0.16 공개 메서드에 heartbeat 호출은 없음 → host 관리로 추정(§9).

## 6. 필수 호출 누락/위반 → 증상 매트릭스

| 위반 | 증상 | 근거 |
|---|---|---|
| SDK 미로드 → handshake 자체 부재 | host 로딩 오버레이("프로토타입 모드, 불러오는 중")가 영구 — **화면 멈춤, 렌즈 무표시** | **q16 H1 CONFIRMED**: `main/resources/static/assets/g2-display/index.html:32-38`+`g2-boot.js:1-117`에 `waitForEvenAppBridge`/`createStartUpPageContainer`/`evenAppMessage` 0건 → 무한 노란 로딩 (`HANDSHAKE.md` §4). host 해제 트리거=createStartUpPageContainer는 추정(host 소스 외) |
| `waitForEvenAppBridge()` 미대기(일반 브라우저/프리뷰) | promise 영원 pending → 조용한 blank, 에러·로그 없음 | g2-devguard.js:2 (vendored 0.0.10 실측 주석) |
| `createStartUpPageContainer` 2회 이상/순서 위반 | 계약 위반 — 첫 UI op·1회 규칙; 이후는 rebuild/upgrade로 | README:138,515; page-lifecycle [1] |
| result 미검사 | invalid(1)/oversize(2)/oom(3) 조용히 화면 없음 | d.ts + first-app [2][3] |
| `textContainerUpgrade` ID/name 불일치 | **silent no-op** | page-lifecycle [1] |
| `updateImageRawData` 동시 전송 | 금지 — 직렬 대기 필수 (우리 120ms 페이싱: main.ts:74) | [1][3] |
| rebuild 시 `menuObject` 생략 | 커스텀 메뉴 **삭제됨**(보존 아님) — 유지하려면 매번 재전송 | [1][5] |
| root에서 `shutDownPageContainer(0)` 또는 자체 종료 UI | **QA 리젝** — root는 (1) 시스템 확인 다이얼로그 필수 | page-lifecycle [1] |
| `isEventCapture:1` 0개/2개+ | 클릭 무반응 / 규칙 위반 | local-testing 실패표(기존 KB) |
| zOrderIndex 일부만/중복 | 로컬 검증 차단 create=invalid/rebuild=false | [3][7] |
| textColor 0~4 범위 밖 | 로컬 차단 INVALID_TEXT_BRIGHTNESS | d.ts [3] |
| `flutter_inappwebview` 부재(웹 미리보기)에서 호출 | `console.warn`+resolve(undefined) silent no-op | HANDSHAKE.md §3 |
| WebView 백그라운드 복귀 | HMR/dev WS 사망 → blank → **QR 재스캔**(버그 아님) | local-testing KB |
| `imageObject`에 바로 픽셀 기대 | 이미지 컨테이너는 placeholder — `updateImageRawData` 없으면 빈 컨테이너 | [1][3] |

## 7. 종료 규칙

- `shutDownPageContainer(exitMode)`: **1 = 시스템 종료 확인 다이얼로그(root 필수)**,
  0 = 즉시 종료(내부 페이지·이미 확인된 플로우만). Dart 측 exitMode만 사용.
- 종료 경로에서 리스너 정리: 우리 코드는 `SYSTEM_EXIT_EVENT(7)`/`ABNORMAL_EXIT_EVENT(6)`
  수신 시 `unsubscribe()` (`main.ts:238-239`); 더블탭 종료는 (1) 호출(`main.ts:224-226`).
- 종료 후 재진입 = 새 WebView 로드 → 다시 **§1 순서 처음부터**(startup은 프로세스당 1회가
  아니라 페이지 로드당 1회). resume 시 startup-container 재생성
  (`main/resources/static/assets/g2-display/g2-input-map.js:36`).

## 8. repo 앵커 (사실 — 이 체크아웃)

- `candidate-artifacts/g2-app-261103g2h/src/main.ts:32` bridge attach+가드 · `:119`
  createStartUpPageContainer · `:127-133` rebuild · `:75-81` updateImageRawData(직렬,
  :74 sleep(120)) · `:203-209` textContainerUpgrade · `:220` onEvenHubEvent ·
  `:224-226` shutDownPageContainer(1) · `:238-239` unsubscribe on exit.
- `candidate-artifacts/g2-app-261103g2h/src/g2/g2-devguard.js:2,96-98` — 영원 pending
  방어 가드(3s 가이드/1.5s probe).
- `candidate-artifacts/g2-perf-261103g2p/textreuse/g2-core.js:338,390` — "startup =
  최초 1회만" 주석 동일 결론.
- `data/agent-handoff/devin-q16-handshake-261104q16/HANDSHAKE.md` — wire 계약 해독
  전문(0.0.10 dist 오프셋 기준; 0.0.16 d.ts와 공개 표면 일치 확인).
- g2-display 라이브 페이지(`main/resources/static/assets/g2-display/`)는 아직 SDK
  handshake 없음 = QR로 열면 멈추는 게 **현상태 예상 동작**(q16 결과와 일치).

## 9. NOT_RUN / 확인 필요

- PB wire에 heartbeat 패킷 성공 코드 존재하나 공개 heartbeat 메서드 없음 — host 관리 추정.
- `audioEvent` PCM 포맷·sampleRate: d.ts는 `audioPcm: Uint8Array`만 — wire 스펙 미확인.
- `getGlassesInfo` enum vs 메서드명 `getDeviceInfo` 불일치 — alias 여부 확인 필요(추정: 동일).
- 시뮬레이터는 bridge를 즉시 resolve하지만 BLE 타이밍·host 오버레이 동작은 실기 전용
  (기존 KB `g2-sim-vs-device-latency-2026-11-03.md`).

## Codex/DOT가 결정할 것

1. g2-display index.html에 SDK seam 붙일지(공식 번들 경로 vs 현재 mock 렌더 유지) — 소스 수정 권한은 dot.
2. SDK pin 0.0.16 apply(기존 SDK_CONTRACT 권장안) 시 lifecycle 문서 이행 여부 최종 판정.
3. 종료/재진입 시 startup 재생성 경로의 실기 검증 담당.

웹: W3_TECH · 검색 1회+fetch 2 · 본문확인 4(T1) · 출처 7(T1 7) · repo 앵커 6파일 · 모순 없음(getGlassesInfo/getDeviceInfo 명명만 표기 차이)
