---
id: 9099d466ed
task_type: python-tooling
tool: git-read-only
tool_detail: script:git diff --no-index (+ *.orig 재구성)
confidence: 0.7
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [evidence, git-no-index, untracked]
source_session: [20261110-1438/devin-19]
---

# 수정 대상 파일이 git-untracked라 git diff로 증거를 만들 수 없을 때

- 도구 후보: **git-read-only** (script:git diff --no-index (+ *.orig 재구성))
- 이유: 세션 시작 전 원본을 *.orig로 복원 재구성한 뒤 git diff --no-index로 변경 hunk 포함 diff 산출 — untracked 파일에서도 diff.patch 증거 요구를 충족
- 근거를 보고한 분석: 20261110-1438/devin-19 (devin/TIMEOUT_DONE_STOP_UNCONFIRMED)
- 증거: REPORT.md '대상 파일이 git untracked라...git diff --no-index 산출'; data/agent-handoff/.../stardust_stream_audit.py.orig, diff-audit.patch
