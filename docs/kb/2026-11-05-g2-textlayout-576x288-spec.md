---
title: G2TextLayout 설계 스펙 — G2 576×288 텍스트 레이아웃 JVM 포트 계약 (미구현 공백 메우기, doc-only)
verified_at: 2026-11-05
review_by: 2027-02-03
importance: high
device: G2
triggers: [G2TextLayout, g2 text layout spec, JVM port, 576x288 clip, widthUnits, wrap, paginate, line pitch 27, 45 units 8 lines, parity fixture, RED test candidates]
sources:
  - url: main/resources/static/assets/g2-display/g2-text-budget.js
    note: 텍스트 레이아웃 SINGLE OWNER — 상수·widthUnits·bands/columns·wrap/paginate·fit*·spec/layout (2026-11-05 읽기, repo)
  - url: main/resources/static/assets/g2-display/g2-core.js
    note: 클라이언트 lossless pager·G2_LAYOUT·perEyeLayout (2026-11-05 읽기, repo)
  - url: main/resources/static/assets/g2-display/g2-mono-renderer.js
    note: sanitizeText·한글 romanize 정책·contrastFix (레이아웃 경계 인접) (2026-11-05 읽기, repo)
  - url: main/resources/static/assets/g2-display/g2-profile.js
    note: per-eye 컨테이너·binocularContent identical (2026-11-05 읽기, repo)
  - url: docs/kb/2026-11-04-g2-display-576x288.md
    note: 형제 KB — 렌더 규격 repo 근거 표 (상수 SSOT)
---

# G2TextLayout 설계 스펙 (576×288, doc-only)

## 0. 한 줄 결론·범위

- 목표: `main/java/com/example/lms/display/g2/G2TextLayout.java` (현재 **미구현**) 의 설계 계약. SSOT는 JS 소유 모듈 `g2-text-budget.js` — 상수·규칙은 거기서만 바꾸고, JVM 쪽은 parity fixture로 고정한다 (`g2-text-budget.js:1-8,30-31`).
- 공백 확인(2026-11-05, 이 체크아웃): `main/java/com/example/lms/display/g2/` 에는 `G2AuthQrController.java` 단 1건만 존재, `G2TextLayout*`·`G2LensBudget`·`G2DisplayContract`·`DisplayProfile` glob 0건 — `docs/kb/2026-11-04-g2-display-576x288.md:132` 판정 재확인. 테스트 위치 선례: `src/test/java/com/example/lms/display/g2/G2AuthQrControllerTest.java`.
- 이 문서는 구현하지 않는다. 줄바꿈·폰트폭·페이지분할·576×288 클립 규칙을 file:line 근거로 확정하고 RED 테스트 후보 목록까지만 내린다.

## 1. 캔버스·클립 규칙 (576×288)

| 항목 | 값·규칙 | 근거 |
|---|---|---|
| 캔버스 | **576×288 px per eye**, mono-green 4bpp(레벨 0..15), additive(black=소등) | `g2-text-budget.js:20-22`, `g2-mono-renderer.js:9,12`, `g2-profile.js:13-15` |
| 컨테이너 | 텍스트 컨테이너 1개 `g2-main-text`: x=0, y=0, w=576, h=288 (좌상단 원점) | `g2-core.js:29` |
| per-eye | 서버는 **한쪽 눈 576×288만** 사전 레이아웃 → SDK가 양안 합성. **1152-wide 버퍼 금지·미러 금지·양안 내용 동일** | `g2-mono-renderer.js:10`, `g2-core.js:166-173`, `g2-profile.js:18-19` |
| 클립 | 컨테이너 밖 픽셀은 SDK가 자름. 우리 쪽 클립 규칙 = **사전 레이아웃이 576×288을 넘지 않게 보장**: 가로 ≤ usableWidthPx 544 (=576−2×padX16), 세로 ≤ totalLines×27px 본문 + 상태행 27 + padY 12×2 | `g2-text-budget.js:32-33,61-65` |
| 라인 피치 | **27px** (pretext measureTextWrap: height = lineCount × 27) | `g2-text-budget.js:23`, 주석 `:9-10` |
| 상태행 | 27px 1줄 예약(힌트 n/m 표기) → 본문 usablePx = 288−24−27 = **237 → 8줄** | `g2-text-budget.js:25,61-63`, `g2-core.js:25` |
| 패딩 | 공식 TextContainerProperty paddingLength **4px** (기본값; 우리 선택은 padX16/padY12) | `g2-text-budget.js:24,57,64` |

## 2. 폰트 폭 모델 (widthUnits)

