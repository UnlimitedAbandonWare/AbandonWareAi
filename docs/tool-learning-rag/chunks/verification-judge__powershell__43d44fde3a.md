---
id: 43d44fde3a
task_type: verification-judge
tool: powershell
tool_detail: script:[IO.File]::WriteAllText
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [gitignore, handoff-write, utf8-nobom]
source_session: [20261110-1438/devin-04]
---

# gitignore된 data/** 경로(agent-handoff·tool-learning-rag 등)에 산출물을 기록할 때

- 도구 후보: **powershell** (script:[IO.File]::WriteAllText)
- 이유: 에디터 write 도구는 .gitignore 매칭 경로를 skip해 성공 표시가 무의미 — WriteAllText UTF-8 no-BOM이 실제 기록을 보장했다
- 피할 것: gitignored 경로에 editor write tool 사용
- 근거를 보고한 분석: 20261110-1438/devin-04 (devin/DONE)
- 증거: conversation.export:1352-1360 (WriteAllText 명시); .gitignore:327 (/data/ gitignore)
