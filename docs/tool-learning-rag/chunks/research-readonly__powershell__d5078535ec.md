---
id: d5078535ec
task_type: research-readonly
tool: powershell
tool_detail: exec(powershell)
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [aggregation, metrics, powershell, read-only-audit]
source_session: [20261110-1438/devin-06]
---

# 수십~수백 개 동형 디렉터리의 작은 상태 파일(verdict/summary)을 읽고 집계하는 메트릭스·감사 작업

- 도구 후보: **powershell** (exec(powershell))
- 이유: Get-ChildItem+Select-String 파이프라인 한 번이 파일별 read 반복보다 빠르고, 사용한 scan.ps1을 ledger에 보존하면 그 자체가 재현 증거가 된다
- 피할 것: read 툴로 디렉터리마다 개별 호출 — 호출 수만 늘고 집계 로직이 증거로 남지 않는다
- 근거를 보고한 분석: 20261110-1438/devin-06 (devin/CHANNEL_DONE)
- 증거: conversation.export: exec 19회 중 다수가 Get-ChildItem/Select-String 집계; data/agent-handoff/devin-devinmetrics-h06-261105h06/scan.ps1; data/agent-handoff/devin-devinmetrics-h06-261105h06/metrics-raw.txt
