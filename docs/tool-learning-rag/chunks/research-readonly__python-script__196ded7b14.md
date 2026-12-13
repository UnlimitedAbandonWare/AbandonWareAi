---
id: 196ded7b14
task_type: research-readonly
tool: python-script
tool_detail: script:python -B + sqlite3
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [codex-logs, session-audit, sqlite, stall-classify, wal-aware]
source_session: [20261110-1438/devin-01]
---

# Codex 세션의 turn 수·토큰·압축·정체 원인을 감사할 때

- 도구 후보: **python-script** (script:python -B + sqlite3)
- 이유: ~/.codex/logs_2·queue_1·memories_1 sqlite에 ro 질의하면 turn/token/jobs/queued_items를 집계 쿼리 한 번에 얻어 입력 기아 vs 크래시·한도·압축을 확정할 수 있다.
- 피할 것: 수MB jsonl 세션 export 통독 — 느리고 필드 노이즈(예: auto_compact_scope_limit를 압축 이벤트로 오독)에 취약.
- 근거를 보고한 분석: 20261110-1438/devin-01 (devin/DONE)
- 증거: runs/20261104-204158_..._bd0b09d8/conversation.export (exec sqlite3 인라인 스크립트 3회); runs/20261104-204158_..._bd0b09d8/stdout.txt:6-9
