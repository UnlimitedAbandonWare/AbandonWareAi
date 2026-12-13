---
id: 32f66b7c0a
task_type: config-ops
tool: gradle-focused
tool_detail: gradle-focused
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [argument-quoting, gradle, powershell]
source_session: [20261110-2246/sol-02]
---

# PowerShell에서 Gradle 속성이 태스크 이름으로 잘못 해석되면 빌드 호출 인자를 먼저 점검한다.

- 도구 후보: **gradle-focused** (gradle-focused)
- 이유: 첫 compileJava는 .splitBuildOutputs=true 태스크 오류로 실패했고, 속성 인자를 인용한 재호출은 60초에 성공했다.
- 피할 것: 인자 전달 오류를 Java 소스 결함으로 보고 코드를 수정하지 않는다.
- 근거를 보고한 분석: 20261110-2246/sol-02 (devin/PARTIAL)
- 증거: %USERPROFILE%/grokbot-tools/devin-dispatch/runs/20261103-091154_PASTE_DEVIN_dailylive-0907_20261103_c3f02e50/conversation.export:1405; %USERPROFILE%/grokbot-tools/devin-dispatch/runs/20261103-091154_PASTE_DEVIN_dailylive-0907_20261103_c3f02e50/conversation.export:1645; %USERPROFILE%/grokbot-tools/devin-dispatch/runs/20261103-091154_PASTE_DEVIN_dailylive-0907_20261103_c3f02e50/stdout.txt:1
