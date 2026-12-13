---
id: 86301c66e5
task_type: verification-judge
tool: get-filehash-sha256-post
tool_detail: Get-FileHash SHA256 post-image 비교
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [byte-identical, evidence, recheck, sha256]
source_session: [20261110-1438/devin-07]
---

# 이전에 검증된 패치를 재증명(recheck)할 때

- 도구 후보: **get-filehash-sha256-post** (Get-FileHash SHA256 post-image 비교)
- 이유: staging post-image 해시가 이전 증거(wave28 기록값)와 전부 일치하면 byte-identical로 전면 재검증을 대체하는 강한 근거가 된다
- 피할 것: 해시 없이 '같다'고 주장만 하는 보고
- 근거를 보고한 분석: 20261110-1438/devin-07 (devin/CHANNEL_DONE)
- 증거: conversation.export:1607 staging post-image 해시 수집; stdout.txt:9 해시 전부 일치
