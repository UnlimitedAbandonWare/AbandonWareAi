---
title: Even Realities G2 한글 렌더 경로 결정 — bitmap Hangul(atlas) vs romanize(text) 스크린당 BLE 비용, dirty-rect+10FPS 하 라우팅 표
verified_at: 2026-11-03
review_by: 2027-02-01
importance: high
triggers: [g2 hangul, G2 한글, 한글 렌더, hangul render, bitmap hangul, romanize, 로마자화, hangulPolicy, g2-hangul-atlas, BLE 비용, per-screen cost, 한글 비트맵, image container 한글, 텍스트 컨테이너 한글, G2 한국어, glyph probe, dirty-rect 한글]
sources:
  - url: https://hub.evenrealities.com/docs/build/display
    note: 공식 Display & UI — 이미지 ≤288×144·≤4/page·순차 전송·100ms 페이싱 (본문 확인 2026-11-03, T1 — g2-ble-throughput-render KB 인용분)
  - url: https://hub.evenrealities.com/docs/reference/faq
    note: 공식 FAQ — "~800ms per full-screen refresh"·이모지 불가 (T1, 동 KB 인용분)
  - url: https://support.evenrealities.com/hc/en-us/articles/13755354799247-Language-Support
    note: 공식 지원 — "Text display on Even G2"에 Korean 포함 (검색결과 본문 확인 2026-11-03, T1 — 실기 검증은 별개)
  - url: https://github.com/expectbugs/G2CC/blob/master/docs/G2_BLE_PROTOCOL.md
    note: 커뮤니티 BTSnoop — text-ack 중앙 62ms·image-ack 176ms·~232B/AA패킷·청크 간 ~250ms (2026-06 캡처, pre-LZ4, T3)
  - url: repo://docs/kb/g2-ble-throughput-render-2026-11-03.md
    note: 사내 KB — BLE 링크 파라미터·갱신 상한·컨테이너 한도 (2026-11-03 검증)
  - url: repo://docs/kb/g2-display-specs.md
    note: 사내 KB — 576×288 4bpp·단일 LVGL 폰트·무음 드롭·한글 범위 미확인 (2026-11-03 검증)
  - url: repo://data/agent-handoff/devin-g2g-hangulbmp-261103g2g/REPORT.md
    note: 사내 레인 — atlas 2517자 16x16 4bpp·래스터라이저·전송 모델 104ms/tile+0.0035ms/B (사내 산출)
  - url: repo://data/agent-handoff/devin-g2e-hangulfont-261103g2e/REPORT.md
    note: 사내 레인 — hangulPolicy=romanize 기본값 결정·하드웨어 glyph probe = keep 전환 게이트 (사내 산출)
  - url: repo://data/agent-handoff/devin-g2p-bench-261103g2p/REPORT.md
    note: 사내 레인 — 더티렉트/10FPS/latest-wins 래더 시뮬, bitmap fifo 치명적 (사내 산출)
  - url: repo://data/agent-handoff/devin-g2r-hangul-261103g2r/g2-hangul-ble-cost.cjs
    note: 본 문서의 벤치 — node 오프라인 비용 모델, 11/11 assertions GREEN (2026-11-03)
---

# Even Realities G2 한글 렌더 경로 — 스크린당 BLE 비용 결정

결론부터: **라이브 텍스트 표면은 전부 SDK 텍스트 경로(romanize → 실기 glyph probe PASS 시 keep/native Hangul)를 쓰고, bitmap Hangul은 정적 카드(최종 답·인증 QR) 전용 일회성 경로**로 남긴다. 이유는 구조적이다 — 이미지 호출 고정비(~104ms/타일)와 576폭 라인이 항상 x=288 타일 경계를 건너기 때문에, 더티렉트를 완벽히 적용해도 **bitmap 최소 재전송 단위 = 2타일 ≈ 498ms**로 텍스트 갱신(~100ms)의 5배다. 스트리밍에서 bitmap은 같은 화면에 ~300-700× 바이트를 태우고도 2-5.5s 수렴 지연이 난다(벤치 실측, SIMULATED).

## 1. 비용 모델 (오프라인 벤치, SIMULATED)

- 벤치: `data/agent-handoff/devin-g2r-hangul-261103g2r/g2-hangul-ble-cost.cjs` → `bench-out.txt` (node v24.13, 결정적 시드, 11/11 GREEN). **실기 측정 아님 — 파라메트릭 모델.**
- 텍스트 경로 비용 = cmd 24B + 라인당 (8B + UTF-8) → AA프레임 232B·7.5ms/write·40B/ms + text-ack 62ms, SDK 100ms 페이싱 플로어 하한 [4][5].
- bitmap 경로 비용 A(주) = 타일당 104ms + raw gray8(w×h)×0.0035ms — 공식 "~800ms 풀스크린"과 정합(4타일 997ms) [1][2][7]. 비용 B(보수) = pre-LZ4 캡처 청크 페이싱 250ms/4KB + image-ack 176ms — 구형 파이프라인 상한 [4].
- 더티렉트: 변경 라인이 걸치는 고정 타일만 재전송(g2p quad-dirty 모델과 동일) [9]. 라인은 576폭 전체를 쓰므로 상단/하단 어떤 라인 변경이든 해당 행의 **좌우 2타일 동시 재전송**.
- 아틀라스(2517자, ~448KB JS/322KB bin)는 호스트 측 에셋 — **스크린당 BLE 비용 0**. BLE 위를 가는 것은 렌더된 타일뿐 [7].

