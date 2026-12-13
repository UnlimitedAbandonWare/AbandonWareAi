---
id: af5ca74c49
task_type: debug-rootcause
tool: python-script
tool_detail: python-unittest
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [mutation-test, ownership, provenance, python]
source_session: [20261110-1438/sol-03]
---

# writer 감사나 파일 복원 경계의 소유권·해시·경로 계약은 정상 경로와 고의 위반 사례를 함께 검사한다.

- 도구 후보: **python-script** (python-unittest)
- 이유: 감사 경계 3개 실패와 hardlink·동일 바이트 검사 2개 실패가 드러났고 보완 후 감사 회귀 24건이 통과했다. 복원 소유권 검사도 별도 RED 2건이 관측됐다.
- 피할 것: 감사 스크립트의 존재나 정상 입력 PASS만으로 모든 writer가 보호됐다고 판정하지 않는다.
- 근거를 보고한 분석: 20261110-1438/sol-03 (codex/PARTIAL)
- 증거: %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-30-02-01a1bf36-cca7-7fe2-bddc-0629f6f519aa.jsonl:870; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-30-02-01a1bf36-cca7-7fe2-bddc-0629f6f519aa.jsonl:899; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-30-02-01a1bf36-cca7-7fe2-bddc-0629f6f519aa.jsonl:1020; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-30-02-01a1bf36-cca7-7fe2-bddc-0629f6f519aa.jsonl:1193
