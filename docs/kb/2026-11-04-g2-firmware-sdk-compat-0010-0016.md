---
title: G2 실사용 버전 호환성 — 펌웨어/Even 앱 floor + SDK 0.0.10→0.0.16 업그레이드 영향 (G2 demo-1 App 0.2.0, 2026-11-04)
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2
triggers: [G2 firmware compatibility, G2 펌웨어 호환, Even app version, min_app_version, min_sdk_version, sdk upgrade 0.0.10 to 0.0.16, even_hub_sdk 0.0.16, evenhub-cli 0.2.0, evenhub-simulator 0.9.5, 펌웨어 2.4.0, Even 앱 2.4.0, open-time gate, G2 demo-1 App, kr.abandonware.g2hub, com.example.g2app261103g2h]
sources:
  - url: https://www.npmjs.com/package/@evenrealities/even_hub_sdk
    note: npm 레지스트리 — `npm view` 재실측 2026-11-04: latest 0.0.16, minAppVersion "2.2.10", 게시 2026-09-24; 버전열 0.0.6~0.0.16 (T1)
  - url: https://hub.evenrealities.com/docs/reference/changelog
    note: 공식 Changelog — current versions SDK 0.0.16/CLI 0.2.0/sim 0.9.5, SDK 0.0.13이 npm minAppVersion 최초 게시(2.2.6), 0.0.10="Stronger WebView background keep-alive" (Last updated 2026-10-20, 본문 재확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/reference/versioning
    note: 공식 Versioning Policy — 0.0.x patch additive, min_app_version 오픈 시점 로컬 게이트(다운로드 시점 체크 없음) (본문 확인 2026-11-04 — 자매 KB 경유, T1)
  - url: https://support.evenrealities.com/hc/en-us/articles/13499311356943-Update-Even-G2-Firmware
    note: 공식 지원 — G2 펌웨어 수동 업데이트 조건(충전 중·배터리 50%+·앱 포그라운드), 순서=앱 먼저→펌웨어 (본문 확인 2026-11-03, T1)
  - url: https://www.npmjs.com/package/@evenrealities/evenhub-cli
    note: npm 레지스트리 — `npm view` 재실측 2026-11-04: latest 0.2.0 (2026-10-20) (T1)
  - url: https://www.npmjs.com/package/@evenrealities/evenhub-simulator
    note: npm 레지스트리 — `npm view` 재실측 2026-11-04: latest 0.9.5 (2026-09-01) (T1)
  - path: candidate-artifacts/g2-app-261103g2h/app.json
    note: repo 매니페스트 — package_id/version/min_app_version/min_sdk_version/whitelist (T1-local)
  - path: candidate-artifacts/g2-app-261103g2h/package.json + package-lock.json
    note: 의존 선언·설치 실측 — sdk ^0.0.10→설치 0.0.10, cli ^0.1.12→0.1.14, sim ^0.7.2→0.7.3 (T1-local)
---

# G2 펌웨어·Even 앱 호환성 + SDK 0.0.10→0.0.16 영향 (기준일 2026-11-04)

## TL;DR (Codex용, 한국어)

- 실사용 게이트는 2개: 폰 **Even 앱 ≥ `min_app_version`(선언 2.2.10)** + 글라스 **펌웨어 ≥ `min_sdk_version` 0.0.10 대응** — 현행 롤아웃 앱/펌웨어 **2.4.0**이면 둘 다 충족, 차단은 플러그인 **오픈 시점**에만 발생.
- npm latest = SDK **0.0.16**(floor 2.2.10)·CLI **0.2.0**·sim **0.9.5**; 우리 설치 = **0.0.10 / 0.1.14 / 0.7.3** (2026-11-04 `npm view` + lock 실측).
- 0.0.10→0.0.16은 공식 semver상 **additive** — 우리 import 8종(`main.ts:2-9`) 무파괴; 직접 이득은 0.0.16의 setTimeout/setInterval 중복콜백 수정(우리 `main.ts:72` pacing·`g2-devguard.js:105` 타이머).
- 유일한 실질 게이트 상승: pack floor 2.2.5→**2.2.10** — 2.4.0 롤아웃 아래 무위험, 단 구 폰(<2.2.10)은 오픈 차단.
- 상세 diff·shim 계약·설치 UX는 자매 KB에 있음 — 중복 기술 금지(§7).

## 1. 실사용 버전 계층 — 게이트 3개

| 계층 | floor | 현재 최신 | 게이트 시점·동작 | 근거 |
|---|---|---|---|---|
| 폰 Even 앱 | `min_app_version` **2.2.10** 선언(`app.json:6`); vendored SDK 0.0.10의 자연 floor는 **2.2.5**(선언이 stricter pin) | **2.4.0** (2026-10-26~28 롤아웃; 직전 2.3.2 = 10-10) | 플러그인 **오픈 시 로컬 체크** — 설치/다운로드 시점엔 체크 없음, 미달 시 차단+앱 업데이트 프롬프트 | versioning 정책(T1); SDK-04 실측(`2026-11-04-g2-verified-facts.md`) |
| 글라스 펌웨어 | `min_sdk_version` **0.0.10**(`app.json:7`) — .ehpk는 `--sdk-ver 0.0.10` 스탬프 | **2.4.0** (G2·R1 동시; Even AI 2.0이 요구) | 동일 오픈 게이트; 펌웨어↔SDK 정확 매핑표는 공식 미게시 → **확인 필요** | `2026-11-04-g2-beta-testers.md:96` |
| 빌드 호스트 node | SDK 0.0.16 요구 **^20‖>=22** | — | `npm install`/빌드 시점 | SDK-01(`verified-facts.md:81`) |

- 선언 `min_app_version 2.2.10`은 SDK 0.0.15+ 자연 floor와 동일값 — 0.0.10 팩 기준 과도 pin이나 현행 2.4.0 환경에선 무해(수정안 staged, 자매 KB SDK-04/HUB-01).
- 폰 앱 2.3.2(10-10)는 **앱+펌웨어 동시 업데이트**를 요구 → 2.3.x 펌웨어 계열이 현장에 존재. 구 조합(앱 2.2.x/펌웨어 2.3.x)은 우리 floor 이내지만 실기 미검증(NOT_RUN).

## 2. 펌웨어 운용 — 실사용 체크

- 펌웨어 배포 채널 = **폰 Even 앱**. 업데이트 순서: **앱 먼저 → 펌웨어**; 수동 조건 = 충전 중·배터리 50%+·앱 포그라운드 유지(공식 지원, T1).
- 2.4.0 내용(자매 KB `g2-last30d-delta-2026-11-03.md` §2): Knowledge Base(베타)·Conversate Pro·Even AI 2.0·AI Cue Expert·Dark UI — 우리 앱 의존성 없음.
- 2.3.2의 앱 레벨 **long-press 사용자화**는 SDK 0.0.14+ `LONG_PRESS_EVENT` 경로와 상호작용 가능 — 우리는 long-press 미사용이라 영향 없음(단 향후 채택 시 OS 단축키 점유 확인 필요, NOT_RUN).
- 네이티브 컨테이너 "펌웨어 표시 타임아웃" 존재 추정(커뮤니티 T3) — Even Hub 컨테이너 페이지 적용 여부 미확인 → 자매 KB `2026-11-04-g2-display-battery-latency-limits.md` §135.
- 구 펌웨어에서도 `min_sdk_version 0.0.10`만 넘으면 동작 추정 — 실기 NOT_RUN, **확인 필요**.

## 3. 우리 앱 SDK 표면 — file:line 증거

| 항목 | 값/코드 | 위치 |
|---|---|---|
| dep 선언 | `"@evenrealities/even_hub_sdk": "^0.0.10"` | `candidate-artifacts/g2-app-261103g2h/package.json:16` |
| 설치 실측 | **0.0.10** (lock packages), CLI **0.1.14**, sim **0.7.3** | `package-lock.json` (lockfileVersion 3) + `node_modules/@evenrealities/{even_hub_sdk,evenhub-cli,evenhub-simulator}/package.json` |
| 매니페스트 floor | `min_app_version "2.2.10"`, `min_sdk_version "0.0.10"` | `app.json:6-7` |
| SDK import 8종 | `waitForEvenAppBridge, TextContainerProperty, ImageContainerProperty, CreateStartUpPageContainer, RebuildPageContainer, TextContainerUpgrade, ImageRawDataUpdate, OsEventTypeList` | `src/main.ts:1-10` |
| 브리지+스타트업 | `attachWithGuard(waitForEvenAppBridge(),…)` / `bridge.createStartUpPageContainer(…)` | `src/main.ts:32`, `src/main.ts:119` |
| 이벤트 enum | CLICK·DOUBLE_CLICK·SYSTEM_EXIT·ABNORMAL_EXIT + `?? CLICK_EVENT` 폴백 | `src/main.ts:215-238` |
| 타이머 경로 | `setTimeout` sleep pacing / devguard 타이머 | `src/main.ts:72`, `src/g2/g2-devguard.js:105`, `src/g2/g2-core.js:196` |
| 미사용 권한 | network whitelist만 선언 — mic/location/camera/album API 무관 | `app.json:9-25` |
| 라이브 번들 | 동일 SDK 심볼 내장(watchForEvenAppBridge 등), 553,231B | `main/resources/static/assets/g2-hub/assets/index-sFCu3iSu.js` |

## 4. 0.0.10 → 0.0.16 델타 — 우리 코드 영향

| 변경 | 도입 | 우리 영향 |
|---|---|---|
| `minAppVersion` npm 메타데이터 | 0.0.13 (floor 2.2.6 최초 게시) | **pack 자동유도 활성화** — 0.0.10은 필드 없어 CLI 번들맵 폴백(floor 2.2.5 + info 라인); 0.0.16은 2.2.10 정확 스탬프 |
| 위치/앨범/카메라/mic 소스 | 0.0.11 | 미사용 — permissions 무관 |
| `zOrderIndex` | 0.0.12 | 미사용 — 이미지 위 텍스트 계층 표현 옵션으로 보류 |
| `textColor` 0..4 | 0.0.14 | 미사용 — 채택 시 0..4 clamp 필수 |
| `LONG_PRESS_EVENT=9`/`RELEASE=10` + 컨텍스트 메뉴/`menuItemClickEvent` | 0.0.14 | 미사용 — wire에 9/10이 와도 `eventTypeOf` 폴백(CLICK)으로 무해(`main.ts:217`) |
| `sysEvent.eventSource` 보존 | 0.0.15 | 미사용 — probe 불가 항목, 지원 주장 금지 |
| setTimeout/setInterval 중복콜백 수정 | 0.0.16 | **직접 이득** — 100ms pacing·frame-gate·devguard 타이머 신뢰도 |
| (기준) WebView background keep-alive 강화 | 0.0.10 | 현재 버전이 이미 포함 — 백그라운드 생존은 이 버전이 기준 |

- 무파괴 근거: 공식 versioning — **0.0.x patch는 additive public surface 추가만 허용**; 우리 import 8종 전부 0.0.16 표면에 존재(자매 KB가 unpkg 0.0.16 `index.d.ts` 본문 확인).
- npm 버전 불변 — 0.0.10의 부재한 `minAppVersion`은 백필 불가 → CLI 폴백 동작은 영구(공식 changelog 본문).

## 5. 업그레이드 위험 표

| 위험 | 수준 | 내용 | 완화 |
|---|---|---|---|
| 폰앱 floor 상승 2.2.5→2.2.10 | 낮음 | <2.2.10 폰은 오픈 차단 — 현행 2.4.0 롤아웃으로 희소 | 사용자 안내 "앱 최신화" 한 줄 |
| CLI 0.1.14→0.2.0 | 중간 | 명령 10개 신설·exit code 체계·`--json` 전면화 — 런북/스크립트 인터페이스 변경 | `package.json:11-13` 스크립트(pack/qr/simulate) 재검증 |
| sim 0.7.3→0.9.5 | 중간 | 0.9.x는 펌웨어 일치 수정 다수(999B text limit·컨테이너 폭/스크롤바) — 시뮬 렌더 기준선 재설정 필요 | 렌더 검수 재실행 후 채택 |
| `app.json:6` 선언 중복 | 낮음 | 0.0.16 채택 시 선언값=자동유도값 동일 → 필드 제거해도 동일 스탬프 | SDK-04 staged 수정안 |
| shim/probe 불필요화 | 낮음 | 0.0.16 고정이면 export-presence bucket probe 불요 | `g2-top10-261103g2q/sdk/shim.js` 계약 참조 |
| 실기 미검증 | — | 실기·시뮬 NOT_RUN — 문서 계약만 | apply는 dot 소유(이 레인은 미적용) |

## 6. 실사용 전 체크리스트 (사용자 관점)

1. 폰 Even 앱 버전 ≥ **2.2.10** 확인 — 현행 2.4.0이면 통과.
2. 글라스 펌웨어 최신화 — 앱에서 업데이트 프롬프트 처리(충전·50%+·포그라운드).
3. Private build 실행은 **폰 앱에서만** — 안경 메뉴 등재는 Beta 승격부터(자매 KB §3).
4. 오픈 차단 메시지 시 순서: 폰 앱 업데이트 → 펌웨어 업데이트 → 그래도 차단이면 `evenhub ls`로 build의 스탬프 floor 확인.
5. 새 build 받을 때 `min_sdk_version` 상향 여부 확인 — 상향은 단방향(구 펌웨어 유저 이탈, published 불변).

## 7. 자매 KB (중복 기술 금지 — 상세는 링크)

- `docs/kb/g2-sdk-version-contract-2026-11-03.md` — 0.0.10↔0.0.16 기능 diff·shim 계약·toJson pass-through 함정.
- `docs/kb/2026-11-04-g2-private-build-install-update.md` — 설치/업데이트/재설치/캐시·exit 4·owner 귀속.
- `docs/kb/2026-11-04-g2-evenhub-upload.md` — pack/upload/`--sdk-ver`/min_app_version 자동유도 상세.
- `docs/kb/g2-last30d-delta-2026-11-03.md` — 2.3.2/2.4.0 릴리스 내용·CLI 0.2.0 명령 목록.
- `docs/kb/2026-11-04-g2-verified-facts.md` — SDK-01/04·HUB-01 실측 행.

## 8. NOT_RUN / 확인 필요

- 실기 2.4.0(또는 2.3.x)에서 우리 private build 동작 — 실기 NOT_RUN.
- `min_sdk_version`↔최소 펌웨어 버전 매핑표 — 공식 미게시 → **확인 필요**.
- 2.3.2 long-press 사용자화와 SDK 이벤트 경로 충돌 — 실기 NOT_RUN(우리는 long-press 미사용).
- package_id 불일치(repo `com.example.g2app261103g2h` vs 지시서 `kr.abandonware.g2hub`) — 자매 KB §1과 동일, **확인 필요**.
- [2026-11-04 devin 재검증] npm 실측: sdk latest 0.0.16 · CLI latest 0.2.0 · sim latest 0.9.5; 로컬 설치 완료(전역 아님, `data/agent-handoff/devin-g2stage-sdkcheck-261104/sdk/`). `index.d.ts` 0.0.10→0.0.16 전수 diff 257행 = 신규 export 추가만·제거 0(additive 확인). `devin-g2pkg-261104` 폴더는 src·`C:\Users\nninn` 1단계·Downloads 미존재 → `candidate-artifacts/g2-app-261103g2h` 기준 유지.

웹: W3_TECH · `npm view` 4패키지 실측 + fetch 1(changelog 본문) · 본문확인 2(T1) + 자매KB T1 인용 · 출처 8(T1 6, repo 2) · 모순 없음
