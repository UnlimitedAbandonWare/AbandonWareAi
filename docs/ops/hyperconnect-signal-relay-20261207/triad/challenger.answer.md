# 1. finding
task_received=SELFASK-TRIAD-44D03D27
Two concrete counterexamples break naive post-processing unless explicitly fenced: (C1) synchronous Stop-hook bursts (`invocationNum` firing twice within 0.6s or slow git scans exceeding the 5s hook timeout) and (C2) signal-publication commits or stale re-summaries falsely triggering recursive execution or fake `VERIFIED_PASS` promotion. Conversely, even when direct GPT Pro Web -> Antigravity push fails, Codex Desktop + DOT fallback restores exact SHA-256 checkout and execution receipts.

# 2. evidence
- Counterexample C1 (Stop-hook burst & timeout): `.agents/hooks.json:38` gives Stop handlers a 4-10s synchronous budget, and `scripts/ecosystem_synergy_quantifier.py:398` lacks `fullyIdle` and digest deduplication, causing duplicate Stop writes; therefore the new Stop handler must finish in `<500ms`, filter non-idle bursts by content digest, and fail-soft to `{}`.
- Counterexample C2 (stale summary / loop): `scripts/task_context.py:139` (`evidence_row`) and `scripts/agy_context_sentinel.py:655` (`reconcile_live_state`) prove that a 1-byte working-tree edit invalidates prior `VERIFIED_PASS` into `STALE_PASS`; re-summarizing old text without matching file SHA-256 bindings must never set `verifiedAtUtc`, and commits touching only `data/agent-handoff/` or `.ai-context/` (`scripts/git_publish_review.py:395`) must suppress new execution signals (`SIGNAL_COMMIT_LOOP_SUPPRESSED`).
- Counterexample C3 (superseded memory re-injection): `scripts/agy_context_sentinel.py:104` (`CANONICAL_TOMBSTONE_RULES`) blocks only 4 patterns, so the 40/30/20/10 composer must extend tombstone filtering to retired Neon, Groq, DuckDuckGo, cancelled live Jev, and superseded caps while preserving T0 user corrections.

# 3. uncertainty
- Windows scheduled task registration and external browser UI acknowledgement remain environment-dependent and must be tested via deterministic offline fixtures without fabricating live remote receipts.

# 4. recommended next check
Falsify both counterexamples in `scripts/test_awx_hyperconnect_relay.py` by asserting: (1) repeated Stop events with identical payload emit 1 record and `<500ms` runtime, (2) 1-byte target mutation demotes `VERIFIED_PASS` to `STALE_PASS`, and (3) signal-only commit payloads return `SIGNAL_COMMIT_LOOP_SUPPRESSED`.

stance: SUPPORT
evidence_tier: T1
