# 1. finding
task_received=SELFASK-TRIAD-DOTRISK2H
Direct editing of `scripts/agy_dot_relay.py` or `scripts/agent_signal_bus.py` or blind merging of existing 30m/60m Windows scheduled tasks must be rejected because active foreign leases and distinct task purposes would cause write collisions and operational breakage.

# 2. evidence
- `data/agent-handoff/dot-agy-relay/ledger.json:1` and active scope lease `62d3e95c6563409187b1e0cfd514162d` hold live ownership on `scripts/agy_dot_relay.py:1`, `scripts/agent_signal_bus.py:1`, and `scripts/agy_fleet_hook.py:1`, requiring strict read-only composition rather than in-place mutation.
- `var/devin-orchestrator-cutover-20261116/documentation_run.py:15` (`AWX-DevinDocumentationRefresh`, 30m), `scripts/rationale_hub/run_hourly.ps1:19` (`GrokBot-RationaleHourly`, 1h), `scripts/pc_audit/audit.py:38` (`DEMO1PcAudit`, 30m), and `scripts/dot_autonomy_tick.ps1:18` (`DEMO1-DOT-Bounded-Autonomy`, 10m) serve distinct non-DOT-risk purposes and must remain untouched.
- `data/agent-handoff/orchestra/inbox/agy/313760c31ab2.json:22` confirms that external cloud DOT UI has zero `READ`/`APPLIED` receipts (`liveCrossProductVerified=false`), blocking any false claim of live external schedule modification.

# 3. uncertainty
- Existing untracked working-tree deletions observed in Git metadata lack confirmed author provenance and must be classified as `UNCONFIRMED` (conditional `P0`) rather than confirmed data loss.

# 4. recommended next check
Verify `agent_scope_lease.py check` returns `conflictingLeaseCount=0` on all declared write targets and confirm all existing unrelated scheduled tasks retain identical triggers and states after `AWX-DOT-RiskCheck-2H` registration.

stance: SUPPORT
evidence_tier: T1
