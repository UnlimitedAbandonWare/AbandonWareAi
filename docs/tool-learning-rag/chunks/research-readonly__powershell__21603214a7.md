---
id: 21603214a7
task_type: research-readonly
tool: powershell
tool_detail: powershell Get-ChildItem -Filter <이름> 1회
confidence: 0.7
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [not-found, scoped-search, temp-root]
source_session: [20261110-1438/devin-16]
---

# Temp/외부 증거 루트의 존재 여부를 판정할 때

- 도구 후보: **powershell** (powershell Get-ChildItem -Filter <이름> 1회)
- 이유: 한 번의 targeted 검색으로 NOT_FOUND 확정 후 drop. 느슨한 regex 광역 검색은 잡음만 생산
- 피할 것: -match에 다수 키워드 OR 조건 광역 검색
- 근거를 보고한 분석: 20261110-1438/devin-16 (devin/FAILED)
- 증거: stdout L276-320 scorecard 잡음; L321-384 동일 검색 반복
