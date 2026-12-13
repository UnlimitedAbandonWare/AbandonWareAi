---
id: 9615444cc4
task_type: test-writing
tool: grokbot-direct
tool_detail: grokbot-direct read-only pass -> 브리프에 file:line 근거 맵 포함
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [brief-quality, evidence-map, preflight]
source_session: [20261110-1438/devin-18]
---

# 버그 재현 브리프를 다른 에이전트에게 보낼 때 선행 read-only 조사 결과가 이미 있는 경우

- 도구 후보: **grokbot-direct** (grokbot-direct read-only pass -> 브리프에 file:line 근거 맵 포함)
- 이유: GrokBot의 fence 맵(:463/:477/:484/:497/:501 등)이 브리프에 있어 Devin은 확인만 하고 곧바로 미커버 조합을 골랐다; 근거 없는 브리프면 같은 탐색을 반복한다
- 피할 것: file:line 없이 '재현해 봐'만 적은 브리프
- 근거를 보고한 분석: 20261110-1438/devin-18 (devin/HOLD)
- 증거: PROMPT.txt:22-27 (GROKBOT READ-ONLY FINDING); stdout.txt:1-5 (fence 재확인 흐름)
