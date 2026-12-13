---
id: 5df684a3ae
task_type: verification-judge
tool: rg
tool_detail: powershell exec (Test-Path, Select-String)
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [citation-verify, fact-check, test-path]
source_session: [20261110-1438/devin-03]
---

# 이전 원장·지시서가 인용한 file:line 주장(문서 부재 등)을 재확인할 때

- 도구 후보: **rg** (powershell exec (Test-Path, Select-String))
- 이유: 원장 내용을 복사 전달하지 않고 인용 위치를 직접 재검증해 판정 근거를 확보; 두 문서 모두 False 확인
- 피할 것: 이전 원장의 주장을 그대로 전달하는 read-only 요약
- 근거를 보고한 분석: 20261110-1438/devin-03 (devin/DONE)
- 증거: conversation.export:L1142 Test-Path → 두 문서 False; stdout.txt:4 CODEX_DRIFT_RUBRIC.md + NOTEPAD_DB_PIPELINE.md still absent
