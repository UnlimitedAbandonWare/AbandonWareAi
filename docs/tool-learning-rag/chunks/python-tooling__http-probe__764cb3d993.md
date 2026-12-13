---
id: 764cb3d993
task_type: python-tooling
tool: http-probe
tool_detail: script:stardust_stream_audit.py --probe-live-stream (또는 동등한 경량 HTTP 프로브)
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [api-spend-guard, free-verification, live-probe, sse]
source_session: [20261110-1438/devin-19]
---

# 외부 유료 API 호출 금지 상태에서 live 18180 엔드포인트 연결성/진단 출력을 검증해야 할 때

- 도구 후보: **http-probe** (script:stardust_stream_audit.py --probe-live-stream (또는 동등한 경량 HTTP 프로브))
- 이유: 잘못된 메서드(GET)와 빈 body(POST {})로 405/400을 받아 엔드포인트 도달+거절 분류를 provider 호출 0으로 증명 가능; 3초 timeout 예산으로 bounded
- 피할 것: 정상 prompt로 실스트림 전송 — 유료 provider 호출 발생, 금지 규칙 위반
- 근거를 보고한 분석: 20261110-1438/devin-19 (devin/TIMEOUT_DONE_STOP_UNCONFIRMED)
- 증거: data/agent-handoff/devin-stream-audit-live-probe-trigger-20261109-1950/live-probe.log (HTTP_STATUS 405/400, elapsedMs 907/406)
