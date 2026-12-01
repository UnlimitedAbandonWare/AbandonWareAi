---
title: Meta Ray-Ban Display 600×600 레이아웃 한 장 — .stage 3역 그리드(cue/cap/status), 오버레이 레이어(inset·z-index·상호배타), 세로 픽셀 예산 공식, 공유 줄 예산, 새 요소 배치 규칙
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: Meta Display
triggers: [meta display layout, MRBD 레이아웃, 600x600 레이아웃, 600×600 배치, .stage grid, cue cap status, 오버레이 레이어, z-index, inset 10px 12px 18px, nova-focus, luna-tp, lens-history, gesture-pick, luna-scripts, hintLineBudget, captionLineBudget, LENS_LINE_BUDGET, MIN_CAPTION_LINES, 세로 예산, 배치 규칙, 새 요소 배치]
sources:
  - url: repo:main/resources/static/assets/display/meta/index.html
    note: 레이아웃 CSS 전량 — viewport·body·.stage grid·3역 CSS·오버레이 inset/z-index (본 체크아웃 file:line 인용)
  - url: repo:main/resources/static/assets/display/meta/receiver.js
    note: 줄 예산 공식·픽셀 측정 경로·paint() 레이어 상호배타 분기 (본 체크아웃 file:line 인용)
  - url: https://wearables.developer.meta.com/docs/develop/webapps/build/
    note: 공식 Build 가이드 — safe zone·폰트 하한 값 자체는 형제 render 지침이 SSOT, 여기서는 링크만 (T1)
---

# Meta Ray-Ban Display(MRBD) 600×600 레이아웃 (한 장)

대상: `main/resources/static/assets/display/meta/` 렌즈 페이지의 **공간 배치** — 어떤 요소가 어느 상자에 몇 px로 놓이고, 남는 세로 예산이 힌트·자막에 어떻게 나뉘는가. 색·대비·폰트 값·한글 줄바꿈 규칙·페이지 분할·금지 목록은 형제 `2026-11-04-metadisplay-render-guidelines.md`(이하 렌더 지침)가 SSOT — 이 문서는 배치·레이어·픽셀 예산만 다루고 겹치는 값은 링크한다. 사양·receiver 계약은 `2026-11-04-metadisplay-spec-receiver.md`, 입력 이벤트는 `2026-11-04-metadisplay-input-events.md`, 자막 표시 규칙은 `2026-11-04-metadisplay-input-subtitle.md` 참조. G2(576×288) 지오메트리와 섞지 않는다(T0 — 이 문장이 유일한 G2 등장).

## 1. 배치 지도 (상자 → DOM → CSS 근거)

- `html,body` 600×600 고정·`overflow:hidden`·배경 `#000` (index.html:13) — 캔버스·안전 여백 값 자체는 렌더 지침 §1.
- `body`는 flex 컨테이너, `padding:8px` (index.html:14).
- `.stage` = `position:relative` + grid 1열 3행 `auto minmax(0,1fr) auto`, 영역 `"cue" "cap" "status"`, `gap:10px`, `padding:10px 12px 18px`, `border:1px solid #fff`(보이는 외곽 프레임), `border-radius:12px`, `overflow:hidden` (index.html:15-26). **3행 외 새 grid row를 추가하면 §2 예산 공식 전부가 깨진다.**
- 행 배정: `#hint`→cue(index.html:27-28), `#transcript`→cap(41-42), `#status`→status(64-65). DOM 순서는 오버레이 4종이 먼저 오고(index.html:102-105) hint→transcript→status(106-108) — 오버레이는 absolute라 흐름 밖.
- `#transcript`는 `align-self:end`로 cap 행 **하단에 닻** (index.html:45) — cap 행이 minmax(0,1fr)로 남는 세로를 다 가져도 텍스트는 하단에 붙고, 힌트는 위에서부터 쌓인다. 자막·힌트가 한 화면을 위(힌트)·아래(자막)로 나눠 쓰는 구조가 이 한 줄에서 온다.
- 절대 오버레이 4종: `#nova-focus`(index.html:73), `#luna-tp`(83), JS 생성 `#lens-history`(receiver.js:444-449) — 셋 다 동일 상자 **`inset:10px 12px 18px`** = .stage 패딩 안쪽 영역과 같은 박스. `#gesture-pick`(index.html:79)·`#luna-scripts`(89) — `left:50%; bottom:24px; transform:translateX(-50%)` 하단 중앙 플로트.

