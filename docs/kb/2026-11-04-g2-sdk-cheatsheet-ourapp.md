---
title: G2 우리 앱 SDK API 치트시트 — "G2 demo-1 App" v0.2.0(candidate g2-app-261103g2h, 라이브 /assets/g2-hub/)이 실제로 부르는 Even Hub SDK 호출 표 — 시그니처·한도·우리 코드 file:line
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2
triggers: [g2 sdk cheatsheet, 우리 앱 SDK, g2-app-261103g2h, g2-hub, waitForEvenAppBridge, createStartUpPageContainer, isEventCapture, shutDownPageContainer, textContainerUpgrade, updateImageRawData, rebuildPageContainer, onEvenHubEvent, TextContainerProperty, ImageContainerProperty, ImageRawDataUpdate, OsEventTypeList, 페이지 한도, G2 demo-1 App]
sources:
  - url: https://hub.evenrealities.com/docs/build/page-lifecycle
    note: 공식 Page Lifecycle — 메서드 6표, create 결과코드 0~3, shutDown(1) root 필수(QA), textContainerUpgrade ID+name 불일치 silent no-op, updateImageRawData 동시 전송 금지·LZ4 0.0.12+, rebuild menuObject 생략=메뉴 삭제 (Last updated 2026-08-25, 본문 확인 2026-11-04, T1)
  - url: https://www.npmjs.com/package/@evenrealities/even_hub_sdk
    note: npm 레지스트리 — `npm view @evenrealities/even_hub_sdk version` = 0.0.16 (time.modified 2026-09-24), 우리 vendored = 0.0.10 (실측 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/build/display
    note: 공식 Display&UI — 캔버스 576x288·컨테이너 수 한도·이미지 288x144 (기존 KB `2026-11-04-g2-agent-quickref.md`가 당일 본문 확인 인용, T1)
---

# G2 우리 앱 SDK 치트시트 (vendored SDK 0.0.10 기준)

## TL;DR (Codex용, 한국어)

- 우리 앱이 부르는 SDK 표면은 **8개**뿐: `waitForEvenAppBridge` → `createStartUpPageContainer`(정확히 1회·첫 UI op) → 갱신 3종(`rebuildPageContainer`/`textContainerUpgrade`/`updateImageRawData`) → `onEvenHubEvent` → `shutDownPageContainer(1)`.
- 화면 구성 고정: 텍스트 컨테이너 **1개**(576x288, `containerID:1` `'g2-main'`, `isEventCapture:1`) + 이미지 **≤4개**(288x144, `containerID:10~13`) → `containerTotalNum`은 항상 5.
- 이벤트: 더블탭 → `shutDownPageContainer(1)`(root 필수), 탭 → 페이지 이동, `SYSTEM_EXIT(7)`/`ABNORMAL_EXIT(6)` → `unsubscribe()`; `CLICK_EVENT(0)`은 wire에서 생략돼 `?? CLICK_EVENT` 보정.
- 이미지는 placeholder 선언 후 `updateImageRawData`로 **직렬** 푸시(≥100ms, 우리 120ms 페이싱); wire = base64 PNG(호스트가 imageToGray4).
- vendored SDK **0.0.10** vs npm latest **0.0.16** — 공개 시그니처 동일, 신기능(textColor·LZ4·long-press·eventSource)만 미탑재. 상세 생명주기는 `2026-11-04-g2-evenhub-sdk-api-lifecycle.md`, 여긴 **우리 코드 매핑**만.

## 1. 앱 식별 (사실 — 이 체크아웃)

| 항목 | 값 | 근거 |
|---|---|---|
| package_id | `com.example.g2app261103g2h` | `candidate-artifacts/g2-app-261103g2h/app.json:2` — 지시서상 `kr.abandonware.g2hub`와 **불일치**, app.json이 사실(§7) |
| name / version | `G2 demo-1 App` / `0.2.0` | `app.json:4-5`, `package.json:4` |
| min_app_version / min_sdk | `2.2.10` / `0.0.10` | `app.json:6-7` |
| vendored SDK | **0.0.10** (의존성 선언 `^0.0.10`) | `node_modules/@evenrealities/even_hub_sdk/package.json:3`, `package.json:16` |
| npm latest | **0.0.16** (2026-09-24 publish) | `npm view` 실측 2026-11-04 |
| 라이브 서빙 | `main/resources/static/assets/g2-hub/index.html` + `assets/index-sFCu3iSu.js` | `index.html:30` — `https://abandonwareai.kro.kr/assets/g2-hub/index.html` |
| 소스(읽기 전용) | `candidate-artifacts/g2-app-261103g2h/src/main.ts` (+`src/g2/*.js` UMD) | `main.ts:1-241`; 변형 `main.ts.merged-v7` 존재(§7) |

## 2. 호출 순서 — 우리 앱 플로우 한 눈에

```
import SDK (main.ts:1-10)                       ← side-effect init, window.EvenAppBridge 설치
  → GUARD.attachWithGuard(waitForEvenAppBridge())   main.ts:32   브리지 없으면 영원 pending → 3s 후 가이드
  → bridge.getDeviceInfo() probe                    main.ts:34   안경 없음=배너(비차단), 1.5s
  → createStartUpPageContainer({1 text + 4 img})    main.ts:119  auth 화면 = QR 카드(정확히 1회)
  → updateImageRawData x4 (직렬, 120ms 간격)        main.ts:70-82
  ── 탭(CLICK) ──────────────────────────────────────────────
  → auth→answer: client.submit() → rebuildPageContainer        main.ts:139-199
      한글 있으면 bitmap 페이지(imageObject x4 + 공백 text)      main.ts:151-178
      아니면 text 페이지 1개                                     main.ts:180-199
  → 페이지 넘김: textContainerUpgrade(무깜빡임)                 main.ts:202-209
  ── 더블탭(DOUBLE_CLICK) → shutDownPageContainer(1)           main.ts:224-226
  ── SYSTEM_EXIT/ABNORMAL_EXIT → unsubscribe()                 main.ts:238-240
```

## 3. API 치트시트 — 시그니처 → 한도 → 우리 코드

시그니처는 vendored `node_modules/@evenrealities/even_hub_sdk/dist/index.d.ts`(0.0.10) 줄번호. 전부 Promise.

| API | 시그니처 (d.ts) | 반환 | 한도·규칙 | 우리 코드 |
|---|---|---|---|---|
| bridge 대기 | `waitForEvenAppBridge(): Promise<EvenAppBridge>` (`:1290`) | bridge | **모든 호출 전 필수**; `window.EvenAppBridge` 부재 시 타임아웃 없이 영원 pending | `main.ts:32` (+가드 `g2-devguard.js:100-127`, 사유 `:2`) |
| 기기 probe | `bridge.getDeviceInfo(): Promise<DeviceInfo\|null>` (`:1130`) | 모델/null | 안경 미연결 감지용, 비차단 | `main.ts:34`, `g2-devguard.js:83-94` |
| 시작 페이지 | `bridge.createStartUpPageContainer(c): Promise<StartUpPageCreateResult>` (`:1167`) | int **0 성공/1 invalid/2 oversize/3 oom** | **정확히 1회·첫 UI op** — 이후엔 rebuild/upgrade만 | `main.ts:119-125` |
| 전체 리드로 | `bridge.rebuildPageContainer(c): Promise<boolean>` (`:1169`) | bool | 레이아웃 변경 시만(깜빡임); `menuObject` 생략 = 커스텀 메뉴 **삭제** | `main.ts:127-133`(auth 재표시), `:156-176`(한글 bitmap), `:180-199`(텍스트) |
| 텍스트 갱신 | `bridge.textContainerUpgrade(c): Promise<boolean>` (`:1173`) | bool | `containerID`+`containerName` 정확히 일치 아니면 **silent no-op**; content ≤2000자 | `main.ts:203-209` (ID 1 `'g2-main'` 일치 필수) |
| 이미지 푸시 | `bridge.updateImageRawData(d): Promise<ImageRawDataUpdateResult>` (`:1171`) | string `success/imageException/imageSizeInvalid/imageToGray4Failed/sendFailed` | **동시 전송 금지 — 직렬**; imageObject는 placeholder일 뿐 | `main.ts:70-82` (`:74` sleep 120ms 직렬 페이싱) |
| 종료 | `bridge.shutDownPageContainer(exitMode?): Promise<boolean>` (`:1201`) | bool | root 페이지는 **반드시 1**(시스템 종료 확인 — QA 리젝 대상), 내부 페이지만 0 | `main.ts:225` (더블탭 → 1) |
| 이벤트 | `bridge.onEvenHubEvent(cb): () => void` (`:1266`) | unsubscribe 함수 | 단일 진입점; `event{listEvent?,textEvent?,sysEvent?,menuItemClickEvent?,audioEvent?}` | `main.ts:220`(구독) `:239`(exit 시 unsubscribe) |
| 탈출구 | `bridge.callEvenApp(method, params?): Promise<any>` | host 결과 | 모든 typed 메서드의 원형 — 우리 앱 미사용 | — |

## 4. 페이로드 모델 — 필드·한도 → 우리 값

| 모델 | 핵심 필드·한도 | 우리 값·위치 |
|---|---|---|
| `CreateStartUpPageContainer` | `containerTotalNum` 1~12(d.ts:647), `textObject` ≤8, `imageObject` ≤4 | `{containerTotalNum: 1+4, textObject:[statusText], imageObject:[4분면]}` — `main.ts:120-124` |
| `RebuildPageContainer` | 동일 필드(d.ts:682), `menuObject` 생략=메뉴 삭제 | 총 3곳 — `main.ts:128-132,157-175,181-198` |
| `TextContainerProperty` | x/y/width/height + border(Width 0~5·Color·Radius·paddingLength 0~32) + containerID/Name + **`isEventCapture`**(d.ts:346) + `content` | `{0,0,576,288, border 0/5, padding 4, ID:1, 'g2-main', isEventCapture:1}` — `main.ts:104-116,160-172,184-196` |
| `ImageContainerProperty` | 위치·크기만, **content 없음(placeholder)**; ≤288x144, 페이지당 ≤4 | `{x:0|288, y:0|144, 288x144, ID:10+i, 'g2-qr-'/'g2-han-'+i}` — `main.ts:85-97`, 4분할 `g2-app.js:157-173` |
| `TextContainerUpgrade` | `{containerID, containerName, contentOffset?, contentLength?, content}` — 부분 갱신 가능 | `{ID:1, 'g2-main', pageContent}` — `main.ts:204-208` |
| `ImageRawDataUpdate` | `{containerID, containerName, imageData: number[]\|base64\|Uint8Array\|ArrayBuffer}` | `{ID:10+i, base64 PNG}` — `main.ts:75-80`; PNG 변환 `:44-59`, raw8 폴백 `:61-67` |
| `OsEventTypeList` | CLICK=0, SCROLL_TOP=1, SCROLL_BOTTOM=2, DOUBLE_CLICK=3, FOREGROUND_ENTER=4, FOREGROUND_EXIT=5, ABNORMAL_EXIT=6, SYSTEM_EXIT=7 (d.ts:707-715) | `eventTypeOf`에서 0 생략 보정 `main.ts:215-218`; 라우팅 `:221-240` |

## 5. 페이지·컨테이너 한도 (우리 앱 기준 요약)

- 캔버스 **576x288**/eye; 우리 텍스트 컨테이너는 항상 전체 화면 1개(`main.ts:107-108`).
- 컨테이너: 텍스트 ≤8 + 이미지 ≤4, `containerTotalNum` ≤12 — 우리는 **항상 5**(1+4).
- `isEventCapture`는 **정확히 1개**, **텍스트 컨테이너에만** — 이미지엔 불가(`answer-hangul-bitmap.js:7` 주석·`:171` 공백 텍스트를 eventText로 둠).
- 문자 상한: create/rebuild **1000자**, `textContainerUpgrade` **2000자**(`g2-text-budget.js:26-27`).
- 이미지 전송: 직렬만, pacing floor ~100ms — 우리 `sleep(120)`(`main.ts:74`); send당 ~104ms 고정비 추정(`answer-hangul-bitmap.js:15-16`).
- `imageData` wire: base64 PNG 우선(호스트 `imageToGray4`가 4bpp 변환) — 시뮬 0.7.3은 raw gray8/packed-4bpp 미렌더(`main.ts:40-43` 주석).

## 6. 이벤트 맵 (우리 라우팅, `main.ts:220-241`)

| 수신 | 판정 | 동작 |
|---|---|---|
| `sysEvent`/`textEvent` = DOUBLE_CLICK(3) | `:224` | `shutDownPageContainer(1)` → `:225` |
| `sysEvent`/`textEvent` = CLICK(0) | `:229` | `APP.onTap` → auth면 answer fetch(`:232`), bitmap이면 재렌더(`:233`), 아니면 `textContainerUpgrade`(`:234`) |
| `sysEvent` = SYSTEM_EXIT(7)/ABNORMAL_EXIT(6) | `:238` | `unsubscribe()` → `:239` |
| `eventType` 누락 | `?? CLICK_EVENT` | CLICK=0은 wire 생략 대비 보정 — `:215-218` |

## 7. 확인 필요 / NOT_RUN

- **package_id 불일치**: 지시서 `kr.abandonware.g2hub` vs 실제 `app.json:2` `com.example.g2app261103g2h` — 릴리즈 전 정정 필요(추정: private build id 미반영).
- **라이브 번들 drift**: 서빙 중 `index-sFCu3iSu.js` vs candidate `dist/assets/index-BlJLVaE4.js` 해시 상이 + `src/main.ts.merged-v7` 변형 존재 — 라이브 번들이 어느 소스 빌드인지 확인 필요.
- SDK 0.0.10→0.0.16 승격 시 신기능(textColor 밝기·LZ4·LONG_PRESS 9/10·`sysEvent.eventSource`) 적용 여부 — pin 결정은 dot 소유(`g2-sdk-version-contract-2026-11-03.md`).
- 본 문서는 코드·공식문서 정적 근건만 — 실기 렌더 NOT_RUN(기존 KB `g2-sim-vs-device-latency-2026-11-03.md` 참조).

## 8. 중복 방지 — 기존 KB는 링크만

생명주기·실패 매트릭스 `2026-11-04-g2-evenhub-sdk-api-lifecycle.md` / 한 장 퀵레프 `2026-11-04-g2-agent-quickref.md` / 입력 이벤트 `2026-11-04-g2-input-events.md` / 업로드 `2026-11-04-g2-evenhub-upload.md` / manifest `2026-11-04-g2-appjson-manifest-versions.md` / 렌더 지침 `2026-11-04-g2-render-guidelines.md` / webview origin `2026-11-04-g2-webview-origin-rules.md` / QR·devserve `2026-11-04-g2-qr-devserve-packaging.md` / 검증 사실 `2026-11-04-g2-verified-facts.md` / Meta 분리 `2026-11-04-g2-vs-metadisplay-separation-guide.md` / 버전 계약 `g2-sdk-version-contract-2026-11-03.md` / 로컬 테스트 `g2-evenhub-local-testing-2026-11-04.md` / 시뮬-실기 지연 `g2-sim-vs-device-latency-2026-11-03.md`.
