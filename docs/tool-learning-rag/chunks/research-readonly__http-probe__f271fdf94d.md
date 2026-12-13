---
id: f271fdf94d
task_type: research-readonly
tool: http-probe
tool_detail: Invoke-WebRequest -Method Head
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [bounded-calls, head-request, live-probe]
source_session: [20261110-1438/devin-02]
---

# 라이브 URL의 도달 가능성·상태를 호출 cap 안에서 실측해야 할 때

- 도구 후보: **http-probe** (Invoke-WebRequest -Method Head)
- 이유: URL별 HEAD 1회로 상태+바이트를 기록 — /assets/g2-hub/ 디렉터리 404 실측이 패치 설계(목적지 index.html)를 바꿨다
- 피할 것: 추정으로 URL 상태를 주장하거나 cap 초과 재시도
- 근거를 보고한 분석: 20261110-1438/devin-02 (devin/DONE)
- 증거: conversation.export:1628 (4-URL HEAD 스크립트); stdout.txt:7,9 (404 발견, live calls 4/4)
