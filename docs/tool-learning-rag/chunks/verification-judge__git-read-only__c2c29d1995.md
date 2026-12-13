---
id: c2c29d1995
task_type: verification-judge
tool: git-read-only
tool_detail: git-diff-scoped
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [exit-code, git, scope, shared-tree]
source_session: [20261110-1438/sol-01]
---

# 공유 작업 트리에서 허용된 소수 파일의 변경만 확인하거나 다른 경로의 접근 오류가 섞일 때 사용한다.

- 도구 후보: **git-read-only** (git-diff-scoped)
- 이유: 전체 diff --stat는 권한 오류로 실패했지만 git diff HEAD -- <허용 경로>는 실제 diff를 반환했다. 해시와 diff만으로 특정 실행의 작성자나 테스트 성공을 입증할 수는 없었다.
- 피할 것: 전체 트리 통계의 실패를 제품 실패로 해석하거나 묶음 최종 exit 0을 모든 하위 명령 성공으로 취급하지 않는다.
- 근거를 보고한 분석: 20261110-1438/sol-01 (codex/DONE?(no patch/test evidence))
- 증거: %USERPROFILE%\.codex\sessions\2026\11\10\rollout-2026-11-10T10-36-47-01a1c319-bf5c-7b80-9746-3aecf95bab6c.jsonl:16; %USERPROFILE%\.codex\sessions\2026\11\10\rollout-2026-11-10T10-36-47-01a1c319-bf5c-7b80-9746-3aecf95bab6c.jsonl:19; %USERPROFILE%\.codex\sessions\2026\11\10\rollout-2026-11-10T10-36-47-01a1c319-bf5c-7b80-9746-3aecf95bab6c.jsonl:39
