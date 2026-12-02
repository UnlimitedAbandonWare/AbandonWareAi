---
title: Even Realities G2 렌더 지침 한 장 — 576×288 좌표·안전 여백, 4-bit 그레이 팔레트, 텍스트 vs 이미지 컨테이너, 한글 줄/페이지 분할, BLE 갱신 예산, 하지 말 것
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2
triggers: [g2 render guidelines, G2 렌더 지침, G2 렌더 가이드, 576x288, 576×288, 안전 여백, safe margin, 4-bit, 그레이스케일 팔레트, text container vs image container, 한글 줄당, hangul chars per line, 페이지 분할, BLE pacing, 갱신 빈도, 렌더 금지, G2 레이아웃 규칙]
sources:
  - url: https://hub.evenrealities.com/docs/build/display
    note: 공식 Display & UI — 캔버스 576×288·4-bit·컨테이너 한도·이미지 288×144·100ms pacing (Last updated 2026-10-09, 본문 확인은 형제 KB 인용분 + 2026-11-04 재확인, T1)
  - url: https://hub.evenrealities.com/docs/build/design-guidelines
    note: 공식 UI/UX Design Guidelines — "The whole canvas is renderable"(안전 여백 = 하드웨어 강제 없음), 패턴 표(가짜 버튼·보더 하이라이트·멀티로우·프로그레스바·페이지 플립) (Last updated 2026-07-10, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/reference/faq
    note: 공식 FAQ — 풀스크린 이미지 갱신 ~800ms, 이모지/컬러/비디오 불가, textColor 0–4 밝기 (Last updated 2026-10-09, 본문 확인은 형제 KB 인용분, T1)
  - url: https://hub.evenrealities.com/docs/get-started/overview
    note: 공식 Overview — "576 x 288 px per eye, monochrome green 16 levels" (Last updated 2026-08-29, 형제 KB 인용분, T1)
  - url: https://support.evenrealities.com/hc/en-us/articles/13499229138959-Specifications
    note: 공식 지원 사양표 — 소비자 스펙 "Resolution 640*350, 27.5°, 60Hz, 1200nits, BLE 5.4" (게시일 미표기, 형제 KB 인용분, T1)
  - url: https://github.com/even-realities/everything-evenhub/blob/main/skills/font-measurement/SKILL.md
    note: 공식 GitHub — @evenrealities/pretext 픽셀 정확 텍스트 측정, 라인 높이 27px·리스트 항목 40px·수평 패딩 12px (형제 KB 인용분, T1)
  - url: https://www.npmjs.com/package/@evenrealities/pretext
    note: npm — pretext: Latin/Cyrillic/Greek/CJK(한·중·일)/Bopomofo wide-char 지원·CJK 경계 줄바꿈 (형제 KB 인용분, T1)
  - url: https://github.com/chortya/epub-reader-g2
    note: 커뮤니티 EPUB 리더 실측 "~59자/줄" — 라틴 기준 (형제 KB 인용분, T3)
---

# Even Realities G2 렌더 지침 (한 장)

대상: Even Hub SDK(`@evenrealities/even_hub_sdk` 0.0.16)로 G2에 그리는 모든 화면. Meta Display(600×600 컬러)와 무관 — 지오메트리·코드 경로 혼용 금지.

## 0. 해상도 충돌 결론 (576×288 vs 640×350)

**결론 1줄: 앱이 주소 지정할 수 있는 캔버스는 눈당 576×288뿐 — SDK 좌표 검증 범위(0–576/0–288)와 개발 문서·glossary가 일치하므로 576×288을 유일 SSOT로 쓰고, 640×350은 소비자 스펙(패널/광학 기준)으로만 인용한다.**

| 출처 | 수치 | 성격 |
|---|---|---|
| 개발 문서 Overview/glossary/display [1][4] | **576 × 288 / eye** | SDK 컨테이너 좌표 상한과 일치 — 위반은 로컬 검증에서 차단 |
| 지원 사양표·제품 페이지 [5] | **640 × 350** | 소비자 스펙(FoV 27.5°·60Hz·1200nits와 함께 게시) — 주소 지정 불가 수치 |
| 비공식 펌웨어 패치 주장 | 실물 패널 640×480, 576×288은 개발 노출 영역 | 단일 커뮤니티 주장, 미검증 — 채택 금지 |

동일 기기에 대한 두 공식 수치이며 Even이 reconcile하지 않았다. repo 판정 근거: `docs/kb/g2-display-specs.md:42-55`, `docs/kb/EVEN-G2-SDK-20261104.md:114-122`, `docs/hardware/EVEN_REALITIES_G2_SPEC_GUIDE.md:13`("640×400은 완전 폐기 사양").

## 1. 좌표·안전 여백

- 캔버스 **576×288/eye**, 원점 좌상단, X→우·Y→하 증가. 양안은 물리적으로 동기화된 같은 그림 — 눈당 1장만 그린다 [1][2].
- **공식 "safe area"는 없다** — design-guidelines 원문 "The whole canvas is renderable" [2]. 여백은 강제가 아니라 가독성 선택:
  - 텍스트 컨테이너 `paddingLength` 0–32로 내부 여백 확보 [1].
  - 실무 권장(본 문서 추정): 본문 텍스트 좌우 ≥8px, 상태바/하단바 각 24–32px 존을 나눠 쓰면 읽기 경계가 명확해짐.
- 장식은 border뿐: `borderWidth` 0–5, `borderColor` 0–15, `borderRadius` 0–10 — 배경 채움 속성 없음 [1].
- 하드 한도: 이미지 ≤4 + 기타 ≤8 = 페이지당 ≤12 컨테이너, `isEventCapture: 1` 정확히 1개, `containerName` ≤16자, ID 페이지 내 유일 [1].

## 2. 4-bit 그레이 팔레트 사용법

- **16단계 그레이(0–15)**를 설계 단위로 쓴다. 하드웨어는 그레이를 그린 음영으로 렌더 — 흰 픽셀=밝은 그린, 검정=꺼짐(투명) [1][2].
- 소스 자산은 그레이스케일로 제작하고 호스트/폰 앱이 4-bit로 변환 — **1-bit 디더링을 앱에서 미리 하지 말 것**(커뮤니티 조언: 오히려 품질 악화) [3].
- `textColor`(SDK 0.0.14+)는 색이 아니라 **밝기 0–4** 다섯 단계 — 생략 시 기본 4(최밝). `0`은 사실상 안 보임. `borderColor`의 0–15 스케일과 다름 [1][3].
- 인앱 아이콘 = 픽셀아트 24×24, 최종 크기 기준 스트로크 ≥2px, 안티앨리어싱 없음, 단일 플랫 소재 [2]. 스토어 아이콘은 더 엄격(1-bit·2×2 블록 검증) [2].
- 컬러·그라디언트·풀컬러 표현 불가 — 회색조만 팔레트다 [2][3].

## 3. 텍스트 vs 이미지 컨테이너 — 선택 표

| 조건 | 선택 | 이유 |
|---|---|---|
| 상태·힌트·자막·스트리밍 텍스트 | **텍스트** | 생성 페이로드에 내용 동봉·`textContainerUpgrade` 무플리커·wire ack 중앙 ~62ms — 가장 빠른 경로 |
| 펌웨어 폰트 세트 안의 문자만 | **텍스트** | 폰트 세트 밖 글리프는 무음 드롭 → 사전 제거 또는 비트맵 |
| QR·차트·커스텀 글리프(한글 아틀라스 등) | **이미지** | 텍스트로 표현 불가한 도형 — 288×144 타일×최대 4, 생성 후 `updateImageRawData` 순차 전송 |
| 첫 화면 | **텍스트 우선, 이미지 후속** | startup 페이로드에 이미지를 실을 수 없음 — 텍스트로 먼저 그리고 타일을 뒤에 채움 |
| 입력이 필요한 비트맵 화면 | **이미지 + 투명 텍스트 캡처층** | 이미지 컨테이너는 `isEventCapture` 불가 — 텍스트 컨테이너를 위에 얹어 입력 수신 |

문자 상한: create/rebuild 1,000자·upgrade 2,000자. 리스트 ≤20항목×≤64자, 부분 갱신 없음 [1]. 상세 비용 표는 `docs/kb/g2-hangul-render-20261103.md:44-53`.

## 4. 한글 줄당 글자수·페이지 분할

- 라인 높이 **27px 고정** → 288px 세로에 **≈10줄/화면**(even-toolkit `G2_TEXT_LINES=10`과 일치) [1].
- 줄당 폭 실측(라틴): 커뮤니티 EPUB 리더 **~59자/줄** [8]. 폰트는 비모노스페이스 가변폭 — 고정폭 전제 설계 금지.
- **한글(fullwidth CJK)**: CJK 문자는 EAW 상 동일 폭이고 라틴의 약 2배폭 → **~28–29자/줄(추정, 실기 미확인)**. 화면당 ≈ 29자×10줄 ≈ **290자/페이지(추정)**. 정확값은 `@evenrealities/pretext`로 픽셀 측정할 것 — 추측 상수 대신 측정 함수가 정답 [6][7].
- **바이트 예산 병기**: 한글은 UTF-8 3B/자. 시뮬 0.7.1 관측의 999-byte 텍스트 캡 기준으로는 ≈330자가 상한 — 문자수가 아니라 바이트로 계산 권장 (`docs/kb/g2-evenhub-sdk-delta-20261103.md:69`).
- 페이지 분할 규칙: 공식 권장 **400–500자 단위 사전 페이지네이션** + `isEventCapture` 컨테이너의 스크롤 경계 이벤트(`SCROLL_TOP/BOTTOM_EVENT`)로 다음 페이지 리빌드 [1][2]. 한글은 위 바이트·글자수 추정으로 더 보수적으로 자른다.
- 한글 렌더 경로 자체(텍스트 vs 비트맵 라우팅, hangulPolicy)는 형제 KB 결정 따름: `docs/kb/g2-hangul-render-20261103.md` — 라이브 스트리밍은 텍스트 경로, 비트맵 한글은 정적 카드 전용.

## 5. 갱신 빈도(BLE pacing) 예산

| 경로 | 하한/비용 | 실효 상한 |
|---|---|---|
| `textContainerUpgrade` | SDK 페이싱과 별개의 가벼운 경로, wire ack 중앙 ~62ms | ≈6–10 갱신/s (10FPS cap 정책과 정합) |
| `updateImageRawData` | **100ms pacing 플로어**(SDK 0.0.14+, held→flush, drop 없음) + 호출당 고정비 | 풀스크린 4타일 ≈**800ms** → 사실상 ~1fps 슬라이드쇼 |
| `rebuildPageContainer` | 전체 리드로 + 하드웨어 플리커 | 페이지 전환 전용 |

- 애니메이션 예산 = **~800ms/프레임** — 네이티브 비디오/GIF 없음, 업그레이드 시퀀스로 흉내 [3].
- 전송 시간 역산(repo 추정 상수): ≈104ms/send + 0.0035ms/byte(raw) + send 간 ≥100ms — 큰 타일 1장 > 작은 타일 여러 장 (`docs/kb/g2-first-screen-canvas-2026-11-03.md:69,100`).
- 더티 타일 전략: 바뀐 타일만 재전송. 576폭 라인은 항상 x=288 경계를 건너므로 라인 갱신 최소 단위 = 좌우 2타일(`docs/kb/g2-hangul-render-20261103.md:39`).
- ack-게이트 직렬 모델: 모든 bridge call을 await 직렬화 — 동시 호출은 연결 크래시 보고 있음. 60Hz(소비자 스펙)는 패널 리프레시이지 콘텐츠 갱신률이 아님 [3][5].

## 6. 하지 말 것 목록

1. 임의 픽셀 프레임버퍼·DOM/CSS/폰트 선택·정렬 옵션을 기대하지 말 것 — 컨테이너 선언형뿐 [1][3].
2. 640×350(또는 640×480 주장치)을 개발 캔버스로 쓰지 말 것 — 좌표 상한은 576×288 [1][4].
3. `createStartUpPageContainer`에 이미지 데이터를 싣지 말 것 — placeholder→`updateImageRawData` 2단만 가능 [1].
4. 이미지 전송·bridge call을 병렬로 날리지 말 것 — 직렬 await 필수 [1][3].
5. 이미지 컨테이너에 `isEventCapture`를 걸지 말 것 — 불가. 텍스트 캡처층 오버레이 [1].
6. `isEventCapture`를 0개 또는 2개로 두지 말 것 — 정확히 1개 [1].
7. 이모지·폰트 세트 밖 글리프를 텍스트로 보내지 말 것 — 무음 드롭. 제거하거나 비트맵으로 [3].
8. 스트리밍 루프에 비트맵 분기를 넣지 말 것 — 최소 재전송 2타일 ≈498ms로 텍스트의 ~5배(`docs/kb/g2-hangul-render-20261103.md:32`).
9. 마지막 행 뒤 `\n`을 남기지 말 것 — 빈 줄 + 스크롤바 유발 [1].
10. Meta Display(600×600 RGB) 지오메트리·코드를 G2에 재사용하지 말 것 — 완전 분리(T0).
11. `zOrderIndex`를 일부 컨테이너에만 쓰지 말 것 — 페이지 단위 all-or-nothing·값 유일 [1].
12. 소스 이미지에 1-bit 디더링·컬러를 입히지 말 것 — 그레이 원본을 보내고 하드웨어 틴트에 맡긴다 [2][3].

## 7. 형제 KB (중복 기술 금지 — 상세는 링크)

- 사양·컨테이너·폰트·글리프 한계 SSOT: `docs/kb/g2-display-specs.md`
- BLE 링크 파라미터·갱신 상한: `docs/kb/g2-ble-throughput-render-2026-11-03.md`
- 첫 화면 2단 구조·시작 비용: `docs/kb/g2-first-screen-canvas-2026-11-03.md`
- 한글 렌더 라우팅·스크린당 BLE 비용: `docs/kb/g2-hangul-render-20261103.md`
- SDK 버전·컨테이너 API 표: `docs/kb/EVEN-G2-SDK-20261104.md`, `docs/kb/g2-evenhub-sdk-delta-20261103.md`

## 8. 검증 상태

- 본문 확인(2026-11-04): design-guidelines(safe-area 부재·패턴 표). 형제 KB 인용분(T1): display·faq·overview·changelog·support specs·pretext.
- repo file:line 인용: 각 절에 명기.
- **추정 명시**: 한글 ~28–29자/줄·~290자/페이지(fullwidth 2배폭 가정 — pretext 실측 또는 실기로 확정 필요), 실무 여백 수치(공식 safe-area 없음의 디자인 제안).
- **NOT_RUN**: 실기 한글 렌더·글자폭 실측·LZ4 후 실효 대역·페이싱 실기 재현(시뮬레이터는 BLE 타이밍 없음).

## Codex/DOT가 결정할 것

- 한글 줄/페이지 수치를 pretext 실측값으로 확정할지, 추정치를 실기 glyph probe와 함께 검증할지.
- 실무 여백(좌우 8px·상하바 존)을 repo 디자인 토큰으로 고정할지.

웹: W3_TECH · 신규 페치 1회(design-guidelines 본문) + 형제 KB 인용 · 출처 8(T1 7) · 모순 해소: 해상도 §0