- 펌웨어 LVGL 폰트 1종, 크기 제어 없음, **비등폭** — 단위 모델은 보수적 wcwidth식 하한(`g2-text-budget.js:2-4,11-12,68-70`).
- 코드포인트 비용 (`g2-text-budget.js:38-47`):
  - `\t`(0x09) → **4**
  - 제어문자(<0x20)·결합표(0x300–0x36F) → **0**
  - 와이드(CJK/전각) → **2**: 범위 0x1100–0x11FF, 0x2E80–0x9FFF, 0xA000–0xA4FF, 0xAC00–0xD7AF, 0xF900–0xFAFF, 0xFF00–0xFF60, 0xFFE0–0xFFE6, 0x20000–0x2FA1F
  - 나머지 → **1**
- `textUnits(s)` = 코드포인트 순회 합산 (`g2-text-budget.js:49-53`). 서로게이트는 반복자(코드포인트) 기준 — char 단위 접근 금지.
- 열 예산 (`g2-text-budget.js:71-81`): narrowUnitPx **12** → `narrowUnits = floor(544/12) = 45`; cjkUnitPx **24**(추정, 실측 필요) → cjkChars = floor(544/24) = 22.
- JVM 계약: `G2TextLayout.widthUnits(int codePoint)` 는 위 표를 **그대로** 이식 — 범위 경계값(0x36F/0x1100/0x2E80/0xA000/0xD7AF/0xF900/0xFF60/0xFFE6/0x20000/0x2FA1F)이 parity 핵심.

## 3. 줄바꿈(wrap) 규칙

소유 함수: `wrap(text, opts)` (`g2-text-budget.js:87-110`) — 그리디 유닛 예산 wrap.

1. 전처리 `clean()`: NFC 정규화 + `\r\n?` → `\n` 통일 (`:83-85`). JVM: `Normalizer.Form.NFC` + 동일 개행 정규화.
2. `\n`으로 split, 각 단락을 코드포인트 배열로 (`:91-94`). 빈 단락은 빈 줄 `''` 보존.
3. 줄 채우기: `used + w > cols` 이면 중단 (`:96-103`). 마지막 공백 위치(lastSpace) 추적.
4. 단어 경계 우선: 줄이 다 차기 전에 끊겼고 구간 내 공백이 있으면 `end = lastSpace` (`:104`) — 공백 뒤에서 재개(`:106`), 출력행은 우측 공백 trim(`:105`).
5. 끊을 수 없는 장토큰: lastSpace 없으면 cols 꽉 채워 하드 컷(`:104` 미적용 → end 그대로).
6. `pos` 진행은 최소 `pos+1` 보장 — 무한루프 방지(`:106`).

JVM 미러 주석도 동일 알고리즘을 가리킨다: "Greedy unit-budget wrap (mirrors G2TextLayout.wrap): honor \n, prefer last space" (`:87`).

## 4. 페이지 분할 — 두 pager 구분 (혼동 금지)

### 4a. 소유 모듈 pager — `G2TextBudget.paginate` (`g2-text-budget.js:112-118`)

- `wrap()` 결과를 `linesPerPage`(기본 `bands().hintLines`) 단위로 통째로 잘라 `'\n'` join.
- **비손실 아님**: wrap 시 trailing space trim·공백 스킵이 들어가므로 `pages.join('\n') !== text` 일 수 있음. 페이지 = 렌더 버킷.
- 빈 입력 → `['']` 1페이지 (`:117`).

### 4b. 클라이언트 lossless pager — `G2Core.paginate` (`g2-core.js:118-164`)

- 불변: **`pages.join('') === text`**, 페이지당 ≤ budget(기본 `pageCharBudget` 360) 코드포인트, 시뮬레이션 행 ≤ `maxLinesPerPage` 8, 행 폭 ≤ `maxUnitsPerLine` 45 (`:119-127`).
- 그래프뮘 클러스터 단위 분할 — `Intl.Segmenter('und', grapheme)`, 부재 시 코드포인트 폴백 (`:108-116`). JVM 대응: `java.text.BreakIterator.getCharacterInstance` (grapheme 근사) — parity fixture로 확인.
- 행 시뮬레이터 (`:132-146`): `\r`·`\n` → rows++/cols=0. `\n`은 line=0, **`\r`는 line++**(라인 길이 카운터에 1코드포인트로 누적 — 구현 계약 그대로, CRLF는 2행 소비).
- 페이지 컷 (`:153-160`): buf 비어있지 않고 (bufLen+cps > pageBudget) 또는 (probe.line > maxUnits) 또는 (probe.rows > maxLines) → push 후 리셋.

JVM 포트는 4a를 `paginate`로, 4b는 서버 측 전송 페이지네이터로 별도 메서드(예: `paginateLossless`)로 둘지 결정 필요 — SSOT 주석은 단위 모델만 위임하라고 한다 (`g2-core.js:10-12`).

