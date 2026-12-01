---
title: Even G2 시뮬레이터 vs 실기 지연 — BLE 우회 구조, 실기 지연 실측, 시뮬·실물 동작 차이
verified_at: 2026-11-03
review_by: 2027-02-01
importance: high
triggers: [g2 simulator, G2 시뮬레이터, evenhub-simulator, 시뮬레이터 실기 차이, 시뮬 실물 차이, simulator vs device, BLE latency, G2 지연, G2 레이턴시, BLE 타이밍, 이미지 전송 속도, updateImageRawData 속도, tile tearing, 타일 찢김, automation port 9898, Even G2 BLE, 실기 검증, QR 사이드로드 지연]
sources:
  - url: https://hub.evenrealities.com/docs/test/simulator
    note: 공식 문서 Simulator v0.9.3 — "Not an emulator": 성능·프레임 페이싱·BLE 타이밍·실기 quirk 미재현 명시 + Caveats 표 (검색결과 전문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/test/local-testing
    note: 공식 문서 Local Testing — "Real BLE timing. Unlike the simulator, you see actual phone-to-glasses latency" (검색결과 전문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/reference/faq
    note: 공식 FAQ — 풀스크린 이미지 갱신 ~800ms(이미지 파이프라인 개선 후), updateImageRawData 100ms 페이싱 플로어 (검색결과 전문 확인 2026-11-03, T1)
  - url: https://www.npmjs.com/package/@evenrealities/evenhub-simulator
    note: npm 공식 — "supplement to, not a replacement for, hardware testing"; 불일치 발견 시 Discord로 버그 리포트 안내 (검색결과 전문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/get-started/overview
    note: 공식 Overview — BLE 5.2, "the glasses are the screen", 코드는 폰에서 실행 (검색결과 전문 확인 2026-11-03, T1)
  - url: https://www.evenrealities.com/blogs/even-insider/how-we-rebuilt-g2-from-the-inside-out
    note: 공식 엔지니어링 블로그 — G1은 phone→L/phone→R/L↔R 무선 3채널 동기, G2는 프레임 내 FPC 유선 동기로 무선 2채널화; TX +9dB·실측 ~28m·"최대 700% 안정성" (검색결과 전문 확인 2026-11-03, T1)
  - url: https://github.com/even-realities/EvenDemoApp/issues/36
    note: 공식 repo 이슈 "Bitmap sending is too slow" — 유저 실측 ~3s(576×136), Even 측 자체 테스트 1.6s(576×286, 패킷 전송+패킷 간 pause+CRC 구성) (생성 2025-03-31, 코멘트 2025-04, 검색결과 전문 확인 2026-11-03, T2)
  - url: https://github.com/expectbugs/G2CC/blob/master/docs/G2_BLE_PROTOCOL.md
    note: 커뮤니티 BLE 캡처 프로토콜 문서 — 유효 MTU 247(ATT 244B), PHY 1M(2M 미지원), conn interval 15→30→90ms·slave latency 4, keepalive 5.000s (문서 기준일 2026-06-10, 검색결과 전문 확인 2026-11-03, T3)
  - url: https://github.com/Thepizzapie/OpenEvenSdk/blob/main/PROTOCOL.md
    note: 커뮤니티 리버스엔지니어링 — G2는 arm당 1개씩 2개 BLE 페리페럴; EvenHub 트래픽은 RIGHT arm만, 텍스트는 양 arm(~18ms/~12ms 페이싱); 하트비트 ~1.5s vs supervision ~2000ms (검색결과 전문 확인 2026-11-03, T3)
  - url: https://github.com/Commute773/g2-kit-unofficial
    note: 커뮤니티 BLE 라이브러리 — 이미지 스트림 sliding-window pipelining + first-stream warmup, 실기 검증 주장·펌웨어 버그 우회는 ble/docs/gotchas.md (검색결과 전문 확인 2026-11-03, T3)
  - url: https://github.com/oneticket99/even_hub_dev_simulator/blob/main/SDK.en.md
    note: 커뮤니티 하네스 문서 — 데이터 경로 widget→EvenAppBridge→Even app→BLE→G2 HUD; "BLE latency / tile tearing: harness·official sim 미재현, 실기 발생"; BLE 대역폭 10–30KB/s (검색결과 전문 확인 2026-11-03, T3)
  - url: https://www.paolorosson.com/notes/even-realities-g2-evenmic
    note: 개발자 실측 블로그 — 풀스크린 이미지 9.4s→449ms(전송 간 대기 축소+압축+양쪽 temple 병렬 전송); G2는 BLE-only·동시 연결 1개·mic 스트림 시 배터리 8.74%/h (게시일 미표기, 검색결과 전문 확인 2026-11-03, T3)
  - url: https://gaprot.jp/2026/08/24/gaprot-even-g2-ble-part2/
    note: 커뮤니티 실기 검증(일본어) — 이미지는 4096B 프래그먼트 직렬 전송, 응답대기 모드 vs 고속 모드, transfer ID 2씩 증가 quirks (게시 2026-08-24, 검색결과 전문 확인 2026-11-03, T3)
  - url: https://github.com/even-realities/everything-evenhub/blob/main/skills/test-with-simulator/SKILL.md
    note: 공식 GitHub org 스킬 — Simulator vs Hardware 차이 표(onDeviceStatusChanged 미발생·eventSource 하드코딩=1·imuData null·폰트 근사·이미지 메모리 제한 미적용) (미러 raw 본문 페치 확인 2026-11-03, T2)
  - url: https://github.com/aleapc/even-hub-devguide/blob/master/docs/getting-started.md
    note: 커뮤니티 가이드 — "simulator does not send events the same way as real hardware … 시뮬에서 완벽해도 실기에서 완전히 깨질 수 있음" (검색결과 전문 확인 2026-11-03, T3)
  - url: https://github.com/ARNLTony/even-g2-crypto-ticker
    note: 커뮤니티 앱 README hardware caveats — BLE 타이밍·이미지 포맷 실기 미검증, CLICK_EVENT가 시뮬에서 발생 안 함 (검색결과 전문 확인 2026-11-03, T3)
  - url: https://zenn.dev/bigdra/articles/eveng2-sdk-features
    note: 커뮤니티 실측 메모(일본어) — 시뮬+실기 양쪽 검증 환경 명시, "BLE経由のためサイズが大きいと転送に時間" (게시일 미확인, 검색결과 전문 확인 2026-11-03, T3)
  - url: https://gall.dcinside.com/mgallery/board/view/?id=even&no=32
    note: 한국 커뮤니티(디시 이븐 리얼리티 마이너갤) 개발일기 1편 — BLE를 "가는 빨대"로 규정, "시뮬레이터와 실물이 미묘하게 다른 부분들이 꽤 있음 … 마지막 검증은 실물로" (게시 2026-08-19, 검색결과 전문 확인 2026-11-03, T3)
  - url: https://github.com/gaebalai/Claude-Code-g2-smart-companion
    note: 한국어 README 커뮤니티 프로젝트 — "시뮬레이터와 실제 기기는 동작이 다릅니다. 최종 확인은 실제 기기 우선", 실기 리스트 스크롤 방향 역감각 알려진 차이 (검색결과 전문 확인 2026-11-03, T3)
  - url: https://support.evenrealities.com/hc/ko-kr/articles/15688149217167-Even-Hub
    note: 공식 한국어 지원 문서 — QR 로컬 테스트 절차 + 개발자 Discord 채널 안내 (검색결과 전문 확인 2026-11-03, T1)
  - url: https://github.com/augmentos-community/augmentos/commit/d19eb6fda6eb19875156637456ac64354fa3813d
    note: MentraOS 커밋 — G1 BLE 페이싱 20ms→2ms·청크 50ms→5ms 완화로 신뢰성 개선 (G1 전용 근거, 2025-01-19, 검색결과 전문 확인 2026-11-03, T3)
---

# Even G2 시뮬레이터 vs 실기 지연 — BLE가 만드는 격차

결론부터: **시뮬레이터는 BLE를 구조적으로 우회한다.** 데스크톱에서 WebView + 로컬 LVGL 윈도우만 띄우므로 폰 앱도, 폰↔안경 BLE 홉도 경로에 없다. 따라서 시뮬레이터에서 측정한 갱신 지연은 실기 지연을 대표하지 못하며, 이는 추측이 아니라 공식 문서가 명시한 한계다: "Performance, frame pacing, **BLE timing**, and real-device quirks are not reproduced" [1]. 지연·타이밍 관련 판정은 반드시 실기(QR 사이드로드 Local Testing)에서 해야 한다 [2].

## 1. 구조적 이유 — 왜 시뮬레이터는 지연을 재현할 수 없나

실기 데이터 경로 [11]: `widget(HTML/TS) → EvenAppBridge(SDK) → Even 앱(폰) → BLE → G2 펌웨어(LVGL)`. 시뮬레이터는 이 중 **Even 앱 + BLE + 펌웨어 구간을 통째로 생략**하고 데스크톱 프로세스 안에서 WebView↔LVGL 윈도우를 직접 연결한다 [1][11]. 자동화 API(:9898)도 로컬 HTTP라 무선 구간이 없다 [4]. 즉:

- 시뮬레이터 지연 = 로컬 IPC/렌더 시간. 폰↔안경 왕복, BLE conn interval, MTU 프래그먼테이션, 펌웨어 큐잉이 전부 0으로 처리된다.
- 공식 Local Testing 문서가 대조 명시: "Real BLE timing. **Unlike the simulator**, you see actual phone-to-glasses latency" [2].
- 공식 npm README도 같은 한계: "supplement to, not a replacement for, hardware testing … inconsistencies between the simulator and real glasses can occur" [4].
- 커뮤니티 하네스 표가 같은 결론을 확인: `BLE latency / tile tearing` — harness 미재현 / official sim 미재현 / **실기 발생** [11].

## 2. 실기 BLE 파라미터(측정/리버스엔지니어링)

| 항목 | 실기 값 | 출처 |
|---|---|---|
| 링크 토폴로지 | 독립 BLE 페리페럴 3개: G2-L, G2-R, R1 ring; 디스플레이는 **R arm만** 주행(L↔R 동기는 G2부터 프레임 내 FPC 유선) | [6][8][9] |
| 유효 MTU | 폰 요청 247 / 안경 응답 517 → 유효 247, ATT 페이로드 244B | [8] |
| PHY | 1M (BLE 5.0 2M PHY 미지원) | [8] |
| Conn interval | 연결 직후 ~15ms → 30ms → 절전 램프 90ms·slave latency 4, 트래픽 시 30ms로 복귀 | [8] |
| Supervision timeout | 5000–6000ms (OpenEvenSdk는 ~2000ms 실측 → 하트비트 ~1.5s 권장) | [8][9] |
| 공식 keepalive | `e0-20 f1=12` 5.000s 주기(±5ms) | [8] |
| 이미지 전송 단위 | 4096B 프래그먼트 직렬, 프래그먼트별 응답대기 모드 vs 고속 모드 | [13] |
| 실효 대역폭 | 10–30KB/s (커뮤니티 추정 — 프레임 시퀀스 애니메이션이 실기에서 깨지는 근거) | [11] |

- G1과 달리 G2는 양안 동기를 무선이 아닌 FPC 유선으로 처리 → 동기 ACK 대기가 무선 대역을 잡아먹지 않음 [6]. G1은 phone→L, phone→R, L↔R 무선 3채널 + ACK 지연 시 양안 디싱크가 드러났다 [6][21].
- 텍스트/텔레프롬프터 모드는 양 arm에 모두 기록(L 먼저 ~18ms → R ~12ms), EvenHub 네이티브 컨테이너 트래픽은 R만 — L로 보내면 펌웨어 플러그인 태스크가 멈춘다 [9].

## 3. 실기 지연 실측치

| 측정 | 값 | 출처·비고 |
|---|---|---|
| 풀스크린 이미지 갱신(공식, 현 파이프라인) | **~800ms** | FAQ [3] — "animation budget을 이 기준으로" |
| `updateImageRawData` 페이싱 플로어 | 호출당 100ms (SDK 0.0.14+) | [3]·g2-display-specs §7 |
| 비트맵 576×136 | ~3s (유저 실측) | EvenDemoApp#36 [7] |
| 비트맵 576×286 | 1.6s (Even 자체 테스트 — 패킷 전송+패킷 간 pause+CRC 합산) | EvenDemoApp#36 [7] |
| 풀스크린 최적화 사례 | 9.4s → 2.9s(전송 간 대기 축소) → ~1s(압축) → **449ms**(양 temple 병렬 분할) | EvenMic [12] |
| 마이크 스트림 배터리 | 8.74%/h (idle 1.27%/h) | EvenMic [12] — 지연 아닌 비용 근거 |
| QR 사이드로드 첫 렌더 | ~1s (스캔→렌즈) | Local Testing·디시 연재 [2][17] |

- 지연 튜닝 레버는 **전송 간 pause 축소, CRC 생략(표시는 정상), 압축, 프래그먼트 파이프라이닝(sliding-window), 양 arm 분할** — 전부 전송 단계 최적화이며 표시 자체는 빠르다 [7][10][12][13]. 이슈 제안된 "buffer에 load → display 명령 분리" 패턴도 같은 논리 [7].
- 시뮬레이터의 이미지 처리는 하드웨어보다 빠르고 크기 제한도 적용 안 함 [1]; `updateImageRawData`의 LZ4(SDK 0.0.12+) 압축 전송 경로는 시뮬에서 검증 불가 — 페이로드를 무압축 이미지로 디코드 [1].

## 4. 지연 외 시뮬↔실기 동작 차이 (공식 스킬 표 + 커뮤니티 보고)

| 항목 | 시뮬레이터 | 실기 | 출처 |
|---|---|---|---|
| `onDeviceStatusChanged` | 미발생(하드코딩 프로필) | 실시간 상태 이벤트 | [1][14] |
| `eventSource` | 항상 1(=오른 arm) | 실제 입력 소스(L/R arm, ring) | [14] |
| `imuData` | 항상 null | 실측 IMU | [14] |
| 폰트/그레이스케일 | 근사 렌더(픽셀 퍼펙트 아님) | 펌웨어 LVGL 폰트 | [1][14] |
| 리스트 스크롤 | 포커스 항목 위치가 실기와 다를 수 있음; 스크롤 방향 역감각 보고 | 네이티브 펌웨어 스크롤 | [1][14][18] |
| 이미지 메모리/크기 제한 | 미적용 | 하드웨어 제한 적용 — 코드에서 강제 필요 | [1][14] |
| CLICK_EVENT | 시뮬에서 발생 안 한다는 보고 | 실제 터치패드 | [16] |
| create 재호출(HMR) | 영구적 `1` 반환 보고(harness) | 앱 실행 단위로 클린 | [11] |
| `updateImageRawData` base64 문자열 | 관대하게 수용 | **실기는 무시 — bytes 필요** | [11] |
| status events | 미발생 | 발생 | [1] |
| 백그라운딩 | 해당 없음 | 폰 잠금/앱 전환 시 WebView suspend→dev WebSocket 사망→복귀 blank→QR 재스캔 | [2] |

- 요약: **레이아웃/카피/이벤트 로직은 시뮬 신뢰 가능, 타이밍·성능·입력 소스·이미지 전송 경로는 실기 필수** [1][14][15].

## 5. 한국 커뮤니티·Discord 근거

- **디시 이븐 리얼리티 마이너갤** 개발일기 연재 1편(2026-08-19): BLE를 "가는 빨대 — 큰 건 못 지나감, 렌즈가 초록 단색·텍스트 위주인 이유"로 설명, "시뮬레이터와 실물이 미묘하게 다른 부분들이 꽤 있음. 마지막 검증은 실물로" + "시뮬과 실물의 차이는 결국 사람이 봐야 함" [17]. 국내 자료 부족을 직접 언급하는 1차 기록.
- **한국어 README 프로젝트**(gaebalai, Claude Code companion): "시뮬레이터와 실제 기기는 동작이 다릅니다. 최종 확인은 실제 기기를 우선" + 실기 리스트 스크롤 방향이 물리 감각과 반대라는 알려진 차이 명시 [18].
- **공식 한국어 지원 문서**: QR 로컬 테스트 절차 + 기술 지원은 공식 Discord 개발자 채널 [19].
- **네이버 카페/블로그·클리앙**: 이번 탐색에서 지연/시뮬-실기 비교 직접 자료는 **미발견**. 클리앙 hit은 한글화 소식글(2026-08-12)뿐 — 지연 근거 아님. 한국어 1차 개발 기록은 디시 마이너갤 연재가 유일하게 확인됨.
- **Discord**: 공식이 버그/불일치 리포트 채널로 지정 [4][19] — 내용이 비인덱싱이라 직접 인용 불가, 채널 존재만 공식 문서로 확인.
- **Reddit**: 직접 시뮬-vs-실기 지연 스레드는 미발견 — 근거는 GitHub 이슈/리버스엔지니어링 문서 쪽에 집중.

## 6. demo-1 repo 연결

- `demo1-g2-simulator-automation`(:9898)·`lens_visual_check` 류 검증은 **레이아웃/로직용**이지 지연 판정용이 아님 — 지연·타이밍 acceptance는 QR 사이드로드 실기 구간(`demo1-g2-real-device-bringup`)에서만 판정 [1][2].
- 시뮬 스크린샷 PASS ≠ 실기 전송 성공: base64 이미지 인자·LZ4 경로·이미지 크기 제한은 실기에서만 깨진다 [1][11].
- geometry·컨테이너 한계: `docs/kb/g2-display-specs.md`; QR 사이드로드 절차: `docs/kb/evenhub-sdk-devqr.md`.

## 7. 검증 상태

- 본문/전문 확인(T1): 공식 Simulator·Local Testing·FAQ·Overview·npm README·엔지니어링 블로그·한국어 지원 문서 — 2026-11-03 웹 검색 결과 전문 기준.
- 커뮤니티(T3): G2CC·OpenEvenSdk·g2-kit·oneticket99 하네스·EvenMic·gaprot·zenn·디시 연재·gaebalai README·devguide·crypto-ticker·MentraOS 커밋.
- **NOT_RUN(실기)**: 본 레인은 문서 조사 전용 — G2 하드웨어 접근·프로세스 제어 없음. 실기 지연 자체 측정·디시 연재 후속편(2편+) 본문 확인·Discord 내부 스레드는 미검증.
- 수치 혼재 주의: 지연 실측은 펌웨어/SDK 버전·전송 패턴에 따라 크게 갈림(같은 풀스크린도 449ms~3s+). 어떤 수치든 "측정 조건+출처"와 함께 인용할 것.

웹: W1_AUTH/W3_TECH · 검색 7회+본문페치 2회 · 본문확인 2 · 출처 21(T1 7) · 한국 커뮤니티 3 + 공식 한국어 1
