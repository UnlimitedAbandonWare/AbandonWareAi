---
id: d22beb6ab8
task_type: verification-judge
tool: pytest
tool_detail: %TEMP% 스테이징 미러 (Copy-Item) + staging 내 git apply/pytest/PS1
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [read-only-lane, reproduce, staging, temp-mirror]
source_session: [20261110-1438/devin-07]
---

# 읽기 전용 레인인데 apply와 테스트 재현까지 증명해야 할 때

- 도구 후보: **pytest** (%TEMP% 스테이징 미러 (Copy-Item) + staging 내 git apply/pytest/PS1)
- 이유: 라이브 sha before==after를 유지하면서 baseline RED→apply→GREEN 전 과정을 실제로 재현할 수 있다
- 피할 것: 라이브 트리에서 직접 apply/test 실행
- 근거를 보고한 분석: 20261110-1438/devin-07 (devin/CHANNEL_DONE)
- 증거: conversation.export:1201 staging mirror 생성; conversation.export:1423 staging에서 git apply exit 0; stdout.txt:8
