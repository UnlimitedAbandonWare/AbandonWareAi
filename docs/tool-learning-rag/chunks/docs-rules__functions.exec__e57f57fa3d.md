---
id: e57f57fa3d
task_type: docs-rules
tool: functions.exec
tool_detail: functions.exec
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [exit-code, local-checks, parallel]
source_session: [20261110-1438/sol-07]
---

# 서로 독립적인 로컬 검증 명령 여러 개의 결과를 함께 수집할 때 사용한다.

- 도구 후보: **functions.exec** (functions.exec)
- 이유: Promise.allSettled로 validator·lint·구조 검사를 병렬 수집했다. fulfilled인 결과에도 exit_code=1이 있어 각 프로세스 상태 확인이 필요했다.
- 피할 것: Promise fulfilled나 도구 호출 완료를 검사 PASS로 치환하지 않는다. 의존 관계가 있는 수정·재검증은 순서대로 수행한다.
- 근거를 보고한 분석: 20261110-1438/sol-07 (codex/UNKNOWN)
- 증거: %USERPROFILE%\.codex\sessions\2026\11\04\rollout-2026-11-04T21-38-26-01a1a691-5c7a-7aa3-a291-5f3bf02fe411.jsonl:54; %USERPROFILE%\.codex\sessions\2026\11\04\rollout-2026-11-04T21-38-26-01a1a691-5c7a-7aa3-a291-5f3bf02fe411.jsonl:59
