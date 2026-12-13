---
id: 297dfde78c
task_type: test-writing
tool: rg
tool_detail: grep(포인트 확인) — 필요 시 read와 병용
confidence: 0.6
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [read-vs-grep, token-cost]
source_session: [20261110-1438/devin-18]
---

# file:line 수준의 fence 존재 확인이 목적인 검증 단계

- 도구 후보: **rg** (grep(포인트 확인) — 필요 시 read와 병용)
- 이유: 이번 세션은 read x10으로 대형 JS를 통독해 prompt token ~1.17M이 들었다; 라인 단위 확인이 목적이면 grep으로 존재만 확인해 토큰을 크게 줄일 수 있다
- 근거를 보고한 분석: 20261110-1438/devin-18 (devin/HOLD)
- 증거: conversation.export function_name 집계 read:10 grep:2; metrics total_prompt_tokens 1172228
