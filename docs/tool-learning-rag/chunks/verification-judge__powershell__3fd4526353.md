---
id: 3fd4526353
task_type: verification-judge
tool: powershell
tool_detail: script:Close-Meta-Display.bat + Start-Meta-Display.bat + Verify bats + 기존 run-smoke.ps1 재사용
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [live-verify, restart, reuse-bats]
source_session: [20261110-1438/devin-11]
---

# demo-1 18180 재기동과 Verify/smoke 실증이 필요한 라이브 검증

- 도구 후보: **powershell** (script:Close-Meta-Display.bat + Start-Meta-Display.bat + Verify bats + 기존 run-smoke.ps1 재사용)
- 이유: 당일 데일리체크가 같은 쌍으로 검증한 절차이며 재사용으로 모든 Verify exit 0과 증거 JSON을 확보했다
- 피할 것: 손코딩 HTTP 호출이나 generic ForceRestart (wear 런타임은 보호되어 멈추지 않음)
- 근거를 보고한 분석: 20261110-1438/devin-11 (devin/TIMEOUT_STOP_UNCONFIRMED)
- 증거: stdout.txt: daily check used run-smoke.ps1, reuse it; conversation.export: Start-RAG bakes -ForceRestart -DevWatch, wear protected
