# 1. finding
task_received=SELFASK-TRIAD-DOTRISK2H
Composing a file-disjoint risk judgment, deduplication, and 2-hour KST incremental check engine (`scripts/agy_dot_risk_guard.py` + `scripts/agy_dot_risk_schedule.ps1`) alongside a minimal parent-lineage and session-bound ACK patch in `scripts/awx_hyperconnect_relay.py` satisfies `DOT-A-01..03` without touching foreign-leased relay files.

# 2. evidence
- `scripts/awx_hyperconnect_relay.py:482` (`_stage_codex_relay`) invokes `orchestra_signal.py new --continuation` without `--parent`, causing `scripts/orchestra_paste.py:158` (`check_current_continuation`) to mark same-task parentless revisions (`data/agent-handoff/orchestra/inbox/codex/a5c7923bfa2b.json:15` and `data/agent-handoff/orchestra/inbox/codex/d8a440c1c299.json:15`) as `ambiguous`.
- `scripts/orchestra_signal.py:538` (`cmd_link`) preserves original IDs via `identityParentId` while linking `parentId` and `children`, enabling lossless lineage repair and clean rev-to-rev chaining.
- `scripts/dot_api_fail_reporter.py:120` (`compute_incident_id`) and `scripts/risk_tier_oracle.py:151` (`classify_path_risk`) provide deterministic cause-anchored hashing and path risk tiers without creating a new telemetry daemon.
- `scripts/doc_maintenance_schedule.ps1:89` and `scripts/pc_audit/audit.py:38` establish the repository's KST timezone check, non-elevated `Limited` `MultipleInstances=IgnoreNew` scheduled task pattern, and silent-when-unchanged incremental check loop.

# 3. uncertainty
- External ChatGPT `UnlimitedAbandon DOT` cloud UI scheduled tasks cannot be read or modified directly by local CLI and must remain `INACCESSIBLE` / `PARTIAL` unless delegated via a single-setting Codex Computer-Use handoff with verified readback receipt.

# 4. recommended next check
Run `python -B -m unittest scripts/test_awx_hyperconnect_relay.py scripts/test_agy_dot_risk_guard.py` verifying Orchestra parent chaining, session-bound monotonic ACK, 2h O(delta) suppression, and 7-field Korean report validation.

stance: SUPPORT
evidence_tier: T1
