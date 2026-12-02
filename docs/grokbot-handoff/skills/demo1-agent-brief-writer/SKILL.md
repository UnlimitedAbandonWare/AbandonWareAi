---
name: demo1-agent-brief-writer
description: >-
  Use this when the user asks for a copy-paste task brief (지시서/PASTE) for Codex,
  Devin, Clean (Cline/킴미), Grok CLI, agy or GPT Pro on AbandonWare demo-1, or
  wants an existing brief rewritten, split by agent, resumed or shortened.
---
# demo-1 Agent Brief Writer (v2, 2026-10-04)

Briefs are pasted cold into another agent. Korean prose; paths, symbols, commands and status words stay English.

## 0. Before writing (Self-Ask first)
1. Root is `C:\AbandonWare\demo-1\demo-1\src` on DESKTOP-M5NOV6K. Rule file is lowercase `agents.md`; status doc `docs\PROJECT_STATUS.md`.
2. Self-Ask: what is requested · what proves current behavior · what is ambiguous · what must not change · smallest seam.
3. Verify every fact on the live PC tree with `file:line` before writing it (machine Shell):
   `powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\nninn\grokbot-tools\Find-Fact.ps1 -Pattern '<regex>' [-Include '*.java'] [-Sub '<subdir>'] [-Max 30]`
   It prints `rel\path:line: text` plus HEAD. Unverified guesses are written as "확인 필요".