## 2. 세로 픽셀 예산 (공식)

`.stage` clientHeight ≈ **582px** (=600 − body padding 8×2 − border 1×2; receiver.js:499 폴백 기본값과 일치). 내부 사용 가능 높이:

```
usable = 582 − padding 28(10+18) − status ≈21(16px×1.3) − gap 10×2 − 2 = 511px
```

힌트/자막 분배는 고정 줄 수가 아니라 **픽셀 예산**으로 결정한다(receiver.js:260-262 주석):

```
hint 가용 px = usable − MIN_CAPTION_LINES(3) × transcriptFontPx × 1.25      (receiver.js:257)
hint 실제 줄 = max(1, min(요청 hintPageLines, LENS_LINE_BUDGET=13,
                        ⌊hint 가용 / (hintFontPx×1.25)⌋))                    (receiver.js:254-258)
cap  실제 줄 = max(3, min(transcriptMaxLines,
                        ⌊(usable − hint 실측 clientHeight) / (transcriptFontPx×1.25)⌋))  (receiver.js:263-268,519-520)
```

기본값 대입(두 폰트 26px → 줄당 32.5px): hint 가용 = 511−97.5 = 413.5 → ⌊12.7⌋=12 → min(11,13,12) = **힌트 11줄**; cap = ⌊(511−357.5)/32.5⌋ = **자막 4줄**. 최대 폰트 36px(줄당 45px) 대입: hint 가용 = 511−135 = 376 → ⌊8.35⌋=**힌트 8줄**, cap = ⌊(511−360)/45⌋=**3줄** — 폰트를 키우면 줄 수가 줄어 총 점유 픽셀은 보존된다. 설정값 범위(font 20–36, 줄 범위)는 렌더 지침 §3.

## 3. 공유 줄 예산 규칙

- 상수 `LENS_LINE_BUDGET=13`, `MIN_CAPTION_LINES=3` (receiver.js:254) — 힌트+자막이 스테이지 한 벽을 함께 나누는 단일 예산.
- cue가 cap 3줄을 **먼저 예약**하고 자기 줄 수를 계산한다(receiver.js:257) — 자막은 힌트가 아무리 커져도 최소 3줄을 잃지 않는다(receiver.js:262 주석, index.html:53 `min-height:3.75em`).
- 힌트가 있으면 자막은 힌트 **실측 높이**(clientHeight)를 뺀 나머지 픽셀을 정수 줄로 환산해 상한을 매 페인트 다시 정한다: `transcript.style.maxHeight = capLines×1.25em` (receiver.js:514-522). 힌트가 없으면 설정값 `transcriptMaxLines`(기본 4, 클램프 3–8, receiver.js:11,18)가 그대로 상한.
- `.has-cue`는 paint()가 토글하는 **상태 마커 클래스**(receiver.js:510) — CSS 규칙이 없어 스타일 영향은 0이다(후크/테스트용).
- 줄 측정은 예측이 아니라 실측: `scrollHeight`/`clientHeight`/`getComputedStyle`을 매번 읽어(fitCaption receiver.js:285-297, splitHintPages 665-700) 숨은 probe로 재측정한다 — 고정폭·자수 상수로 줄 수를 자르지 말 것(렌더 지침 §4).

## 4. 오버레이 레이어·상호 배타

| 레이어 | 상자 | z-index | 표시 중 숨기는 것 |
|---|---|---|---|
| 기본 본문 | grid 3역 | — | — |
| `#nova-focus` | inset 10/12/18 (index.html:73) | 없음(DOM 순서로 최하) | hint+transcript, status 조건부 |
| `#luna-tp` | inset 10/12/18 (index.html:83) | 4 | hint+transcript |
| `#gesture-pick` | bottom:24px 플로트 (index.html:79) | 5 | 겹쳐 표시(본문 비활성 아님) |
| `#luna-scripts` | bottom:24px 플로트, max-height 60% (index.html:89) | 6 | 겹쳐 표시 |
| `#lens-history` | inset 10/12/18 (receiver.js:446) | 7 | hint+transcript+status 전부 |

