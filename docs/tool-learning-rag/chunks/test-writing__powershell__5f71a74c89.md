---
id: 5f71a74c89
task_type: test-writing
tool: powershell
tool_detail: exec + \ 선빌드 Add-Content 또는 [IO.File]::WriteAllText(UTF8 no-BOM)
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [channel-append, encoding, powershell, utf8]
source_session: [20261110-1438/devin-14]
---

# PowerShell 5.1에서 채널 로그나 UTF-8 문서를 append/rewrite할 때

- 도구 후보: **powershell** (exec + \ 선빌드 Add-Content 또는 [IO.File]::WriteAllText(UTF8 no-BOM))
- 이유: -Value 인라인 + 연결은 ParameterBindingException; WriteAllText no-BOM은 한글이 깨지지 않고 콘솔 mojibake와 파일 바이트를 구분 가능
- 피할 것: 인라인 문자열 연결·BOM 기본 인코딩
- 근거를 보고한 분석: 20261110-1438/devin-14 (devin/EXITED_UNVERIFIED)
- 증거: conversation.export:1052 (ParameterBindingException); conversation.export:1093 (\ 빌드 성공); conversation.export:2627 (WriteAllText no-BOM)