## 5. 밴드 레이아웃·상한

- `bands(opts)` (`g2-text-budget.js:56-66`): usablePx = 288−2·padY−statusLines·27; totalLines = max(1, floor(usablePx/27)); hintLines = totalLines−transcript−separator; usableWidthPx = 576−2·padX.
- `spec()` (`:204-218`) = **JVM `G2TextLayout.Spec.g2()` 미러**: { widthPx 576, heightPx 288, padX 16, padY 12, statusPx 27, linePitchPx 27, columns 45, totalLines 8, transcriptMinLines 2, transcriptMaxLines 4, hintMaxPages 64, hintCharsMax 520, conversationCharsMax 520 }.
- `layout(conversation, hint)` (`:220-249`): transcript는 필요 줄수를 [min2, max4] 안에서 차지(힌트 있으면 totalLines−1 상한), 나머지가 hint 페이지 높이(≥1). 구분선 = dim 불가라 리터럴 `'─'×min(columns,40)=40` (`:243-244`). `effectiveHintPageLines(reserveSeparator)` (`:245-247`).
- 문자 상한 (`:26-27,35`): create/rebuild **1000**, upgrade **2000**, hint **520**/64페이지, conversation **520**. `capChars`는 서로게이트 절단 금지 head cap (`:141-146`).
- `fitTranscript` (`:158-180`): newest-units-first — `dropOldestUnit`(문장→쉼표→단어, 정규식 `:136-139`) 반복, 끝까지 안 맞으면 유닛 이진탐색으로 뒤쪽 꼬리 유지.
- `fitHint` (`:182-202`): 문장 단위 원자 수용 — (chars ≤ maxChars) ∧ (wrap 줄수 ≤ maxLines) 만족하는 동안만 추가; 하나도 못 넣으면 wrap 선두 maxLines줄 슬라이스.
- 한글: 텍스트 경로 기본 **romanize**는 `sanitizeText` 소유 — 레이아웃 모듈이 재구현하지 않는다 (`g2-mono-renderer.js:77-90,97-106`). widthUnits는 한글을 2로 계산하되 실제 전송 문자는 romanize 결과(ASCII)라는 점에 주의 — 호출 순서는 sanitize → layout.
- Meta(600×600 컬러)와 상수·모듈 공유 금지 (`g2-profile.js:4`, `g2-mono-renderer.js:2`).

## 6. JVM 포트 API 스케치 (계약)

```java
// package com.example.lms.display.g2 — src/main/java/com/example/lms/display/g2/G2TextLayout.java
public final class G2TextLayout {
  public record Spec(int widthPx, int heightPx, int padX, int padY, int statusPx,
                     int linePitchPx, int columns, int totalLines,
                     int transcriptMinLines, int transcriptMaxLines,
                     int hintMaxPages, int hintCharsMax, int conversationCharsMax) {
    public static Spec g2() { /* spec() mirror — g2-text-budget.js:204-218 */ }
  }
  public static int widthUnits(int codePoint);          // :38-47
  public static int textUnits(String s);                // :49-53 (코드포인트 순회)
  public static String clean(String s);                 // :83-85 (NFC + \r\n?→\n)
  public static List<String> wrap(String s, int cols);  // :87-110
  public static List<String> paginate(String s, int cols, int linesPerPage); // :112-118
  public static String capChars(String s, int maxCodePoints);   // :141-146
  public static String fitTranscript(String s, int cols, int maxLines);      // :158-180
  public static String fitHint(String s, int cols, int maxLines, int maxChars); // :182-202
  public static LayoutResult layout(String conversation, String hint);       // :220-249
}
```

- 상수는 `G2TextLayout.G2`/`MARGINS`로 이식하되 **값 편집은 JS SSOT에서만** — 교차 언어 parity fixture가 고정 (`g2-text-budget.js:30-31`).
- 순수 함수·상태 없음(Spring bean 불필요). 의존성 추가 금지 — JDK 표준(Normalizer, BreakIterator)만.

## 7. RED 테스트 후보 목록 (구현 전 실패 예상)

위치: `src/test/java/com/example/lms/display/g2/G2TextLayoutTest.java` (신규). 전부 **RED** — 클래스 부재로 컴파일 실패가 첫 RED.

