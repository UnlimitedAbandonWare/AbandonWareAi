# 1. finding
task_received=SELFASK-TRIAD-DOTRISK2H
Three adversarial counterexamples falsify naive risk reporting and ACK handling unless fenced: (C1) cross-session `APPLIED` and late-`READ` regression in `record_ack`, (C2) duplicate risk creation from timestamp/wording drift or normal idle/cooldown states, and (C3) unreached signals marked report-complete or infinitely retried.

# 2. evidence
- Counterexample C1 (ACK session & stage regression): `scripts/awx_hyperconnect_relay.py:530` hashes empty `session_ref` without `SAFE_ID_RE` validation, and `scripts/awx_hyperconnect_relay.py:546` overwrites `stage="APPLIED"` back to `"READ"` (`signalState="ACKNOWLEDGED"`) on a late `READ` or foreign session, whereas `scripts/agy_dot_relay.py:846` isolates receipts per `(system, sessionRef)`.
- Counterexample C2 (false-positive & duplicate risk inflation): `scripts/agy_context_sentinel.py:104` and `scripts/dot_api_fail_reporter.py:134` show that diagnostic timestamps, hash12 variations, normal session completion, `429` cooldown holds, and `INACCESSIBLE` external UI states cause alert storms unless `riskId` hashes `(scopeKey, anchorId, target, causeKey)` and normal/tombstoned states are suppressed.
- Counterexample C3 (premature completion vs retry storm): `scripts/test_jev_devtool_and_dot_alert_isolation.py:157` proves `STAGED_LOCAL_OUTBOX` (`UNCONFIRMED`) is distinct from user delivery; marking `SENT_UNCONFIRMED` as complete hides missed alerts, while retrying `DELIVERY_UNKNOWN_HELD` or `401/403/429` causes duplicate or forbidden calls.

# 3. uncertainty
- Live ChatGPT `UnlimitedAbandon DOT` UI user reach requires either a user-imported receipt or an open authenticated UI surface; local mock delivery must be tagged separately from `USER_REACHED` live proof.

# 4. recommended next check
Encode C1, C2, and C3 as deterministic unit tests in `scripts/test_awx_hyperconnect_relay.py` and `scripts/test_agy_dot_risk_guard.py`, including causal merge (`provisional` -> `confirmed`), P0 cap exemption, and restart state recovery.

stance: SUPPORT
evidence_tier: T1
