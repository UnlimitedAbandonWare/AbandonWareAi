---
id: ee2e7c0749
task_type: verification-judge
tool: devin
tool_detail: devin + detached spawn (Start-Process -RedirectStandard* -WindowStyle Hidden 또는 schtasks), spawn한 exec 세션 종료 후 STATUS 출력
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [detached-exit, dispatch, jvm-restart, timeout]
source_session: [20261110-1438/devin-11]
---

# dispatch 런이 서버나 JVM 같은 장수 프로세스를 재기동해야 할 때

- 도구 후보: **devin** (devin + detached spawn (Start-Process -RedirectStandard* -WindowStyle Hidden 또는 schtasks), spawn한 exec 세션 종료 후 STATUS 출력)
- 이유: 이 run은 작업을 12분에 DONE했지만 자식 JVM이 파이프를 잡아 devin.exe가 종료하지 못해 25분 hard kill, TIMEOUT_STOP_UNCONFIRMED가 됐다
- 피할 것: cmd /c Start-Meta-Display.bat를 세션을 닫지 않은 채 실행하고 종료 시도
- 근거를 보고한 분석: 20261110-1438/devin-11 (devin/TIMEOUT_STOP_UNCONFIRMED)
- 증거: verdict.txt: TIMEOUT_STOP_UNCONFIRMED; exit_code.txt: 124; conversation.export tail step47 12:15:37Z STATUS DONE; stdout.txt: cmd /d /c Start-Meta-Display.bat
