---
id: 5b69e36b1d
task_type: verification-judge
tool: http-probe
tool_detail: powershell Get-NetTCPConnection + Invoke-WebRequest GET /
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [live-gate, pid-check, read-only]
source_session: [20261110-1438/devin-05]
---

# 읽기 전용 제약에서 live 포트 프로브 전에 프로세스 동일성과 서버 UP을 증명해야 할 때

- 도구 후보: **http-probe** (powershell Get-NetTCPConnection + Invoke-WebRequest GET /)
- 이유: 리스너 PID before/after 일치로 재시작 없음을 증명하고, 200 게이트로 후속 유료 call 낭비를 막는다
- 피할 것: 증상 호전을 위해 프로세스 kill/재시작(스코프 위반이며 타 레인과 충돌)
- 근거를 보고한 분석: 20261110-1438/devin-05 (devin/CHANNEL_DONE)
- 증거: conversation.export:1083; stdout.txt:8
