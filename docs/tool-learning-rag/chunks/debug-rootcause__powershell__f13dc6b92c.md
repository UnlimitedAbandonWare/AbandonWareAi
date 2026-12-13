---
id: f13dc6b92c
task_type: debug-rootcause
tool: powershell
tool_detail: powershell-exec
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [elevation, refused-13, restart, windows-il]
source_session: [20261110-1438/devin-10]
---

# 다른 권한 수준(elevated)이 소유한 장기 프로세스/포트를 비상승 셸에서 재시작해야 할 때

- 도구 후보: **powershell** (powershell-exec)
- 이유: whoami/IL과 소유 프로세스의 CommandLine 가독성을 먼저 확인하면 REFUSED-13이 설계상 결정론적임을 알 수 있고, 불가능한 kill을 재시도하는 대신 정확한 'still elevated' 판정으로 간다
- 피할 것: Stop-Process -Force 재시도, 임의 PID 대량 kill, 우회 권한 상승 시도
- 근거를 보고한 분석: 20261110-1438/devin-10 (devin/PARTIAL)
- 증거: runs/20261102-212651_PASTE_DEVIN_launcher-asr-gate-2115_20261102_172ec3d4/stdout.txt:14
