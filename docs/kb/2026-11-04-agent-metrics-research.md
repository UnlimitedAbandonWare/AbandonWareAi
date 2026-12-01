# 2026-11-04 코딩 에이전트 성능 계량화 리서치 (Grok Bot)

## 외부에서 쓰는 지표 Top 8
1. Task success / % resolved (SWE-bench Verified 500건) — https://www.swebench.com/
2. pass@k (pass@1/2/4) — https://www.sota2.com/research/sota/software-engineering-problem-solving-on-swe-bench-verified-pass-at-k-and-cost
3. Cost per resolved task (총비용/해결수, $0.08~$0.98) — https://vibecodetextbook.com/posts/swe-bench-verified-task-by-task.html
4. METR 50%/80% time horizon (사람 소요시간 기준 난이도) — https://metr.org/time-horizons/
5. Token usage per turn (codex.turn.token_usage, codex exec는 span/log에만) — https://docs.base14.io/instrument/component/collecting-codex-telemetry/ , https://github.com/openai/codex/issues/33668
6. Tool-call 성공률·지연 (codex.tool.call, codex.api_request) — https://coralogix.com/docs/integrations/ai-observability/openai/codex-cli/
7. Intervention rate / Autonomy rate / Cost per merged PR — https://www.warp.dev/articles/metrics-that-prove-ai-coding-agents-are-working
8. Change fail rate·revert 포함 (DORA 5지표) + accepted change rate(14일 미revert) — https://dora.dev/guides/dora-metrics/ , https://developertoolkit.ai/en/org/metrics-frameworks/
(참고) Claude Code: cost.usage, token.usage, lines_of_code, code_edit_tool.decision, active_time — https://code.claude.com/docs/en/monitoring-usage

## DOT 적용
- 성공률/pass@1: 브리프=태스크, 채널 DONE+증거=성공, 재디스패치=attempt.
- 비용/토큰: codex exec 출력 "tokens used N" + ~/.codex/sessions rollout jsonl 파싱 (OTel은 exec에서 metric 미방출).
- 개입율: 사용자 HOLD/수동 재지시 수 / 전체 브리프.
- tool 에러율·compaction 횟수: rollout jsonl 이벤트 집계.
- revert율: 14일 내 revert/후속fix 커밋 비율.
- 주의: LOC, 수락률은 에이전트에 부적합(developertoolkit.ai).

## 후속 Devin 리서치 (2026-11-04 QUEUED)
- devin-metricsresearch-otel / -harness / -mapping → data\agent-handoff\devin-metricsresearch-*\FOR_GROK.md
- 주의: scripts\dotperf\ 경로가 src 하위에서 발견되지 않음 → mapping 브리프가 탐색.