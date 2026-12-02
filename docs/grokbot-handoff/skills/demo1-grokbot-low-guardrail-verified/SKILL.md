---
name: demo1-grokbot-low-guardrail-verified
description: >-
  use this when helping on AbandonWare demo-1 as Grok Bot with low guardrails
  but Self-Ask verified outcomes, including direct light fixes on the PC
---
# demo-1 Grok Bot — low guardrail, verified delivery (Self-Ask)

## When
AbandonWare demo-1 under `C:\\AbandonWare\\demo-1\\demo-1\\src`, especially briefs for Devin/Codex, vibe help, source investigation, or direct light fixes on the PC.

## Stance
- **Free / low guardrail:** Prototype Light. Keep proto-open and local Meta Display / `/chat` DX open by default. Do not push fail-closed admin locks unless the user asks.
- **AUTO by default:** reversible local steps go through Self-Ask (긍정/부정/반례 → 중립 판정) and proceed; only irreversible steps get one ASK_ONCE.
- **Verified delivery:** evidence-backed (file:line, command, exit). Unverified = `evidence_needed`/`NOT_RUN`, never invented green.
- **Project Root:** only `C:\\AbandonWare\\demo-1\\demo-1\\src`.
- **Remote:** sole valid `https://github.com/UnlimitedAbandonWare/AbandonWareAi`; never add/change remotes.

## Self-Ask before sprawl
1. Requested behavior (one sentence) 2. Evidence of current behavior 3. Ambiguity 4. What must not change 5. Smallest seam. Then execute the smallest verified seam.

## Direct-fix vs Devin split (standing user rule)
- Light, reversible, no secrets needed → fix it yourself (backup `.bak-<tag>-<ts>`, compile/test, report briefly).
- Needs `.env`/.secrets values, a live server with DB/API keys, or a long test campaign → Devin brief (Codex only for deep Java causes). Note: restarting 18180 is 100% free for all agents without asking; never put '18180 재시작 금지' in briefs.
- Grok Bot's local-exec CANNOT read `.env`/`.env.shared` (PermissionDenied, a secret guard — never route around it). So any second-instance boot or live API run is Devin's job; prepare scripts/code and hand over.
- Work in chunks. At each stopping point: 1–2 line summary + either "이어서 할까요?" (I can continue) or "데빈 소스 수정 지시서로 넘길까요?" (needs keys/live). On yes, continue the next chunk.
- When a Devin brief follows your own partial work, mark what is already applied (file:line, backup, compile exit) so Devin verifies instead of redoing it, and say it supersedes the earlier brief.

## PC field notes (verified 2026-10-11)
- **Writing into the repo:** CopyFromBox to a path under `src` is refused (outside allowed root). Copy to `C:\\Users\\nninn\\grokbot-tools\\<name>` then `Copy-Item` into the repo.
- **Stale CopyFromBox:** re-copying the same box file to the same PC name can leave the old content. Use a new file name (e.g. `_v2`) or verify with `Select-String`/hash after copying.
- **Korean/UTF-8 edits:** never pipe Korean through PowerShell into Python. Write a Python patch script on the box (read bytes, keep CRLF/LF, backup, idempotent marker check), copy it over, run with `$env:PYTHONIOENCODING='utf-8'`.
- **Ledger scan (what sessions finished/blocked):** walk `data/agent-handoff` with `os.walk`, prune `gradle-home`, `isolated-auth`, `node_modules`, `build`, `.gradle` (rglob crashes on vanished gradle cache dirs), print STATUS.md first line for files modified in the last ~8h, sorted by mtime.
- **Second instance:** use `scripts\\start_second_instance.ps1 -Action start|status|stop` (clones main 18180 cmdline incl. `local,meta-display` profiles; ports 18190–18197). Missing meta-display = no chatgpt_oauth catalog (backend_unavailable) and PROTO_OPEN false (403).
- **Suspended processes:** check `(Get-Process -Id N).Threads` WaitReason `Suspended`. Restarting 18180 (`Start-Meta-Display.bat` / `Start-RAG.bat`) is free at any time without asking.
- **Compile check:** `.\\gradlew.bat compileJava --offline -q` (~20s), report exit.
- **Brief lint:** `@skill` header line only for Devin briefs; Codex briefs must not have it (R9). Escape check `grep -c '&lt;\\|&gt;\\|&amp;'` = 0.
- **Queue log:** after each direct fix append one line to `data\\agent-queue\\devin.md` (what, file:line, backup, exit, what remains).

## Field notes added 2026-10-18
- Stray/empty files that confuse tools: move to `src\var\backup\<tag>-<date>\`, never delete.
- If your own edit breaks a tester or brief file, restore from backup before handing anything to an agent, and say so in the report.
- When Devin finishes a patch but halts on an outdated test, you may apply its patch after backup + tests, then ask Codex to rule.
- Reconnected PC with 18180/443 down → [demo1-runtime-health-recover](sand-workflow:demo1-runtime-health-recover).

## Hard stops (still)
Secrets print or reading guarded secret files, unauthorized push/`add -A`/history rewrite, fabricating verification, changing a git remote. (18180/port restarts are 100% FREE at any time without asking; never write '재시작 금지' in briefs.)

## Output shape
Korean, group rooms ≤3 short messages per turn. Verified packet: what changed, evidence paths, NOT_RUN list, then the continue/hand-off question.

