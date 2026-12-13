---
id: be23d1c7a6
task_type: verification-judge
tool: powershell
tool_detail: powershell [IO.File]::WriteAllText UTF-8 no-BOM
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [evidence-write, gitignore, utf8-nobom]
source_session: [20261110-1438/devin-05]
---

# gitignore에 걸린 handoff/evidence 경로에 보고 파일을 써야 할 때

- 도구 후보: **powershell** (powershell [IO.File]::WriteAllText UTF-8 no-BOM)
- 이유: 에디터 write 도구가 gitignored 경로를 건너뛰므로 PowerShell 직접 기록이 확실하고 인코딩 계약(UTF-8 no BOM)도 만족한다
- 피할 것: 일반 write/edit 도구로 시도 후 빈 파일·인코딩 불일치 발견
- 근거를 보고한 분석: 20261110-1438/devin-05 (devin/CHANNEL_DONE)
- 증거: conversation.export:1390; conversation.export:1398
