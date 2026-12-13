---
id: ce622b1afb
task_type: research-readonly
tool: rg
tool_detail: grep
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [file-line-mapping, inventory, ripgrep]
source_session: [20261110-1438/devin-02]
---

# 리포 전체에서 특정 URL/문자열의 생성·참조 지점을 전수 인벤토리할 때

- 도구 후보: **rg** (grep)
- 이유: ripgrep 스윕으로 39곳을 file:line으로 먼저 매핑하고 hit만 정독 — 36스텝 8.1분 완주로 비용 최소
- 피할 것: 후보 파일을 read로 전수 정독(토큰·시간 낭비)
- 근거를 보고한 분석: 20261110-1438/devin-02 (devin/DONE)
- 증거: conversation.export grep tool_calls 다수(L1001-1712); stdout.txt:4 (11 생성 + 32 문서 매핑)
