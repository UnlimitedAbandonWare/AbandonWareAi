---
id: 7173805135
task_type: research-readonly
tool: read
tool_detail: read
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [encoding, mojibake, powershell, verify-bytes]
source_session: [20261110-1438/devin-02]
---

# exec 콘솔에서 비ASCII가 깨져 보여 파일 손상 여부를 판단해야 할 때

- 도구 후보: **read** (read)
- 이유: Get-Content의 ANSI 디코딩은 UTF-8 정상 파일도 mojibake로 보여준다 — read 도구가 실제 바이트를 보여 오판·불필요 재작성을 막았다
- 피할 것: 콘솔 출력만 근거로 파일을 재작성(이미 정상인 파일을 망가뜨릴 수 있음)
- 근거를 보고한 분석: 20261110-1438/devin-02 (devin/DONE)
- 증거: conversation.export:1827-1835 (Get-Content mojibake); conversation.export:1856,1872,1895 (read로 UTF-8 정상 확인)
