---
title: Even Hub SDK 델타 2026-11-03 — 0.0.16 이후 신규 릴리스, 컨테이너 한도, 한글/CJK, BLE 처리량
verified_at: 2026-11-03
review_by: 2027-02-01
importance: high
triggers: [even_hub_sdk 0.0.16, evenhub sdk changelog, evenhub-cli 0.2.0, evenhub-simulator 0.9.5, image container 288x144, text container limit, G2 한글, G2 CJK, BLE throughput, BLE MTU 204, G2 firmware 2.4.0, sdk delta, g2-app 업그레이드]
sources:
  - url: https://hub.evenrealities.com/docs/reference/changelog
    note: 공식 Changelog — 패키지별 current versions·영역별 릴리스 맵 (Last updated 2026-10-20, 본문 확인 2026-11-03, T1)
  - url: https://www.npmjs.com/package/@evenrealities/even_hub_sdk
    note: npm — SDK 0.0.16이 latest, 버전 히스토리+한국어 changelog 0.0.8~0.0.16 (본문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/build/display
    note: 공식 Display & UI — 이미지 컨테이너 288x144, 100ms pacing, ~800ms 전체 갱신, zOrderIndex 패턴 (본문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/reference/faq
    note: 공식 FAQ — 고정 시스템 폰트, 이모지 불가, LZ4 근거, 800ms 갱신 (본문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/reference/versioning
    note: 공식 Versioning Policy — 0.0.x 패치가 public surface 추가 가능, min_app_version 게이트 (검색 요약 기준, T1)
  - url: https://hub.evenrealities.com/docs/cli/builds
    note: 공식 CLI Builds — `--sdk-ver` 명시적 floor 선택 (검색 요약 기준, T1)
  - url: https://support.evenrealities.com/hc/ko-kr/articles/13755354799247
    note: 공식 지원센터 지원 언어 — G2 텍스트 표시 언어에 한국어·중국어·일본어 포함 (본문 확인 2026-11-03, T1)
  - url: https://www.evenrealities.com/translation-glasses
    note: 공식 제품 페이지 — 35개 언어 표시, 한국어/일본어/중국어 표시 가능, Ar/Bn/Hi는 표시 불가(one-way) (본문 확인 2026-11-03, T1)
  - url: https://github.com/kalanihelekunihi/evenRealities-openCFW/blob/main/docs/features/eventhub.md
    note: openCFW 프로토콜 문서 — BLE display channel MTU 204B, ImageRawDataUpdate 자동 분할 필드, service 0xE0-20/0xE0-00 (검색 요약 기준, T3)
  - url: https://deepwiki.com/even-realities/evenhub-templates/5-template:-image-rendering
    note: 공식 템플릿 분석 — BLE 프레임 0.5~2.0s, PNG/JPG→4-bit 자동변환, 직렬 전송 필수 (검색 요약 기준, T3)
  - url: https://zenn.dev/bigdra/articles/eveng2-sdk-features
    note: 커뮤니티 실측 — 텍스트 1000/2000자, 이미지 200x100(구형 관측치, 현행 공식과 상이 → STALE 표시) (T3)
  - url: https://9to5google.com/2026/10/26/even-realities-g2-glasses-update-adds-knowledge-based/
    note: G2 2.4.0 업데이트 — Knowledge Base·Conversate Pro·Even AI 2.0 (본문 확인 2026-11-03, T2)
  - url: https://support.evenrealities.com/hc/en-us/articles/13499311356943
    note: 공식 지원센터 — G2 펌웨어 수동 업데이트 절차 (충전 중·배터리 50%+, 앱 포그라운드 유지) (본문 확인 2026-11-03, T1)
  - url: https://smartglassesgeek.com/even-g2-v2-4-0-knowledge-base-pro-mode-beta/
    note: 2.4.0 정리 — 업데이트 순서 = 앱 먼저, 그다음 펌웨어; 새 Even AI는 G2+R1 펌웨어 2.4.0 필요 (검색 요약 기준, T3)
---

# Even Hub SDK 델타 (기준일 2026-11-03)

`docs/kb/evenhub-sdk-devqr.md`와 `devin-g2c-sdkfacts-261103g2c` 팩트시트 이후 델타만 정리.
원칙: npm 레지스트리 + 공식 changelog가 버전 SSOT, 문서 페이지는 지연(stale)될 수 있음.

## 1. 0.0.16 이후 릴리스 — "없음"이 정답

2026-11-03 기준 **`@evenrealities/even_hub_sdk` latest = 0.0.16** (2026-09-24). 이후 SDK 릴리스 0건 [1][2].
신규는 SDK가 아니라 CLI·시뮬레이터·폰앱·펌웨어 쪽이다:

| 패키지 | 최신 | 게시 | 델타 내용 |
|---|---|---|---|
| SDK `even_hub_sdk` | **0.0.16** | 2026-09-24 | `setTimeout`/`setInterval` 콜백 중복 실행 수정 [2] |
| SDK 0.0.15 | — | 2026-09-07 | Even App floor **2.2.10** 상향; long-press `sysEvent`가 `eventSource` 보존(우측 템플/링/좌측 템플 구분) [2] |
| CLI `evenhub-cli` | **0.2.0** | 2026-10-20 | 신규 명령 10개(`create`/`upload`/`update`/`ls`/`promote`/`delist`/`testers`/`rm`/`download`/`logout`), 전 명령 `--json`, 실패유형별 exit code, 로컬 사전검증, 중단 업로드 캐시 드래프트 재사용; `self-check --json` [1] |
| Simulator | **0.9.5** | 2026-09-01 | grouped changelog에 0.9.4/0.9.5 항목 미기재(내용 불명 — 확인 필요). install-tools 페이지는 아직 0.9.3 표기 = stale [1] |
| Even App | **2.4.0** | 2026-10-26 | Knowledge Base(beta)·Conversate Pro·Even AI 2.0·AI Cue Expert·Dark UI; G2+R1 펌웨어 2.4.0 요구; **앱 먼저→펌웨어 순서** [12][14] |

npm SDK changelog (0.0.8~0.0.14 요약, 사실) [2]: 0.0.8 = `appMenu`/`glassesMenu` 시작소스 이벤트 + **시작 페이지 컨테이너 4→12** + IMU; 0.0.10 = WebView 백그라운드 유지 강화; 0.0.11 = 위치·앨범·카메라·mic 소스; 0.0.12 = `zOrderIndex` + 이미지 LZ4; 0.0.13 = `minAppVersion` 메타(2.2.6); 0.0.14 = contextual menu·`menuItemClickEvent`·LONG_PRESS(9/10)·`textColor` 0~4·audio `direction`/`speakerRole`.

## 2. 이미지 컨테이너 한도 — 공식 288×144, 구형 200×100 관측은 STALE

- **현행 공식 (2026-10-09 페이지): 최대 288×144 px**, 4-bit, 페이지당 최대 4개, `createStartUpPageContainer` 시 전송 불가(placeholder→`updateImageRawData`), 동시 전송 금지, SDK 0.0.12+ LZ4 자동 [3].
- 커뮤니티/구형 관측치 **200×100** (zenn 실측, openCFW 표) — 구 펌웨어/SDK 시절 한도로 보이며 현행 공식과 상충 → **STALE, 채택 금지** [9][11].
- 전송 예산: `updateImageRawData` **100ms pacing floor**(0.0.14+, held→next flush, drop 없음), 전체화면 갱신 ≈**800ms**, 템플릿 실측 프레임 **0.5~2.0s** [3][4][10].
- `updateImageRawData` 성공 = "전송 수락"이지 픽셀 점등 확인 아님 [3]. 이미지 우선 앱 패턴: 전체화면 텍스트 컨테이너 `content:' '`+`isEventCapture:1`을 뒤(zOrderIndex 낮게)에 두고 입력 수집 [3].
- 입력 형식: `number[]`/`Uint8Array`/`ArrayBuffer`/base64; SDK가 PNG/JPG→4-bit 그레이 자동 변환(`imageToGray4Failed` 신호로 실패 통지). 시뮬레이터 0.9.2+는 **raw Gray8과 packed Gray4 둘 다** 수락 → 시뮬에서 둘 다 "보이므로" 와이어 포맷 판정은 실기에서만 [1][10].

## 3. 텍스트 컨테이너 한도 — 자릿수는 동일, byte/char 뉘앙스 주의

- `createStartUpPageContainer` ≤**1000**자, `textContainerUpgrade` ≤**2000**자, `rebuildPageContainer` ≤1000자; 전체화면 ≈400~500자 [3] — sdkfacts F7과 일치(변경 없음).
- 시뮬레이터 0.7.1이 펌웨어 매칭으로 적용한 한도는 **999-byte** 표기 — 멀티바이트(CJK) 텍스트는 **바이트 기준**이 실제 상한일 수 있음 → 한글 본문은 문자수보다 바이트 예산으로 계산 권장 [1].
- 리스트: ≤20 items, 항목당 공식 표기 64자이나 시뮬 0.7.3은 **63 bytes** 캡 — 마찬가지로 바이트 기준 해석이 안전 [1][3].

## 4. 폰트·한글/CJK — 벤더 공식이 "한국어 표시"를 명시 (기존 가정 상향)

- 공식 지원센터 "지원 언어": **G2 텍스트 표시 언어에 한국어·중국어 간/번·일본어 포함** (35개; 아랍어·벵골어·힌디어는 표시 불가 = one-way) [7][8].
- 그러나 커뮤니티 LVGL 글리프 표(sdkfacts F13)에는 Hangul 블록 부재 → **충돌 판정**: 내장 기능(번역 등)의 표시 경로와 **플러그인 텍스트 컨테이너 경로가 다를 수 있음**. 플러그인 `TextContainerProperty`의 한글 렌더 = **실기 미확인(NOT_RUN)**. 시뮬레이터 0.2.0 노트 "lighter CJK font"는 CJK 폰트 존재의 정황 증거 [1].
- 고정 시스템 폰트·크기 조절 없음·이모지 불가(기하/박스문자 대체) — 변경 없음 [4][11].

## 5. BLE·처리량 — wire 수치 첫 확보

- openCFW 프로토콜 문서: EvenHub BLE service **0xE0-20(TX)/0xE0-00(RX)**, display channel **MTU 204 bytes**, 초과 시 `ImageRawDataUpdate`가 `mapSessionId`/`mapTotalSize`/`compressMode`/`mapFragmentIndex`/`mapFragmentPacketSize` 필드로 자동 분할(T3, 단독 소스 — 실기 확인 권장) [9].
- BLE 5.2, `.ehpk` 실용 상한 ~10MB — 변경 없음 [4].
- 시뮬레이터 한계(공식): LZ4 해제 안 함, 밝기 비측광 — 압축 경로·가독성 최종 판정은 실기 [1].

## 6. staged g2-app(`candidate-artifacts/g2-app-261103g2h`) 변경 제안

| 항목 | 현재 | 제안 | 근거 |
|---|---|---|---|
| SDK dep | `^0.0.10` (+vendored 0.0.10) | **`0.0.16` pin, 재벤더** | setTimeout 중복콜백 수정은 paging/타이머 코드에 직접 영향; textColor·zOrderIndex·LZ4·menu·long-press 획득 [2] |
| CLI devDep | `^0.1.12` | **`0.2.0`** | `--json`/exit code로 디스패치 자동화 가능 [1] |
| Simulator devDep | `^0.7.2` | **`0.9.5`** | automation API + textColor 렌더 + Gray8/Gray4 수락 parity [1] |
| pack 명령 | `evenhub pack app.json dist` | `... --sdk-ver 0.0.16` | floor 2.2.10 명시 스탬프(기본은 npm latest 조회) [6] |
| 이미지 와이어 | 8bpp Gray8 | **유지** | 공식은 인코딩 이미지+raw 모두 수용, 호스트가 gray4 변환. 단 시뮬은 둘 다 통과 → 와이어 판정은 실기 [3][10] |
| 이미지 크기 | 288×144×4분할 | **유지** | 구형 200×100 관측은 STALE [3][11] |
| 한글 렌더 | `answer-hangul-bitmap.js`(이미지) | **유지(기본)** | 벤더는 한국어 표시 지원 주장하나 플러그인 텍스트 경로 미확인 → 비트맵 폴백 유지, 실기 확인 후 native 텍스트 전환 검토 [7][8] |
| 텍스트 예산 | 문자 기준 | **바이트 기준 병기** | 999-byte 시뮬 캡 → 한글 1글자=3바이트로 여유 계산 [1] |
| perf 가드 | ~10FPS cap·dirty-rect | **유지** | 100ms pacing+800ms 전체갱신 예산과 양립 [3] |
| Even AI 2.0 | — | 기회 메모 | "Even Hub 앱을 AI 채팅에서 오픈" 지원 → 향후 voice-launch 경로 후보 [12] |

## 7. NOT_RUN / 모순 메모

- 시뮬레이터 0.9.4/0.9.5 변경 내용: 공식 changelog에 행 없음 → 내용 불명.
- 플러그인 텍스트 컨테이너 한글 렌더: 실기 미확인(벤더 지원언어 목록 vs 커뮤니티 글리프 표 충돌).
- openCFW MTU 204B/분할 필드: 단일 T3 소스, 공식 문서 없음.
- npm CLI 페이지 fetch는 403 — CLI changelog는 공식 changelog 페이지로 대체 확인.

웹: W3_TECH · 검색 4회+fetch 2 · 본문확인 5(T1) · 출처 14(T1 8) · 모순 있음(한글 글리프·이미지 크기 288x144 vs 200x100·시뮬 버전 표기)
