---
id: 3de7ee950d
task_type: debug-rootcause
tool: read
tool_detail: read
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [contract-test, minimal-diff, pinned-literal]
source_session: [20261110-1438/devin-10]
---

# 계약 테스트가 리터럴 호출문을 pin한 함수를 감싸는 패치를 할 때

- 도구 후보: **read** (read)
- 이유: 수정 전 pin 어서션(assertIn 리터럴)을 확인해야 리터럴을 지우지 않고 try/catch로 감싸는 최소 diff를 선택할 수 있다
- 피할 것: 호출문 rename/inline 또는 복사 헬퍼 생성 — 핀 테스트를 깬다
- 근거를 보고한 분석: 20261110-1438/devin-10 (devin/PARTIAL)
- 증거: scripts/test_no_gpu_launcher_contract.py:55-88; scripts/start_rag_stack.ps1:400-401
