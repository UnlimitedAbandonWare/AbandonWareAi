---
id: e0ef71d21d
task_type: dispatch-infra
tool: devin
tool_detail: mcp:devin_spec_template
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [dispatch, hook-test, read-only, spec]
source_session: [20261110-1438/sol-06]
---

# 위임 훅을 시험하거나 작은 읽기 작업을 명확한 계약으로 하위 에이전트에 전달해야 할 때 적용한다.

- 도구 후보: **devin** (mcp:devin_spec_template)
- 이유: 템플릿 조회 후 한 관심사의 goal·미확인 context·acceptance와 읽기 전용 범위를 담은 명세가 등록됐다. 실제 하위 결과의 품질까지 검증된 것은 아니다.
- 피할 것: 원문 그대로 전달하거나 훅 시험에서 부모가 본작업을 대신 수행하면 위임 계약을 검증하기 어렵다.
- 근거를 보고한 분석: 20261110-1438/sol-06 (codex/UNKNOWN)
- 증거: %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T18-30-25-01a1bfa5-0291-7530-a3e7-1880829a981b.jsonl:10; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T18-30-25-01a1bfa5-0291-7530-a3e7-1880829a981b.jsonl:21; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T18-30-25-01a1bfa5-0291-7530-a3e7-1880829a981b.jsonl:23; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T18-30-25-01a1bfa5-0291-7530-a3e7-1880829a981b.jsonl:26
