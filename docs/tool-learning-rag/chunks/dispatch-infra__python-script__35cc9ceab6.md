---
id: 35cc9ceab6
task_type: dispatch-infra
tool: python-script
tool_detail: script:sqlite mode=ro + mtime 비교
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [evidence, readonly-probe, sqlite]
source_session: [20261110-1438/devin-09]
---

# 에이전트 상태 DB(jobs/retry)를 관측만 하고 쓰기는 금지된 환경에서 before/after 증거가 필요할 때

- 도구 후보: **python-script** (script:sqlite mode=ro + mtime 비교)
- 이유: 읽기 전용 쿼리와 파일 mtime만으로 상태 전이를 입증해 보호 파일 쓰기 0(A8 PASS) 유지
- 피할 것: DB 직접 UPDATE — 이번 범위 밖이며 승인 필요
- 근거를 보고한 분석: 20261110-1438/devin-09 (devin/PARTIAL)
- 증거: stdout.txt A2 PASS: error->running->error 전이와 retry_remaining 2->1 기록
