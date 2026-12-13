---
id: 7d1949dd46
task_type: dispatch-infra
tool: rg
tool_detail: rg
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [effort, metadata, model, provenance]
source_session: [20261110-1438/sol-06]
---

# 실행 모델이나 effort별 학습 표본을 분류할 때 적용한다.

- 도구 후보: **rg** (rg)
- 이유: 현재 분석에서 rollout의 turn_context를 겨냥한 검색으로 gpt-6.1-sol/medium을 확인해 ultra 라벨과의 불일치를 찾았다. rg는 현재 분석에 사용했으며 원본 세션 도구 목록에는 넣지 않았다.
- 피할 것: 브리프 라벨이나 모델명만으로 effort를 추정하거나 전체 로그를 출력하지 않는다.
- 근거를 보고한 분석: 20261110-1438/sol-06 (codex/UNKNOWN)
- 증거: %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T18-30-25-01a1bfa5-0291-7530-a3e7-1880829a981b.jsonl:8
