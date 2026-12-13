---
id: 89facaccfb
task_type: verification-judge
tool: powershell
tool_detail: powershell-exec (인자 따옴표 + 빌드 텍스트로 성공 판정)
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [nativecommanderror, powershell, quoting]
source_session: [20261110-1438/devin-11]
---

# Windows PowerShell에서 Gradle -P 속성 전달이나 2>&1 사용

- 도구 후보: **powershell** (powershell-exec (인자 따옴표 + 빌드 텍스트로 성공 판정))
- 이유: 따옴표 없는 -Pawx.*는 점에서 분리되고 2>&1 NativeCommandError는 성공을 exit 1처럼 보이게 한다
- 피할 것: 인용 없는 -P 인자와 종료코드만 믿는 판정
- 근거를 보고한 분석: 20261110-1438/devin-11 (devin/TIMEOUT_STOP_UNCONFIRMED)
- 증거: stdout.txt: PowerShell split -Pawx.splitBuildOutputs at the dot; exit 1 is NativeCommandError quirk
