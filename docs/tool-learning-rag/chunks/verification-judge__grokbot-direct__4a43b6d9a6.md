---
id: 4a43b6d9a6
task_type: verification-judge
tool: grokbot-direct
tool_detail: read-tool로 이전 REPORT.md·FOR_GROK.md·probe 스크립트 병렬 선독
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [baseline-first, parallel-read, recurring-task]
source_session: [20261110-1438/devin-05]
---

# baseline 비교가 요구되는 반복 관측 작업을 시작할 때

- 도구 후보: **grokbot-direct** (read-tool로 이전 REPORT.md·FOR_GROK.md·probe 스크립트 병렬 선독)
- 이유: 분류 규칙과 관례(creds mtime 기록 방식 등)를 미리 알아야 산출물 형식이 이전 run과 호환돼 DELTA가 성립한다
- 피할 것: baseline 미확인 상태로 프로브부터 실행(표기·분류 불일치로 비교 불가)
- 근거를 보고한 분석: 20261110-1438/devin-05 (devin/CHANNEL_DONE)
- 증거: conversation.export:969; conversation.export:1054
