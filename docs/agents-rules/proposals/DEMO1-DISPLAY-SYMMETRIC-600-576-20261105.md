# DEMO1-DISPLAY-SYMMETRIC-600-576 (proposal, 2026-11-05)

Lane: GrokBot-dothelp / Devin buffer. Status: proposal only — 소스·JS·Java 변경 없음.
목적: Meta Display 600×600(컬러)와 G2 576×288(흑백 16단계/4bpp)에서 **같은 개념**을 다루는 규칙을 항목별 쌍으로 고정한다. 폰트·줄수·페이지·여백·입력·BACK.

## 유지 원칙 (선행 조건)

- 두 화면은 완전 분리 유지 — 공유 코드·공유 상수·공유 모듈 제안 금지. 대칭은 **규칙(문서) 차원**뿐이다. T0 분리 규칙 + `g2-profile.js:4`, `g2-mono-renderer.js:2` 명시 그대로.
- 각 열의 값 SSOT는 해당 측 KB/소스 — 이 문서는 값을 새로 정하지 않고 쌍(개념 대 개념)과 대칭 여부만 고정한다.
- 대칭 열 판정: `쌍`=양쪽에 같은 개념 규칙 존재(값은 각자) / `G2공백`=576 측만 부재 / `600공백`=Meta 측만 부재 / `추정`=값 미확정.

## 항목별 대칭 규칙표

| # | 개념 | Meta 600×600 | G2 576×288 | 대칭 | 근거 |
|---|---|---|---|---|---|
| 1 | 캔버스·색심도 | 600×600 CSS px 고정·additive 풀컬러 | 576×288/eye·mono-green 4bpp·양안 동일 | 쌍 | `meta/index.html:5-6,13`; `g2-text-budget.js:20-22`, `g2-profile.js:13-15` |
| 2 | 폰트 크기 | 가변 20–36px 클램프·기본 26(서버 echo 우선) | LVGL 고정 1종·크기 제어 없음·비등폭 | 쌍(비대칭 구조) | `receiver.js:11,16-17`, `LensDisplayPrefs.java:17`, `volatile-knobs.md:40`; `g2-text-budget.js:2-4` |
| 3 | 폰트 폭 모델 | Malgun Gothic/system-ui·숨은 probe 픽셀 실측 | widthUnits 유닛 모델(narrow 12/cjk 24) | 쌍·둘 다 실측치 추정 | `index.html:14`, `receiver.js:28-49`; `g2-text-budget.js:38-53,69-74` |
| 4 | 라인 피치 | 가변 = fontPx×1.25(본문)/×1.3(status) | 고정 27px | 쌍 | `index.html:33,57,68`; `g2-text-budget.js:23` |
| 5 | 본문 줄수 | 픽셀 예산 동적: hint 11(4–13)·cap 4(3–8)·공유 예산 13 | 고정 밴드: totalLines 8·transcript 2–4 | 쌍 | `receiver.js:18-19,254-268`, `layout-600:41-48`; `g2-text-budget.js:61-63` |
| 6 | 열·폭 예산 | 유효폭 560px·자수 상수 금지(실측만) | 544px → 45 narrow units | 쌍 | `layout-600:36,81`; `g2-text-budget.js:64,71-81` |
| 7 | 여백·안전영역 | body 8 + stage 10/12/18 + 툴킷 8dp(T1) | 공식 safe-area 없음·선택값 padX16/padY12 | 쌍·G2 실무 여백은 추정 | `index.html:14,22`, `render-guide:35-36`; `g2-render-guide:46-48,121,127`, `g2-text-budget.js:33` |
| 8 | 상태행(n/m) | 16px×1.3 ≈ 21px·nbsp 상시 예약 | 27px 1줄 예약 | 쌍 | `receiver.js:525-527`, `layout-600:35,72`; `g2-text-budget.js:25` |
| 9 | 페이지 표시 | status 행 `n/m` | 상태행 `n/m` | 쌍(동일 형식) | realglass checklist M2; `g2-text-budget.js:25` |
| 10 | 페이지 넘김 | autoPageMs 자동(5000·0=off·1000–100000)+키 moveHint; 마지막 페이지 간격 축소 금지 | 이벤트 전용: tap=next·SCROLL_UP/DOWN 매핑은 repo 사전에 있으나 g2-hub 앱은 스와이프 미처리 | 쌍·G2 자동넘김 정책 문서 없음 | `receiver.js:11,22,533,644-651`; `g2-input-map.js:21-22`, `main.ts:220-241` |
| 11 | 표시 유지(TTL/hold) | hint/transcript 20000ms·first-show 앵커·클램프 문서화 | TTL·hold 개념 0건 | G2공백 | `receiver.js:11`, `volatile-knobs:17,38,40`; `assets/g2-display/` grep 0건 |
| 12 | 문자 상한 | 힌트 1180자·128쪽×120자·conversation 1400자(280 wire) | create 1000·upgrade 2000·hint 520/64p·conv 520 | 쌍 | `receiver.js:12`, `volatile-knobs:21,33`; `g2-text-budget.js:26-27,35` |
| 13 | 한글 경로 | 시스템 폰트 네이티브·`overflow-wrap:anywhere` | romanize 기본 / 16×16 비트맵 아틀라스 별도 | 쌍(경로 상이) | `index.html:14,38`; `g2-mono-renderer.js:77-90`, `g2-hangul-bitmap.js:40-49` |
| 14 | 줄 측정 방식 | probe 실측(scrollHeight/clientHeight) | pretext 측정 + widthUnits 추정 병기 | 쌍 | `receiver.js:28-49,285-297`; `g2-text-budget.js:9-12,38-53` |
| 15 | 구분선·레이아웃 구조 | grid 3역(cue/cap/status) 구조 분리 | 리터럴 `'─'×40` 행(dim 불가) | 쌍 | `index.html:19-26`, `layout-600:25`; `g2-text-budget.js:243-244` |
| 16 | 오버레이·이벤트 캡처 | 오버레이 5종 + paint() 상호배타 | 컨테이너 ≤12/페이지·isEventCapture 정확히 1·zOrderIndex all-or-nothing | 쌍 | `layout-600:60-72`; `g2-render-guide:50,105-106`, `main.ts:115,171,195` |
| 17 | 입력 모델(제스처→액션) | keydown ArrowUp/Down/Left/Right·Enter → moveHint/pickOpen; 외부 소스(HID·R1·템플) → SCROLL_UP/DOWN/SELECT/BACK 정규화 | onEvenHubEvent CLICK(0)/SCROLL_TOP(1)/SCROLL_BOTTOM(2)/DOUBLE_CLICK(3)/LONG_PRESS(9,10) → SELECT/SCROLL_UP/SCROLL_DOWN/BACK/LONG_ACTION | 쌍(정규화 사전 양쪽 존재) | `input-devices.yaml:23-39`, `display-remote-input.js:47-50,131-169`, `receiver.js:623-651`; `g2-input-map.js:19-30`, `display-input-arbiter.js:12,23,264` |
| 18 | BACK/닫기 | 전용 BACK 이벤트 없음: 밴드 back 제스처는 네이티브 셸 소유(history.back/네이티브 오버레이), 페이지에 Escape 미보장 → repo는 Escape/Backspace/BrowserBack 소비 4경로 | 전용 BACK 이벤트 없음: 앱이 DOUBLE_CLICK(3)에 매핑 → 루트는 shutDownPageContainer(1) 시스템 종료확인, 내부 페이지는 이전 페이지 복귀(무음 0 금지) | 쌍(구조 동일: OS 선점 + 앱 매핑) | `receiver.js:487,616,628,631,637`, `luna-teleprompter.js:139`; `g2-input-map.js:23`, `main.ts:224-227`, `g2-input-events KB §5` |
| 19 | 서버(JVM) 계약 | `LensDisplayPrefs` 범위 검증 존재(400 거부) | `G2TextLayout` 미구현 — 설계 스펙·RED 후보 22건만 | G2공백 | `LensDisplayPrefs.java:16-17`; textlayout spec §0,§6–§7, `display/g2/` = QR 컨트롤러 1건뿐 |
| 20 | 실기 측정 절차 | 체크리스트 문서 존재(M1–M4)·headless 582/21 PASS | 체크리스트 없음 — NOT_RUN 목록만 | G2공백 | `2026-11-05-metadisplay-600-realglass-checklist.md`; `g2-render-guide:122` |

