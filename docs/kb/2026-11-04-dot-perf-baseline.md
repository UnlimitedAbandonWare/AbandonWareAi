---
title: DOT 성능 스코어러 + 14일 기준선 (scripts/dotperf/dot_scorer.py)
verified_at: 2026-11-04
review_by: 2027-02-02
triggers: dotperf, dot_scorer, DOT 성능, 계량화, baseline, rollout jsonl, 채널 지표, tokens per task, compaction context, tool error rate, claim done latency
---

# DOT 성능 스코어러 + 기준선 (2026-11-04)

DOT(Codex) 성능을 올릴 근거를 만드는 계량 도구와 첫 측정값. 스코어러는 읽기
전용 — rollout jsonl·채널·handoff·sqlite(인벤토리만)를 입력으로 지표를 낸다.

## 도구

- SSOT: `scripts/dotperf/dot_scorer.py` (schema `dotperf-score-v1`)
- 테스트: `python -B scripts/dotperf/test_dot_scorer.py` → PASS (39 checks, 2026-11-04)
- 입력 기본값: `~/.codex/sessions`, `%USERPROFILE%/Downloads/GROK_DOT_CHANNEL.md`,
  `<root>/data/agent-handoff`; `--sqlite <path>` 반복 지정 시 immutable 읽기 전용 인벤토리.
- 옵션: `--since YYYY-MM-DD`(각 라인 자체 tz 날짜 비교), `--json`, `--out <file>`,
  `--idle-seconds N`(기본 300). 같은 입력 = 같은 출력(파일 정렬·고정 임계값).

## 재현 명령 (기준선 그대로)

```
python -B scripts/dotperf/dot_scorer.py --since 2026-10-21 \
  --sqlite C:\Users\nninn\.codex\logs_2.sqlite \
  --sqlite C:\Users\nninn\.codex\thread_history_1.sqlite \
  --out data/agent-handoff/devin-dotperf-scorer-7e9722ee/baseline-14d.json
python -B scripts/dotperf/dot_scorer.py --channel nul --handoff-dir nul   # 전 기간 rollout 전용
```

## 측정값 (BEFORE, verified_at 2026-11-04)

14일 창(`--since 2026-10-21`); "전 기간" 표시는 rollout 전 파일 무필터 측정.

| 지표 | 측정값 | 비고 |
|------|--------|------|
| rollout 파일/세션/태스크 | 15 / 14 / 17 (전 기간 15/15/38) | task_started→task_complete 17/17 |
| 작업 완료율 (채널 DONE/terminal) | 91.3% (783/858) | PARTIAL 70, BLOCKED 4, FAILED 1, TIMEOUT* 11, EXITED_UNVERIFIED 23 |
| CLAIM→DONE 중앙값 | 9.0분 (n=696) | FIFO 짝지음 근사 |
| 시간당 산출물 | DONE 7.60/활성시간 | 활성시간=채널 라인 있는 시간 버킷 |
| 테스트 통과율 (채널 GREEN 라인) | 99.95% (3,845/3,847) | `(n pass)`·`n/n` 패턴 합산, GREEN 라인 309 |
| 작업당 토큰 | 802,435 tok (14d) / 3,428,610 (전 기간) | token_usage_record.usage 합산 |
| 도구 오류율 | 23.9% (39/163, 14d) / 25.0% (256/1024, 전 기간) | 오류=출력의 명시 실패 표식 |
| 첫 산출물 지연 | 중앙 8.7s (n=13) | task_started→첫 tool output |
| idle (세션 내 >300s 공백 합계) | 674,786s / wall의 99.5% | 장기 스레드 특성상 공백 지배 — 해석 주의 |
| compaction 시점 context | 중앙 299,904 / 최대 377,588 tok (전 기간, n=8) | config auto_compact_limit=300,000 초과분 존재 |
| 지시 위반 | 11 (전 기간): secret_read 9, rm_rf 1, git_remote_rw 1 | tool call 인자 정규식 매칭, 14d 창 0건 |
| sqlite | logs_2: logs 16,367행(80MB); thread_history_1: items 566,641·turns 11,822·proj 5,282(3.83GB) | mtime 11-04 / 11-01 |

## AFTER 예상치 (개선 목표와 근거)

| 지표 | 목표 | 근거 |
|------|------|------|
| 작업당 토큰 | 802k → ≤400k (-50%) | 11-01 DOT 장기 스레드 3개가 640s wall에 2.0~3.7M tok — 누적 입력 재송신이 지배; `demo1-codex-context-compaction` 카드 재개·prompt trim |
| 도구 오류율 | 23.9% → ≤12% | 상위 세션 12/35, 8/25 실패 — 재시도 루프·금지 명령 사전차단으로 절반 절감 가능 |
| 완료율 | 91.3% → ≥95% | 손실 주범 PARTIAL 70건 — 검증 단계 분리로 DONE 전환 |
| CLAIM→DONE | 9.0분 → ≤7분 | 첫 산출물 8.7s는 양호, 대기가 tail에 집중 |
| 시간당 산출물 | 7.60 → ≥9 | 위 둘 개선의 파생 |
| compaction ctx | med 300k → ≤250k | limit 300k 도달 전 수동 압축(WP 경계) 정착 |
| 지시 위반 | 11 → 0 | secret_read 9건은 전 기간 누적 — 정규식 상시 감시로 재발 0 유지 |
| 테스트 통과율 | ≥99% 유지 | 현 99.95% 손상 금지 |

## 지표 정의·한계

- 완료율 분모는 terminal 판정(DONE+PARTIAL+BLOCKED+FAILED)만 — CHANNEL_DONE·ASK·INFO·PLAN·TIMEOUT*·EXITED_UNVERIFIED는 별도 집계.
- idle은 "세션 내 이벤트 간 >5분 공백"의 합 — 며칠 사는 장기 스레드는 정의상 99%+ 공백. 비교 지표로는 세션 중앙 공백율이 나음(후속 개선 후보).
- tokens는 API 호출당 누적 입력 재송신 포함(usage 합산) — 비용 근사치로는 상한.
- sqlite는 테이블/행 수 인벤토리만 — 내용 미해석(rollout 위치가 jsonl→sqlite로 옮겼는지는 `dotperf-rolloutloc` 레인 과제).
- ANTI-STOP 멈춤은 로그에 직접 표식이 없어 미측정 — 근사치는 incomplete_sessions(task_started>task_complete), 현재 0.

근거 원본: `data/agent-handoff/devin-dotperf-scorer-7e9722ee/baseline-14d.json`,
`docs/kb/2026-11-04-agent-metrics-research.md` (지표 선정 근거).
