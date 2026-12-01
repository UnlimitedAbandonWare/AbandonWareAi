---
title: Meta Ray-Ban Display 렌더 지침 한 장 — 600×600 좌표·안전 여백, additive 색/대비, 폰트 크기, 한글 줄바꿈·페이지 분할, 투과 화면 가시색, 금지 목록
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: Meta Display
triggers: [meta display render guidelines, MRBD 렌더 지침, 600x600, 600×600, additive display, 투과 디스플레이, safe zone, 안전 여백, 대비 4.5, 한글 줄바꿈, hint lines, lens font, mrbd font size, 가시색, 렌더 금지]
sources:
  - url: https://wearables.developer.meta.com/docs/develop/webapps/build/
    note: 공식 Build 가이드 — additive·색/폰트·뷰포트·D-pad 입력·미지원 API (본문 페치 2026-11-04, T1)
  - url: https://wearables.developer.meta.com/docs/develop/webapps/design/foundations/overview/
    note: 공식 UI Toolkit foundations — 색/타이포/여백 시맨틱 토큰·재질·포커스 인프라 목차 (본문 페치 2026-11-04, T1)
  - url: https://github.com/facebookincubator/meta-wearables-webapp/blob/main/AGENTS.md
    note: 공식 웹앱 플러그인 — 33ms 프레임 예산(패널 30Hz)·전송/요청 예산·Toolkit 우선 규칙 (본문 페치 2026-11-04, T1)
  - url: https://github.com/meta/meta-ray-ban-display-ui-toolkit-web
    note: 공식 UI Toolkit README — @wearables-ui-toolkit/mrbd 패키지·시뮬레이터 링크 (본문 페치 2026-11-04, T1)
  - url: https://www.meta.com/ai-glasses/retail-demo/BESTBUY_US_-_US/display/
    note: 공식 제품 사양 — 600×600 풀컬러·20° FOV·42ppd·90/30Hz·30–5000nits (형제 KB 인용분, T1)
  - url: https://www.ray-ban.com/usa/l/discover-meta-ray-ban-display
    note: 공식 제품 페이지 — 단안 LCoS+웨이브가이드 구성 (형제 KB 인용분, T1)
  - url: https://www.uploadvr.com/meta-ray-ban-display-review/
    note: 실기 리뷰 — additive 투과 체감·밝기 인상 (형제 KB 인용분, T3)
  - url: https://chromewebstore.google.com/detail/meta-ray-ban-display-simu/jpjlmmodokemlepklkdbimceggpbjcll
    note: 공식 MRBD 시뮬레이터(Chrome) — 600×600 additive 프레임 미리보기 (toolkit README 경유, T1)
---

# Meta Ray-Ban Display(MRBD) 렌더 지침 (한 장)

대상: `main/resources/static/assets/display/meta/` 렌즈 페이지와 MRBD를 노리는 모든 웹 화면. Even Realities G2(576×288 흑백)와 지오메트리·코드 경로·수치를 섞지 않는다(사용자 확정 T0 — 이 문장이 G2 수치의 유일한 등장이다). 사양·receiver 상세는 `docs/kb/2026-11-04-metadisplay-spec-receiver.md`, 분리 기준은 `docs/kb/2026-11-04-g2-vs-metadisplay-separation-guide.md` 참조.

## 1. 좌표·뷰포트·안전 여백

