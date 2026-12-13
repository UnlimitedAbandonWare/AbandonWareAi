---
id: bfbf25e354
task_type: verification-judge
tool: rg
tool_detail: powershell exec (Get-Content -Tail + Select-String)
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [ack-check, channel, tail-grep]
source_session: [20261110-1438/devin-03]
---

# GROK_DOT_CHANNEL.md 등 채널에서 상대방 최신 ACK 유무를 판정할 때

- 도구 후보: **rg** (powershell exec (Get-Content -Tail + Select-String))
- 이유: tail 40줄로 최신성 제한 후 키워드 검색으로 ACK 라인 유무 판정; 전체 파일 정독 불필요해 토큰·시간 절약
- 피할 것: 채널 전체를 읽는 read — 수천 줄 규모에서 낭비
- 근거를 보고한 분석: 20261110-1438/devin-03 (devin/DONE)
- 증거: conversation.export:L1149 Get-Content -Tail 40; conversation.export:L1190 Select-String 'DRIFT_RUBRIC|NOTEPAD_DB|memory-pack|dot ->'
