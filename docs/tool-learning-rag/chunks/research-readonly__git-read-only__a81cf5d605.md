---
id: a81cf5d605
task_type: research-readonly
tool: git-read-only
tool_detail: git diff --no-index
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [diff, git-diff-no-index, patch, proposal]
source_session: [20261110-1438/devin-02]
---

# 제품 파일을 건드리지 않는 조건에서 git apply 가능한 proposal.patch 산출물이 필요할 때

- 도구 후보: **git-read-only** (git diff --no-index)
- 이유: 임시 orig/patched 실파일로 diff를 만들고 헤더 경로만 치환하면 형식이 항상 유효 — 손작성 diff는 exit 128로 1회 실패했다
- 피할 것: here-string으로 @@ hunk와 헤더를 직접 조립(줄수·EOF 개행 오류로 corrupt patch)
- 근거를 보고한 분석: 20261110-1438/devin-02 (devin/DONE)
- 증거: conversation.export:1901-1909 (corrupt patch exit 128); conversation.export:1975,2012,2020 (diff --no-index → apply-check exit 0)
