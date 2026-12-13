---
id: 2810000189
task_type: python-tooling
tool: unittest-mock-sse-server
tool_detail: unittest mock SSE server
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [edge-cases, mock-server, sse, unittest]
source_session: [20261110-1438/devin-19]
---

# SSE 스트림의 stall/flood/silent-close/refused 같은 네트워크 엣지를 테스트해야 할 때

- 도구 후보: **unittest-mock-sse-server** (unittest mock SSE server)
- 이유: live 서버로는 재현 불가능한 엣지(이벤트 경계 버퍼 초과, 무응답 stall, refused)를 mock이 결정적으로 커버; 신규 9개 테스트 추가로 GREEN 달성
- 피할 것: live 서버만으로 검증 — 엣지 재현 불가, flaky, 유료 호출 위험
- 근거를 보고한 분석: 20261110-1438/devin-19 (devin/TIMEOUT_DONE_STOP_UNCONFIRMED)
- 증거: PROMPT.txt D2; REPORT.md 'LiveStreamProbeTests 9개 추가'; green.log 33/33 OK
