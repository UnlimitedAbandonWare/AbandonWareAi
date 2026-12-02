---
title: Even Realities G2 첫 화면 그리기 — 컨테이너 캔버스(텍스트 vs 이미지), 시작 비용, 함정, 첫 화면 계산 옵션(사전 비트맵·아틀라스 캐시·부분 갱신)
verified_at: 2026-11-03
review_by: 2027-02-01
importance: high
triggers: [g2 first screen, G2 첫 화면, first-screen, 첫 페인트, createStartUpPageContainer, startup page, canvas vs text, image container vs text container, G2 시작 비용, startup cost, precompute bitmap, cache atlas, glyph atlas, partial update, G2 pitfall, Even Hub 첫 화면, 288x144 tile, 이미지 타일, BLE 전송 비용]
sources:
  - url: https://hub.evenrealities.com/docs/build/display
    note: 공식 개발 문서 Display & UI System — "The glasses don't render arbitrary HTML", 캔버스 576×288/eye 4-bit, 컨테이너 한도, text/image 컨테이너 속성 (Last updated 2026-10-09, 본문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/get-started/quickstart/first-app
    note: 공식 개발 문서 Your First App — 첫 화면 = 단일 풀스크린 TextContainer + createStartUpPageContainer 예제, waitForEvenAppBridge 선행 (검색결과 전문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/build/page-lifecycle
    note: 공식 개발 문서 Page Lifecycle — create 한 번/rebuild/upgrade/updateImageRawData 역할 분리, 리빌드 플리커, 결과 코드 (검색결과 전문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/reference/faq
    note: 공식 개발 문서 FAQ — 풀스크린 이미지 갱신 ~800ms, 100ms 페이싱 플로어, LZ4 자동 압축(0.0.12+), 임의 픽셀 불가 (Last updated 2026-10-09, 검색결과 전문 확인 2026-11-03, T1)
  - url: https://cdn.jsdelivr.net/npm/@evenrealities/even_hub_sdk@0.0.13/README.md
    note: 공식 SDK README(jsdelivr 미러) — startup page 예제, containerTotalNum 1–12/text ≤8/image update는 create 후, LZ4 내부 압축 (검색결과 전문 확인 2026-11-03, T1)
  - url: https://github.com/nickustinov/even-g2-notes/blob/main/docs/architecture.md
    note: 커뮤니티 리버스 아키텍처 — iPhone WebView↔BLE 프록시 구조, 안경은 코드 실행 없는 표시/입력 주변기기, dual micro-LED는 FPC 물리 동기화 (검색결과 전문 확인 2026-11-03, T3)
  - url: https://g2-texting.web.app/guide
    note: 커뮤니티 실전 가이드 — BLE 10–30KB/s, 페이지 렌더=네트워크 왕복 수백ms, 렌더 후 ~600ms 유령 탭, protobuf 0값 드롭, 이미지 잦은 갱신 시 링크 프리즈 (검색결과 전문 확인 2026-11-03, T3)
  - url: https://raw.githubusercontent.com/NeverSight/skills_feed/refs/heads/main/data/skills-md/even-realities/everything-evenhub/glasses-ui/SKILL.md
    note: 커뮤니티 스킬 미러(everything-evenhub glasses-ui) — 이미지 프레임 ~0.5–2s/BLE, 전 bridge call 직렬화, 호출당 타임아웃(~30s 행), 이미지 컨테이너 isEventCapture 불가 (본문 확인 2026-11-03, T3)
  - url: https://zenn.dev/bigdra/articles/eveng2-sdk-features
    note: 커뮤니티 실측(일본어) — 3단계 갱신 모델(create/rebuild/partial), 이미지 데이터는 startup에 실을 수 없음, 직렬 전송 (게시일 미확인, 검색결과 기준 2026-11-03, T3)
  - url: https://deepwiki.com/even-realities/evenhub-templates/5-template:-image-rendering
    note: 공식 템플릿 분석(DeepWiki) — 프레임 전송 0.5–2.0s, 직렬화 promise chain, imageToGray4 파이프라인 (검색결과 기준 2026-11-03, T3)
  - url: https://github.com/even-realities/EvenDemoApp/issues/36
    note: 공식 org 이슈 — G1시대 BMP 전송: Even 자체측정 576×286 ≈1.6s(패킷 간 일시정지+CRC), 사용자 측 576×136 ≈3s — 세대·프로토콜 다름, STALE 참고치 (2025-04 코멘트, 검색결과 기준 2026-11-03, T2)
  - url: https://zenn.dev/gpsnmeajp/scraps/beb45043a2d731
    note: 커뮤니티 스크랩 — "첫 스타트업 화면은 텍스트 우선·최소로", 이른 이미지 컨테이너 생성이 시작 리스크, 백그라운드 WebView 타이머 스로틀링 (검색결과 기준 2026-11-03, T3)
  - url: file:///candidate-artifacts/g2-app-261103g2h/src/main.ts
    note: 이 체크아웃 스테이지 후보 — 텍스트 컨테이너 + 4×288×144 이미지 타일 첫 화면, 120ms 슬립 직렬 전송 (실측 2026-11-03)
  - url: file:///candidate-artifacts/g2-app-261103g2h/src/answer-hangul-bitmap.js
    note: 이 체크아웃 스테이지 후보 — 임베딩 4bpp 한글 아틀라스→프레임 합성, SEND_OVERHEAD_MS=104·PER_BYTE_MS=0.0035 추정 상수 (실측 2026-11-03)
  - url: file:///docs/kb/g2-display-specs.md
    note: 형제 KB — 디스플레이 사양·컨테이너/폰트/CJK 한계 SSOT (본문 확인 2026-11-03)
---

# Even Realities G2 첫 화면 그리기 — 캔버스/컨테이너, 시작 비용, 함정, 계산 옵션

결론부터: **G2 첫 화면은 HTML이 아니라 SDK 컨테이너 합성**이다. 가장 빠른 첫 페인트는 **텍스트 컨테이너 단독**(페이지 생성 페이로드에 텍스트가 같이 실림, BLE 왕복 1회)이고, 비트맵 첫 화면은 **플레이스홀더 생성 → 순차 이미지 전송** 2단 구조라 공식 기준 풀스크린 약 800ms, 커뮤니티 실측 프레임당 0.5–2s가 더 든다 [1][4][8][10]. "계산"은 폰 WebView에서 하고 안경은 표시만 한다 — 첫 화면 계산 옵션은 ①텍스트 우선+이미지 후속 ②사전 계산 비트맵 ③글리프 아틀라스 캐시 ④부분 갱신 조합이다 [6][13][14].

## 1. 첫 화면은 어떻게 그려지나 — HTML 아님, 컨테이너 캔버스

- 안경은 **코드가 돌지 않는 표시/입력 주변기기**. 앱 로직은 폰의 Even 앱 WebView(Flutter `flutter_inappwebview` 안의 웹앱)에서 돌고, `EvenAppBridge`가 폰 앱을 거쳐 BLE로 컨테이너 명령을 보낸다. 두 눈의 micro-LED는 물리 FPC로 동기화 — 앱은 **눈당 576×288 캔버스 1장**만 그린다 [6].
- 공식 문서 원문: "The glasses don't render arbitrary HTML. They composite a fixed canvas from a small set of SDK container objects" — DOM/CSS/flexbox 없음, 절대 좌표 컨테이너만 [1].
- 첫 화면 절차: `await waitForEvenAppBridge()` → `createStartUpPageContainer(...)` **딱 1회** → 이후 `rebuildPageContainer`/`textContainerUpgrade`/`updateImageRawData`로 갱신 [2][3].
- 페이지 한도(공식): 이미지 ≤4 + 기타 ≤8 = 총 ≤12; `isEventCapture: 1` 정확히 1개; `containerID`/`containerName`(≤16자) 페이지 내 유일; 좌표 0–576/0–288. 위반은 SDK가 로컬에서 검증해 기기까지 가지 않는다(결과 코드 1=invalid, 2=oversize, 3=out of memory) [1][3][5].
- 공식 "Your First App"의 첫 화면 = **576×288 텍스트 컨테이너 1개** — 제일 단순하고 제일 빠른 형태 [2].

## 2. 텍스트 vs 이미지 컨테이너 — 첫 화면 두 경로

| 항목 | 텍스트 컨테이너 | 이미지 컨테이너(비트맵 경로) |
|---|---|---|
| startup 시 데이터 | `content`가 페이지 생성 페이로드에 **동봉** → 생성=표시 | **페이로드에 픽셀 전송 불가** — 빈 플레이스홀더만 생성, `updateImageRawData`로 나중 전송 [1][5][9] |
| 크기 | 0–576×0–288 자유 | 컨테이너당 **20–288 × 20–144** → 풀스크린엔 2×2=4장 타일 필요 [1][8] |
| 입력 | `isEventCapture` 가능 | **불가** — 입력 받으려면 텍스트 컨테이너를 캡처층으로 얹어야 함 [8] |
| 문자 한도 | create/rebuild 1,000자 · upgrade 2,000자 · 풀스크린 ≈400–500자 | — |
| 갱신 | `textContainerUpgrade` 무플리커 | `updateImageRawData`, 순차 전송만(동시 전송 금지) |
| 첫 페인트 | BLE 왕복 ~1회(수백 ms 추정) | 페이지 생성 + N장 이미지 전송(아래 §3) |

## 3. 시작 비용 (startup cost)

- **텍스트 첫 화면**: 생성 호출 1회에 텍스트 동봉 → 사실상 BLE 왕복 1회분. 커뮤니티는 "페이지 렌더 = 네트워크 왕복, rebuild도 수백 ms"로 기술 [7].
- **비트맵 첫 화면**(공식·커뮤니티 수치 나열):
  - 공식 FAQ: 풀스크린 이미지 갱신 **≈800ms**(이미지 파이프라인 개편 후 실측) [4].
  - 커뮤니티: 프레임당 **0.5–2.0s**(공식 템플릿 분석), BLE 링크 **10–30KB/s** [7][10].
  - 호출당 고정 오버헤드 **~104ms** + SDK 0.0.14+ **호출당 ≥100ms 페이싱 플로어** → 4장 타일은 전송량과 무관하게 **≈716ms 바닥**(104×4 + 100×3, repo 추정 상수) [4][14].
  - 전송량: 576×288 = 165,888px → gray8 165,888B → 4bpp **82,944B(≈81KiB)**. 타일 288×144 = 41,472px → 4bpp **20,736B**. LZ4는 0.0.12+부터 자동 — 밀도 낮은 화면(텍스트/QR 위주)일수록 유효 대역이 커져 800ms에 근접, 꽉 찬 그래디언트는 커뮤니티 수치(수 초)에 가까워질 수 있음 — **모순 아닌 입력 의존 추정, 실기 실측 NOT_RUN** [4][5][11].
  - WebView 측 준비: QR 스캔→렌더 ~1초(dev 루프), `waitForEvenAppBridge`는 시뮬레이터 즉시·실기는 브리지 초기화 대기 [2][13].
- **갱신 비용 위계**: `textContainerUpgrade`(가장 가볍고 무플리커) < `updateImageRawData`(타일당 수백ms~초) < `rebuildPageContainer`(전체 리드로 + 하드웨어 플리커) [3][9].

## 4. 알려진 함정 (첫 화면 관점)

1. **이미지는 startup에 못 싣는다** — 첫 페인트는 본질적으로 2단: 페이지 생성(이미지 빈 박스) → 타일 순차 전송. "첫 화면에 그림이 곧바로"를 원하면 텍스트를 먼저 띄우고 이미지를 뒤에 채운다 [1][8][9].
2. **타일 크기 불일치** — 이미지가 컨테이너보다 작으면 하드웨어가 타일링하고, 차원 mismatch는 `imageSizeInvalid`. 288×144 타일 ×4(2×2)로 576×288을 정확히 덮는 배치가 표준 [8][14].
3. **동시 전송 금지·직렬화는 이미지만이 아니다** — 모든 bridge call을 `await` 직렬화(렌더+스토리지 동시 호출은 연결 크래시 보고), 호출당 `Promise.race` 타임아웃 권장(불안정 홉이 ~30s 행) [8].
4. **`isEventCapture`는 이미지 컨테이너에 없다** — 비트맵 화면에서 입력 받으려면 투명 텍스트 컨테이너를 캡처층으로 올려야 함(정확히 1개 규칙 주의) [8].
5. **렌더 직후 유령 탭**(커뮤니티 실측) — 페이지 그린 뒤 호스트가 내는 "selection settled" 이벤트가 실제 탭과 바이트 동일 → **렌더 후 ~600ms는 탭 무시** 권장 [7].
6. **protobuf 0값 드롭** — `eventType: 0`(CLICK_EVENT)은 와이어에서 생략돼 `undefined`로 옴 → `?? CLICK_EVENT`로 읽을 것(repo 후보가 이미 이 패턴 사용) [7][13].
7. **zOrderIndex는 all-or-nothing** — 페이지에서 하나라도 쓰면 전 컨테이너에 필요, 값은 페이지 내 유일 [1].
8. **텍스트 컨테이너 upgrade는 ID+name 정확 일치** — 불일치는 무음 실패. 마지막 행 뒤 `\n`은 빈 줄+스크롤바를 만듦(제거) [8][15].
9. **백그라운드 WebView 사망/스로틀** — 폰 잠금·앱 전환·Android kill로 dev WebSocket/HMR이 죽고 복귀 시 blank → 첫 화면을 무거운 비동기 체인에 의존시키지 말 것(타이머 스로틀링 포함) [7][12][13].
10. **이른 이미지 작업 = 시작 리스크** — 커뮤니티 조언: "첫 스타트업 화면은 텍스트 우선·최소로", 이미지 컨테이너 생성·업로드·무거운 런타임 핸드오프를 시작 크리티컬 패스에서 빼라 [12].
11. **Windows BLE 직접 실험 주의** — Hub 경로(폰 프록시)와 무관하게 Windows BLE는 불안정·느리다는 기록; Hub 앱 개발은 폰 경유가 정상 경로 [12].

## 5. 첫 화면 계산 옵션 (first-screen calc)

모든 옵션의 계산 주체는 폰 WebView(또는 서버/빌드타임) — 안경 측 연산은 없다. 차이는 "무엇을 언제 계산해 어느 컨테이너로 보내느냐"다.

| 옵션 | 내용 | 첫 페인트 비용 | 적합한 화면 |
|---|---|---|---|
| **A. 텍스트 우선(partial)** | 첫 화면 = 텍스트 컨테이너만(≤1,000자), 이미지 타일은 생성 후 후속 전송; 이후 `textContainerUpgrade`로 부분 갱신 | ~BLE 왕복 1회(수백ms) + 이미지는 점진 | 상태/카운터/안내 — 공식 first-app 권장형 [2][7][12] |
| **B. 사전 계산 비트맵(precompute)** | 576×288 화면을 gray8/4bpp로 래스터(런타임 canvas 또는 빌드타임 에셋) → 4타일 분할 → 순차 `updateImageRawData` | 페이지 생성 + ≳716ms 바닥 + 전송(공식 ~800ms~수 초) | QR·차트·아이콘·펌웨어 폰트 밖 글리프(한글 등) [13][14] |
| **C. 아틀라스 캐시(cache atlas)** | 글리프/요소를 미리 래스터한 아틀라스를 번들 임베드 → 런타임엔 blit 합성만 → 타일 전송. 래스터 비용 ↓, 전송 비용은 B와 동일 | 계산 수 ms(추정) + B와 동일한 전송 | 한글 등 대량 커스텀 글리프·반복 페이지 [14] |
| **D. 부분 갱신(partial)** | 첫 화면 이후 변경분만: 텍스트는 `textContainerUpgrade`(≤2,000자, 무플리커, contentOffset/Length 부분 치환), 이미지는 바뀐 타일만 재전송 | 텍스트 upgrade < 타일 1장 < 리빌드 | 카운터·페이지네이션·상태 바 [3][8] |

- **권장 조합(repo 후보와 일치)**: 첫 화면 = A(텍스트 status + 이벤트 캡처) + B(QR 카드 4타일 후속 전송). 한글 답변처럼 펌웨어 폰트가 못 그리는 문자는 C(아틀라스→비트맵), ASCII 위주는 A로 유지하고 D로 이어간다 [13][14].
- **역산 규칙(repo 추정 상수)**: 전송시간 ≈ 104ms/send + 0.0035ms/byte(raw) + send 사이 ≥100ms 페이싱 — "몇 장 보낼까"를 바이트 수로 먼저 계산 [14].
- **타일 최적화**: 고정 오버헤드가 지배적이라 **큰 타일 1장 > 작은 타일 여러 장**; 화면 하단만 바뀌면 상단 2타일 재전송을 건너는 부분 전송이 유효(델타 인코딩은 없지만 타일 단위 생략은 가능) [8][15].

## 6. demo-1 repo 연결

- 스테이지 후보 구현: `candidate-artifacts/g2-app-261103g2h/src/main.ts` — §5 권장 조합 그대로(텍스트 컨테이너 + `splitQuadrants` 4타일, 120ms 슬립 직렬 전송); `answer-hangul-bitmap.js`/`answer-hangul-atlas.js` = 옵션 C, `g2-auth-qr.js` = 옵션 B(런타임 QR 래스터).
- 사양·컨테이너/폰트 한계 SSOT: `docs/kb/g2-display-specs.md`(형제 KB, 상한값·글리프 표·textColor).
- 실기 적용은 dot lane — 본 문서는 KB 참고 자료이며 소스 변경 없음.

## 7. 검증 상태

- 본문 확인(T1): docs/build/display(페치). 검색결과 전문 확인(T1): first-app, page-lifecycle, faq, SDK README(jsdelivr 0.0.13).
- 본문 확인(T3): everything-evenhub glasses-ui 미러. 검색결과 기준(T2/T3): EvenDemoApp #36(T2·G1세대 STALE), nickustinov architecture, g2-texting guide, zenn 2편, DeepWiki 템플릿.
- 로컬 실측: candidate-artifacts/g2-app-261103g2h 파일 3점 정독.
- **NOT_RUN**: 실기 첫 페인트 계측(텍스트/비트맵 각각), LZ4 후 실효 대역, 유령 탭 600ms 창 실기 확인, `createStartUpPageContainer` 자체 왕복 시간.
- **모순/주의**: 공식 ~800ms vs 커뮤니티 0.5–2s·10–30KB/s — LZ4가 밀도 낮은 화면에서만 800ms를 가능케 한다는 입력 의존 해석(추정). G1 이슈의 1.6s는 구세대 BMP 프로토콜이라 Hub SDK 수치로 쓰지 않음. zenn의 이미지 크기 범위(20–200×20–100)는 공식(20–288×20–144)과 불일치 — 공식 우선.

웹: W3_TECH · 검색 4회+본문페치 2회 · 본문확인 2(T1 1) · 출처 15(T1 5) · 모순 있음(공식 800ms vs 커뮤니티 초단위, 타일 범위 표기)
