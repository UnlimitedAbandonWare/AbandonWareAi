---
id: 4976ea6ba6
task_type: verification-judge
tool: http-probe
tool_detail: Invoke-WebRequest
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [http-status, invoke-webrequest, live-probe, powershell51]
source_session: [20261110-1438/devin-04]
---

# 라이브 루프백(127.0.0.1) HTTP 엔드포인트의 상태코드를 빠르게 실측해야 할 때

- 도구 후보: **http-probe** (Invoke-WebRequest)
- 이유: PS5.1에서 -UseBasicParsing -TimeoutSec + try/catch 한 명령으로 status·본문 길이를 확보 — 두 엔드포인트 200과 schemaVersion·phase까지 확인했다
- 피할 것: 브라우저 프리뷰·외부 MCP — 로컬 루프백에 과하고 '외부 API 0' 제약에 걸린다
- 근거를 보고한 분석: 20261110-1438/devin-04 (devin/DONE)
- 증거: conversation.export:1083 (Invoke-WebRequest /chat); stdout.txt:4 (/chat·auth 200 확인)
