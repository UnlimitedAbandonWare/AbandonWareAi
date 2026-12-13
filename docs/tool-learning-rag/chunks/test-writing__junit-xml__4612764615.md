---
id: 4612764615
task_type: test-writing
tool: junit-xml
tool_detail: JUnit XML(build/test-results) 교차확인 후 보고
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [cross-check, junit-xml, verification]
source_session: [20261110-1438/devin-14]
---

# run_verified_command 등 래퍼의 totals/통계 필드를 Acceptance 근거로 쓸 때

- 도구 후보: **junit-xml** (JUnit XML(build/test-results) 교차확인 후 보고)
- 이유: 래퍼 JSON이 totals.tests=0으로 오표기했고 XML tests=15/5/42 합산 62가 실측; 래퍼 숫자만 믿으면 0건 PASS로 오보고할 뻔함
- 피할 것: 래퍼 totals 필드 단독 인용
- 근거를 보고한 분석: 20261110-1438/devin-14 (devin/EXITED_UNVERIFIED)
- 증거: conversation.export:2292 (totals.tests=0); conversation.export:2329 (XML tests=15+5+42)
