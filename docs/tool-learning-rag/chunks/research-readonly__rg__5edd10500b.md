---
id: 5edd10500b
task_type: research-readonly
tool: rg
tool_detail: powershell mtime-filter + grep
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [config-check, mtime-filter, rules-drift, targeted-grep]
source_session: [20261110-1438/devin-01]
---

# '오늘 rules/config에 새 제한이 들어왔나'를 점검할 때

- 도구 후보: **rg** (powershell mtime-filter + grep)
- 이유: Get-ChildItem에 오늘 날짜 컷을 걸어 후보만 추린 뒤 바뀐 파일만 grep하면 전체 규칙 통독 없이 신규 규칙 0건을 증명할 수 있었다(config.toml 히트는 전부 이력 주석).
- 피할 것: 모든 rules 파일을 열어 읽는 방식.
- 근거를 보고한 분석: 20261110-1438/devin-01 (devin/DONE)
- 증거: conversation.export exec: '$cut=(Get-Date).Date; Get-ChildItem ...rules...' 2회 + grep 1회; stdout.txt:11
