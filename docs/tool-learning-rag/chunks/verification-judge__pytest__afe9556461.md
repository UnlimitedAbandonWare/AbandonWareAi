---
id: afe9556461
task_type: verification-judge
tool: pytest
tool_detail: pytest -q + tests.log tail/Select-String (F 마커 검색)
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [partial-output, pre-existing-failure, timeout]
source_session: [20261110-1438/devin-12]
---

# 파일 단위 타임아웃으로 잘린 pytest 출력에서 실패 신호를 복구할 때

- 도구 후보: **pytest** (pytest -q + tests.log tail/Select-String (F 마커 검색))
- 이유: W21이 TIMEOUT 문자열만 보고 놓친 ~6개 사전 실패를 partial output의 F 마커로 확인하고, 최근 커밋 무관함을 git log로 반증했다
- 피할 것: TIMEOUT을 실패 0건으로 간주하기
- 근거를 보고한 분석: 20261110-1438/devin-12 (devin/TIMEOUT)
- 증거: stdout.txt: 'test_awx_mcp_toolbox.py TIMEOUT again (240.03s) - partial output shows F failures'
