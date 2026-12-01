---
title: Even G2 실사용 운영 한계 — 배터리(192mAh·2일), BLE 절전 램프·지연, 답변 대기 타임아웃(클라이언트 25s/서버 600s cap) 권장값
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2
triggers: [g2 배터리, G2 battery, 192mAh, 배터리 수명, charging case, g2 지연 한계, BLE 절전, conn interval 90ms, slave latency, supervision timeout, keepalive 5s, g2hub 답변 대기, 60초 대기, X-Budget-Ms, deadline, outcome-unknown, 갱신 빈도, update frequency, g2-hub 운영, display timeout, textContainerUpgrade 비용, 이미지 전송 비용, auto brightness, evenhub 실사용 한계]
sources:
  - url: https://support.evenrealities.com/hc/en-us/articles/13499279151375-Battery-Charging
    note: 공식 지원 Battery & Charging — 안경 192mAh/0.744Wh, 케이스 2000mAh/7.4Wh, "typical usage에서 2일", 케이스로 ~7회 재충전, 접점식 충전 (검색결과 본문 전문 확인 2026-11-04, T1)
  - url: https://support.evenrealities.com/hc/en-us/articles/13499229138959-Specifications
    note: 공식 지원 Specifications — Battery 192mAh·"Regular use for 2 days", Auto brightness control, BLE 5.4, 640*350·60Hz·1200nits·IP65 (검색결과 표 전문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/build/device-apis
    note: 공식 개발 문서 Device APIs — getDeviceInfo() = model/serial/battery/wearing/charging/in-case, onDeviceStatusChanged 실시간 배터리·착용·충전 이벤트 (Last updated 2026-08-29, 본문 확인 2026-11-04, T1)
  - url: https://www.evenrealities.com/smart-glasses
    note: 공식 제품 페이지 — "Up to two days of battery life", 케이스 7회 충전, 완충 1–1.5시간 (검색결과 본문 발췌 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/reference/faq
    note: 공식 FAQ — 풀스크린 이미지 갱신 ~800ms, updateImageRawData 100ms 페이싱 플로어 (기존 KB 인용 유지, T1)
  - url: https://github.com/expectbugs/G2CC/blob/master/docs/G2_BLE_PROTOCOL.md
    note: 커뮤니티 BTSnoop 캡처 — MTU 247·conn interval 15→30→90ms·slave latency 4·supervision 5000–6000ms·공식앱 keepalive e0-20 f1=12 5.000s 주기·ack 중앙값(image-push 176ms/text 62ms) (문서 기준 2026-06, 본문 발췌 확인 2026-11-04, T3)
  - url: https://pkg.go.dev/github.com/Wang-Yu-Che/even-g2-go/g2
    note: 커뮤니티 Go SDK — DisplayText가 "refreshes the view before the firmware's display timeout" 실행, SendNavigationHeartbeat 세션 유지 → 네이티브 컨테이너에 펌웨어 표시 타임아웃 존재 추정 (본문 발췌 확인 2026-11-04, T3)
  - url: https://www.paolorosson.com/notes/even-realities-g2-evenmic
    note: 개발자 실측 블로그 — mic 스트림 시 배터리 8.74%/h, idle 1.27%/h (게시일 미표기, 기존 KB 인용 유지, T3)
  - url: https://github.com/kissyjpf/evenhub-running-tracker
    note: 커뮤니티 EvenHub 앱 — createStartUpPageContainer 실패 시 5s 재시도 패턴, 링크 다운 중 갱신 중단, keep-screen-on 옵션 (검색결과 본문 발췌 확인 2026-11-04, T3)
  - url: https://ocuclaw.com/timeline
    note: 커뮤니티 서드파티 클라이언트 릴리즈 노트 — "glasses display stays off while it sleeps"(안경 수면 시 표시 꺼짐), dead-link 감지 ~10s (검색결과 발췌 2026-11-04, T3)
  - url: docs/kb/g2-ble-throughput-render-2026-11-03.md
    note: repo KB — BLE 청킹/ack-게이트 페이싱/~800ms 갱신/컨테이너 한도 SSOT (중복 인용 대신 링크)
  - url: docs/kb/g2-sim-vs-device-latency-2026-11-03.md
    note: repo KB — 시뮬 vs 실기 지연 구조 차이, 실기 지연 실측표 (링크 전용)
  - url: docs/kb/g2-display-specs.md
    note: repo KB — 576×288/4bpp·폰트·컨테이너 모델 SSOT (링크 전용)
  - url: docs/kb/2026-11-04-g2-verified-facts.md
    note: repo KB — QR/라이브 검증 팩트 레저, QR-14 WKWebView jetsam 백그라운드 사망 (링크 전용)
---

# Even G2 실사용 운영 한계 — 디스플레이·배터리·지연·대기 타임아웃

대상: Even Hub private build `kr.abandonware.g2hub` v0.2.0 "G2 demo-1 App"
(라이브 `https://abandonwareai.kro.kr/assets/g2-hub/index.html`, dist =
`main/resources/static/assets/g2-hub/assets/index-sFCu3iSu.js`).

## TL;DR (Codex용, 한국어)

1. 우리 앱의 실제 대기 계약은 **60초가 아니라 25초**다 — `G2_CLIENT_BUDGET_MS=20000`(`X-Budget-Ms`) + margin 5000ms → deadline 25s에 `outcome-unknown` 실패, 재전송 없음. 라이브 번들도 `t=2e4,w=5e3`으로 동일.
2. 서버는 `X-Budget-Ms`를 최대 **600,000ms**(10분)까지 수용 — 60초 대기를 진짜로 쓰려면 클라이언트 예산만 올리면 되고 서버 cap는 문제 아님. 대신 예산 없이 치면 기본 **1.5초**만 준다.
3. 대기 중 BLE는 자동으로 **절전 램프(90ms interval + slave latency 4)**로 내려가고 공식 keepalive 5s가 링크를 지킴 → 25~60초 정적 대기는 링크/배터리 모두 저렴하다.
4. 대기 화면은 **텍스트 1회 갱신**(ack 중앙 ~62ms)이 정답 — 스피너용 이미지 재전송은 ~800ms/프레임 + 청크당 ~176ms로 비싸고 의미 없다.
5. 배터리: 안경 192mAh·공칭 2일 — mic 스트림 8.74%/h vs idle 1.27%/h(커뮤니티 실측)라 텍스트 위주 우리 앱의 한 시간 비용은 idle 근처로 추정(**실측 NOT_RUN**).

## 1. 우리 앱의 대기 타임아웃 — 코드 기준 (사실 vs 브리프 수치)

| 계층 | 값 | 근거 |
|---|---|---|
| 클라이언트 처리 예산 (`X-Budget-Ms`) | **20,000ms** | `candidate-artifacts/g2-app-261103g2h/src/g2/g2-core.js:34` — `G2_CLIENT_BUDGET_MS = 20000`, :277 헤더 전송 |
| 클라이언트 deadline margin | **+5,000ms** → 총 **25,000ms** | `g2-core.js:35` (`G2_DEADLINE_MARGIN_MS`), :200-201 `deadlineMs` 계산 |
| deadline 초과 동작 | `fail('outcome-unknown')` 확정, **재전송 없음** | `g2-core.js:265-268` |
| 동일 본문·in-flight 재전송 차단 | 제출 자체가 조기 return | `g2-core.js:236-238` |
| 라이브 번들 값 | `t=2e4, w=5e3` (동일 20s+5s) | `main/resources/static/assets/g2-hub/assets/index-sFCu3iSu.js` @offset 76794 부근 |
| 서버 수용 범위 | `X-Budget-Ms` 1..**600,000ms**, 부재 시 기본 **1,500ms** | `main/java/com/example/lms/api/PublicRequestBudgetGuard.java:103-106`, :382-412 (`validateTimeBudgetHeader`) |
| 서버 chat 실행 상한 | `chat.run.max-duration-seconds` 기본 600s | `PublicRequestBudgetGuard.java:107-108` |
| 엔드포인트 | `apiBase + '/api/chat/sync'` (POST, 블로킹) | `src/g2/g2-app.js:40`, `src/main.ts:139-150`; `ChatApiController.java:1472` `@PostMapping("/sync")` |

- **브리프의 "60초 답변 대기"와 코드의 관계**: 코드상 하드 대기는 25s다. 60s는 (a) 사용자 체감 최악 경로 또는 (b) 예산 상향 설계 목표로 읽는 게 정확하다. 60s를 채택하려면 `budgetMs`를 ~55,000으로 올려 deadline 60s를 만들면 됨 — 서버 cap 600s 안이라 서버 변경 불필요(추정, 코드 경로상 유효).
- 대기 중 렌즈 표시: `client.submit()` 진행(phase=LOADING) 동안 **렌즈는 이전 화면(auth 카드 또는 이전 페이지)이 그대로** 남는다 — 결과 도착 후 `rebuildPageContainer`로 교체(`main.ts:141-199`). 현재 코드에 "로딩 중" 별도 렌즈 표시는 없다.
- 대기 중 WebView 생존: iOS WKWebView는 폰 잠금/앱 전환 시 suspend→jetsam으로 죽고 복귀 시 blank→QR 재스캔(공식 이슈 open) — 25s든 60s든 **Even App이 포그라운드일 때만 대기가 유효**. 근거: `docs/kb/2026-11-04-g2-verified-facts.md` QR-14.

## 2. 대기 중 BLE 링크 — 절전 램프와 keepalive

커뮤니티 BTSnoop 캡처 기준(G2CC, 2026-06 — 펌웨어 드리프트 가능):

- **접속 직후 ~15ms → 30ms 안정 → 약 2초 무트래픽 후 절전 램프: conn interval 90ms + slave latency 4** → 유효 이벤트 간격 최대 ~450ms까지 늘어남. 트래픽 발생 시 30ms로 복귀.
- **Supervision timeout 5000–6000ms** — 이 시간 안에 링크 레벨 활동이 없으면 단절 판정.
- **공식 앱 keepalive `e0-20 f1=12`를 5.000s(±5ms) 주기로 전송** — 호스트(Even App)가 링크를 자동 유지하므로 우리 앱의 fetch 대기 중 별도의 keepalive 코드는 필요 없다.
- 해석(추정): 25~60s 정적 대기는 대부분 절전 램프 구간에서 보낸다. 결과 도착 후 첫 `rebuildPageContainer`/`updateImageRawData`가 interval 복귀를 기다리는 만큼 최대 수백 ms 추가될 수 있으나, 이미지 4청크 push 비용(~800ms+)에 비하면 작다.
- 링크 단절 시: `onDeviceStatusChanged`로 감지 가능(공식). 커뮤니티 앱은 `createStartUpPageContainer` invalid 응답을 5s 간격 재시도 패턴으로 복구.

## 3. 배터리 한계 (공식 + 실측)

| 항목 | 값 | 출처 |
|---|---|---|
| 안경 내장 배터리 | **192mAh / 0.744Wh** | 공식 지원 Battery & Charging·Specifications |
| 공칭 수명 | **일반 사용 2일**(정보 확인·알림·내비 간헐 사용 기준) | 공식 지원·제품 페이지 |
| 충전 케이스 | 2000mAh / 7.4Wh — 안경 약 **7회** 완충 | 공식 지원 |
| 완충 시간 | **1–1.5시간**, 접점식(케이블 없음) | 공식 지원·제품 페이지 |
| 밝기 | 최대 1200nits + **Auto brightness control**(자동 밝기) | 공식 Specifications |
| mic 스트림 배터리 | **8.74%/h** (idle 대비 1.27%/h) | 커뮤니티 EvenMic 실측(T3) |
| 배터리 관측 API | `bridge.getDeviceInfo()` → battery·wearing·charging·in-case; `onDeviceStatusChanged` 실시간 | 공식 Device APIs |

- 해석: 공칭 2일 ≈ 평균 ~2%/h 이내 소비를 상정. 우리 앱은 mic를 쓰지 않으므로 시간당 비용은 스트리밍(8.74%/h)이 아니라 **idle + BLE 텍스트 트래픽** 수준 — 텍스트 갱신 몇 회/분은 배터리 영향이 작다(정량 실측 없음, 추정).
- 배터리를 먹는 것은 대기 시간이 아니라 **전송량**: 이미지 push(최대 ~20KB/청크 시퀀스, ack ~176ms/청크)와 mic 스트림. 정적 대기 자체는 keepalive(5s에 소프레임) 외 비용 ~0.
- 실사용 팁: `getDeviceInfo().battery`를 앱 시작 시 읽어 상태줄에 표시 가능(공식 API, 이벤트로 실시간 추적 가능) — 우리 앱은 미구현.

## 4. 디스플레이·갱신 빈도 한계 (대기 화면 관점)

상세 한도는 기존 KB SSOT(`docs/kb/g2-display-specs.md`, `docs/kb/g2-ble-throughput-render-2026-11-03.md`)에 있고 여기서는 **대기 화면에 관한 수치만** 재인용:

| 동작 | 비용 | 근거 |
|---|---|---|
| `textContainerUpgrade` | wire ack 중앙 **~62ms** — 대기 중 유일한 "저렴한" 갱신 | G2CC 캡처(T3) |
| `rebuildPageContainer`(텍스트만) | wire ack ~86ms | G2CC 캡처(T3) |
| `updateImageRawData` 호출 | SDK 페이싱 플로어 **100ms/회**, 청크 ack 중앙 ~176ms | 공식 FAQ + G2CC |
| 풀스크린 이미지 4분면 push | 공식 예산 **~800ms** + 우리 코드는 청크 간 `sleep(120)` | FAQ + `main.ts:69-83` |
| 펌웨어 이미지 상한 | ~20KB/이미지(커뮤니티) → 카드 4분할 필수 | OpenEvenSdk(T3) + `g2-app.js:153-173` |
| 네이티브 컨테이너 표시 타임아웃 | 존재 추정 — Go SDK가 "firmware display timeout 전 refresh" 구현 | even-g2-go(T3) — **우리 Hub 페이지에 동일 적용 여부 미확인** |

- Even Hub 페이지는 `shutDownPageContainer` 호출 또는 OS 회수 전까지 유지된다(페이지 라이프사이클 문서 계약). 정적 대기 중 주기적 "살려두기" 갱신이 공식 문서상 요구되진 않음 — 단, 커뮤니티는 네이티브 텍스트/내비 경로에 표시 타임아웃+하트비트 패턴을 씀(우리 Hub 컨테이너에 필요한지는 NOT_RUN).
- 안경 수면(착용 해제 등) 시 디스플레이 자체가 꺼진다는 커뮤니티 기록(OcuClaw) — 대기 중 안경을 벗으면 답변이 와도 보이지 않는다는 뜻.

## 5. 답변 대기 권장 설계 (현행 25s / 상향 60s 양쪽 적용)

| 상황 | 권장 | 이유 |
|---|---|---|
| 대기 시작 즉시 | "WAITING…" **텍스트 1회** `textContainerUpgrade` (또는 페이지 1회 rebuild) | ack ~62ms, 배터리·대역 비용 거의 0. 현재 코드는 이전 화면 유지 — 개선 여지 |
| 대기 중 진행 표시 | 필요 시 텍스트만, **간격 ≥ 5초** (keepalive 주기와 정합) | 더 잦은 갱신은 절전 램프를 깨워 배터리만 씀. 스피너를 이미지로 그리지 말 것(~800ms/프레임, 사실상 슬라이드쇼) |
| 대기 중 이미지 재전송 | **금지** | QR/한글 카드 4분면 push 1회 = ~800ms+ BLE 점유 — 대기 중 반복하면 링크와 배터리를 태운다 |
| 60s 대기 채택 시 | `budgetMs` ≈ 55,000 + margin 유지 → deadline 60s (서버 cap 600s 하한 충분) + 대기 30s 시점 1회 "still working" 텍스트 갱신 | 헤더 계약상 유효; 클라이언트 상수 2개만 변경 |
| 대기 실패 | `outcome-unknown` → "tap to retry" 정적 에러 페이지(현행 패턴 유지) | 재전송 없이 실패 확정 후 사용자 탭으로만 재시도 — 중복 비행 방지 설계와 일치 |
| 안경 미착용/수면 | 배터리·wearing 상태를 `onDeviceStatusChanged`로 받으면 "take off = 답변 비표시" 주의문구 | 수면 중 표시 꺼짐(커뮤니티) |
| 폰 백그라운드 | 60s 대기는 **Even App 포그라운드 전제**로 문서화 — iOS jetsam으로 WebView 사망 가능 | QR-14 실측 |

## 6. 기존 KB와의 관계 (중복 방지 — 상세는 각 문서로)

- BLE 청킹·ack 페이싱·~800ms 갱신·컨테이너 한도 → `docs/kb/g2-ble-throughput-render-2026-11-03.md`
- 시뮬 vs 실기 지연·실기 지연 실측표 → `docs/kb/g2-sim-vs-device-latency-2026-11-03.md`
- 576×288·폰트·컨테이너 모델 → `docs/kb/g2-display-specs.md`
- QR/라이브 검증 팩트(WKWebView jetsam 포함) → `docs/kb/2026-11-04-g2-verified-facts.md`
- 입력 이벤트(탭/더블탭/스와이프) → `docs/kb/2026-11-04-g2-input-events.md`

## 7. 확인 필요 / NOT_RUN

- **실기 배터리 실측**: 우리 앱(텍스트+QR/한글 이미지 카드)의 시간당 소비 — 공칭 2일/mic 8.74%/h 사이 어디인지 미측정.
- **Hub 페이지 표시 타임아웃 존재 여부**: 네이티브/텔레프롬프터 경로의 "firmware display timeout"이 Even Hub 컨테이너 페이지에도 적용되는지 — 공식 문서 미명시, 실기 확인 필요.
- **60s 채택 시 실기 검증**: budget 상향 후 60s 대기 중 링크 안정성(절전 램프 복귀 지연), WebView 포그라운드 유지 여부.
- **자동 밝기 동작 상세**: Specifications에 "Auto brightness control" 존재만 표기, 대기 중 밝기 정책·수동 제어 API 유무 미확인.
- **R1 링 페어링 여부가 배터리에 주는 영향** — 미확인.

## 8. 검증 상태

- 본문 확인(T1): 공식 지원 Battery & Charging(검색결과 전문), Specifications(표 전문), hub Device APIs(페치), 제품 페이지(발췌) — 2026-11-04.
- 코드 근거(repo, VERIFIED): `candidate-artifacts/g2-app-261103g2h/src/g2/g2-core.js:34-35,265-268,277`; `src/g2/g2-app.js:40`; `src/main.ts:69-83,139-150`; `main/resources/static/assets/g2-hub/assets/index-sFCu3iSu.js`(t=2e4·w=5e3); `main/java/com/example/lms/api/PublicRequestBudgetGuard.java:103-108,382-412`; `main/java/com/example/lms/api/ChatApiController.java:1472`.
- 커뮤니티(T3): G2CC 캡처, even-g2-go, EvenMic, running-tracker, OcuClaw — **비공식** 표시 유지.
- **NOT_RUN**: G2 실기 하드웨어 전반(배터리 소비 실측, Hub 표시 타임아웃, 절전 램프 복귀 지연), 라이브 18180 대기 경로 종단 측정.
- 수치 주의: 배터리 "2일"은 공식 공칭(조건 미세정); 지연/ack 수치는 펌웨어·시대별 편차 큼 — 인용 시 출처와 측정 조건 병기.

웹: W1_AUTH · 검색 3회 + 본문페치 1회 · 본문확인 4 · 출처 10(T1 5 + repo 4) · 모순 없음(해상도 640*350은 소비자 스펙 — 개발 캔버스 576×288과 기존 충돌 기록 유지, 본문 §6 링크)
