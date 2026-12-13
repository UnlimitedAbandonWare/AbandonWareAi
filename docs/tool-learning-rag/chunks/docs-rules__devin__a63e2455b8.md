---
id: a63e2455b8
task_type: docs-rules
tool: devin
tool_detail: devin
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [pre-existing-failure, scope-discipline, verdict-separation]
source_session: [20261110-1438/devin-08]
---

# 게이트 실패가 pre-existing인지 신규인지 판정할 때

- 도구 후보: **devin** (devin)
- 이유: 동일 게이트(agents_md_budget.py check, governance test)를 old/new 양쪽에 실행해 '동일 재현 + 신규 코드 0'으로 pre-existing을 증명하고 범위 밖 수정을 피함
- 피할 것: 기존 실패를 고쳐 DONE을 노리는 범위 확장 — 지시서가 'pre-existing은 고치지 말라'고 명시
- 근거를 보고한 분석: 20261110-1438/devin-08 (devin/PARTIAL)
- 증거: run/stdout.txt:15 (budget FAIL pre-existing, unchanged); PROMPT.txt:35 (pre-existing FAIL known, do not fix)
