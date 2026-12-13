---
id: 3db1f53b7d
task_type: debug-rootcause
tool: node-test
tool_detail: node --test
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [async, deterministic, javascript, regression]
source_session: [20261110-1438/sol-03]
---

# 비동기 요청 교체 뒤 늦은 완료가 현재 요청의 상태를 지우는 오류는 타이머와 Promise 순서를 제어해 재현해야 한다.

- 도구 후보: **node-test** (node --test)
- 이유: G2 실패 재현은 1 PASS·4 FAIL이었고 수정 후 관련 4개 테스트 파일의 47건이 모두 통과했다.
- 피할 것: 실기기나 외부 LLM부터 호출하면 요청 순서 경합의 재현 조건을 고정하기 어렵다.
- 근거를 보고한 분석: 20261110-1438/sol-03 (codex/PARTIAL)
- 증거: %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-30-02-01a1bf36-cca7-7fe2-bddc-0629f6f519aa.jsonl:91; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-30-02-01a1bf36-cca7-7fe2-bddc-0629f6f519aa.jsonl:139
