---
title: Even Realities G2 디스플레이 사양·렌더 한계 — 해상도(576×288 vs 640×350), 모노 4-bit, 폰트, CJK/한글 글리프, 텍스트 레이아웃
verified_at: 2026-11-03
review_by: 2027-02-01
importance: high
triggers: [g2 display, G2 디스플레이, 576x288, 576×288, 640x350, 640×350, G2 해상도, G2 폰트, LVGL font, 한글 글리프, 한글 렌더, CJK, G2 텍스트, text container, 이븐 G2, even g2 render, 렌즈 텍스트, G2_TEXT_LINES, updateImageRawData, textContainerUpgrade, 컨테이너 모델, 4-bit greyscale, micro-LED green]
sources:
  - url: https://hub.evenrealities.com/docs/get-started/overview
    note: 공식 개발 문서 Overview — "576 x 288 px per eye, monochrome green 16 levels, BLE 5.2" (Last updated 2026-08-29, 본문 검색결과 전문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/build/display
    note: 공식 개발 문서 Display & UI System — 캔버스/컨테이너/텍스트·리스트·이미지 제약/폰트 섹션 (Last updated 2026-10-09, 본문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/build/design-guidelines
    note: 공식 개발 문서 UI/UX Design Guidelines — 디스플레이 제약·아이콘 규격·유용 문자 표 (Last updated 2026-07-10, 본문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/reference/faq
    note: 공식 개발 문서 FAQ — 컬러/폰트/이모지 불가, ~800ms 이미지 갱신, zOrder/textColor SDK 버전 요구 (Last updated 2026-10-09, 본문 확인 2026-11-03, T1)
  - url: https://support.evenrealities.com/hc/en-us/articles/13499229138959-Specifications
    note: 공식 지원 사양표 — "Resolution 640*350, 27.5°, 60Hz, 1200nits, Micro LED green, BLE 5.4" (게시일 미표기, 본문 검색결과 전문 확인 2026-11-03, T1)
  - url: https://support.evenrealities.com/hc/en-us/articles/13755354799247-Language-Support
    note: 공식 지원 Language Support — "Text display on Even G2" 언어 목록에 Korean·Japanese·Chinese(간/번) 포함 (게시일 미표기, 본문 검색결과 전문 확인 2026-11-03, T1)
  - url: https://github.com/even-realities/everything-evenhub/blob/main/skills/font-measurement/SKILL.md
    note: 공식 GitHub(even-realities org) — @evenrealities/pretext: 라인 높이 27px 고정, 리스트 항목 40px·수평 패딩 12px, 폰트 폴백 체인 evenroster→evenroster_crylgrek→cn, CJK(중·일·한)+Bopomofo 지원 (검색 스니펫 전문 확인 2026-11-03, T1)
  - url: https://www.npmjs.com/package/@evenrealities/pretext
    note: 공식 패키지 README — 픽셀 정확 텍스트 측정, "Latin, Cyrillic, Greek, CJK (Chinese, Japanese, Korean), Bopomofo" (npm 페이지 403으로 게시/버전 날짜 미확인, README 스니펫 기준 2026-11-03, T1)
  - url: https://eyejive.com/even-g2-two-resolutions-support-page-glossary/
    note: 미디어 보도 — 두 공식 해상도 충돌 정리, 비공식 패치의 "실물 640×480·개발 노출 576×288" 주장 인용(미검증) (게시 2026-10-20, 본문 확인 2026-11-03, T3)
  - url: https://www.engadget.com/2288658/even-realities-g2-smart-glasses-review/
    note: 리뷰 — G2 640×350(G1 640×200 대비), FoV 27.5°(G1 25°), 60Hz(G1 20Hz), 1200nits(G1 1000nits) (게시일 미표기, 검색 스니펫 기준 2026-11-03, T2)
  - url: https://buildforglasses.com/devices/even-g2/
    note: 서드파티 스펙 집계 — 두 출처 해상도 차이 나란히 표기 (페이지 내 checked 2026-10-22 표기, 검색 스니펫 기준 2026-11-03, T3)
  - url: https://github.com/nickustinov/even-g2-notes/blob/main/docs/display.md
    note: 커뮤니티 리버스엔지니어링 노트 — 글리프 표·fullwidth 모노스페이스 우회·이미지 제약 (시뮬레이터 v0.0.7·2025-02 기준 명시, 본문 확인 2026-11-03, T3)
  - url: https://www.npmjs.com/package/even-toolkit
    note: 커뮤니티 툴킷 README — G2_TEXT_LINES=10, image tile 288×144, 타이포그래피 표(WebView용 추정) (검색 스니펫 기준 2026-11-03, T3)
  - url: https://github.com/chortya/epub-reader-g2
    note: 커뮤니티 EPUB 리더 — 실측 "~59자/줄" (게시일 미확인, 검색 스니펫 기준 2026-11-03, T3)
  - url: https://zenn.dev/bigdra/articles/eveng2-sdk-features
    note: 커뮤니티 실측 메모(일본어) — TextContainerProperty 동작, 글자수 상한, 폰트 크기 API 부재 (게시일 미확인, 검색 스니펫 기준 2026-11-03, T3)
---

# Even Realities G2 디스플레이 사양·렌더 한계

demo-1의 Even Hub 앱은 **눈당 576×288 px, 16단계 녹색 그레이스케일(4-bit)**을 사용한다. 레이아웃, 이미지 래스터, SDK 컨테이너 좌표 및 테스트 픽스처가 따르는 기준이다. [Even Hub 개발 문서](https://hub.evenrealities.com/docs/getting-started/architecture)와 [g2-profile.js](../../main/resources/static/assets/g2-display/g2-profile.js)에서 확인했다. 640×350은 [소비자 지원 사양표](https://support.evenrealities.com/hc/en-us/articles/13499229138959-Specifications)의 수치이며, 640×400은 이전 프로젝트 메모에 남은 수치다.

## 1. SDK 캔버스와 소비자 사양표

| 출처 | 수치 | 성격 |
|---|---|---|
| 개발 문서 Overview/Glossary | **576 × 288 px per eye** | SDK 좌표 범위와 일치(xPosition 0–576, yPosition 0–288) [1][2] |
| 지원 사양표(support) | **640 × 350** | 소비자 스펙 — FoV 27.5°·60Hz·1200nits와 함께 게시 [5] |
| 비공식 패치 주장 | 실물 패널 640×480, 576×288은 개발 노출 영역 | 단일 커뮤니티 주장, 미검증 [9] |

- EyeJive(2026-10-20)가 이 충돌을 공식 기록으로 정리: 두 문서 모두 같은 프레임을 기술하며, Even이 어느 쪽이 출하 하드웨어인지 밝히지 않음. "안전한 해석은 보수적인 것 — 작은 패널 가정" [9].
- BLE 버전도 문서마다 다름: 개발 문서 5.2 vs 지원 사양표 5.4 [1][5].
- G1 대비(Engadget 리뷰): 640×350(G1 640×200), 27.5°(25°), 60Hz(20Hz), 1200nits(1000nits) — 소비자 스펙 기준의 세대 차이 [10].
- **demo-1 repo 판정**: 기존 KB·스킬이 "576×288 per-eye mono green 4bpp"로 기록해 왔고(`var/archive/g2-evenhub-legacy/evenhub-sdk-devqr.md` — 2026-11-26 `docs/kb/`에서 이관, `demo1-g2-real-device-bringup`), Even Hub SDK는 컨테이너 좌표를 0–576/0–288로 검증한다. Hub 앱용 지오메트리는 576×288을 SSOT로 유지. 640×350은 소비자 사양표를 인용할 때 출처를 함께 표시.

## 2. 물리 디스플레이 사양

- 듀얼 micro-LED(눈당 1), **모노 그린**, 웨이브가이드, 양안(binocular), passthrough 98% [1][5]
- 색심도: **4-bit 그레이스케일 = 16단계 그린**. 흰 픽셀=밝은 그린, 검정=꺼짐(투명). 컬러 렌더 불가 — 소스 자산은 그레이스케일로 만들고 하드웨어가 틴트 [2][4]
- 임의 픽셀 드로잉 불가 — 표면은 **컨테이너 모델**(텍스트·이미지·리스트)이며 CSS/flexbox/DOM 없음 [2][4]
- 호스트(폰 앱)가 전송 전 4-bit 그레이스케일로 변환 — 앱에서 1-bit 디더링을 하면 오히려 품질이 나빠짐(커뮤니티 조언) [12]
- 지원표 부가 스펙: 60Hz, 최대 1200nits, FoV 27.5° — 소비자 문서 기준 [5]

## 3. 컨테이너 모델 제약 [2]

- 페이지당 **이미지 컨테이너 최대 4 + 기타 컨테이너 최대 8** (총 12)
- `isEventCapture: 1` 컨테이너 **정확히 1개** — 모든 입력이 그 컨테이너로 라우팅
- 겹침 가능; `zOrderIndex`(SDK 0.0.12+)로 명시적 스태킹 — 페이지 단위 **all-or-nothing**, 값은 페이지 내 유일. 미지정 시 선언 순(나중이 위)
- 배경/채우기 속성 없음 — 유일한 장식은 border: `borderWidth` 0–5, `borderColor` 0–15(text는 0–16), `borderRadius` 0–10, `paddingLength` 0–32
- `containerName` 최대 16자, `containerID` 페이지 내 유일
- 공유 좌표: `xPosition` 0–576, `yPosition` 0–288, `width` 0–576, `height` 0–288
- 검증은 SDK가 로컬에서 수행 — 위반 시 기기에 도달하지 않고 에러 코드 반환

## 4. 폰트

- **단일 LVGL 폰트가 펌웨어에 베이크** — 폰트 선택·크기 조절·볼드/이탤릭/정렬 옵션 전부 없음. **비모노스페이스(가변폭)** [2][12]
- 라인 높이 **27px 고정**, 리스트 항목 높이 40px 고정·수평 패딩 12px (`@evenrealities/pretext` 공식 측정 라이브러리) [7][8]
- 폰트 세트 밖 문자는 **조용히 드롭**(placeholder glyph도 안 뜸) [2]
- `textColor`(SDK 0.0.14+): 이름과 달리 **밝기 0–4 다섯 단계**. 생략 시 기본 4(최밝). `textColor: 0`은 사실상 안 보일 수 있음. `borderColor`의 0–15와 다른 스케일 [2][4]
- 폴백 체인: `evenroster → evenroster_crylgrek → cn` — getAdvW가 이 순서로 advance width 조회 [7]
- **모노스페이스 우회(커뮤니티)**: CJK fullwidth 문자는 Unicode East Asian Width(F/W) 상 서로 같은 폭 — ASCII→fullwidth 변환(+0xFEE0), 스페이스는 U+3000(ideographic space). 그리드형 UI에 사용 [12]
- 정렬 우회: "가운데 정렬"은 스페이스 패딩으로 수동 [2]
- 참고: even-toolkit의 타이포그래피 표(24/20/17/15/13/11px)는 **폰 측 WebView 설정 UI용 디자인 토큰**(커뮤니티 문서 근거, 추정) — 렌즈 렌더 폰트와 무관 [13]

## 5. CJK / 한글 글리프 지원

- **공식 지원 페이지 "Text display on Even G2" 목록에 Korean·Japanese·Chinese(간체/번체)·Cantonese 포함** — 한글 텍스트 표시는 공식 기능 목록상 지원 [6]
- `@evenrealities/pretext`(공식): "Wide character support — Latin, Cyrillic, Greek, **CJK (Chinese, Japanese, Korean)**, Bopomofo". CJK 경계 줄바꿈 처리 포함 [8]
- 커뮤니티 글리프 표(시뮬레이터 v0.0.7, 2025-02 — 실기·현 펌웨어와 다를 수 있음, STALE 주의) [12]:
  - ASCII/Latin-1: 5자(¨ ¯ ´ µ ¸) 빼고 거의 완전
  - 화살표 12자(←↑→↓↔↕↖↗↘↙⇒⇔), 박스 드로잉 단선 대부분(점선/이중선 다수 누락), 블록 요소 부분, 기하 도형 선택적, 기타 심볼 13자(★☆☉☎☏☜☞♠♡♣♤♥♧), 타이포 심볼 소수(©®™†※°∞), 위/아래 첨자, 분수 소수
  - **완전 부재**: Miscellaneous Technical(U+2300–23FF), Dingbats, **이모지(U+1F300+)** — 공식 FAQ도 "이모지 불가" 확인 [4]
  - CJK ideographs(日火水木金土 등)·Bopomofo(ㄌㄛㄜ)·fullwidth Latin/숫자 렌더 확인
- **한글(Hangul) 범위 전체가 펌웨어 폰트에 있는지는 미확인** — 공식은 "한국어 텍스트 표시 지원"만 명시하고 글리프 범위 표는 없음. 누락 글리프는 무음 드롭이므로 한글 출력 기능은 실기 테스트 필수 → **NOT_RUN(실기 한글 렌더)**
- 디자인 가이드의 "유용 문자" 표: 진행바 `━ ─ █▇▆▅▄▃▂▁`, 내비 `▲△▶▷▼▽◀◁`, 선택 `●○ ■□ ★☆`, 보더 `╭╮╯╰ │─`, 카드 `♠♣♥♦` — 전체 글리프 표는 커뮤니티 노트 참조 [3][12]

## 6. 텍스트 레이아웃 한계 [2]

- 텍스트 컨테이너: **왼쪽 정렬·위쪽 정렬만**. 정렬 옵션·폰트 크기·볼드/이탤릭 없음
- 컨테이너 폭에서 자동 줄바꿈, `\n`은 강제 개행
- 내용 오버플로: `isEventCapture: 1`이면 펌웨어가 내부 스크롤(끝 도달 시 `SCROLL_TOP_EVENT`/`SCROLL_BOTTOM_EVENT` 경계 이벤트). 아니면 **클립** [2][12]
- 문자수 상한: `createStartUpPageContainer` **1,000자**, `textContainerUpgrade` **2,000자**, `rebuildPageContainer` **1,000자**
- 풀스크린(576×288) 텍스트 ≈ **400–500자** — 공식 권장은 400–500자 단위 사전 페이지네이션 + 스크롤 이벤트로 리빌드 [2][3]
- 커뮤니티 실측: 표준 레이아웃 **~59자/줄**, 라인 높이 27px → 288÷27 ≈ **10줄**(even-toolkit `G2_TEXT_LINES=10`과 일치) [7][13][14]
- 리스트 컨테이너: **항목 ≤20개, 항목당 ≤64자**, 단일 라인, 항목별 스타일·구분선·높이 제어 없음, 부분 갱신 불가(변경 = 페이지 리빌드) [2][12]
- 텍스트 갱신은 `textContainerUpgrade` — 리빌드보다 빠르고 무플리커. `contentOffset`/`contentLength`로 부분 치환 가능 [2]
- 팁(커뮤니티): 그리드 마지막 행의 뒤따르는 `\n`이 빈 줄을 만들어 스크롤바를 띄움 — 마지막 개행 제거 [12]

## 7. 이미지·애니메이션 [2][4][12]

- 이미지 컨테이너: **최대 288×144 px**(커뮤니티: 폭 20–288·높이 20–144), 4-bit 그레이스케일, `number[]`/`Uint8Array`/`ArrayBuffer`/base64
- `createStartUpPageContainer` 중 이미지 데이터 전송 불가 — 플레이스홀더 생성 후 `updateImageRawData`
- 동시 이미지 전송 금지(순차 큐). 이미지가 컨테이너보다 작으면 하드웨어가 타일링 — 크기 일치 필수
- 전송: SDK 0.0.12+부터 `updateImageRawData` 페이로드 **LZ4 자동 압축**; 0.0.14+부터 호출당 **100ms 페이싱 플로어**
- **풀스크린 이미지 갱신 ≈ 800ms** — 애니메이션 예산을 이 기준으로. 커뮤니티 측정: 호출당 고정 오버헤드 ~104ms라 큰 컨테이너 1개 > 작은 컨테이너 여러 개
- 영상/애니메이션 GIF 네이티브 지원 없음 — 텍스트/이미지 갱신 시퀀스로 흉내

## 8. 아이콘·스토어 에셋 [3]

- 인앱 아이콘 = 픽셀아트, 보통 **24×24**, 최종 크기에서 스트로크 ≥2px, 안티앨리어싱 없음(순수 on/off), 단일 플랫 소재·단일 주제
- 스토어 아이콘(포털 업로드 검증): **1-bit 모노**, 모든 점등 픽셀은 2×2 블록의 일부 → 실효 12×12 디테일 예산

## 9. demo-1 repo 연결

- QR 사이드로드·Prototype mode·SDK/CLI 버전: `var/archive/g2-evenhub-legacy/evenhub-sdk-devqr.md` (geometry 576×288 per-eye 4bpp와 본 문서 일치; `docs/kb/`에서 이관)
- Even Terminal이 렌더하는 캔버스도 동일 576×288: `var/archive/g2-evenhub-legacy/even-terminal.md` (`docs/kb/`에서 이관)
- 실기 브링업·시뮬레이터 자동화·힌트 싱크 스킬: `.agents/skills/demo1-g2-*` — 한글 출력 설계 시 §5의 NOT_RUN(실기 한글 렌더)를 먼저 해소할 것

## 10. 검증 상태

- 본문 확인(T1): hub 개발 문서 4페이지(display·design-guidelines·faq 본문, overview 검색결과 전문), 지원 문서 2페이지(사양·언어 — 검색결과 전문), 공식 GitHub font-measurement, EyeJive 본문
- 요약/스니펫 기준: npm pretext(403으로 페이지 직접 접근 불가 — 403 재시도 금지 준수), even-toolkit, buildforglasses, engadget, epub-reader-g2, zenn
- **NOT_RUN**: 실기(G2 하드웨어) 렌더 전반 — 한글 글리프 실측, textColor:0 가시성, 이미지 타일링; 물리 패널 실해상도(640×350 vs 비공식 640×480 주장) — Even 공식 reconcile 없음
- **모순 있음**: 576×288(개발) vs 640×350(지원); BLE 5.2(개발) vs 5.4(지원). 커뮤니티 글리프 표는 시뮬레이터 v0.0.7(2025-02) 기준 — 현 펌웨어 드리프트 가능

웹: W1_AUTH/W3_TECH · 검색 4회+본문페치 5회 · 본문확인 6 · 출처 15(T1 8) · 모순 있음(해상도·BLE)

## 11. 2026-11-21 공개 웹 번들 확인

공개 [G2 Hub 페이지](https://abandonwareai.kro.kr/assets/g2-hub/index.html)의 HTML이 직접 참조하는 JS 파일을 확인하고, 공개 응답과 저장소 배포 자산의 SHA-256을 비교한다. 2026-11-21 기준 참조 파일은 `index-DAHcZcLl.js`이며 HTML과 JS가 모두 일치했다. 이 확인은 서빙된 웹 자산에 대한 증거이며 물리 안경에서의 렌더 검증은 별도로 수행한다.
