---
id: 89da12e6fe
task_type: test-writing
tool: codex-sol-ultra
tool_detail: script:work_journal.py open → source_edit_session.ps1 begin → codex_work_checkpoint.py assess/begin→seal→verify→finish →
confidence: 0.8
confidence_kind: heuristic
n_reporting_sources: 1
n_sessions: 1
tags: [checkpoint, lease, ledger, work-journal]
source_session: [20261110-1438/devin-14]
---

# demo-1 dispatch run에서 파일 변경이 포함된 모든 작업

- 도구 후보: **codex-sol-ultra** (script:work_journal.py open → source_edit_session.ps1 begin → codex_work_checkpoint.py assess/begin→seal→verify→finish →)
- 이유: preimage 보존·scope 등록·lease 충돌 방지·검증 ref 연결이 규약; end에는 -OwnerId/-TaskId, close에는 --result verified(enum)가 필요해 에러 메시지로 즉시 보정 가능
- 피할 것: git 기반 백업/커밋 — 금지 목록
- 근거를 보고한 분석: 20261110-1438/devin-14 (devin/EXITED_UNVERIFIED)
- 증거: conversation.export:1577 (journal open); conversation.export:1661 (lease begin); conversation.export:1882 (checkpoint begin); conversation.export:2590 (end -OwnerId/-TaskId); conversation.export:2663 (close --result verified)
