---
id: 788e0c4579
task_type: debug-rootcause
tool: powershell
tool_detail: powershell-focused
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [fixture, powershell, retry-budget, watcher]
source_session: [20261110-1438/sol-03]
---

# PowerShell watcher의 재시도 예산·cooldown·호출자 영수증을 검증할 때는 실제 함수를 불러오는 집중 fixture를 쓴다.

- 도구 후보: **powershell** (powershell-focused)
- 이유: dev_reload_watch_tests.ps1 실행에서 58건, 보완 후 61건 PASS와 별도 종료 코드 0을 확인했다.
- 피할 것: fixture 통과를 실행 중 watcher 교체나 실제 장치 재연결 성공으로 확대하지 않는다.
- 근거를 보고한 분석: 20261110-1438/sol-03 (codex/PARTIAL)
- 증거: %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-30-02-01a1bf36-cca7-7fe2-bddc-0629f6f519aa.jsonl:259; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-30-02-01a1bf36-cca7-7fe2-bddc-0629f6f519aa.jsonl:406; %USERPROFILE%\.codex\sessions\2026\11\09\rollout-2026-11-09T16-30-02-01a1bf36-cca7-7fe2-bddc-0629f6f519aa.jsonl:613
