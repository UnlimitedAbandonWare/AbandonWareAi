---
id: 0f30c7e43c
task_type: test-writing
tool: rg
tool_detail: read + grep(지목 파일만)
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [anchored-brief, no-web, read-only-intake]
source_session: [20261110-1438/devin-14]
---

# 브리프가 file:line 앵커와 수정 허용 목록을 이미 준 한정 mock/테스트 설계

- 도구 후보: **rg** (read + grep(지목 파일만))
- 이유: web_search·MCP·subagent 0회로 충분했고 10분 완주; 탐색 낭비 없이 브리프 앵커가 곧 설계 근거가 됨
- 피할 것: 범용 codebase 탐색·외부 조사 — 앵커가 있는데 재탐색은 시간 낭비
- 근거를 보고한 분석: 20261110-1438/devin-14 (devin/EXITED_UNVERIFIED)
- 증거: PROMPT.txt:21-32 (file:line 사실표); conversation.export function_name 목록 (read 10·grep 3·web 0)
