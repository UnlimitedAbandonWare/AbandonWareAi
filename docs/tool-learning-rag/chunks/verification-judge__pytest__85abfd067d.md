---
id: 85abfd067d
task_type: verification-judge
tool: pytest
tool_detail: pytest 단일 파일 직렬 실행 + git show 읽기 전용
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [commit-verification, pytest, read-only]
source_session: [20261110-1438/devin-12]
---

# 특정 커밋이 느리거나 깨진 테스트를 실제로 고쳤는지 검증할 때

- 도구 후보: **pytest** (pytest 단일 파일 직렬 실행 + git show 읽기 전용)
- 이유: 0f65959c의 두 파일 diff를 git show로 확인한 뒤 pytest 재실행으로 13 passed/26.67s GREEN을 직접 증명했다
- 피할 것: diff 내용만 보고 GREEN을 추정하는 것
- 근거를 보고한 분석: 20261110-1438/devin-12 (devin/TIMEOUT)
- 증거: stdout.txt: 'test_source_lease_lifecycle is GREEN now - 13 passed in 26.67s (was 13 failed in W21)'
