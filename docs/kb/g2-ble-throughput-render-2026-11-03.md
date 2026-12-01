---
title: Even Realities G2 BLE 전송·렌더 갱신 한계 — BLE 링크 파라미터, 이미지/캔버스 갱신 상한, 실효 프레임레이트, 컨테이너 한도
verified_at: 2026-11-03
review_by: 2027-02-01
importance: high
triggers: [g2 ble, G2 BLE throughput, G2 전송 속도, 블루투스 처리량, updateImageRawData 속도, 이미지 갱신, image refresh 800ms, frame rate, 프레임레이트, 애니메이션 예산, 컨테이너 한도, container limits, isEventCapture, BLE MTU, conn interval, LZ4, 100ms pacing, G2 렌더 한계, even g2 animation, G2 슬라이드쇼]
sources:
  - url: https://hub.evenrealities.com/docs/get-started/overview
    note: 공식 개발 문서 Overview — "576 x 288 px per eye, monochrome green 16 levels, Bluetooth LE 5.2" (Last updated 2026-08-29, 본문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/build/display
    note: 공식 개발 문서 Display & UI System — 컨테이너 한도·이미지 288×144·100ms 페이싱·~800ms 풀스크린 갱신 (Last updated 2026-10-09, 본문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/reference/faq
    note: 공식 개발 문서 FAQ — "~800ms per full-screen refresh", LZ4 선택 이유, 캔버스 576×288 (Last updated 2026-10-09, 본문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/reference/changelog
    note: 공식 개발 문서 Changelog — SDK 0.0.12 LZ4·zOrderIndex(2026-07-10), 0.0.14 100ms hold·textColor(2026-08-20), 현행 버전표 (Last updated 2026-10-20, 본문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/build/page-lifecycle
    note: 공식 개발 문서 Page Lifecycle — updateImageRawData 결과 코드·"don't call concurrently"·메서드별 문자 상한 (검색결과 본문 발췌 확인 2026-11-03, T1)
  - url: https://www.evenrealities.com/smart-glasses
    note: 공식 제품 페이지 — 소비자 스펙 "Resolution 640*350, Refresh rate 60Hz, 1200 nits, BLE 5.4" (검색결과 본문 발췌 확인 2026-11-03, T1)
  - url: https://www.evenrealities.com/blogs/even-insider/how-we-rebuilt-g2-from-the-inside-out
    note: 공식 엔지니어링 블로그 — BLE 5.2→5.4 이행, PAwR, "The advantage isn't peak throughput; it's predictable behavior", collisions −50%·energy −25%·recovery −35% (검색결과 본문 발췌 확인 2026-11-03, T1)
  - url: https://github.com/even-realities/EvenDemoApp/issues/36
    note: 공식 org GitHub 이슈 — Even 측 답변 "self-test로 576×286 이미지 ~1.6초(패킷 전송+패킷 간 pause+CRC 검사)" (2025-04-02 스레드, 검색결과 본문 발췌 확인 2026-11-03, T1-조직/T3-시대)
  - url: https://github.com/expectbugs/G2CC/blob/master/docs/G2_BLE_PROTOCOL.md
    note: 커뮤니티 BTSnoop 바이트 디코딩(캡처 2026-06-07/09, 안정 세션) — MTU 247·ATT 244B·1M PHY·interval 15→30→90ms·청킹 ~232B·앱 청크 ≤4096B·ack 중앙값·ack-게이트 페이싱 (본문 확인 2026-11-03, T3)
  - url: https://github.com/Thepizzapie/OpenEvenSdk/blob/main/PROTOCOL.md
    note: 커뮤니티 리버스엔지니어링 — G2 = 렌즈당 독립 BLE 주변기기 2개, EvenHub 트래픽은 우측 암 전용, supervision ~2000ms·heartbeat ~1.5s, 이미지 펌웨어 상한 ~20KB·≤3800B 프래그먼트·윈도우 4 ack (검색결과 본문 발췌 확인 2026-11-03, T3)
  - url: https://deepwiki.com/even-realities/evenhub-templates/5-template:-image-rendering
    note: DeepWiki 템플릿 해설 — "BLE bandwidth is limited, frames typically take 0.5–2.0 seconds to transfer", 직렬 프라미스 체인, 이미지 제약 요약 (검색결과 본문 발췌 확인 2026-11-03, T3)
  - url: https://support.evenrealities.com/hc/en-us/articles/13499229138959-Specs
    note: 공식 지원 사양표 — 640*350·60Hz·BLE 5.4 표 (직접 페치 403 — 재시도 금지 준수, 검색결과 표 전문 확인 2026-11-03, T1-출처/요약기준)
  - url: https://github.com/Tohoso/tmux-on-g2/blob/main/docs/SDK-NOTES.md
    note: 커뮤니티 SDK 노트 — 컨테이너 한도 미러, 이미지 "width 20–200·height 20–100" (공식 288×144와 수치 상이 — 구버전 추정, 검색결과 본문 발췌 확인 2026-11-03, T3)
  - url: https://github.com/huomingyao/Even-Realities/blob/main/everything-evenhub/skills/sdk-reference/SKILL.md
    note: 커뮤니티 sdk-reference — "Calls must be serial — await each before the next" (검색결과 본문 발췌 확인 2026-11-03, T3)
---

# Even Realities G2 BLE 전송·렌더 갱신 한계

결론부터: G2 렌더 갱신은 **BLE 처리량이 아니라 ack-게이트 직렬 전송 모델에 의해 제한**된다. 공식 수치는 풀스크린 이미지 갱신 **~800ms**(파이프라인 개선 후 측정)와 `updateImageRawData` **100ms 페이싱 플로어**뿐 — 공식 fps 타겟은 존재하지 않는다. Even 자체 블로그도 "장점은 피크 처리량이 아니라 예측 가능한 동작"이라고 못 박는다 [7]. 애니메이션은 ~800ms/프레임 예산으로 설계하고, 빈번한 갱신은 `textContainerUpgrade`(wire 실측 ack 중앙 ~62ms)가 빠른 경로다 [2][3][9].

## 1. BLE 링크 — 버전·협상 파라미터·토폴로지

- **버전 표기 충돌**: 개발 문서 Overview는 "Bluetooth LE **5.2**" [1], 소비자 사양·제품 페이지·지원 사양표는 "**BLE 5.4**" [6][12]. 공식 엔지니어링 블로그가 정리: **G2는 G1 대비 Bluetooth 5.2→5.4로 이행**, PAwR(Periodic Advertising with Responses)로 채널 과포화 없이 G2+R1 연결 유지 — "장점은 피크 처리량이 아니라 간섭 환경에서의 예측 가능한 동작", packet collisions −50%·energy −25%·recovery −35% [7].
- **협상 파라미터(커뮤니티 BTSnoop 캡처, 2026-06)** [9]:
  - MTU: 폰 요청 247 / 안경 응답 517 → **유효 247, ATT 페이로드 244B**
  - **PHY 1M 고정** — 2M PHY 업데이트 이벤트 없음(안경이 BLE 5.0 2M 미지원)
  - Data length: maxTxOctets 247, maxTxTime 17040µs
  - Conn interval: 접속 ~15ms → 30ms 안정화 → **절전 램프 90ms·slave latency 4**(펌웨어가 접속 ~2초 후 저전력 상태 요청, 트래픽 발생 시 30ms로 복귀)
  - Supervision timeout: 5000→6000ms
- **토폴로지**: G2 = **렌즈당 독립 BLE 주변기기 2개**, 둘 다 연결 필요. EvenHub 트래픽(컨테이너·이미지·mic)은 **우측 암 전용** — 좌측으로 보내면 펌웨어 plugin task wedging; 텍스트/텔레프롬프터 모드만 양안 필요 [10]. 캡처상 우측 링크가 표시 트래픽 전량(101:0) 처리 [9].
- **keepalive**: 공식앱 `e0-20 f1=12` 킵얼라이브 **5.000s 주기**(±5ms); 커뮤니티 관측 supervision ~2000ms·heartbeat ~1.5s 권고 [9][10] — 둘은 서로 다른 링크 레벨 기술이므로 상한이 아니라 각각의 관측값으로 기록.

## 2. 와이어 청킹·페이싱(실측, 커뮤니티 캡처) [9][10]

- AA 프레임 페이로드 **~232B/패킷**(4096B 청크 = 18패킷); 비최종 패킷 CRC 없음, 최종 패킷에 전체 페이로드 CRC-16/CCITT 1회.
- 이미지 앱 레벨 청크 **≤4096B**(공식앱) / OpenEvenSdk는 **≤3800B 프래그먼트·윈도우 4 in-flight ack** 관측 — 캡처 시기·경로 차이, 둘 다 실측.
- 간격: 같은 이미지 청크 간 **~190–300ms**, 다음 이미지 영역 간 **~205–220ms**, 청크 내 AA 프래그먼트 간 중앙 **~14ms**.
- **호스트는 시간이 아니라 ack로 페이싱**: 100회 쓰기 중 ack 전 신규 전송 0회 — msgId ack 대기 → 다음 op.
- ack 지연 중앙값: image-push **176ms**, text-update **62ms**, rebuild **86ms**, keepalive 54ms.
- **원자 버스트 금지**: ~360패킷 풀프레임 단발은 링크 드롭(`reason=3`) — 청크 페이싱 + keepalive 인터리브 필수 [9].
- 펌웨어 이미지 상한 **~20KB/이미지** → 풀프레임은 288×144 타일 2×2 그리드로 분할 [10].

## 3. 이미지/캔버스 갱신 한도 (공식) [2][3][4][5]

- 이미지 컨테이너 **≤288×144 px·4-bit 그레이스케일**, 페이지당 **최대 4개**; 입력 캡처 불가(이미지 위에 텍스트 컨테이너 오버레이 필요).
- `createStartUpPageContainer` 중 이미지 데이터 전송 불가 → 플레이스홀더 생성 후 `updateImageRawData`로 푸시.
- **동시 전송 금지** — 직렬 await 필수("no concurrent image sends") [2][5][14].
- 전송 압축: SDK **0.0.12+(2026-07-10)**부터 `updateImageRawData` 페이로드 **LZ4 자동 압축**; LZ4 선택 이유 = "가장 낮은 압축해제 메모리 + 즉각적 인코드/디코드 → 안경 RTOS 메모리 예산" [3][4]. 주의: 2026-06 캡처(0.0.12 이전)에서는 BMP4 무압축 전송이 관측됨 — 캡처 시대와 현 SDK를 혼동 금지 [9].
- 페이싱: SDK **0.0.14+(2026-08-20)**부터 호출당 **100ms 홀드** — 윈도우 내 도착 호출은 다음 호출 시 flush, 드롭 없음. "100ms를 플로어로" [2][4].
- **풀스크린 이미지 갱신 ≈ 800ms**(공식 측정, 이미지 파이프라인 리워크 후) — FAQ/Display/FAQ-refresh 모두 동일 수치 [2][3].
- 과거 수치와의 관계: Even 공식 이슈 답변(2025-04)은 576×286 이미지 **~1.6초**(패킷 전송+pause+CRC) — 파이프라인 리워크·LZ4 이전 수치로 현재 800ms와 시대가 다르다 [8]. DeepWiki 템플릿 해설의 "프레임당 0.5–2.0초"도 같은 구형~현형 혼재 추정치 [11].

## 4. "권장 프레임레이트" — 공식 수치 없음, 실효 상한만 존재

- 공식 문서 어디에도 fps 권장치는 없다. 대신 공식이 주는 예산 3개: **~800ms 풀스크린 갱신**(≈1.25fps 상한), **100ms 페이싱 플로어**(SDK 수용 기준 ≤10 sends/s), **ack-게이트 직렬 모델**(실효는 ack 지연 ~176ms/청크에 의해 더 낮음) [2][3][4][9].
- 디스플레이 패널의 **60Hz**(소비자 사양)는 하드웨어 리프레시이며 콘텐츠 갱신률과 무관 — 혼동 금지 [6][12].
- 애니메이션 공식 지침: "네이티브 비디오/GIF 없음 — `textContainerUpgrade`/`updateImageRawData` 시퀀스로 흉내, **~800ms 예산으로 설계**" [3].
- 실무 해석(본 문서 추정): 풀프레임 이미지 애니메이션 ≈1fps 이하, 부분 타일/텍스트 갱신이 유일한 "빠른" 경로. 텍스트 업데이트 ack ~62ms 중앙값이므로 상태표·자막류는 텍스트가 정답 [9].
- 커뮤니티 플로우 제어 힌트: 첫 CREATE 직후 첫 이미지 버스트를 펌웨어가 무음 드롭 → sacrificial warmup 전송 필요(직접 BLE 경로 한정 관측) [10].

## 5. 컨테이너 한도 (공식 요약 — 상세는 `docs/kb/g2-display-specs.md`) [2][5]

- 페이지당 **최대 12 컨테이너 = 이미지 ≤4 + 기타 ≤8**; `isEventCapture: 1` **정확히 1개**.
- 문자 상한: `createStartUpPageContainer` 1000자, `textContainerUpgrade` 2000자, `rebuildPageContainer` 1000자.
- 리스트: 항목 ≤20개·항목당 ≤64자, 부분 갱신 없음(변경=리빌드).
- `zOrderIndex`(0.0.12+): 페이지 내 유일·all-or-nothing.
- 커뮤니티 노트 상이치: tmux-on-g2는 이미지 w20–200·h20–100 기재 — 공식 288×144보다 보수적, 구버전 추정으로 **공식 수치 우선** [13].

## 6. demo-1 연결

- `assets/g2-display/`·`.agents/skills/demo1-g2-*` 렌더 경로는 **스트리밍이 아니라 힌트/자막 텍스트 갱신 중심**으로 설계되어야 함 — 풀프레임 이미지 루프는 ~800ms/프레임 BLE 예산을 초과 사용해 사실상 슬라이드쇼(~1fps)가 상한.
- QR 사이드로드 dev 루프(HMR ~1초)와 무관하게, **디바이스 도달 후 렌더 갱신은 이 문서의 상한**을 따른다.
- 실기 측정 NOT_RUN: 현재 펌웨어(v2.4.x)·SDK 0.0.16 조합의 풀스크린 갱신 실측, LZ4 압축률별 전송 시간, 90ms 절전 구간에서의 ack 지연 증가분.

## 7. 검증 상태

- 본문 확인(T1): hub 개발 문서 3페이지(display·faq·changelog, 페치)+overview(페치) — 2026-11-03.
- 검색결과 본문 발췌 확인: evenrealities.com 제품 페이지·엔지니어링 블로그, page-lifecycle, 지원 사양표(직접 페치 403 — 재시도 금지), EvenDemoApp 이슈 #36.
- 본문 확인(T3): G2CC G2_BLE_PROTOCOL.md(페치 — 바이트/타임스탬프 인용 수준), OpenEvenSdk PROTOCOL.md·DeepWiki·tmux-on-g2·everything-evenhub 미러(검색 발췌).
- **NOT_RUN**: 실기 G2 하드웨어 전송 시간 측정 전반(현 펌웨어), LZ4 유무에 따른 wire 바이트 diff, 시뮬레이터에서의 페이싱 재현(시뮬레이터는 LZ4 해제 안 함 — changelog 명시).
- **모순 있음**: BLE 5.2(개발 문서) vs 5.4(소비자/블로그 — 5.4가 최신 설명); 이미지 상한 288×144(공식) vs 20–200×20–100(일부 커뮤니티 노트); 앱 청크 ≤4096B(G2CC) vs ≤3800B(OpenEvenSdk).

웹: W1_AUTH/W3_TECH · 검색 4회 · 본문확인 6(T1 4) · 출처 14(T1 8) · 모순 있음(BLE 버전·이미지 상한·청크 크기)
