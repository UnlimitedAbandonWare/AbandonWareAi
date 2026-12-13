---
id: f69f7be97d
task_type: verification-judge
tool: powershell
tool_detail: exec(powershell)
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [acl-denied, classpath, fallback-evidence, file-hash]
source_session: [20261110-1438/devin-04]
---

# 타 세션/타 사용자 JVM의 CommandLine·classpath가 Win32_Process ACL로 읽히지 않을 때

- 도구 후보: **powershell** (exec(powershell))
- 이유: Get-CimInstance가 null을 돌려줘도 빌드 산출물 class mtime ≤ PID start + Get-FileHash 동일성 + 직전 EVIDENCE의 canonical -cp로 동일 판정 가능 — 실제 이 우회로 DONE을 유지했다
- 피할 것: 관리자 권한 상승·우회 도구 — HOLD 위반이며 불필요
- 근거를 보고한 분석: 20261110-1438/devin-04 (devin/DONE)
- 증거: conversation.export:1119-1129 (cmdline unavailable); conversation.export:1310 (Get-FileHash); stdout.txt:5