4. Extend existing seams (scripts, `.agents\skills`, ledgers under `data\agent-handoff\`); never a parallel stack.
5. Roles: Codex = product source; Devin / Grok CLI / Clean / agy = tools, scripts, rules, verification; GPT Pro = attachment analysis draft. If agents share files, add an ownership table.

## 1. Skeleton
`bash /workspace/tools/brief_new.sh <CODEX|DEVIN|GROK|CLEAN|GPTPRO|AGY> <topic> [yyyymmdd]`
creates `/workspace/briefs/PASTE_<AGENT>_<topic>_<date>.txt` with the fixed order:
[ANTI-STOP] → 첫 명령 Set-Location + 환경 → 0 한 줄 목표 → 1 확인된 사실 (file:line, KST, HEAD) → 공통 규칙 (ledger `data\agent-handoff\<agent>-<topic>-<8hex>\`, lease `source_edit_session.ps1 -Action begin/end`, 수정 허용 = budget, 변경 금지) → 작업 단계 → HOLD → ASK_ONCE → 절대 금지 → Acceptance (NOT_RUN) → 보고 형식 (first line `외부 API:`) → [ANTI-STOP].
- Devin only: one deduplicated `@skill` line on top (core 9 + topic skills that really exist in `.agents\skills`). No @skill line for Codex / Grok / GPT Pro.
- Codex: [ANTI-STOP] is mandatory; after editing its goal file, give a one-line nudge.
- Grok CLI: G0–G9, outputs in `var\codex-assist-<topic>\`, new files only, `.grok\rules` pointer ≤5 lines.
- Clean: read-only or inside its lease (it runs on the original tree).
- GPT Pro ZIP work: use the `demo-1 GPT Pro ZIP Work Brief` skill.

## 2. Fixed policy lines
- Cost order: Devin(swe-2-max unlimited) → OAuth(chatgpt-oauth:* / gpt-5.6-luna / Codex OAuth first, user 10/24 quota-first) → paid external API → free → local Ollama last (SSOT demo-1 docs/agents-rules/DEMO1-RULE-SUPERSEDE-LEDGER.md; Codex effort default high, ultra only for judge/deep root-cause; Devin concurrent max = dispatch.config.json maxConcurrent, 현재 20 — 사용자 목표 약 10, 10/31). A live-call cap per brief (≈25 for a full browser self-check), no retry on 401/403/429, root cause at the top of the report, mock ≠ live.
- Scope budget: small (≤3 files, ≤300 lines) reversible files on the cause chain may be added AUTO with a SCOPE_EXPAND record unless forbidden or foreign-leased. Conservative = apply + checkpoint.
- Protected files: Acceptance says "이 세션이 보호 파일에 쓴 횟수 = 0, 다른 변경은 EXTERNAL_DRIFT", never "hash unchanged start/end".
- Scanner false positives: fix the scanner with a general rule + regression test; never rename variables to dodge it; never list checkers as 변경 금지.
- Verification target: local 127.0.0.1:18180 first for state changes; public https://abandonwareai.kro.kr/chat ≤3 sends with a [devin-test] prefix.
- PROTO_OPEN stays on; admin or logout checks are never completion criteria.
- Forbidden: push/pull/commit, `git add -A`, reset/checkout/restore/stash/clean, "remote 추가·변경 금지 (유효 remote = origin AbandonWareAi 하나)" (never name the old repo), full suite, global clean, reading/printing .env/secrets/tokens, PROTO_OPEN/admin hardening, foreign lease/hunk edits, DB schema change, dataset deletion (backup only), chat.js (explicit per-task exception only), global settings that affect other chats, skip-permissions / full-access modes.

## 3. Check, then deliver (5 steps)
1. Lint: `python3 /workspace/tools/brief_lint.py /workspace/briefs/<file>` must print RESULT PASS (fill placeholders until no warnings remain). It also prints size and sha12.
2. CopyFromBox to the PC (never in parallel with the write; it lands in `C:\Users\nninn\`).
3. Machine Shell: `powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\nninn\grokbot-tools\Place-Brief.ps1 -Name <file> -Sha <sha12>` and confirm MATCH. No `src\agent-prompts\…\BRIEF.txt` copy.
4. Reply: Downloads path, size, sha12, `말로: 「…」`, `한 줄:`. Group rooms: ≤3 messages per turn.
5. Memory log line (file, size, sha12, gist).
Never put secret values in a brief; never post briefs to rooms or DMs without approval.

## 4. Devin run lines (added 2026-10-18)
- File name `PASTE_DEVIN_<topic>_<yyyymmdd>.txt`; fix briefs for reviewer blocks: `PASTE_DEVIN_dot-blocked-<topic>_<date>.txt`.
- Fixed lines: 수정 허용 = exact file list; PROJECT_STATUS.md·rules·skills 수정 금지 (unless the topic); one run ≈25 min, 20–30 min sized work; finish by writing a channel `DONE` line with diff + RED→GREEN, then request review; restarting 18180 is free for all agents (user rule 10/22); no git, cost line per spend guard ("cap, not target").
- Acceptance separates: RED first → fix → GREEN on final hash; exit 0 ≠ Acceptance; mock ≠ real device (real-device items go to ASK_USER, not Acceptance).
- Running it: [demo1-devin-dispatch-executor](sand-workflow:demo1-devin-dispatch-executor).

## 5. Brief status header + judge-queue brief (ROLE-OPT 2026-10-18)
- Put a status line right after the @skill/[ANTI-STOP] lines: `상태: QUEUED #n | RUNNING | DONE | RETIRED (<reason>)` so queues never re-run finished or superseded briefs (4 briefs were made redundant by Codex on 10/17–18).
- Judge-queue brief for dot/Codex: `PASTE_CODEX_role-opt-judge_<date>.txt` with items J1…Jn, each carrying the question, evidence path, and a **기본안** (applied as `DEFAULT_APPLIED` after the 60-min SLA if reversible). Acceptance = one channel verdict line per item + VERDICTS.md table.
- When the replay/measurement needs the old tool version, copy the backup next to the original (same folder) so path-relative behaviour (e.g. `HERE`) stays identical.

## MRBD UI briefs (2026-10-18)
- Add to Acceptance: `python -B scripts\mrbd_visual_gate.py [--patch <STAGED.patch>] --label <topic>` before→after counts + artifact path + screenshot PNG (HIGH left = not DONE), plus the `lens_visual_check --serve-source` line. PC lint `scripts\devin_brief_lint.py` wants a bare `Set-Location ...` line before the goal and steps numbered G/D/WP.

