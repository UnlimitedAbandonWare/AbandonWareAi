---
id: abd4ff6081
task_type: docs-rules
tool: codex-sol-ultra
tool_detail: scripts/test_codex_instruction_governance.py
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [governance, reuse-test-as-library, verify-on-temp-copy]
source_session: [20261110-1438/devin-08]
---

# demo-1 지시문에서 보존 대상 마커·거버넌스 문자열의 구/신 동일성 검증

- 도구 후보: **codex-sol-ultra** (scripts/test_codex_instruction_governance.py)
- 이유: 게이트와 동일한 의미론의 함수를 temp copy에 그대로 재사용해 118+15 마커와 error_codes 동일성 확인
- 피할 것: 자체 정규식 재작성 — heading-scope/whitespace-normalize 의미론이 어긋남
- 근거를 보고한 분석: 20261110-1438/devin-08 (devin/PARTIAL)
- 증거: run/stdout.txt:4-5 (계약 의미론 확인); run/stdout.txt:14 (governance_error_codes identical)
