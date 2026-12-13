---
id: b9f4c08e84
task_type: verification-judge
tool: logs-debug-events.ndjson
tool_detail: logs/debug-events.ndjson 윈도우 tail 필터(route.attempt·breaker 패턴)
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [breaker, error-classification, ndjson, no-retry]
source_session: [20261110-1438/devin-05]
---

# 5xx를 fresh provider_error vs stale breaker vs breaker collateral로 분류해야 할 때

- 도구 후보: **logs-debug-events.ndjson** (logs/debug-events.ndjson 윈도우 tail 필터(route.attempt·breaker 패턴))
- 이유: errorClass와 breaker mint 시각이 로그에 있어 추가 live call 없이 분류됐다; 재호출은 cap만 소진하고 upstream 미입증 상태를 재생산할 뿐이다
- 피할 것: 같은 호출을 다시 쏴서 '복구됐나 보기'(401/403/429 no-retry 원칙 위배·cap 소진)
- 근거를 보고한 분석: 20261110-1438/devin-05 (devin/CHANNEL_DONE)
- 증거: conversation.export:1256; conversation.export:1298; stdout.txt:6
