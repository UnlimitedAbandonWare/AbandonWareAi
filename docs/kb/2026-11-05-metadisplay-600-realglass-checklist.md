---
title: Meta Ray-Ban Display 600×600 실기(글래스) 측정 5분 체크리스트 — 프레임(clientH 582 대응)·상태바·잘림 시각 판정 + 기록 양식
verified_at: 2026-11-05
review_by: 2027-02-03
importance: high
device: Meta Display
triggers: [meta display real glass, 실기 측정, 실유리 측정, MRBD 실기, 600x600 실측, clientH 582, stage clientHeight, 상태바 잘림, status bar clipping, lens frame check, 렌즈 프레임, real device checklist, meta/index.html#view, Meta AI web app 등록, lens_visual_check 실기]
sources:
  - url: repo:main/resources/static/assets/display/meta/index.html
    note: 측정 도구로 쓰는 마크업 — body padding 8 + .stage border 1px #fff + #status 하단 행 (file:line 인용)
  - url: repo:main/resources/static/assets/display/meta/receiver.js
    note: 측정 대상 값의 폴백 기본값 — stage clientHeight 582·statusHeight 21 (file:line 인용)
  - url: repo:main/resources/static/assets/display/app.js
    note: 토큰 발급·표시 URL 조립 — lensLink()→meta/index.html#view=<token> (file:line 인용)
  - url: https://wearables.developer.meta.com/docs/develop/webapps/build/
    note: 공식 Build 가이드 — 웹앱 공개 HTTPS + Meta AI 앱 등록 경로 (T1, 등록 경로 자체는 미관측)
---

# Meta Ray-Ban Display 600×600 실기(글래스) 측정 — 5분 체크리스트

목적: `2026-11-04-metadisplay-layout-600.md` §6의 남은 NOT_RUN — **실기(글래스) 렌더**를 사용자가 5분 안에 측정해 채운다. headless Chromium 실측(stage clientHeight 582·statusH 21)은 완료(`data/agent-handoff/lens-visual-check/20261105-0309-source/results.json`, 11/11 PASS). 이 문서는 **실기 CSSOM이 그 모델과 일치하는지를 눈으로 판정**하는 절차다. G2(576×288) 지오메트리와 섞지 않는다(T0 — 이 문장이 유일한 G2 등장).

측정 원리(사실): `.stage`는 `border:1px solid #fff` 둥근 외곽선을 **항상 그린다**(index.html:15-26). body padding 8 + border 1×2를 뺀 stage clientHeight=582는 **뷰포트가 정확히 600×600일 때만** 온전히 보인다 — 어느 한 변이라도 잘리면 실기 뷰포트/레이아웃이 모델과 다르다는 직접 증거다. additive 특성상 검정 배경은 투명이라 흰 프레임·텍스트만 눈에 띈다(렌더 지침 §2).

사전 조건(1회 설정, 이미 돼 있으면 0초): 서버 생존(18180 또는 공개 URL 응답), 안경 충전·페어링 완료, Meta AI 앱 → Display 설정 → Web apps에 웹앱 등록(공식 문서 기준, 이 체크아웃 미관측 — **확인 필요**).

## 1. 절차 (타임박스 5분)

| # | 시간 | 동작 | 기대 |
|---|---|---|---|
| 0 | 0:00–0:30 | 생산자 화면 열기: `…/assets/display/index.html` (로컬 `http://127.0.0.1:18180`, 공개 `https://abandonwareai.kro.kr`) | "Meta 표시 화면" 링크 표시 |
| 1 | 0:30–1:00 | 링크 주소 복사 — 형태 `…/assets/display/meta/index.html#view=<64hex>` (app.js:125-128; 토큰 12h 유효, controller:343-344) | #view=토큰 포함 URL 확보 |
| 2 | 1:00–1:30 | 그 URL 전체(#view 포함)를 Meta AI 앱 → Display → Web apps에 등록(미등록 시). 이미 등록돼 있으면 열기만 | 안경에 웹앱 항목 표시 |
| 3 | 1:30–2:00 | 안경에서 웹앱 열기. 화면이 꺼지면(20s dim/25s sleep, DAT 공식) 2손가락 더블탭으로 깨움 | 흰 둥근 외곽 프레임 표시 |
| 4 | 2:00–4:00 | §2 M1–M3 측정(아래). 콘텐츠 없어도 프레임+상태줄은 항상 렌더됨 | M1·M2 판정 완료 |
| 5 | 4:00–5:00 | §3 기록 양식 채워 회신/저장 | verdict 1개 + 사진·메모 |

## 2. 측정 항목 (눈으로 판정 — 코드·도구 불필요)

- **M1 프레임 = clientH 582 대응**: 흰색 1px 둥근 외곽선의 **4변 전부**가 렌즈 화면 안에 온전히 보이고, 한 변도 가장자리에 잘리지 않는가.
  - PASS: 4변 전부 보임 + 상하좌우 여백이 대략 균등 → 실기 뷰포트가 600×600 페이지를 그대로 수용 ⇒ `stage clientHeight 582` 모델과 일치(사실: CSS가 600×600 고정이라 프레임이 온전하면 clientH=582 필연).
  - FAIL: 어느 변이든 잘림 → **잘린 변(상/하/좌/우)과 정도(살짝/반/전부)** 를 기록. 프레임 아예 안 보이면 별도 표기(`frame_absent`).
- **M2 상태바**: 프레임 안쪽 **최하단에 한 줄** 상태줄(예: 페이지 표시 `1/1`, 또는 `Connecting…` 등 상태 문구, 16px·높이 ≈21px 예약)이 글자 반 잘림 없이 온전히 보이는가.
  - PASS: 한 줄 온전. FAIL: 줄이 반만 보이거나 아예 잘림(`status_clipped`/`status_absent`). 상태줄은 빈 문자열 대신 nbsp로 높이가 항상 예약된다(receiver.js:525-527) — 내용 없어도 높이 검사 가능.
- **M3 텍스트 잘림** (힌트·자막이 한 번이라도 표시된 순간에만; 없으면 `skip` 허용): 힌트 첫 줄이 프레임 상단 안에서 시작하고, 마지막 자막 줄이 상태줄 위에서 끝나며, 어느 줄도 가로로 반 잘리거나 프레임 좌우 밖으로 새지 않는가.
  - PASS: 모든 보이는 줄 온전. FAIL: 잘린 줄 위치(hint N번째/cap N번째)와 방향(가로 반 잘림/좌우 넘침) 기록.
- **보조 M4 (선택, +1분)**: 설정에서 렌즈 폰트를 36으로 올린 뒤 M1–M3 재관찰(큰 폰트에서도 프레임이 안 깨지는지). 기본 26으로 돌려둘 것.
- 비교 기준: headless 582 실측 산출물 `data/agent-handoff/lens-visual-check/20261105-0309-source/600x600-f26-cap4-hp11-default.png` — 실기 화면이 이 PNG와 같은 상대 배치(프레임 여백·상태줄 위치)면 정상.

## 3. 기록 양식 (복사해 채우기)

```yaml
realglass_600:
  measured_at_kst: ""          # 예: 2026-11-05 21:40
  url_host: ""                 # public-kro-kr | local-18180
  token_age_min: null          # 발급 후 경과 분 (12h 넘으면 재발급)
  m1_frame: ""                 # pass | fail-top | fail-bottom | fail-left | fail-right | frame_absent
  m1_margin_even: ""           # yes | no | unknown
  m2_status: ""                # pass | status_clipped | status_absent
  m3_text: ""                  # pass | fail(위치/방향 메모) | skip-no-content
  m4_font36: ""                # pass | fail | skip
  reference_png_match: ""      # yes | no | unknown
  verdict: ""                  # REALGLASS-PASS | REALGLASS-FAIL | PARTIAL
  photo: ""                    # 렌즈 촬영본 파일명/경로 (있으면)
  notes: ""                    # 잘림 정도·이상 징후 자유 기술
```

합격 규칙: **M1 pass + M2 pass** 이면 `REALGLASS-PASS`(M3 skip 허용 — 콘텐츠 부재는 실패가 아님). M3까지 pass면 완전 합격. M1·M2 중 하나라도 fail이면 `REALGLASS-FAIL` + 잘린 변/줄 위치가 핵심 증거. 측정 중 화면 sleep으로 중단되면 깨운 뒤 해당 항목만 재확인 — 이미 본 항목은 다시 안 봐도 됨.

## 4. 보조 — 18180 실서빙 렌더 (같은 NOT_RUN 묶음)

데스크톱 브라우저를 정확히 600×600 뷰포트로 맞추고 `http://127.0.0.1:18180/assets/display/meta/index.html#view=<token>`을 열면 같은 M1–M3 절차로 "18180 실서빙" 항목도 채울 수 있다(뷰포트 강제는 개발자도구 device toolbar 600×600). 실기와 달리 CSSOM 수치를 개발자도구로 직접 읽을 수 있으므로 `stage.clientHeight`·`status.clientHeight` 실측값도 함께 기록하면 headless 582/21과 정량 비교가 된다.

## 5. 사실 vs 추정

- 사실(본 체크아웃 file:line): 프레임 항상 표시(index.html:15-26)·600×600 고정(:13)·body padding 8(:14)·status nbsp 예약(receiver.js:525-527)·stage/status 폴백 582/21(:499,518-519)·토큰 64hex·12h(controller:328,343-344)·URL 조립 `meta/index.html#view=<token>`(app.js:125-128).
- 사실(공식·외부): 웹앱은 공개 HTTPS 필요(로컬·사설 IP 불가) — Build 가이드. 20s dim/25s sleep·2손가락 더블탭 — DAT/공식 도움말(운영 표 §1·§4).
- 추정/확인 필요: Meta AI Web apps 등록 경로(문서 기준, 이 체크아웃 미관측) · `#view=` 해시 포함 URL의 등록 허용 여부 · 안경 브라우저가 서버를 직접 HTTPS로 치는지(운영 표 §7).
- 한계: 실기에서 CSSOM 수치(px)를 직접 읽는 개발 도구 경로는 미확인 — 이 체크리스트는 "582/21 모델과의 일치"를 시각 합격으로 판정한다. 정량 수치가 정책상 필요하면 Meta DAT/remote inspect 조사가 별도 작업(NOT_RUN).

## 검증 상태

- repo file:line 인용: index.html:13-26, receiver.js:254-268,499,518-527, app.js:125-128, controller:328,343-344 (2026-11-05 체크아웃).
- headless 582/21 실측 근거: `data/agent-handoff/lens-visual-check/20261105-0309-source/results.json` 11/11 PASS.
- **NOT_RUN**: 실기(글래스) 본 측정 자체 — 이 문서는 측정 절차이며 실행은 사용자. 18180 실서빙 브라우저 측정도 미실행.

## Codex/DOT가 결정할 것

- 시각 합격(REALGLASS-PASS)이면 §6 NOT_RUN 해소에 충분한지, 아니면 실기 CSSOM 정량 수치까지 요구할지(후자면 DAT 조사 지시서 필요).
- M1 fail 시 대응 절차(뷰포트 강제·safe-zone 조정)를 별도 지시서로 둘지 여부.
