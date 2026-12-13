---
id: 57596b9366
task_type: python-tooling
tool: powershell
tool_detail: script:source_edit_session.ps1
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [backup, lease, repo-relative, scope-control]
source_session: [20261110-1438/devin-15]
---

# lease를 잡는데 허용 파일 일부가 repo 밖(예: %USERPROFILE%\grokbot-tools)에 있을 때

- 도구 후보: **powershell** (script:source_edit_session.ps1)
- 이유: lease는 repo-relative 대상만 가능 — repo 밖 파일은 백업+sha12로 보호하고 repo 안 ledger 파일만 lease로 묶어 scope 위반 0 유지
- 피할 것: repo 밖 경로를 lease target에 포함(실패/무의미)
- 근거를 보고한 분석: 20261110-1438/devin-15 (devin/EXITED_UNVERIFIED)
- 증거: stdout.txt:6 (A1 backups+sha12); conversation.export:1830 (lease targets=4 ledger files)