## 2. 스크린당 BLE 비용 표 (모델 A / 괄호 = 보수 B)

| 스크린 | romanize first | romanize 1-line 갱신 | bitmap first | bitmap 1-line 갱신 | keep(native, 참조) |
|---|---|---|---|---|---|
| 힌트 1라인 (144px 존) | 119B / 100ms | 71B / 100ms | 2타일 81KB / **498ms**(3045) | 2타일 / 498ms | 123B / 100ms |
| 답변 3라인 | 216B / 100ms | 102B / 100ms | 2타일 81KB / 498ms(3045) | 2타일 / 498ms | 219B / 100ms |
| 힌트존 7라인 | 325B / 100ms | 102B / 100ms | 2타일 81KB / 498ms(3045) | 2타일 / 498ms | 323B / 100ms |
| 풀페이지 14라인 | 1164B / 136ms | 102B / 100ms | 4타일 162KB / **997ms**(6091) | 2타일 / 498ms | 1555B / 153ms |
| 상태 티커(라인당) | 115B / 100ms | 67B / 100ms | 2타일 / 498ms | 2타일 / 498ms | 114B / 100ms |

- 스트림 36회 append@45ms (10FPS gate / latest-wins): text = 1.7-2.1KB·수렴 즉시; bitmap = 580KB-1.16MB·수렴 지연 **1.9-5.5s** [10].
- 유효 갱신률 상한: 텍스트 ≈ 6-10 갱신/s(100ms 플로어+62ms ack), bitmap ≈ 1-2 스크린/s(직렬 타일) — 공식 애니메이션 예산 "~800ms/프레임"과 일치 [2][4].

## 3. 라우팅 결정 표

| 표면 | 경로 | 정책 | 근거 |
|---|---|---|---|
| 스트리밍 힌트/자막 | **textContainerUpgrade** | romanize → probe PASS 시 keep | 갱신 비용 5-30× 차이; 10FPS 게이트와 정합 |
| 정적 최종 답 카드 | text(keep PASS 시) 또는 bitmap 일회성 | 사용자 Hangul 우선 시 bitmap ≤1s 예산 | 일회성이면 997ms 감내 가능 |
| 인증/로그인 QR 카드 | **bitmap 타일(QR) + 텍스트 캡션** | QR은 어차피 이미지 | QR은 텍스트 경로 불가 — 하이브리드 페이지 |
| 상태/티커 | text | romanize/keep | 라인당 67-100ms vs 498ms |
| 이모지·특수 글리프 | 텍스트 경로에서 제거(무음 드롭 방지) | romanize 정책이 이미 수행 | 펌웨어 폰트 세트 밖 = 조용한 드롭 [5] |

- **FLIP GATE(기존 결정 유지)**: 실기 한글 glyph probe(`한글` SDK 텍스트 푸시) PASS → `hangulPolicy=keep`, bitmap은 "폰트 세트 밖 글리프" 전용 fallback. FAIL → romanize 영구 + bitmap은 정적 카드만.
- keep(native Hangul)가 열리면 텍스트 경로 비용은 romanize와 동급(1555B vs 1164B/페이지)이면서 실제 한글을 표시 — bitmap은 사실상 불필요해진다 [8].

## 4. demo-1 연결

- 라우트 상수+함수는 `data/agent-handoff/devin-g2r-hangul-261103g2r/proposal.patch`에 `g2-hangul-route.js`(NEW, staged-only)로 제안 — recutv2+hangulbmp 이후 적용.
- bitmap 경로는 `updateImageRawData` 직렬 큐 + latest-wins 단일 비행만 허용 — 스트리밍 루프에 bitmap 분기 금지.
- 실기 glyph probe 결과는 `demo1-g2-display-*` 스킬/본 문서 §5 NOT_RUN 갱신 대상.

## 5. 검증 상태

- 사실(본 체크아웃 확인): atlas 2517자·16x16·pitch 20·35cols·타일 ≤288x144·≤4 — g2-hangul-bitmap.js 소스; romanize 표 — g2-romanize.js; g2p 시뮬 래더·상수.
- 추정(파라메트릭): 모든 ms 수치 — 공식 ~800ms 앵커에 정합시킨 모델 A + pre-LZ4 캡처 기반 보수 모델 B. 두 모델 모두 결론 불변(text << bitmap).
- **NOT_RUN**: 실기 BLE 전송 시간·한글 glyph probe·WebView 내 atlas 래스터·LZ4 실측 압축률 — 전부 하드웨어 필요.
- 모순 없음; 단 수치는 모델 의존 — 실기 측정으로 갱신 예정.

웹: 사내 KB·레인 산출물 기반 (신규 외부 페치 0 — 상위 출처는 각 KB 문서 인용분) · 오프라인 벤치 1회 GREEN 11/11 · 출처 10(T1 3)