## 비대칭 정리 (한쪽만 규칙 존재)

- **TTL/hold (#11)**: 600 측만 존재. G2에 "표시 유지 없음(이벤트 전용)" 1줄 명시 또는 새 정책 필요.
- **서버 계약 (#19)**: 600 측만 JVM 검증. G2는 `G2TextLayout` spec이 계약 후보 — 구현은 별 레인.
- **실기 절차 (#20)**: 600 측만 체크리스트. G2 실기 측정 절차 문서 부재.
- **추정 잔여**: 폰트 폭 실측(양쪽 #3)·G2 실무 여백(#7)·G2 페이지 플립 400–500자·cjkUnitPx 24.

## 사실 vs 추정

- 사실(이 체크아웃 2026-11-05): 표의 file:line은 `docs/kb/2026-11-05-display-600-vs-g2-576-gap.md`(h06 docgap 결과) + `2026-11-04-metadisplay-input-events.md` + `2026-11-04-g2-input-events.md`/`g2-input-mapping-ourapp.md` + `2026-11-05-g2-textlayout-576x288-spec.md` 재인용.
- 추정 계승: 600 한글 ≈21자/줄·G2 cjkUnitPx 24·G2 실무 여백 — 원 KB `추정` 표기 그대로.
- NOT_RUN: 실기 측정 전부·Gradle 빌드(문서 전용 레인)·18180 GET(불필요).

## Codex/DOT가 결정할 것

- G2 TTL/자동 페이지: "없음(이벤트 전용)" 명시 vs 신규 정책 설계.
- G2 입력 스와이프: 역방향 페이지를 켤지(현 g2-hub는 미처리 — 의도/미구현 판정).
- 폰트 폭 실측 범위: headless/pretext로 충분한지, 실기 필수인지.
- 채택 시 이 문서를 규칙(`docs/agents-rules/DEMO1-*.md`)으로 승격할지 — 승격 전까지 proposal.
