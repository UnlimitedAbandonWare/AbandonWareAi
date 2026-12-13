---
id: b9c93bf150
task_type: config-ops
tool: python-script
tool_detail: script:Verify-RAG.bat
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [freshness, runtime, verification]
source_session: [20261110-2246/sol-02]
---

# 컴파일 성공 후 최신 코드가 실행 중인지 판정해야 한다.

- 도구 후보: **python-script** (script:Verify-RAG.bat)
- 이유: compileJava 성공과 HTTP 200에도 freshness가 stale-candidate로 실패하여 이전 JVM 실행을 구분했다.
- 피할 것: 컴파일 성공이나 페이지 HTTP 200만으로 배포 완료를 선언하지 않는다.
- 근거를 보고한 분석: 20261110-2246/sol-02 (devin/PARTIAL)
- 증거: %USERPROFILE%/grokbot-tools/devin-dispatch/runs/20261103-091154_PASTE_DEVIN_dailylive-0907_20261103_c3f02e50/conversation.export:1645; %USERPROFILE%/grokbot-tools/devin-dispatch/runs/20261103-091154_PASTE_DEVIN_dailylive-0907_20261103_c3f02e50/conversation.export:1951
