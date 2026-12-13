---
id: 8e6891b78a
task_type: research-readonly
tool: rg
tool_detail: rg
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [context-cost, output-budget, targeted-search, truncation]
source_session: [20261110-1438/sol-05]
---

# 여러 파일이나 긴 문서의 출력이 잘려 핵심 근거를 잃을 수 있을 때 사용한다.

- 도구 후보: **rg** (rg)
- 이유: 초기 문서 묶음과 넓은 소스 범위 출력은 truncation 경고를 냈다. 마지막 호출은 좁힌 행 범위와 심볼 검색으로 전환해 잘림 없이 cmd_seal의 검증 범위와 relay.publish 호출을 확보했다.
- 피할 것: Get-Content의 전체 문서 출력과 수백 줄 범위를 반복해서 합치지 않는다. 처음부터 필요한 심볼·행 범위와 결과량을 제한한다.
- 근거를 보고한 분석: 20261110-1438/sol-05 (codex/UNKNOWN)
- 증거: %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-31-48-01a1bf38-6d4f-7971-9d77-e9847453a60a.jsonl:18; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-31-48-01a1bf38-6d4f-7971-9d77-e9847453a60a.jsonl:21; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-31-48-01a1bf38-6d4f-7971-9d77-e9847453a60a.jsonl:37; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-31-48-01a1bf38-6d4f-7971-9d77-e9847453a60a.jsonl:55; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-31-48-01a1bf38-6d4f-7971-9d77-e9847453a60a.jsonl:59; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-31-48-01a1bf38-6d4f-7971-9d77-e9847453a60a.jsonl:62
