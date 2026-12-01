# thinkboost (Lane A, until 2026-11-01 16:00 KST, Grok Bot, user pt2u)
Measure thinking-technique overlays on real failed tasks; keep winners; STAGED patches only.
- tick: `powershell -NoProfile -ExecutionPolicy Bypass -File tools\thinkboost\tick.ps1 [-DryRun]`
- evalset.jsonl (build_evalset.py: non-DONE Devin runs since 10/25 + BLOCKED Codex journals), score.py (rubric 0-100), overlays\*.md
- rounds: A/B/C/D overlay phases in parallel -> M merge (WINNERS.md, STAGED_thinking.patch.txt, FOR_CODEX.md) -> next round until 15:30 start cutoff
- ledger: data\agent-handoff\devin-thinkboost-<ledger_id.txt>\r<n>\<phase>\
