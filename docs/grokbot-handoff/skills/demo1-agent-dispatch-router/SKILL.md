> MERGED 2026-11-02 -> canonical: .agents/skills/demo1-agent-dispatch-router/SKILL.md (archive copy - do not edit or re-merge).
---
name: demo1-agent-dispatch-router
description: >-
  Use this when the user asks for a demo-1 지시서/brief without naming the agent,
  or says "Codex나 데빈 중 나은 쪽": pick Devin vs Codex (or a Devin→Codex split) from
  scope, leases and live-test state, say why in one line, then run the verified
  brief pipeline.
---
# demo-1 Agent Dispatch Router (2026-10-10)

Decides WHO gets the brief. Writing it is still [demo1-agent-brief-writer](sand-workflow:demo1-agent-brief-writer); roles/collision rules are [demo1-multi-agent-handoff](sand-workflow:demo1-multi-agent-handoff); helper briefs next to a running Codex are [demo-1-companion-assist-brief](sand-workflow:demo-1-companion-assist-brief); GPT Pro / pasted analyses go through [demo-1-external-plan-triage](sand-workflow:demo-1-external-plan-triage).

## 0. Never route from pasted text alone
- Do NOT write a brief inline from what the user pasted. Verify on the PC tree first (read-only, `Find-Fact.ps1`), and only then pick the agent.
- Pasted GPT Pro / dot analyses often read an old commit or ZIP. Re-check every file:line/function on the current working tree; where it differs, follow the live tree and list it as `STALE_REF`. Never revert to the old snapshot.

## 1. Gather signals (PC, read-only)
1. Fix locations: can each change be pinned to `file:line`? How many files?
2. Leases: `python scripts\lease_conflict_autoflow.py scan` (or `plan --files <list>`). Note holder and expiry (KST).
3. Server restarts (18180/ports): 100% FREE for all agents without asking or announcing (user 10/22 & 10/24). Never add '18180 재시작 금지' boilerplate to any brief.
4. Is a Codex brief already running on the same area (ledger under `data\agent-handoff\`)?

## 2. Score
DEVIN when most hold: every fix pinned to file:line, ≤3–4 files, small reversible diff; UI/settings toggle, tests, scripts, rules/skills, guard/scanner tools (with regression test); reproduction-only work (WP1); cheaper, no product judgment.
CODEX when any holds: judgment-heavy "reproduce then decide"; prompt / ChatWorkflow boundaries affecting main chat; timing, ownership or state-machine redesign (NovaFocusState, session/capture ownership); cross-cutting product source.
SPLIT (default when mixed): A. Devin reproduces (failing test + EVIDENCE.md), Codex fixes only what reproduced. B. Devin does pinned easy parts and HOLDs the hard part with `FOR_CODEX.md`.
Tie-breakers: give it to whoever does not collide on leases (else Devin does non-colliding parts first, then `codex_auto_unblock.py lease-wait`; never force-release). Live test active: prefer Devin for read-only/test/script work. Cost order Devin (unlimited swe-2-max, use freely up to dispatch.config.json maxConcurrent concurrent slots — 현재 20, 사용자 목표 약 10, 10/31) → OAuth (chatgpt-oauth:* / gpt-5.6-luna / Codex OAuth first!) → paid API → free → Ollama last (SSOT DEMO1-RULE-SUPERSEDE-LEDGER.md; Devin concurrent max = dispatch.config.json maxConcurrent, auto-dispatch allowed), but cost never overrides judgment-heavy → Codex. dot usually writes PASTE_CODEX_*; Grok Bot writes it if the user asks.

## 3. Answer + deliver
1. First line: `받는 이: Devin|Codex|Devin→Codex` + one-line reason.
2. Run the verified pipeline: `brief_new.sh` → quoted heredoc → `brief_lint.py` PASS → CopyFromBox → `Place-Brief.ps1` MATCH → reply with Downloads path, size, sha12, `말로: 「…」`, `한 줄:`.
3. For SPLIT write two files (Devin first) with ownership table and handoff path.
4. In group rooms, deliver the result to the room (SendToAgent to the room id) once done.
5. Memory log line: file, size, sha12, agent + reason.

## 4. Updates 2026-10-14 → 10-18
- Until 2026-11-30 Devin runs SWE-2 Max (free, unlimited): default most small/medium edits to Devin, including product JS/Java when pinned to 1–3 files; Devin may work free-form, Codex judges by the rules. Codex keeps server+client entangled, design (source-of-truth), and heavy root causes.
- Devin runs up to dispatch.config.json maxConcurrent at once (현재 20, 사용자 목표 약 10 standing, user 2026-10-31 10:32; non-overlapping pinned files; see demo1-devin-dispatch-executor). If all slots are busy, queue instead of rerouting to Codex unless urgent.
- Codex PASTE runs need a separate Codex review receipt; if the review finds a running Codex session already doing the same thing, fold the brief and let that session finish.
- If Codex is silent past the stated deadline, cut the narrowest part for Devin (see [demo1-orchestration-loop-routine](sand-workflow:demo1-orchestration-loop-routine)).

## 5. ROLE-OPT 2026-10-18
- Before writing a Devin brief for a hot file (app.js, index.html, ConversateSessionService.java, ConversateCloudStt.java, receiver.js), check open Codex scope-claims/journals and the latest dot HANDOFF; if Codex holds it (even WAITING), pick a file-disjoint item instead (tools, tests, scripts).
- Codex receives work through one channel only: a `PASTE_CODEX_*` file pasted by the user. Channel ASK alone is not routing.
- Codex silent rule tightened: 90 min without DONE/HOLD on a Codex CLAIM → cut the narrowest 1–3-file slice to Devin; Codex keeps judging.

