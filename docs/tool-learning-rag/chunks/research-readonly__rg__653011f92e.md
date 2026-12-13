---
id: 653011f92e
task_type: research-readonly
tool: rg
tool_detail: rg
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [avoid-broad-listing, file-discovery, handoff-tree, rg]
source_session: [20261110-1438/devin-16]
---

# data/agent-handoff 같은 거대 트리에서 이름 있는 산출물을 찾을 때

- 도구 후보: **rg** (rg)
- 이유: rg --files | rg <이름> 한 방이면 끝. Get-ChildItem -Recurse 광역 리스팅은 출력이 잘려 11회 반복해도 못 읽음
- 피할 것: Get-ChildItem -Recurse | -match (수백 파일 리스팅)
- 근거를 보고한 분석: 20261110-1438/devin-16 (devin/FAILED)
- 증거: stdout.txt L386-737 동일 명령 11회 반복; L447 Searching ...native-polish... in .\data\agent-handoff 로 위치 확정
