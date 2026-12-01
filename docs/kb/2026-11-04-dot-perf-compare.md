---
title: DOT 성능 전후 비교 대시보드 (scripts/dotperf/dot_perf_compare.py)
verified_at: 2026-11-04
review_by: 2027-02-02
triggers: dotperf, dot_perf_compare, DOT 성능, 계량화, baseline compare, 전후 비교, 틱 요약
---

# DOT 성능 전후 비교 (2026-11-04)

`dot_scorer.py` 의 `dotperf-score-v1` JSON 두 개(기준선 vs 이후 측정)를 지표별
증감 표 + 틱용 1줄 요약으로 변환하는 도구. 스코어러와 마찬가지로 읽기 전용.

## 도구

- SSOT: `scripts/dotperf/dot_perf_compare.py`
- 자기 검증: `python -B scripts/dotperf/dot_perf_compare.py --selftest` → PASS (18 checks, 2026-11-04)
- 사용: `python -B scripts/dotperf/dot_perf_compare.py --before <baseline.json> --after <after.json> [--oneline|--json|--out <md>]`
- 지표 방향: down=낮을수록 좋음(tokens_per_task·tool_error_rate·claim→done·violations·idle·compaction ctx·첫 산출물 지연), up=높을수록 좋음(completion·DONE·done/hour·test pass rate), info=방향 없음. 결측은 n/a.

## 재현 명령 (2026-11-04 측정 그대로)

```
python -B scripts/dotperf/dot_scorer.py --since 2026-10-21 \
  --out data/agent-handoff/devin-dotperf-dashboard-f90453ec/after-14d.json
python -B scripts/dotperf/dot_perf_compare.py \
  --before data/agent-handoff/devin-dotperf-scorer-7e9722ee/baseline-14d.json \
  --after  data/agent-handoff/devin-dotperf-dashboard-f90453ec/after-14d.json \
  --out    data/agent-handoff/devin-dotperf-dashboard-f90453ec/compare-table.md
python -B scripts/dotperf/dot_perf_compare.py --before <b> --after <a> --oneline   # 3시간 틱 1줄
```

## 측정값 (2026-11-04, --since 2026-10-21)

| 지표 | 기준선(16:20경) | 재측정(16:50경) | 판정 |
|------|----------------|----------------|------|
| 완료율 DONE/terminal | 91.3% (783/858) | 91.6% (822/897) | BETTER (+0.4p.p) |
| CLAIM→DONE 중앙 | 9.0분 (n=696) | 8.0분 (n=722) | BETTER (-11%) |
| DONE/활성시간 | 7.60 | 7.98 | BETTER (+5%) |
| 테스트 통과율 | 99.95% (3,845/3,847) | 99.95% (3,885/3,887) | = |
| 작업당 토큰 | 802,435 | 802,435 | = |
| 도구 오류율 | 23.9% (39/163) | 23.9% (39/163) | = |
| 첫 산출물 지연 | 8.7s | 8.7s | = |
| 지시 위반 (14d 창) | 0 | 0 | = |
| rollout 파일/세션/태스크 | 15/14/17 | 15/14/17 | = |

- rollout 측 지표가 전부 동결인 이유: 11-01 이후 새 rollout jsonl 0건
  (지시서 확인 사실 §1). 채널 측만 움직임 — 개선분은 전부 채널 유입 라인.
- 틱 1줄: `DOTPERF | completion 91.3%->91.6% | tokens_per_task 802435->802435 |
  tool_error_rate 23.9%->23.9% | claim->done 9.0->8.0 | done/hour 7.6->8.0 | violations 0->0`

## AFTER 예상치 (개선 후, 기준선 문서 목표 재확인)

| 지표 | 현재 | 목표 | 근거 |
|------|------|------|------|
| 작업당 토큰 | 802k | ≤400k | docs/kb/2026-11-04-dot-perf-baseline.md:55 — 장기 스레드 누적 입력 재송신 지배 |
| 도구 오류율 | 23.9% | ≤12% | baseline.md:56 — 재시도 루프·금지 명령 사전차단 |
| 완료율 | 91.6% | ≥95% | baseline.md:57 — PARTIAL 70건 전환이 손실 주범 |
| CLAIM→DONE | 8.0분 | ≤7분 | baseline.md:58 — tail 대기 집중 |
| DONE/h | 7.98 | ≥9 | 위 개선 파생 |
| compaction ctx | n/a(14d) / 전 기간 med 300k | ≤250k | baseline.md:60 — WP 경계 수동 압축 |
| 지시 위반 | 0 (14d) / 11 (전 기간) | 0 유지 | baseline.md:61 |

## 한계

- 비교 대상은 같은 schema(`dotperf-score-v1`)만 허용 — 다른 스키마는 즉시 거부.
- `--since` 창이 다르면 증감이 창 효과와 섞임 — 비교 시 같은 창 유지.
- rollout 지표는 jsonl 신규 기록이 있어야 움직임 — sqlite 전환 구간은
  `dotperf-rolloutloc` 레인 과제 (baseline.md:69).

근거 원본: `data/agent-handoff/devin-dotperf-dashboard-f90453ec/after-14d.json`,
`compare-table.md`, `oneline.txt`; 기준선 `devin-dotperf-scorer-7e9722ee/baseline-14d.json`.
