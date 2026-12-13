---
id: 507f614b8a
task_type: debug-rootcause
tool: rg
tool_detail: rg
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [cost, exit-code, jsonl, log-analysis, snapshot-drift]
source_session: [20261110-1438/sol-03]
---

# 대형 과거 세션의 도구 효율을 평가할 때는 digest로 후보를 좁힌 뒤 원본의 구조화 이벤트를 제한 검색한다.

- 도구 후보: **rg** (rg)
- 이유: digest는 204.1분·errors 0을 기록했지만 원본에는 testExit=1, 실패 테스트, 이후 502와 더 늦은 누적 토큰 이벤트가 있었다.
- 피할 것: digest 집계나 바깥 셸 exit=0을 무실패·낮은 비용·완료의 증거로 취급하지 않는다.
- 근거를 보고한 분석: 20261110-1438/sol-03 (codex/PARTIAL)
- 증거: C:\AbandonWare\demo-1\demo-1\src\data\agent-digest\20261109\codex_0629f6f519aa.md:3; C:\AbandonWare\demo-1\demo-1\src\data\agent-digest\20261109\codex_0629f6f519aa.md:7; C:\AbandonWare\demo-1\demo-1\src\data\agent-digest\20261109\codex_0629f6f519aa.md:18; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-30-02-01a1bf36-cca7-7fe2-bddc-0629f6f519aa.jsonl:91; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-30-02-01a1bf36-cca7-7fe2-bddc-0629f6f519aa.jsonl:870; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-30-02-01a1bf36-cca7-7fe2-bddc-0629f6f519aa.jsonl:5615
