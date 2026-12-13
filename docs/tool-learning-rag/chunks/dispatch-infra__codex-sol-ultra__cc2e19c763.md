---
id: cc2e19c763
task_type: dispatch-infra
tool: codex-sol-ultra
tool_detail: script:codex_runs_status.ps1 + runs dir 목록
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [dedupe, dispatch, preflight]
source_session: [20261110-1438/devin-09]
---

# 한 번뿐인 소비형 리소스(세션/PASTE/토큰 상한)를 발사하기 전

- 도구 후보: **codex-sol-ultra** (script:codex_runs_status.ps1 + runs dir 목록)
- 이유: 미소비 여부를 먼저 확인해 이중 소비를 막음; 본 세션도 'runs since 11-01 없음, lock 없음' 확인 후 발사
- 피할 것: dedupe 없는 즉시 발사
- 근거를 보고한 분석: 20261110-1438/devin-09 (devin/PARTIAL)
- 증거: stdout.txt: 'No runs since 2026-11-01 and no lock — the PASTE is unconsumed'
