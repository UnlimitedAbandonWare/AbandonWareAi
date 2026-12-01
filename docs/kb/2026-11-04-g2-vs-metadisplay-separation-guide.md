---
title: G2 vs Meta Ray-Ban Display 분리 결정 가이드 — 기기별 코드 경로·파일 소유, 공유 가능/금지 경계, 판단 순서도, 흔한 실수
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2+Meta(비교)
triggers: [g2 vs meta, G2 Meta 분리, 기기 분리, separation guide, 576x288 vs 600x600, g2-display, display/meta, MRBD G2 차이, even g2 meta, 디스플레이 기기별 경로, per-eye, 4bpp, mono green, lens receiver, G2TextBudget, DISPLAY_DEFAULTS, 공유 금지, geometry 혼용]
sources:
  - url: https://hub.evenrealities.com/docs/get-started/overview
    note: Even 공식 개발 문서 Overview — "576 x 288 px per eye, monochrome green 16 levels, BLE 5.2" (본문 확인 2026-11-03, g2-display-specs.md 인용 재확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/build/display
    note: Even 공식 Display & UI System — 컨테이너/캔버스 모델, 텍스트·이미지 제약 (본문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/reference/faq
    note: Even 공식 FAQ — 컬러/폰트 크기/이모지 불가, 이미지 갱신 ~800ms (본문 확인 2026-11-03, T1)
  - url: https://support.evenrealities.com/hc/en-us/articles/13499229138959-Specifications
    note: Even 지원 사양표 — 소비자 스펙 "Resolution 640*350" — 개발 표면 576×288과 충돌하는 두 번째 공식 수치 (본문 확인 2026-11-03, T1)
  - url: https://wearables.developer.meta.com/docs/develop/dat/display-overview/
    note: Meta 공식 Wearables DAT Display 개요 — 컴포넌트 기반 레이아웃, SDK가 안경 렌더 처리 (본문 확인 2026-11-04, T1)
  - url: https://wearables.developer.meta.com/docs/develop/dat/display-ios/
    note: Meta 공식 iOS 디스플레이 가이드 — "send() 호출마다 디스플레이 전체 교체, 증분 업데이트 없음, 세로 스크롤만" (본문 확인 2026-11-04, T1)
  - url: https://wearables.developer.meta.com/docs/develop/webapps/
    note: Meta 공식 Web Apps — MRBD 전용, 공개 HTTPS 호스팅 필수 (본문 확인 2026-11-04, T1)
---

# G2 vs Meta Ray-Ban Display 분리 결정 가이드

결론부터: **두 기기는 "서버 답 본문(텍스트)"까지만 공유하고, geometry·페이징·렌더·전송·저장 키는 전부 분리**다. 리포도 이미 그렇게 짜여 있다 — G2는 `assets/g2-display/` + `display/g2/` 패키지, Meta는 `assets/display/meta/` + `assist/DisplayConversateController`로 물리적으로 다른 소유자다. 이 문서는 그 경계를 file:line으로 고정하는 유일한 비교 문서다(나머지 KB는 단일 기기만 다룸).

## 0. 기기 상수 (T0, 혼용 금지)

| 항목 | Even Realities G2 | Meta Ray-Ban Display |
|---|---|---|
| 캔버스 | **576×288 px per-eye** | **600×600 px** |
| 색 | 모노 그린 4-bit (16단계), additive(검정=소등/투명) | 컬러 additive(검정=투명) |
| 폰트 | 고정 LVGL 단일 폰트, 크기 조절 없음, proportional | CSS/시스템 폰트, px 크기 조절 가능 |
| 갱신 | 컨테이너 단위, 이미지 ~800ms/BLE 제약 | `send()` 호출마다 전체 교체(증분 없음) [6] |
| 입력 | Even 앱 제스처(SDK 이벤트) | 터치패드 + Neural Band |
| 양안 | 서버는 **한쪽 눈 576×288만** 사전 레이아웃, SDK가 양안 합성(1152-wide 버퍼 금지) | 단일 600×600 스테이지 |

근거: G2 상수 — `main/resources/static/assets/g2-display/g2-mono-renderer.js:12` (`G2_SPEC={canvas:{width:576,height:288},perEye:true,color:'mono-green',bitsPerPixel:4,levels:16,additiveBlack:true}`), `g2-text-budget.js:19-28`. Meta 상수 — `main/resources/static/assets/display/meta/index.html:5` (`viewport width=600, height=600`), `index.html:13` (`width: 600px; height: 600px`). 640×350은 소비자 사양표 수치일 뿐 개발 캔버스가 아니다 [5]; MRBD 600×600을 G2에 적용하는 것은 T0 위반(`docs/agents-rules/DEMO1-DOC-TIER.md` T3: 다른 기기 geometry 적용 금지).

## 1. 기기별 코드 경로·파일 소유 (repo file:line)

### G2 (`assets/g2-display/` — 신규 분리 경로)

| 역할 | 파일 | 앵커 |
|---|---|---|
| 진입 페이지(로컬 프리뷰) | `main/resources/static/assets/g2-display/index.html` | `:5` viewport `width=576`, `:16,18` eye 576×288, `:40` `data-device="even-g2" data-route="/g2/"` |
| 부트/배선 | `g2-display/g2-boot.js` | `:2-3` "Meta 모듈·경로·키는 어떤 형태로도 참조하지 않는다(격리 계약)", `:8` 스토리지 `awx.g2.` 전용, `:34` endpoint `/api/chat/sync` |
| 텍스트 레이아웃(SINGLE OWNER) | `g2-display/g2-text-budget.js` | `:1` SINGLE OWNER 선언, `:19-28` `G2` 상수(linePitchPx 27, pageCharsMax 1000, upgradeCharsMax 2000), `:32-36` `MARGINS`(hintCharsMax 520) |
| 픽셀 계층(4bpp) | `g2-display/g2-mono-renderer.js` | `:12` G2_SPEC, `:9-10` per-eye 의미론·1152 금지, `:74-80` 한글 정책(romanize 기본) |
| 한글 비트맵 | `g2-display/g2-hangul-bitmap.js`, `g2-hangul-atlas.js` | index.html `:35-36` 스크립트 배선 |
| 입력 맵 | `g2-display/g2-input-map.js` | `configs/g2/g2-input-map.yml`의 JS 미러 (g2-boot.js `:5`) |
| 코어 클라이언트 | `g2-display/g2-core.js` | g2-boot.js `:30,34` `G2Core.createClient({endpoint:'/api/chat/sync'})` |
| 프로필/라우트 | `g2-display/g2-profile.js`, `g2-route.json` | g2-boot.js `:28` `G2Profile.selectProfile('g2')` |
| 서버(G2 전용) | `main/java/com/example/lms/display/g2/G2AuthQrController.java` | `:37` `@RequestMapping("/api/display/g2/auth")`, `:29-31` "Meta Display 자산·ChatGptOAuthRecoveryController.java는 건드리지 않는다 — 서비스 계층만 재사용" |
| 서버(JVM 레이아웃 포트) | `main/java/.../g2/G2TextLayout.java` | g2-text-budget.js `:5` 주석상 SSOT 선언 — **live tree 미존재(추정/계획), 생성 시 이 파일이 유일 소유자** |

### Meta (`assets/display/meta/` — 기존 경로)

| 역할 | 파일 | 앵커 |
|---|---|---|
| 렌즈 스테이지 | `main/resources/static/assets/display/meta/index.html` | `:5` viewport 600×600, `:13` body 600px |
| 수신기/계약 | `display/meta/receiver.js` | `:11` `DISPLAY_DEFAULTS`(hintFontPx 26, hintPageLines 11, hintTtlMs 20000, autoPageMs 5000, hintTargetChars 1000), `:12` 계약 상한(hintPages 128쪽×120자, conversation 1400자), `:62` 전송 `/api/assist/display/relay/` |
| 부트 | `display/meta/boot.js` | index.html이 로드하는 런타임 부트 |
| 텔레프롬프터 | `display/meta/luna-teleprompter.js` | meta 폴더 전용 |
| 서버(Meta 전용) | `main/java/com/example/lms/assist/DisplayConversateController.java` | `:454` `/api/assist/display/relay/poll`, `:462` `/ack`, `:468` `/settings`, `:478` `/lens-settings` 등 relay 군 |
| 설정/nob | `application-meta-display.yml` + `docs/volatile-knobs.md` | Fold `lensSettings`가 우선(규칙 SSOT) |

## 2. 공유해도 되는 것 vs 안 되는 것

| 공유 OK (서버/도메인 계층) | 공유 금지 (기기 표면 계층) |
|---|---|
| **서버 답 본문**: /chat·Conversate가 만드는 답 텍스트·힌트 원문 — 기기는 같은 문자열을 각자 예산으로 잘라 씀 | **geometry**: 576×288 vs 600×600, per-eye 합성 vs 단일 스테이지 — 상수 복붙 자체가 T0 위반 |
| 서비스 계층 재사용 — `G2AuthQrController.java:30-31`이 `ChatGptOAuthRecoveryOperations`만 재사용하고 컨트롤러는 분리한 선례 | **페이징·문자 예산**: Meta `hintPageLines 11`/`hintTargetChars 1000`(receiver.js:11) vs G2 `pageCharsMax 1000`/`hintCharsMax 520`·linePitch 27px(g2-text-budget.js:24,27,35) — 의미가 다른 우연히 비슷한 숫자를 이식하지 말 것 |
| Owner/세션·인증 해결(`ClientOwnerKeyResolver`, `OwnerKeyBootstrapFilter`) | **렌더 파이프**: Meta는 DOM/CSS 컬러(receiver.js fitAtomicHint), G2는 4bpp 팩킹·Bayer·한글 비트맵(g2-mono-renderer.js:55-75) |
| 공통 규칙·리스·검증 절차(lease, work-journal, doc-tier) | **전송**: Meta `/api/assist/display/relay/*` 폴링(DisplayConversateController) vs G2 `/api/chat/sync`(g2-boot.js:34)+`/api/display/g2/auth` + Even Hub SDK 컨테이너 |
| 테스트 철학(fixture·계약 테스트 패턴) | **저장 키**: Meta `lensSettings`/`saveSetting('lensDisplay')` vs G2 `awx.g2.*` 네임스페이스(g2-boot.js:8) — 키 공유 시 한 기기 저장값이 다른 기기를 덮어씀 |
| | **TTL/hold/auto-page knob 의미론**: Meta `transcriptTtlMs`/`autoPageMs`는 receiver 계약(receiver.js:11,20-23), G2는 컨테이너 TTL이 아니라 텍스트 예산으로 표현 |

## 3. 판단 순서도 (수정 요청이 오면)

```
1) 어느 기기 표면인가?
   ├─ 모르겠다 → 멈추고 사용자/브리프 확인. "디스플레이"만 적힌 작업은 기기를 먼저 확정
   ├─ G2  → 소유 파일 = assets/g2-display/*, main/java/.../display/g2/*, /api/chat/sync·/api/display/g2/*
   └─ Meta → 소유 파일 = assets/display/meta/*, assist/DisplayConversateController, /api/assist/display/relay/*
2) 고치는 층이 무엇인가?
   ├─ 답 텍스트 생성(프롬프트·모델·RAG) → 공유 서비스 계층 OK. 단 기기별 문자 예산은 각자 SSOT에서만 읽기
   ├─ 배치/페이징/폰트/픽셀/TTL → 해당 기기 소유 파일만. 다른 기기 파일은 읽기 전용 참고
   └─ 엔드포인트/계약 추가 → 그 기기 prefix 아래 신규 경로(/api/display/g2/..., /api/assist/display/...) — 상대 prefix 재사용 금지
3) 숫자가 필요한가?(폭·줄·자·ms)
   └─ 그 기기 SSOT에서만 읽기: G2=g2-text-budget.js G2/MARGINS, Meta=receiver.js DISPLAY_DEFAULTS + docs/volatile-knobs.md
4) 검증은?
   ├─ G2: Even 시뮬레이터(9898)/Even Hub QR 실기 — Meta 검증 절차(lens_visual_check)로 대체 불가
   └─ Meta: node tools\lens_visual_check\lens_visual_check.cjs 600×600 실렌더 + mrbd_visual_gate — G2에 강제하지 않음
```

## 4. 흔한 실수 (실제 관측·규칙 근거)

1. **MRBD 600×600을 G2에 적용** — 최다 실수. T0 위반(DEMO1-DOC-TIER T3 "다른 기기(MRBD geometry 적용 금지)"). G2는 항상 576×288 per-eye(g2-mono-renderer.js:12).
2. **양안 버퍼 1152×288로 레이아웃** — 서버는 한쪽 눈만 배치, SDK가 합성(g2-mono-renderer.js:10 주석, g2-boot.js:44 "미러 금지").
3. **Meta 문자 예산 이식** — `hintTargetChars 1000`·`hintPageLines 11`을 G2 힌트에 그대로 씀. G2는 `hintCharsMax 520`·64쪽 상한(g2-text-budget.js:35)과 27px 라인피치가 별개 모델.
4. **G2에 폰트 크기/컬러 CSS 요구** — 고정 LVGL 단일 폰트·모노 16단계. 폰트 크기 API 부재 [3][4]. 컬러 자산 요구도 동일 오류.
5. **저장 키 혼용** — `lensSettings`(Meta·Fold 저장값 우선)와 `awx.g2.*`(G2)를 같은 키로 읽으면 한쪽 설정이 다른 쪽 사이클을 오염.
6. **Meta `send()` 전체교체 모델을 G2에 가정** — Meta는 호출마다 전체 교체 [6], G2는 컨테이너 갱신+이미지 타일(288×144)·~800ms BLE 예산 [3]. "전면 리드로" 비용을 같은 식으로 계산하지 말 것.
7. **역방향도 오류**: G2 27px 라인피치·4bpp 패킹을 Meta 스테이지에 적용 — Meta는 DOM 측정 라인(receiver.js:252 "~13 measured rendered lines of the 600px stage").
8. **QR/인증 카드를 Meta receiver로 서빙** — G2 로그인 QR은 `/api/display/g2/auth` 전용 경로(G2AuthQrController.java:37). q16 실패(페이지에 SDK handshake 없음)도 경로 혼동 부류.

## 5. 사실 vs 추정

- 사실(본 checkout 확인): 위 file:line 전부, lease·격리 계약 주석(g2-boot.js:2-3, G2AuthQrController.java:29-34), INDEX에 Meta 전용 KB 0편.
- 사실(공식 문서): G2 576×288·모노 16단계 [1][2], 컬러/폰트크기 불가 [3], Meta DAT `send()` 전체 교체·Web App MRBD 전용 [6][7].
- 추정/확인 필요: `G2TextLayout.java`(g2-text-budget.js:5 주석상 선언, live tree 미존재), G2 `/api/chat/sync` 계약 필드(본 문서 범위 밖 — sync-client 브리프 확인), Even 소비자 사양 640×350과 개발 576×288의 reconcile 상태 [5].

## 6. Codex/DOT가 결정할 것

1. `G2TextLayout.java` JVM 포트의 생성 시점·패키지 위치(주석은 `main/java/.../g2/`를 지목하나 파일 부재).
2. G2 `/api/chat/sync`와 Meta relay 계약의 필드 단위 공유 여부(현재는 별도 계약 유지 중).
3. 두 기기 공통 "답 본문" 생성 지점을 단일 서비스로 명시할지(현재는 암묵적 공유).

## 7. 관련 KB (중복 기술 금지 — 상세는 각 문서로)

- G2 사양·폰트·CJK: `docs/kb/g2-display-specs.md`, `g2-hangul-render-20261103.md`, `g2-ble-throughput-render-2026-11-03.md`, `g2-first-screen-canvas-2026-11-03.md`, `EVEN-G2-SDK-20261104.md`
- G2 브링업/로컬 테스트: `evenhub-sdk-devqr.md`, `g2-evenhub-local-testing-2026-11-04.md`, `EVEN-G2-DEVMODE-REG-20261104.md`, `even-terminal.md`
- Meta 계약: `.agents/skills/demo1-meta-display-simple-caption/SKILL.md`(canonical), `docs/meta-display-integration.md`, `docs/meta-display-verification.md`, `docs/agents-rules/DEMO1-META-DISPLAY.md`, `docs/volatile-knobs.md`
- 규칙: `docs/agents-rules/DEMO1-DOC-TIER.md`(T0/T3), `docs/agents-rules/DEMO1-LENS-VISUAL-VERIFY.md`, `docs/agents-rules/DEMO1-MRBD-VISUAL-GATE.md`