| # | 테스트명 | 기대값 | 근거 |
|---|---|---|---|
| T1 | `spec_g2_matchesJsMirror` | Spec.g2() = {576,288,16,12,27,27,45,8,2,4,64,520,520} | `:204-218` |
| T2 | `widthUnits_table` | '\t'→4, 0x1F→0, 0x300→0, 'a'→1, '가'(0xAC00)→2, '。'(0x3002)→2, '￦'(0xFFE6)→2 | `:38-47` |
| T3 | `widthUnits_boundaries` | 0x11FF→2 / 0x1200→1, 0x9FFF→2 / 0xA000→2, 0xD7AF→2 / 0xD7B0→1, 0x2FA1F→2 / 0x2FA20→1 | `:42-45` |
| T4 | `textUnits_mixed` | "ab가" → 1+1+2=4 | `:49-53` |
| T5 | `clean_nfcAndNewlines` | "a\r\nb\rc" → "a\nb\nc"; NFD 입력 → NFC 동등 | `:83-85` |
| T6 | `wrap_prefersLastSpace` | wrap("aaa bbb ccc",7) → ["aaa","bbb ccc"] | `:96-106` |
| T7 | `wrap_hardCutLongToken` | 공백 없는 50u 토큰, cols=45 → [45u,5u] | `:97-106` |
| T8 | `wrap_cjkDoubleWidth` | '가'×23, cols=45 → [22자,1자] | `:42-45,88-110` |
| T9 | `wrap_emptyParagraphPreserved` | "a\n\nb" → ["a","","b"] | `:91-94` |
| T10 | `wrap_tabFourUnits` | "ab\tcd", cols=7 → ["ab","cd"] (tab=4 → 1+1+4=6 ≤7, +c=7 → "ab\tc"? 구현 결과를 JS 실행으로 fixture 생성 후 고정) | `:40,96-106` |
| T11 | `paginate_lineBuckets` | wrap 결과 17줄, linesPerPage=8 → [8,8,1]줄×3페이지 | `:112-118` |
| T12 | `paginate_emptyGivesOnePage` | paginate("") → [""] | `:117` |
| T13 | `capChars_noSurrogateSplit` | 경계가 서로게이트 쌍 중간 → 절단하지 않고 직전까지 | `:141-146` |
| T14 | `dropOldestUnit_sentenceFirst` | "One. Two." → "Two."; 문장 부재 시 쉼표→단어 순 | `:148-156,136-139` |
| T15 | `fitTranscript_newestTail` | 4줄 초과 대화 → 최신 유닛 우선 잔류, 줄수 ≤4 | `:158-180` |
| T16 | `fitTranscript_unbreakableTail` | 공백 없는 장토큰 → 뒤에서 맞는 꼬리(이진탐색) | `:171-179` |
| T17 | `fitHint_atomicSentences` | maxChars·maxLines 초과 문장은 통째로 드롭, 부분 문장 없음 | `:182-202` |
| T18 | `fitHint_fallbackSlice` | 첫 문장부터 안 맞으면 wrap 선두 maxLines줄 슬라이스 | `:197-200` |
| T19 | `layout_sharedBudget` | 대화 2줄+힌트 → transcriptLines=2, hintPageLines=6, separator='─'×40 | `:220-249,243-244` |
| T20 | `layout_hintCaps` | 힌트 600자 → 520자 cap + hintTruncated=true; 페이지 >64 → 64로 절단 | `:35,235-238` |
| T21 | `effectiveHintPageLines_separatorReserve` | transcript>0 && hint 있을 때 −1 (하한 1) | `:245-247` |
| T22 | `parity_fixture_smoke` | JS에서 고정 입력벡터(ASCII/CJK/혼합/이모지 전/개행 변형)로 생성한 expected JSON vs JVM 출력 전량 일치 | `:5-6,30-31` |

실행 방법(구현 레인): `.\gradlew.bat -Pawx.splitBuildOutputs=true -Pawx.buildHostId=<run-id> test --tests com.example.lms.display.g2.G2TextLayoutTest` (디스패치 per-run 출력 인자 계승). JS 측 fixture 생성은 `node`로 `g2-text-budget.js` require 후 벡터 출력.

## 8. 미확인·추정 (채택 전 재검증)

| 항목 | 상태 |
|---|---|
| cjkUnitPx 24 | 추정 — 실기 폰트 폭 실측 필요 (`g2-text-budget.js:70,74`) |
| 페이지 플립 권장 400–500자 | 추정 — 공식 가이던스 인용 주석 (`:11`) |
| `\r` 행 시뮬레이터 line++ 의도 여부 | 구현 계약 그대로 인용 — 의도 확인은 소유자 검토 필요 (`g2-core.js:135-137`) |
| JVM paginateLossless 필요성 | 미정 — 서버 측 전송 경로가 core pager 계약을 필요로 하는지 호출부 확인 후 결정 |
| 실물 기기 측정(글리프 존재·실폭) | NOT_RUN — kb metadisplay-600 RESOLVED와 별개, 실유리 측정은 본 태스크 범위 밖 |
