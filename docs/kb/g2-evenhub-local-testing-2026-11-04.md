---
title: Even Hub Local Testing·QR 사이드로드 현재 공식 문서 상태 — evenhub qr 플로우, 네트워크 화이트리스트≠CORS 면제, SDK latest 0.0.16(공식 문서 페이지는 0.0.14로 지연)
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
triggers: [evenhub qr, local testing, QR sideload, Scan QR, Even Hub tab, network whitelist, app.json network, CORS, WebView, HMR, backgrounding, even_hub_sdk latest, 0.0.16, 0.0.14, container limits, isEventCapture, waitForEvenAppBridge, G2 실기, 로그인 QR]
sources:
  - url: https://hub.evenrealities.com/docs/test/local-testing
    note: 공식 Local Testing — `evenhub qr --url http://<lan-ip>:5173` → Even Hub 탭 Scan QR → 실기 렌더; HMR·실 BLE·실 입력; 백그라운드 시 WebView 죽음→재스캔; 실패표(방화벽/AP isolation/bridge 미대기/isEventCapture 누락) (Last updated 2026-06-04, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/get-started/architecture
    note: 공식 Architecture — 폰 WebView(Chromium/WKWebView)가 번들 호스팅, 렌즈는 BLE로 컨테이너 렌더+입력만; `app.json network` 화이트리스트는 Even 측 권한 체크이며 CORS 우회가 아님 — 프로덕션 fetch는 화이트리스트 AND Access-Control-Allow-Origin 둘 다 필요 (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/build/display
    note: 공식 Display&UI — 캔버스 576×288/eye 4-bit 16레벨 녹색; 페이지당 이미지 컨테이너 ≤4 + 기타 ≤8; 정확히 1개만 isEventCapture:1; 이미지 컨테이너 ≤288×144; 리스트 ≤20항목·항목당 ≤64자; zOrderIndex는 SDK 0.0.12+ (Last updated 2026-10-09, 본문 확인 2026-11-04, T1)
  - url: https://registry.npmjs.org/@evenrealities%2feven_hub_sdk/latest
    note: npm 레지스트리 실측 — latest=0.0.16, tarball even_hub_sdk-0.0.16.tgz, minAppVersion 2.2.10, engines node ^20||>=22 (실측 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/get-started/quickstart/install-tools
    note: 공식 Install Tools 페이지는 "Current version: 0.0.14, published 2026-08-20, floor 2.2.9" 기술 — npm latest(0.0.16)보다 낡은 문서값, drift 주의 (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/get-started/overview
    note: 공식 Overview — 개발 플로우 5단계(simulator → qr → pack → beta → submit); 라이브 표면은 plugins 하나, widgets/layouts/AI skills는 예정 (본문 확인 2026-11-04, T1)
---

# Even Hub Local Testing / QR 사이드로드 — 2026-11-04 현재 문서 상태

## 실기 데일리 플로우 (공식)

```
npm run dev                                  # 터미널1: dev 서버 (예 vite 5173)
evenhub qr --url "http://<lan-ip>:5173"      # 터미널2: QR 생성
```

폰: **Even Hub 탭 → 개발자 섹션 → Scan QR** → ~1초 내 실기 렌더. HMR 동작 —
파일 저장 시 재스캔 없이 렌즈가 다시 그린다. simulator `evenhub-simulator
http://localhost:5173`는 BLE 타이밍·실 입력이 없는 보조 수단.

## QR payload 규칙 (demo-1 적용)

- 공식 문서 예시는 LAN IP이지만 **어떤 도달 가능 URL이든** `--url`에 넣으면 된다 —
  demo-1 최단은 공개 `https://abandonwareai.kro.kr/assets/g2-display/index.html`
  (방화벽 추가 0, 폰 위치 무관). `127.0.0.1`/localhost는 폰에서 절대 불가 → 금지.

## 네트워크 화이트리스트 ≠ CORS 면제 (신규 명시, T1)

- `app.json`의 `network` 화이트리스트는 **Even 측 권한 체크**일 뿐 CORS 우회가 아니다.
- 프로덕션 `fetch()` = ① 도메인이 화이트리스트에 등재 AND ② 원격 API가 올바른
  `Access-Control-Allow-Origin` 등 CORS 헤더 반환 — **둘 다** 필요.
- localhost에선 되는데 WebView에서만 실패 = 거의 항상 원격 측 CORS 미설정.
- demo-1 함의: G2 WebView 번들이 `/api/chat/sync`·`/api/display/g2/auth`를 fetch할
  경로라면 18180 응답에 CORS 헤더 존재 여부를 apply 전 점검 대상에 포함.

## 로컬 테스팅 한계 (공식 표, 요약)

- 폰이 Even 앱을 백그라운드로 보내면(잠금·앱 전환) WebView 정지 → 복귀 시 백지
  → **QR 재스캔이 정상 복구 경로** (버그 아님).
- 커버 안 함: `.ehpk` 패키징·매니페스트 검증·실 권한 프롬프트·잠금 상태 QA
  (제출 전 Beta Testing 필요).
- 실패표: "Couldn't connect"=인바운드 방화벽 / 스캔 후 무응답=AP isolation /
  페이지 로드 후 백지=`waitForEvenAppBridge()` 누락 / 클릭 무응답=
  `isEventCapture:1` 누락.

## 컨테이너 한도 (576×288/eye, 4bpp 녹색 16레벨 — SSOT 재확인 일치)

- 페이지당: 이미지 컨테이너 ≤4(각 ≤288×144) + 그 외 ≤8; 이벤트 캡처는 정확히 1개.
- 텍스트 컨테이너: 정렬·폰트크기·볼드 없음(왼쪽정렬 위쪽정렬 고정). 리스트 ≤20항목·64자.
- 이미지는 createStartUpPageContainer에 포함 불가 → placeholder 생성 후 upgrade.

## SDK 버전 drift 경고

- npm `latest` = **0.0.16** (`minAppVersion` 2.2.10, node ^20||>=22) — 실측.
- 공식 Install Tools 문서는 아직 "0.0.14 / floor 2.2.9" — 문서 페이지가 npm보다
  뒤처짐. `app.json` `min_sdk_version`은 설치한 실버전에 맞출 것(공식 지침).
- 기존 KB `g2-sdk-version-contract-2026-11-03.md`(0.0.10 vendored vs 0.0.16)와
  모순 없음 — 0.0.16이 latest라는 동일 결론을 npm에서 재확인.

## 개발 모드 게이트 (요약 — 상세는 g2-devmode-registration-checklist)

hub.evenrealities.com/login(앱과 동일 계정) → 앱 재기동 → Even Hub 탭 개발자
섹션+Scan QR. CLI: `evenhub login` + `self-check --json` role≥1.
