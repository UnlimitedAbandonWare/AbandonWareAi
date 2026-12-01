---
title: G2 Even Hub SDK 버전 계약 — 0.0.10(vendored) vs 0.0.16(latest) diff·권장 pin·shim 계약
verified_at: 2026-11-03
review_by: 2027-02-01
importance: high
triggers: [even_hub_sdk 0.0.10, even_hub_sdk 0.0.16, sdk pin, g2-app sdk 업그레이드, textColor, zOrderIndex, LONG_PRESS_EVENT, menuItemClickEvent, minAppVersion 2.2.10, sdk shim, toJson pass-through, g2 top10]
sources:
  - url: https://www.npmjs.com/package/@evenrealities/even_hub_sdk
    note: npm — latest 0.0.16(2026-09-24), 버전 히스토리+changelog 0.0.14/15/16 본문 확인 2026-11-03 (T1)
  - url: https://hub.evenrealities.com/docs/reference/changelog
    note: 공식 Changelog — current versions SDK 0.0.16/CLI 0.2.0/sim 0.9.5, 영역별 릴리스 맵 (본문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/reference/versioning
    note: 공식 Versioning Policy — 0.0.x patch가 additive public surface 추가 가능, bump마다 릴리스 노트 읽기 (본문 확인 2026-11-03, T1)
  - url: https://unpkg.com/@evenrealities/even_hub_sdk@0.0.16/dist/index.d.ts
    note: 0.0.16 export/타입 표면 — 메뉴·검증함수·AppLocation·textColor/zOrderIndex 필드 확인 (본문 확인 2026-11-03, T1)
  - url: https://socket.dev/npm/package/@evenrealities/even_hub_sdk
    note: socket.dev — 0.0.14/0.0.15 changelog 영문 본문(버전별 교차 확인) (본문 확인 2026-11-03, T2)
---

# G2 SDK 버전 계약 (기준일 2026-11-03)

`g2-evenhub-sdk-delta-20261103.md`가 릴리스 델타를 다뤘다면, 이 문서는 **staged 후보가 실제로
쓰는 API 표면의 버전 계약**만 고정한다. 상세: `candidate-artifacts/g2-top10-261103g2q/sdk/SDK_CONTRACT.md` + `shim.js`.

## 1. 결정

- npm latest = **0.0.16** (2026-09-24). `g2-app-261103g2h`는 `^0.0.10` + vendored 0.0.10.
- 권장: **`0.0.16` pin** (+CLI 0.2.0, sim 0.9.5). 근거: 0.0.16의 setTimeout/setInterval
  중복콜백 수정이 우리 100ms pacing·frame-gate 타이머 경로에 직접 해당; floor Even App
  **2.2.10**은 현재 2.4.0 롤아웃 아래 충족.
- 공식 semver 정책상 0.0.x는 additive — 0.0.10용 코드 무파괴. 유일한 게이트는 app floor.

## 2. 우리 표면 기준 diff (0.0.10 → 0.0.16)

| 기능 | 도입 | 우리 코드 영향 |
|---|---|---|
| `zOrderIndex` (text/image/list) | 0.0.12 | 이미지 우선 화면의 뒤 텍스트 캡처 패턴에 사용 가능 — 구런타임 strip |
| `textColor` 0..4 (text + upgrade) | 0.0.14 | 디밍/계층 표시 옵션 — 0..4 clamp 필수 |
| `LONG_PRESS_EVENT=9` / `LONG_PRESS_RELEASE_EVENT=10` | 0.0.14 | 입력 레인 long-press 해석(0.0.10 enum 부재, wire ordinal은 고정) |
| contextual menu + `menuItemClickEvent` | 0.0.14 | 미사용, 향후 옵션 |
| `sysEvent.eventSource` 보존(long-press) | 0.0.15 | 우측템플/링/좌측템플 구분 — probe 불가, 지원 주장 금지 |
| setTimeout/setInterval 중복콜백 수정 | 0.0.16 | paging 타이머 신뢰도 |
| 위치/앨범/카메라/mic 소스 | 0.0.11 | 미사용 |

## 3. 함정 — 0.0.10 toJson pass-through

0.0.10 `TextContainerProperty`/`ImageContainerProperty`는 생성자에 준 **모르는 키도 toJson에
그대로 실어 보낸다**(실물 probe 확인). 즉 wire에 키가 있다고 지원으로 보면 안 되고,
미지원 런타임에서는 `G2SdkShim.normalize*Spec`이 strip해야 한다. 이것이 shim의 존재 이유.

## 4. shim 계약 요약 (`candidate-artifacts/g2-top10-261103g2q/sdk/shim.js`)

- version export 없음 → **export-presence probe**로 bucket(`0.0.10-or-earlier`/`0.0.11+`/`0.0.14+`)만 확정.
- `detectFeatures`가 capability flags 반환; probe 불가 항목(eventSource 보존 등 0.0.15 동작변경)은 항상 false = 지원 주장 금지.
- `normalizeText/Image/ListContainerSpec` — `textColor`/`zOrderIndex` strip + textColor 0..4 clamp.
- `OS_EVENT_FALLBACK` — wire ordinal 0..10 고정표; 0.0.10 enum에 없는 9/10도 호스트가 보낼 수 있음.
- 검증: `node --test candidate-artifacts/g2-top10-261103g2q/sdk/shim.test.js` → 9 pass/0 fail (2026-11-03, 실물 0.0.10 포함).

## 5. NOT_RUN / 주의

- 실기기·시뮬레이터 NOT_RUN — 계약 문서+shim만. 0.0.11~0.0.13 구간 bucket은 export로 구분 불가 → zOrderIndex는 보수적으로 strip.
- apply(dependency bump + 재벤더 + pack `--sdk-ver 0.0.16`)는 dot 소유 — 이 레인은 apply하지 않음.

웹: W3_TECH · 검색 2회+fetch 2 · 본문확인 5(T1 4) · 출처 5 · 모순 없음
