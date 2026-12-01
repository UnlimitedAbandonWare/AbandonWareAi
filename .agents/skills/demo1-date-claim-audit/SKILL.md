---
name: demo1-date-claim-audit
description: "Use to audit repo docs, skills, rules and handoffs for hard-coded date, issuer, expiry, promotion-deadline or version claims that may be stale against the current SSOT truth (user-dated decisions, live diagnosis); output is a proposal-only file:line table — never auto-apply · 날짜 주장 감사"
---

# demo1 Date Claim Audit

Audit live repo text for embedded factual claims with dates (end dates, cert issuers/expiry, promo deadlines, "until/through" assertions) and classify each against the current truth source. Proposal-only: the run never edits originals — an apply needs its own brief with backup-first.

## Boundary — route elsewhere when the ask is really

- Vendor API shape / Ollama inventory drift vs live -> `demo1-api-spec-drift-guard` (external truth source; this skill audits repo-internal assertions).
- Deadline/scope judgment for a task -> `demo1-deadline-scope-guard`.
- Re-reading spec variables before a patch -> `demo1-mutable-spec-policy`.
- Semantic overlap of skills/rules -> `demo1-adaptive-rule-lab`.
- Stale task/scope claims or unclaimed edits -> `agent-session-watchdog` parallel-lane preflight (`codex_parallel_preflight.py`).

## Method

1. Fix the truth first, in writing: user-dated decisions in `data/agent-handoff/DOT_MEMORY_PACK.md` + channel DECISION lines beat docs; a timestamped live diagnosis (e.g. cert probe) beats narrative memory. Record `truth = <claim> (<source>, <when>)` for every claim class before scanning.
2. Pick the pattern set for the ask and keep it in the report so the audit is reproducible (examples: `(?i)swe-?2`, `zerossl|let's encrypt`, `2026-11-20|11-20`, `through (October|November)`, `date\(2026`, `(?i)cert|인증서`).
3. Scan live surfaces only: `docs/agents-rules`, `docs/grokbot-handoff`, `.agents/skills`, `AGENTS.md`, `data/agent-handoff/DOT_MEMORY_PACK.md`, `data/agent-handoff/**/HANDOFF*.md` — excluding `*.bak*` and `_bak_archive_*` from live counts; `.bak`/archive hits go in their own section.
4. Classify every hit with `file:line` + quoted line:
   - **STALE-live** — contradicts current truth; write the proposed replacement text, DO NOT apply.
   - **STALE-bak** — archived/backup copy; standard policy leaves baks, list for completeness only.
   - **NOT-stale** — already corrected, an incident/evidence date, or a mechanism name (e.g. ZeroSSL as ACME fallback), no action.
5. Distinguish claim vs record: a log line recording a past state ("INFO x expires y (manage-0115)") is history — propose an appended `-> SUPERSEDED <diag>` annotation, never a rewrite.
6. Report shape (prototype = `data/agent-handoff/devin-date-claims-audit-261101c/REPORT.md`): VERDICT line first, then Scope scanned / Truth / A. STALE-live / B. live-correct confirmations / C. STALE-bak / D. adjacent wrong-date class / E. NOT-stale / Notes. No auto-apply; apply = separate brief.

## Why it exists

ZeroSSL cert + swe-2 11/01-class corrections ran as ad-hoc audits for 4 consecutive dispatch batches (rules-date-fix-1715, skills-promo-apply, date-claims-audit-261101c, skills-date-fix-261101d). This skill fixes the repeatable procedure.