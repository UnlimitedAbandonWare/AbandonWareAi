---
id: 9dd685be8d
task_type: docs-rules
tool: python-script
tool_detail: python:json
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [jsonl, metadata, session-audit, summary-drift]
source_session: [20261110-1438/sol-07]
---

# 요약된 세션 보고를 근거로 모델·effort·오류 여부와 도구 선택 교훈을 분류할 때 사용한다.

- 도구 후보: **python-script** (python:json)
- 이유: 원본 JSONL의 turn_context와 도구 결과를 선택적으로 확인하면 medium effort와 복구된 validator 오류가 드러난다. digest의 무오류 요약과 입력의 ultra 표기를 그대로 신뢰할 수 없다.
- 피할 것: digest의 UNKNOWN 또는 최종 PASS 한 줄만으로 무오류·ultra 실행·실기기 성공을 확정하지 않는다.
- 근거를 보고한 분석: 20261110-1438/sol-07 (codex/UNKNOWN)
- 증거: %USERPROFILE%\.codex\sessions\2026\11\04\rollout-2026-11-04T21-38-26-01a1a691-5c7a-7aa3-a291-5f3bf02fe411.jsonl:10; %USERPROFILE%\.codex\sessions\2026\11\04\rollout-2026-11-04T21-38-26-01a1a691-5c7a-7aa3-a291-5f3bf02fe411.jsonl:59; %USERPROFILE%\.codex\sessions\2026\11\04\rollout-2026-11-04T21-38-26-01a1a691-5c7a-7aa3-a291-5f3bf02fe411.jsonl:68; C:\AbandonWare\demo-1\demo-1\src\data\agent-digest\20261104\codex_5f3bf02fe411.md:11
