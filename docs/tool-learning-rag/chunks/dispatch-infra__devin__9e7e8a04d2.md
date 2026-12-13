---
id: 9e7e8a04d2
task_type: dispatch-infra
tool: devin
tool_detail: mcp:devin_sub_status
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [async, evidence, queue, status]
source_session: [20261110-1438/sol-06]
---

# 비동기 위임에서 요청 등록과 실제 실행 또는 결과 완료를 구분해야 할 때 적용한다.

- 도구 후보: **devin** (mcp:devin_sub_status)
- 이유: 등록 응답의 ok=true 뒤에도 조회 결과는 PENDING, pid=0, 결과 증거 0건이었다. state·reason·pid·증거를 함께 보면 관찰 범위를 정확히 제한할 수 있다.
- 피할 것: 등록 성공이나 run ID만으로 완료를 선언하지 않는다. 이 훅 시험의 단회 조회를 일반 작업의 종료 정책으로 확대하지 않는다.
- 근거를 보고한 분석: 20261110-1438/sol-06 (codex/UNKNOWN)
- 증거: %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T18-30-25-01a1bfa5-0291-7530-a3e7-1880829a981b.jsonl:10; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T18-30-25-01a1bfa5-0291-7530-a3e7-1880829a981b.jsonl:26; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T18-30-25-01a1bfa5-0291-7530-a3e7-1880829a981b.jsonl:28; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T18-30-25-01a1bfa5-0291-7530-a3e7-1880829a981b.jsonl:31
