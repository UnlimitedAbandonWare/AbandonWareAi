---
name: demo1-nova-focus
description: Use when implementing or fixing Nova Focus, the '노바' wake-word focused conversation on Conversate + Meta lens.
---
# Nova Focus — Codex digest of the pasted directive

Feature contract: existing Fold6 transcription + literal wake token `노바` opens Focus, submits each confirmed question once and accepts follow-ups during the configured idle window. Focus raw Q/A is ephemeral by default: bounded RAM only, cleared on close/scope change; durable acceptance metadata preserves idempotency without ChatMessage bodies. Existing legacy history is preserved but never automatically recalled or indexed. `recallEnabled` and `rememberFactsEnabled` default OFF and are independent; only explicitly selected/confirmed facts enter owner-scoped personal memory. This current contract supersedes the older persistent-Q/A instructions in the spec copies below. Mic/PCM and ordinary hints remain independent.
## Spec location and authority order

1. `agent-prompts/nova-focus/` — repo copies of the spec:
   - `Nova_Focus_Source_Modification_Instructions.md` — base contract (phases A–F, tests T01–T48, anchors E01–E28)
   - `Nova_Focus_Text_Flow_Addendum.md` — **supersedes** the base doc's §9 first-render timer and the §10.1/§10.2 *paged* answer display with the sequential typewriter flow
   - `Nova_Focus_Source_Evidence.md` — source anchors from the user's ZIP
2. Live user instructions and the current privacy contract above supersede historical spec copies. On code facts the **live repo source** wins.
3. Path mapping: ZIP `java/com/example/lms/...` → `main/java/com/example/lms/...`; ZIP `resources/...` → `main/resources/...`. Proposed names (`NovaFocusService`, `NovaWakeMatcher`, `ChatExecutionContext`, `display-focus-flow.js`, `NovaFocusProfile/Turn`) are **proposals** — reuse existing equivalents if present; do not assume they exist.
## Non-goals

No new mic/ASR/wake-word engine, no always-on listener, no auth/accounts, no second chat engine, no page-number UI for focus answers, no unrequested global model/provider changes or credential provisioning, no changes to general hint paging/TTL/`ld-*` settings, no new frameworks. Git follows AGENTS.md's conditional local-commit contract.
## Resume note (read before opening scope)

Two earlier sessions stalled at registration: journals `nova-focus-17795bf7`, `nova-focus-flow-263cc992` (`in_progress`, 0 events = liveness unknown, not done). Re-read actual files; do not restart scope blindly. Some implementation targets sit under **expired** leases (`main/java/com/example/lms/service/chatworkflow.java` = `rag-chat-path-gate-c3`, `conversatelocalcardgenerator.java` = `madwain-live-verify`): expired + `owner-evidence-needed` still blocks overlap — use `scoped-blocker-recovery` lease lifecycle (proven dead owner → `-Action recover`) or take non-overlapping work first; never delete or steal a lock. `.windsurf/rules/meta-rayban-display-runtime.md` still carries the superseded "do not change force-hint 180 s" lock — `AGENTS.md` (settings-driven display/generation knobs) wins over it.
## Must-pass gates (subset of T01–T48 + addendum)

T01 OFF→no focus side effects; T03 hints OFF + Nova ON works; T05 wake retraction zero-cost; T07 wake+question in one utterance; T10 multi-segment question submits once; T14 THINKING barge-in never cancels; T19 no auto-close during generation; T20 idle timer at `presentation_done` only; T22 close keeps mic/transcript; T25 close-vs-completion CAS; T27 read token cannot write; T30 poll side-effect-free; T34 one room per owner; T38 provider messages carry bounded context; T39 web-OFF recall; T45 lens keys drive focus display not hint pages; T48 full OFF regression. Addendum: 600-grapheme @80 ms never early-closes; no split graphemes; repeated snapshot = no replay/timer-slide; hidden→visible resumes mid-position without dumping backlog; expired answers stay dead.
## Guards that still apply

Work-ledger journal + checkpoint cycles; `source_edit_session` lease for app source; `demo1-source-edit-three-way-preflight` for app-source mutation; `AGENTS.md` model lock + `configs/api-routing.yaml` (no new/paid model without approval); no secrets in logs/tests; synthetic fixtures for verification; matching Close/Start wear BAT pair for live Java proof; `$demo1-goal-complete-stop` at acceptance.

## 상세 (references)

아래 섹션은 본 파일에서 이동됨(삭제 없음): `references/spec-details.md`

- ## Explicit Display settings work
- ## Contract checklist (the rules that make or break it)
- ## Phase order (spec §14 → repo steps)
- ## Live readiness (grokbot3 2026-10-09)
- ## Camera wake word (second wake, 2026-10-09)
