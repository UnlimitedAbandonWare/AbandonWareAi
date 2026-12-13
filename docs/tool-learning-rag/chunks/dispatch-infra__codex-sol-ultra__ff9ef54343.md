---
id: ff9ef54343
task_type: dispatch-infra
tool: codex-sol-ultra
tool_detail: dispatcher 재배치(리셋 후 동일 브리프) 또는 codex-sol-ultra 폴백
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [dispatch-infra, rate-limit, retry-boundary, swe-2-max]
source_session: [20261110-1438/devin-17]
---

# 무료 티어 swe-2-max one-shot 디스패치가 시작 수 분 내 'Reached free model rate limit'(retryable 수십 초)로 죽을 때

- 도구 후보: **codex-sol-ultra** (dispatcher 재배치(리셋 후 동일 브리프) 또는 codex-sol-ultra 폴백)
- 이유: 오류가 에이전트 프로세스 수준에서 fatal(exit 1)이라 run 내부 재시도가 불가능하고, 작업 자체 결함이 아닌 인프라 실패이므로 재실행이 최소 비용
- 피할 것: 같은 run 안에서의 재시도 로직 — 프로세스가 이미 죽어 적용 불가
- 근거를 보고한 분석: 20261110-1438/devin-17 (devin/FAILED)
- 증거: runs\20261101-122628_...\stdout.txt:2; runs\20261101-122628_...\runner-summary.json (startedAt 03:26:29 / exit 03:28:42, exitCode 1)