- 상호 배타는 CSS가 아니라 `paint()`의 **조기 return 분기**로 강제한다 — focus → luna → history 순으로 본문을 숨기고 끝낸다(receiver.js:505-507). 새 오버레이는 z-index만으로는 부족하고 이 분기 체인에 합류해야 한다.
- `[hidden]`, `#transcript:empty`, `#hint:empty`는 `display:none !important`(index.html:72) — 숨긴 요소는 clientHeight=0이라 **측정 전에 반드시 unhide**(receiver.js:562,581 주석).
- `#lens-history`는 JS 동적 생성: 패널 `inset:10px 12px 18px`·zIndex '7'·fontSize 26px·lineHeight 1.25, 제목 22px, 본문 `max-height:calc(100% − 84px)`, 하단 상태 18px, 목록은 최대 7행 표시(receiver.js:446-449,466-467).
- status 행은 빈 문자열 대신 nbsp로 **항상 높이를 예약**(receiver.js:525-527) — 페이지 표시·상태 문구가 사라져도 자막 하단이 점프하지 않는다.

## 5. 새 요소 배치 규칙 (placement)

1. 본문류는 새 grid row를 만들지 말고 기존 3역(cue/cap/status) 중 하나에 합류하거나 오버레이로 — grid 변경은 §2 공식의 `padding·gap·statusHeight` 전제를 깬다.
2. 새 전체 오버레이 = `position:absolute; inset:10px 12px 18px; background:#000; overflow:hidden` + z-index 4–7 사이 + paint() 배타 분기 추가 (nova/luna/history 패턴 그대로).
3. 새 보조 바 = `left:50%; bottom:24px; transform:translateX(-50%)` 플로트 패턴(index.html:79,89) — 본문을 밀지 않고 겹친다.
4. 오버레이 내부 폰트는 기존 스케일을 재사용: 목록 항목 22px(index.html:80,90), 제목 18px(74,86), 페이지 표시 16px(88) — 새 크기를 발명하지 않는다. 본문 16px 미만 금지 등 폰트 값 자체는 렌더 지침 §3.
5. status 행에 넣는 문구는 한 줄(16px×1.3≈21px)에 들어가야 §2 공식이 성립 — 두 줄 이상은 statusHeight 기본값 21을 깬다(receiver.js:499,524-527).
6. 측정 프로브는 실측 `clientWidth`를 복사해 숨은 위치에서 재측정한다(receiver.js:30-35) — 본문 유효 폭(600−16−24 = 560px)을 상수로 박지 말 것. 한글 줄바꿈·페이지 분할 규칙 자체는 렌더 지침 §4.
7. 오버레이 배경은 `#000` — additive 특성상 검정은 투명이므로 덮는 순간 아래 본문은 "가려지는" 게 아니라 빛이 사라져 안 보이게 된다(렌더 지침 §2/§5).

## 6. 검증 상태

- repo file:line 인용: index.html:13-91(CSS 전량·DOM 순서 100-108), receiver.js:11,254-268,285-297,444-449,466-467,496-528,562-585,665-700 (2026-11-04 체크아웃).
- §2 픽셀 계산은 공식 대입값 — stage clientHeight 582·statusHeight 21은 코드 폴백 기본값(receiver.js:499,518-519)과 일치. **headless Chromium 600×600 CSSOM 실측으로 확인(2026-11-05)**: stage rect 584(border 1×2 포함)→clientHeight·scrollHeight 582, status clientH 21(used 20.8) — `lens_visual_check --serve-source` 11/11 PASS, `data/agent-handoff/lens-visual-check/20261105-0309-source/results.json`. 실기(글래스) CSSOM은 여전히 미측정.
- 중복 점검: 색/대비·폰트 값·한글 줄바꿈 규칙·페이지 분할·금지 목록 = 렌더 지침 SSOT로 링크만, 본문 재기술 없음.
- **NOT_RUN**: 실기(글래스) 렌더·18180 실서빙 렌더. headless source-mode 렌더는 위 행의 results.json 참조(측정 목적 2026-11-05 실행).

## Codex/DOT가 결정할 것

- stage clientHeight·statusHeight의 **실기(글래스)** CSSOM 값 — headless Chromium 실측은 582/21로 확정(§6, 2026-11-05). 실기기기 측정이 정책상 필요한지 여부만 Codex/DOT 판정.
- JS 생성 오버레이 z-index 상한(현재 history=7) 정책 — 새 오버레이가 더 위로 가야 하는 경우의 배정 규칙 문서화 여부.
