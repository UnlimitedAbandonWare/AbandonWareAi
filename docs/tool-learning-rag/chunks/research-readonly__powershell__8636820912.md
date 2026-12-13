---
id: 8636820912
task_type: research-readonly
tool: powershell
tool_detail: exec(powershell)
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [channel-append, concurrent-write, self-verify]
source_session: [20261110-1438/devin-06]
---

# 여러 에이전트가 공유하는 단일 파일(채널/로그)에 한 줄 append할 때

- 도구 후보: **powershell** (exec(powershell))
- 이유: [IO.File]::ReadAllText/WriteAllText + 쓰기 직후 바이트 tail 재검증이 필요 — 이번 세션에서 1차 append가 stray \r\n을 남겼고 검증 없이는 오염된 채 종료될 뻔했다
- 피할 것: 검증 없는 Add-Content/문자열 append — 경합 시 빈 줄·개행 오염을 놓친다
- 근거를 보고한 분석: 20261110-1438/devin-06 (devin/CHANNEL_DONE)
- 증거: conversation.export ~line 1449-1563: append → 바이트 tail 확인 → stray \r\n 제거 재작성; stdout.txt: 'Channel line is clean — exactly one line added by me'
