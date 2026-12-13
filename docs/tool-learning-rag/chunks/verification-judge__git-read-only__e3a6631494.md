---
id: e3a6631494
task_type: verification-judge
tool: git-read-only
tool_detail: git apply --check + git show --stat
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [apply-check, drift-check, git, read-only]
source_session: [20261110-1438/devin-07]
---

# 패치 묶음이 아직 라이브에 적용 가능한지 판정만 필요할 때

- 도구 후보: **git-read-only** (git apply --check + git show --stat)
- 이유: 라이브를 수정하지 않고 적용 가능성(exit 0)과 간여 커밋의 파일 집합이 번들과 disjoint인지를 한 번에 확인할 수 있다
- 피할 것: 라이브에 git apply 실실행 — read-only 레인 위반
- 근거를 보고한 분석: 20261110-1438/devin-07 (devin/CHANNEL_DONE)
- 증거: conversation.export:1149 git apply --check exit 0; conversation.export:1156 git show --stat 924e1079 d8c566d9 disjoint; stdout.txt:6-7
