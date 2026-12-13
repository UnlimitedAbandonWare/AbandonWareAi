---
id: 4ec5c64669
task_type: verification-judge
tool: sha256-before-after
tool_detail: sha256 before/after 스크립트(스윕 전에 기록, 후에 append)
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [integrity, parallel-lanes, sha256]
source_session: [20261110-1438/devin-12]
---

# 공유 작업 트리의 읽기 전용 레인에서 무결성(before==after)을 증명할 때

- 도구 후보: **sha256-before-after** (sha256 before/after 스크립트(스윕 전에 기록, 후에 append))
- 이유: 15개 중 1개의 외부 변경(병렬 레인 커밋)을 정확히 포착했다
- 피할 것: 변경 원인 포렌식에 무제한 파고들기 - 잔여 타임박스를 다 태워 산출물을 잃는다
- 근거를 보고한 분석: 20261110-1438/devin-12 (devin/TIMEOUT)
- 증거: sha_before_after.txt:7 vs :24 (A89AAD->9B00D6); stdout.txt tail: 3efd220e/e123c3f2/c1ec9f92 중간 커밋 조사
