---
title: DOT 채널 읽기 비용 계량 (scripts/dotperf/channel_read_cost.py)
verified_at: 2026-11-04
review_by: 2027-02-02
triggers: dotperf, channel_read_cost, GROK_DOT_CHANNEL, chan.py tail, 채널 읽기 비용, prompt inject, rollout CommandExecution
---

# DOT 채널 읽기 비용 계량 (2026-11-04)

채널 파일(`GROK_DOT_CHANNEL.md`, 측정 시점 1,404,128B)이 DOT 컨텍스트에 들어가는
경로와 바이트를 rollout jsonl에서 계량한 결과. 스캐너는 읽기 전용.

## 도구

- SSOT: `scripts/dotperf/channel_read_cost.py` (schema `dotperf-chanload-v1`)
- 테스트: `python -B scripts/dotperf/channel_read_cost.py --selftest` → PASS
  (2026-11-04, 8 fixture 이벤트 → 6 클래스 분류 검증)
- 입력 기본값: `~/.codex/sessions`(rollout-*.jsonl), 채널
  `%USERPROFILE%/Downloads/GROK_DOT_CHANNEL.md`, chan.py
  `C:\Users\nninn\grokbot-tools\channel\chan.py`
- 옵션: `--since YYYY-MM-DD`(rollout 파일명 날짜), `--probe-tail N`(실측 tail
  비용), `--json`, `--out`

## 재현 명령 (기준선 그대로)

```
python -B scripts/dotperf/channel_read_cost.py --probe-tail 100 --json \
  --out data/agent-handoff/devin-dotperf-chanload-719e2c26/chanload.json
```

## 측정값 (BEFORE, verified_at 2026-11-04)

rollout 15개 파일 전 기간 스캔(2026-08-22 ~ 2026-11-01; 11-02 이후 rollout
jsonl 부재 — `logs_2.sqlite`에는 채널/chan.py 기록 0행, CommandExecution이
logs_2에 기록되지 않음을 같은 세션에서 확인).

| 지표 | 측정값 | 비고 |
|------|--------|------|
| 채널 파일 직접 읽기 | **0회 / 0B** | Get-Content·type·read_text 등 전부 0 |
| `chan.py tail` 사용 | **0회** | bounded_read도 0 — tail 사용률 0% |
| `chan.py append` 호출 | 0회 | rollout에 append 명령 기록 없음 |
| GROK_INBOX/DOT_OUTBOX 읽기 | 7회 / 72,761B | read_text·Get-Content 경유, 평균 10.4KB |
| 채널 형식 라인 유입 | 22건 | 전부 GROK_INBOX 출력 안에 포함(동일 타임스탬프 형식) — prompt_inject 0 |
| 채널 파일 현재 크기 | 1,404,128B | 전체 1회 읽기 ≈ 350k tok 상한(4B/tok) |
| `chan.py tail --max 100` 실측 | 24,770B stdout | 전체 대비 **98.2% 절감** |

## 해석

- "DOT가 1.38MB 채널을 반복해서 읽는다"는 가설은 관측 rollout에서 **부정**됨 —
  직접 읽기 0회. 채널 라인은 (a) 지시서/dispatch 헤더가 인용한 한두 줄,
  (b) GROK_INBOX 출력 안에 섞여 들어오는 라인 두 경로뿐이다.
- 진짜 비용은 GROK_INBOX/DOT_OUTBOX 계열 읽기(7회 72.8KB)와, 만약 향후
  지시서가 "채널을 확인해"라고 지시할 때 생길 전체 읽기 위험(≈1.4MB ≈ 350k tok).
- tail 유도 문구가 미리 박혀 있으면 그 위험을 24.8KB로 상한할 수 있다.

## AFTER 예상치

| 지표 | 목표 | 근거 |
|------|------|------|
| 채널 확인 1회 비용 | 1,404,128B → ≤24,770B (-98.2%) | `chan.py tail --max 100` 실측값 |
| tail 사용률 | 0% → 채널 확인 지시 시 100% | 지시서·규칙 문구안(STAGED proposal) |
| GROK_INBOX 읽기 | 회당 10.4KB 유지 | 이미 bounded; 추가 조치 불필요 |

## 한계

- 관측 창 = rollout jsonl 15개(08-22~11-01). 11-02 이후 활동은 logs_2.sqlite에
  있으나 그 테이블엔 CommandExecution/채널 기록이 없어 미관측(커버리지 한계).
- 바이트 = `aggregated_output`/tool output의 UTF-8 크기 — 컨텍스트 토큰의
  상한 근사(4B/tok 가정은 추정치).
- prompt_inject는 "툴 호출과 무관하게 채널 형식 라인을 품은 jsonl 라인"만 집계.
  지시서가 채널 파일명만 언급(본문 인용 없음)한 경우는 비용이 아니라 미집계.

근거 원본: `data/agent-handoff/devin-dotperf-chanload-719e2c26/chanload.json`.
제안 문구안(STAGED): 같은 폴더 `proposal.patch`.