- 캔버스 **600×600 CSS px 고정**, 원점 좌상단. viewport 메타 `width=600, height=600, initial-scale=1.0, user-scalable=no` + `mrbd-web-app-capable` 필수 (index.html:5-6, 공식 [1]).
- `html,body` 600×600·`margin:0`·`overflow:hidden`·배경 `#000` — 뷰포트 밖 콘텐츠는 물리적으로 소실된다 (index.html:13, 공식 [1]).
- 공식 safe-area는 툴킷 시맨틱 인셋(사방 8dp → 실효 584×584)으로 존재; 단독 커스텀 페이지라도 가장자리 8~10px는 비운다 [2](형제 KB 인용 T1).
- 리포 실측 여백: body `padding:8px` (index.html:14) + `.stage` `padding:10px 12px 18px` (index.html:22) → **본문 텍스트 유효 폭 = 600−16−24 = 560px**, 세로는 status/cap 행을 뺀 나머지(grid `auto minmax(0,1fr) auto`, index.html:19-21).
- 하단 `bottom:24px` 오버레이(#gesture-pick, #luna-scripts, index.html:79/89)는 본문 겹침을 피하려고 플로트 — 새 오버레이도 같은 패턴으로.

## 2. 색·대비 (additive 투과)

- **순검정(#000)은 완전 투명** — 빛을 더하지 않으므로 실제 세계가 비친다. 검정 글자·아이콘은 "안 보임"과 동일 (공식 [1]).
- 배경은 어둡게: 어두운 배경은 투과해 사라지고, **밝은 배경은 글레어**로 가독성을 죽인다 (공식 [1]).
- 텍스트·UI는 밝고 고대비 — 공식 대비 기준 4.5:1 이상(형제 KB 인용 T1). 본문은 순백, 보조는 밝은 회색/청색 계열이 이 리포 팔레트: `#fff` hint(index.html:35), `#a8adb3` transcript(index.html:58), `#8ab4f8` status(index.html:69), 반전 선택 `#dce7ef` 배경+`#000` 글자(index.html:81/91).
- 보이는 면(surface)은 어두운 회색(#121417·#1C1E21·#24262B 툴킷 팔레트, 형제 KB 인용 T1)으로 "반투명 판"처럼 — 완전 불투명 검정보다 배경 위 존재감이 있다.
- 포커스는 밝은 시안 계열(공식 예시 `#00d4ff` border+glow [1]) — 어두운 아웃라인은 포커스로 읽히지 않는다.

## 3. 폰트 크기·타이포

- 공식 하한: **본문 16px 미만 금지, 주 콘텐츠 20–24px** [1]. 툴킷 역할 스케일(형제 KB 인용 T1): H1 28 bold·H2 22 bold·Body 16·Meta 12·인터랙티브 요소 최소 14dp.
- 리포 실측(전송 기본값, 서버 echo가 이김): hint 26px bold 700(index.html:31-32, receiver.js:11), transcript 26px medium 500 고정 소형(index.html:55-56), status 16px(index.html:67), gesture 항목 22px(index.html:80/90), nova-status 18px(index.html:74).
- 조정 가능 범위(클램프=전송 가드): font 20–36px (receiver.js:16-17; 서버 `LensDisplayPrefs.java:17` 동일 범위, 벗어나면 400 거부).
- line-height 1.25(hint·transcript·nova)/1.3(status·gesture·luna) (index.html:33,57,68,80,87), hint `letter-spacing:-0.02em`(index.html:34).
- 서체 `"Malgun Gothic", system-ui, sans-serif` (index.html:14) — 별도 웹폰트 없음, 시스템 폰트 전제.

## 4. 한글 줄바꿈·페이지 분할

- `overflow-wrap:anywhere` + `white-space:normal`(hint)/`pre-wrap`(transcript·luna) — 단어 경계 없는 한글도 임의 지점 절단 (index.html:38,61,87).
- **픽셀 실측이 정답**: `fitAtomicHint`가 숨은 probe로 `scrollHeight > lines×lineHeight` 검사해 문장 단위로 수용(receiver.js:28-49) — 고정폭·자수 상수로 줄 수를 예측해 자르지 말 것.
- 추정(실기 미확인): 유효 폭 560px에서 26px 한글은 ≈21자/줄(전각 폭 가정), 라틴은 더 많음 — `hintTargetChars` 240–1100(기본 1000, receiver.js:23)으로 서버가 길이를 먼저 조인다.
- 줄 예산: hint 4–13줄(기본 11, receiver.js:19), transcript 3–8줄(기본 4, receiver.js:18). `max-height: calc(1.25em * var(--*-lines))`로 넘침은 하드 클립(index.html:36,54).
- 문장 분할은 `Intl.Segmenter`(granularity sentence, receiver.js:38); 전부 못 넣으면 `힌트가 너무 길어요.` 폴백(receiver.js:44).
- 계약 상한: 단편 힌트 1180자, hintPages 128쪽×120자, conversation 1400자 (receiver.js:12).
- 이 렌즈는 **키 입력 없음** — 페이지 넘김은 `autoPageMs` 자동(기본 5000, 0=off, 1000–100000, receiver.js:22)이 유일 경로; 마지막 페이지 간격 단축 금지(규칙).

## 5. 밝기·투과 화면에서 보이는 색

- 광원 밝기 30–5000nits 자동 조정(주변광 센서), 수동 조정도 있음 [5][7].
- 가시성 순서(additive 특성): **순백 > 채도 높은 밝은색(시안·노랑·연두) > 밝은 회색 > 중간 회색 > 어두운색 ≈ 검정(투명)**. 흐린 낮·밝은 배경 위에서는 중간 회색이 묻힌다 — 상태·보조 정보만 회색으로.
- 실기 인상: 5000nit여도 "ghostly translucent" 체감(UploadVR [7]) — 종이 화면 같은 명암 대비를 기대하지 말고 **발광 오버레이**로 설계.
- 전면 광누출 ~2% — 옆 사람에게 화면이 거의 안 보이지만(프라이버시), 사용자에게도 그만큼 옅다 [7].

## 6. 입력·인터랙션 렌더 규칙

- 입력은 방향키(ArrowUp/Down/Left/Right)+Enter(선택)+Escape(뒤로) 매핑뿐 — 마우스·터치·물리 키보드 없음, EMG 핀치=Select (공식 [1]).
- 인터랙티브 요소는 전부 focusable + 탭 타깃 **최소 88px**, 포커스 항상 가시화 [1].
- 스크롤 자체는 웹 API로 존재하나 공식은 "avoid scrolling" [1]; 이 리포 렌즈는 키가 없어 `overflow:hidden`+autoPage로 대체 — "스크롤 불가"를 절대화하지는 않는다(규칙).
- 미지원 API: 카메라·마이크·알림 [1]. 앱 아이콘은 PNG(≥52×52) 또는 유니코드 — **SVG 불가** [1]. TTS는 `speechSynthesis` 영어 1목소리, `volume` 무시·boundary 이벤트 없음 [1].
- 성능 예산(공식 플러그인 [3]): 첫 페인트 <1s·사용 가능 <5s·초기 전송 <300KB·요청 <15개·**프레임 33ms(패널 30Hz)** — 60fps 루프 금지.
- 리포 렌즈는 읽기 전용 폴러: `#view` 토큰 `^[a-f0-9]{64}$` 검증, `/lens/text` 폴링만(receiver.js:101-107,139) — 화면에 상호작용 요소를 만들 필요가 없다.

## 7. 금지 목록

1. 밝은/흰 배경 채우기 — 글레어로 전체 가독성 붕괴 [1].
2. 검정·어두운색 텍스트/아이콘 — additive에서 투명=무표시 [1].
3. 본문 16px 미만·인터랙티브 14dp 미만 폰트 [1].
4. 호버·커서·터치 전제 UI, 포커스 없는 인터랙션 [1].
5. 600×600 밖 요소 배치·`overflow:visible` 본문 — 잘려도 에러 없이 소실 [1].
6. 고정폭/자수 상수로 한글 줄 수 예측 절단 — probe 실측(`fitAtomicHint`) 경로만 [repo].
7. 서버 검증 범위(font 20–36·줄·TTL 범위) 밖 설정 전송 — 400 `invalid_lens_settings` 거부; 저장된 Fold `lensSettings`를 클라이언트가 임의 클램프/덮어쓰기 금지 [repo+규칙].
8. `receiver.js` 변경 후 `index.html`의 `?v=sha8-…` 범프 누락 — 구버전 캐시가 계속 로드됨 (index.html:98).
9. 60fps 애니메이션·상시 requestAnimationFrame — 프레임 예산 33ms [3].
10. SVG 아이콘·카메라/마이크/알림 의존 기능 [1].
11. G2용 자산·좌표·컨테이너 API를 이 페이지에 이식 — 기기·SDK가 완전히 다르다(T0).
12. 렌즈 페이지에 URL·QR·작은 링크 텍스트 렌더 — 안경 답변은 핵심만, 링크 0개(사용자 확정).

## 8. 검증 상태

- 본문 페치(2026-11-04): 공식 build 가이드(뷰포트·색·폰트 하한·입력·미지원 API·성능), foundations 개요, 웹앱 플러그인 AGENTS.md(33ms 예산 등), UI toolkit README.
- repo file:line 인용: index.html·receiver.js 실측값 각 절 명기(2026-11-04 체크아웃).
- **추정 명시**: 한글 ≈21자/줄(전각 26px 가정 — probe 또는 실기로 확정 필요), 툴킷 dp 단위 수치(8dp safe zone·타입 스케일·4.5:1)는 형제 KB 인용(T1).
- **NOT_RUN**: 실기 색 가시성 비교·한글 줄폭 실측·lens_visual_check(이 변경은 문서-only라 해당 없음).

## Codex/DOT가 결정할 것

- 한글 자/줄 추정치를 probe·실기 측정값으로 확정할지 여부.
- 툴킷 dp 수치(8dp safe zone 등)를 repo 디자인 토큰으로 고정할지 여부.
