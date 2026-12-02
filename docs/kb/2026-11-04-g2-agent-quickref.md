---
title: G2 에이전트 한 장 퀵레퍼런스 (Codex/DOT용) — 핵심 수치·SDK 호출 순서·QR 테스트·금지 목록·상세 KB 링크
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2
triggers: [g2 quickref, G2 퀵레퍼런스, g2 cheat sheet, G2 한 장, createStartUpPageContainer, waitForEvenAppBridge, evenhub qr, 576x288, G2 QR 멈춤, G2 시작 순서, isEventCapture]
sources:
  - url: https://hub.evenrealities.com/docs/build/display
    note: 공식 Display&UI — 캔버스·컨테이너 한도·문자 상한·이미지 pacing (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/test/local-testing
    note: 공식 Local Testing — evenhub qr 플로우·HMR·실패표 (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/get-started/quickstart
    note: 공식 Quickstart — 계정 등록→개발자 섹션→Scan QR (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/cli/project
    note: 공식 CLI Project — evenhub init/qr 옵션·exit 코드 (본문 확인 2026-11-04, T1)
  - url: https://www.npmjs.com/package/@evenrealities/even_hub_sdk
    note: npm — SDK latest 0.0.16, Even App ≥2.2.10 (실측 2026-11-04, T1)
  - url: https://www.npmjs.com/package/@evenrealities/evenhub-cli
    note: npm — CLI latest 0.2.0 (실측 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/reference/changelog
    note: 공식 Changelog — SDK 0.0.16 / CLI 0.2.0 / simulator 0.9.5 (본문 확인 2026-11-04, T1)
  - url: https://github.com/even-realities/evenhub-templates
    note: 공식 템플릿 — minimal/asr/image/text-heavy 스캐폴드 (본문 확인 2026-11-04, T1)
---

# G2 에이전트 퀵레퍼런스 (2026-11-04)

대상 = Even Realities G2 + Even Hub SDK만. Meta Display(600×600 컬러)는 별도 표면 — geometry·코드 경로 혼합 금지. 자세한 근거는 §6 링크로.

## 1. 핵심 수치

| 항목 | 값 |
|---|---|
| 캔버스 | **576×288 px/eye**, 4-bit = 녹색 16단계, origin 좌상단 |
| 텍스트 | 라인 높이 27px → **~10줄/화면**, ~59자/줄(커뮤니티 실측), 단일 LVGL 폰트 |
| 문자 상한 | create/rebuild **1,000자**, `textContainerUpgrade` **2,000자** (`g2-text-budget.js:26-27`) |
| 전체 화면 텍스트 | ≈400–500자, `isEventCapture:1`이면 펌웨어 스크롤 |
| 컨테이너 | 페이지당 이미지 ≤4 + 기타 ≤8 (total ≤12); `isEventCapture` **정확히 1개** |
| 이미지 | 컨테이너당 **≤288×144**, 4bpp, LZ4 자동(SDK 0.0.12+) |
| 리스트 | ≤20항목, 항목당 ≤64자, 인플레이스 갱신 없음(리빌드) |
| 속성 | `textColor` 0–4 = 밝기(0.0.14+), `zOrderIndex`(0.0.12+, 페이지 내 unique) |
| BLE/갱신 | `updateImageRawData` **100ms pacing floor**, 풀스크린 이미지 **~800ms** |
| 버전 | SDK latest **0.0.16** / CLI **0.2.0** / sim **0.9.5**; vendored **0.0.10**; app floor 2.2.10(현재 2.4.0) |

## 2. 꼭 부를 SDK 호출 순서

1. `const bridge = await waitForEvenAppBridge()` — bridge 객체 없으면 **영원 pending**(타임아웃 없음). SDK import 부수효과가 `window.EvenAppBridge`·`window._listenEvenAppMessage`를 설치한다.
2. **`createStartUpPageContainer`** — 최초 1회만, 다른 UI op 전에 반드시. 이 호출이 host의 노란 로딩 오버레이를 해제한다. 반환: 0 성공/1 invalid/2 oversize/3 outOfMemory.
3. 이후 갱신: `rebuildPageContainer`(페이지 재구성) / `textContainerUpgrade`(무깜빡임 인플레이스, `contentOffset` 부분 갱신) / `updateImageRawData`(이미지 placeholder → raw 푸시, 직렬·동시 전송 금지).
4. 입력·수명: `bridge.onEvenHubEvent(cb)`(CLICK=0..IMU=8, 0.0.14+ LONG_PRESS=9/10), `bridge.onLaunchSource(cb)`, 종료 `shutDownPageContainer(exitMode)`.
- 이미지는 startup 컨테이너에 **실을 수 없음** → placeholder 생성 후 `updateImageRawData`.
- **q16 실증 함정**: 현재 QR 대상 `main/resources/static/assets/g2-display/index.html:32-38`은 desktop preview seam만 로드 — `g2-boot.js:1-117`에 SDK handshake 0개 → 호출 2번이 영원히 안 일어나 영구 로딩 (근거: `data/agent-handoff/devin-q16-handshake-261104q16/HANDSHAKE.md` §4).

## 3. QR 테스트 3줄

```bash
npm run dev                                   # 터미널1: dev 서버 (0.0.0.0 바인딩, 예 vite:5173)
evenhub qr --url "http://<LAN-IP>:5173"       # 터미널2: QR 출력 (로그인 불필요)
# 폰: Even Hub 탭 → 개발자 섹션 → Scan QR → ~1초 실기 렌더, 저장 시 HMR
```

- demo-1 최단(방화벽 0): `evenhub qr --url https://abandonwareai.kro.kr/assets/g2-display/index.html` — 단 현재 SDK handshake 부재로 화면 안 뜸(§2 q16).
- 전제 1회: 폰 앱에서 계정 생성 → `hub.evenrealities.com/login` 동일 계정 → 앱 재기동 → 개발자 섹션 출현.
- 실패표: `Couldn't connect`=인바운드 방화벽 / 스캔 무응답=AP isolation / 로드 후 blank=`waitForEvenAppBridge` 누락 / 클릭 무반응=`isEventCapture:1` 누락 / 재방문 blank=백그라운드 WebView 사망→**재스캔이 정상 복구**.

## 4. 금지 목록

- 임의 픽셀·풀컬러·비디오·폰트 선택·크기·볼드·정렬 옵션 — API에 없음(폰트 세트 밖 글리프는 **무음 드롭**).
- `127.0.0.1`/`localhost`를 QR payload에 — 폰에서 절대 도달 불가.
- startup 페이지에 이미지 포함 / 동시 다중 이미지 전송 / `isEventCapture` 2개 이상 / 문자 상한 초과.
- 라이브 스트리밍·틱커에 bitmap Hangul — 최소 재전송 2타일≈498ms vs 텍스트 ~100ms(5×). bitmap은 정적 카드(최종 답·인증 QR) 전용, 직렬 latest-wins만.
- `app.json network` 화이트리스트를 CORS 우회로 착각 — 프로덕션 fetch는 whitelist AND `Access-Control-Allow-Origin` 둘 다 필요.
- install-tools 문서의 "SDK 0.0.14"를 pin 근거로 — npm latest **0.0.16**이 SSOT.
- G2 수치를 Meta Display(600×600 컬러) 코드·geometry에 혼합. 반대도 금지.

## 5. repo 앵커 (file:line)

- QR 대상 페이지(SDK 없음): `main/resources/static/assets/g2-display/index.html:32-38`, `g2-boot.js:1-117`, `g2-boot.js:34`(/api/chat/sync 클라이언트).
- 실제 SDK 앱(미서빙): `candidate-artifacts/g2-app-261103g2h/src/main.ts:32` attachWithGuard, `:119` createStartUpPageContainer; vendored SDK 0.0.10 `.../node_modules/@evenrealities/even_hub_sdk/package.json:3`; d.ts 계약 `index.d.ts:1290`(waitForEvenAppBridge), `:552-578`(StartUpPageCreateResult).
- resume 경로 메모: `g2-input-map.js:36` (bridge 재연결 시 startup-container 재생성).

## 6. 더 자세한 건 (KB 링크)

| 주제 | 문서 | 절 |
|---|---|---|
| SDK API·컨테이너·BLE 한계 | `docs/kb/EVEN-G2-SDK-20261104.md` | §2–5 |
| 핸드셰이크·타임아웃·q16 원인 | `data/agent-handoff/devin-q16-handshake-261104q16/HANDSHAKE.md` | §1–4 |
| QR 사이드로드·Prototype mode·실패표 | `docs/kb/evenhub-sdk-devqr.md`, `docs/kb/g2-evenhub-local-testing-2026-11-04.md` | 전체 |
| 개발자 모드·계정 등록 | `docs/kb/EVEN-G2-DEVMODE-REG-20261104.md`, `docs/kb/g2-devmode-registration-checklist-2026-11-03.md` | 전체 |
| 버전 계약·shim | `docs/kb/g2-sdk-version-contract-2026-11-03.md` | §2–4 |
| 한글 라우팅(romanize/bitmap) | `docs/kb/g2-hangul-render-20261103.md` | §3 |
| 디스플레이 사양·폰트·글리프 | `docs/kb/g2-display-specs.md` | §4–6 |
| 첫 화면·타일·시작 비용 | `docs/kb/g2-first-screen-canvas-2026-11-03.md` | 전체 |
| BLE 처리량 상한 | `docs/kb/g2-ble-throughput-render-2026-11-03.md` | 전체 |
| 최근 60일 델타 | `docs/kb/g2-last30d-delta-2026-11-03.md`, `docs/kb/g2-evenhub-sdk-delta-20261103.md` | 전체 |
| CLI 설치 실측 | `docs/kb/evenhub-cli-20261104.md` | 전체 |
| 실기 브링업(도달성·방화벽) | `.agents/skills/demo1-g2-real-device-bringup/SKILL.md` | §절차A |

## Codex/DOT가 결정할 것

- QR 타겟에 SDK seam 추가 vs `g2-app-261103g2h` dist 서빙 — 어느 쪽으로 handshake를 봉합할지(q16 후속).
- `hangulPolicy=keep` 전환 — 실기 glyph probe 결과 필요.
- SDK pin 0.0.16 apply(dependency bump·재벤더·`pack --sdk-ver`) 시점 — dot 소유, 본 문서는 조언.
