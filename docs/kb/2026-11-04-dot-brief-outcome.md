---
title: DOT 지시서 품질-결과 상관 계량 (scripts/dotperf/brief_outcome_corr.py)
verified_at: 2026-11-04
review_by: 2027-02-02
triggers: dotperf, briefq, 지시서 품질, PASTE_CODEX, PASTE_DEVIN, 상관, done rate, 작업 쪼개기, ANTI-STOP, 수정허용
---

# DOT 지시서 품질 ↔ 결과 상관 (2026-11-04)

DOT가 쓰는 지시서(PASTE_*.txt)의 **길이·수정허용 파일 수·ANTI-STOP 유무**와
채널 결과(DONE율·발행→첫 terminal 판정 분)의 상관을 측정하는 도구와 첫 수치.
읽기 전용 — 지시서 본문과 채널 md만 입력으로 쓴다.

## 도구

- SSOT: `scripts/dotperf/brief_outcome_corr.py` (schema `dotperf-briefq-v1`)
- 테스트: `python -B scripts/dotperf/brief_outcome_corr.py --selftest` → PASS (13 checks, 2026-11-04)
- 특징 추출: bytes/chars/lines, `수정 허용` 라인의 경로 토큰 수(allowed_edit_count),
  `ANTI-STOP`·`Acceptance` 존재, 발행 시각 = 파일 mtime(KST).
- 결과 조인: 후보 = 파일명 전체 stem(정밀) → slug + 본문 `data/agent-handoff/<dir>`
  이름(느슨). 정규화(소문자 alnum) 부분일치, **발행 이후** 첫 terminal 판정만 채택
  (CHANNEL_DONE→DONE 환산; 이전 언급은 선행 사이클 잡음).
- 채널 기본값: Downloads 의 `GROK_DOT_CHANNEL*` 전부 — 현재본 + `archive-*` +
  `.bak-*` (회전된 이력 포함). `--channel` 반복 지정 가능, `--pattern` 반복 가능.

## 재현 명령

```
python -B scripts/dotperf/brief_outcome_corr.py --selftest
python -B scripts/dotperf/brief_outcome_corr.py \
  --out data/agent-handoff/devin-dotperf-briefq-0f0d5f06/brief-outcome-codex.json
python -B scripts/dotperf/brief_outcome_corr.py --pattern PASTE_DEVIN_*.txt \
  --out data/agent-handoff/devin-dotperf-briefq-0f0d5f06/brief-outcome-devin.json
```

## 측정값 (BEFORE, verified_at 2026-11-04)

원시 JSON: `data/agent-handoff/devin-dotperf-briefq-0f0d5f06/brief-outcome-{codex,devin}.json`

| 코퍼스 | n | 조인됨 | coverage | DONE율 | 판정지연 중앙 |
|--------|---|--------|----------|--------|---------------|
| PASTE_CODEX_* (dot→Codex) | 17 | 1 | **5.9%** | 0/1 | 0.0분 |
| PASTE_DEVIN_* (dot→Devin dispatch) | 1,594 | 800 | 50.2% | **94.5%** | 11.0분 |

PASTE_DEVIN 코퍼스 버킷 (조인된 800건 기준):

| 버킷 | n(전체/조인) | DONE율 | 지연 중앙 |
|------|--------------|--------|-----------|
| 크기 small<2KB | 241 / 164 | **97.6%** | 9분 |
| 크기 mid 2–6KB | 1,213 / 593 | 94.6% | 11분 |
| 크기 large>6KB | 140 / 43 | **81.4%** | **528분** |
| 수정허용 0 | 470 / 155 | 91.0% | 16분 |
| 수정허용 1–3 | 620 / 295 | **98.3%** | 10분 |
| 수정허용 ≥4 | 504 / 350 | 92.9% | 12분 |
| ANTI-STOP 있음 | 880 / 282 | 95.4% | 20분 |
| ANTI-STOP 없음 | 714 / 518 | 94.0% | 10분 |

상관: Spearman bytes↔DONE = **-0.112**, bytes↔지연분 = **+0.103** (n=800).

## 해석 — 좋은 작업 쪼개기 기준 (제안)

측정이 가리키는 달콤한 지점 (사실: 위 표 / 추정: 효과 크기):

- **지시서 본문 ≤6KB(≈한국어 1,500~2,000자)**: large>6KB는 DONE율 -13~16pp,
  지연 중앙 47배(528분) — 대형 지시서는 분할이 회수율과 속도 둘 다 이긴다.
- **수정허용 파일 1–3개**: 98.3% DONE(최고) vs 0개 91.0% / ≥4개 92.9%.
  범위를 명시하되 3개를 넘기면 분할.
- **ANTI-STOP은 선택적**: DONE율 +1.4pp에 지연 2배 — 위험 작업에만 쓰고
  소형 되돌릴 수 있는 작업에서는 생략이 빠르다 (교란 주의: ANTI-STOP이
  붙는 지시서가 애초 더 무거울 수 있음).
- **조인 명명 규약**: PASTE_CODEX coverage 5.9% — dot 산출이 파일명 slug를
  채널에 그대로 쓰지 않아 측정 불가. 지시서 한 줄 목표에 채널 보고용
  task-id를 명시하면 다음 측정 주기에 Codex 코퍼스도 계량 가능.

## AFTER 예상치 (근거 = 위 측정 분포)

| 지표 | 현재 | 목표 | 근거 |
|------|------|------|------|
| 대형(>6KB) 지시서 비중 | 8.8% (140/1594) | ≤3% | 분할 시 그 구간 DONE율이 mid 수준(94.6%)으로 회귀 기대 |
| 수정허용 0 또는 ≥4 비중 | 61.1% (974/1594) | ≤40% | 1–3개 고정 시 DONE율 +5~7pp (98.3 vs 91~93) |
| 조인 coverage (CODEX) | 5.9% | ≥60% | task-id 명명 규약 한 줄 |
| 매칭 코퍼스 DONE율 | 94.5% | ≥96% | 위 두 개선의 합성 (버킷 가중 재계산) |
| 지연 중앙 | 11분 | ≤10분 | large 꼬리 제거 효과 |

## 한계

- coverage 50.2%: PASTE_DEVIN 중 상당수는 dispatch가 아닌 dot 조언문(`-for-dot`,
  `assist-dot-*` tick)이라 실행 판정이 원래 없음 — 비율 자체가 별도 지표.
- 발행 시각 = 파일 mtime: 재저장/터치 시 발행이 실제 전달보다 늦게 잡힘.
- 이름 재사용 잡음: 동일 slug의 연속 지시서(g2t-dotask3 등 8분 간격 쌍)는
  첫 판정이 이전 파일에 귀속될 수 있음 — stem 정밀 후보가 대부분 흡수.
- 채널 `.bak-*` 포함으로 중복 라인 존재 — "가장 이른 판정" 규칙상 결과 무영향.
- PASTE_CODEX n=17·조인 1건: 상관 미측정 — 측정 인프라 문제이지 성능 판정 아님.
