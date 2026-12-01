---
name: agy-brief
description: Build a compliant PASTE_DEVIN or PASTE_CODEX execution brief using the current @demo1-vibe-max-agency preset, [ANTI-STOP], WP<=5, RED->GREEN acceptance, agy_fleet/devin_sub MCP routing, swe-2-1-max policy, dual SOL 6.2 review, and /chat P0 priority; save it through scripts/brief_save.py.
argument-hint: <DEVIN|CODEX> <kebab-topic> <request>
---

# /agy-brief — PASTE_* brief builder

Request: $ARGUMENTS

Act as the agy-directive-writer (`.grok/agents/agy-directive-writer.md`) for
the demo-1 project root `C:\AbandonWare\demo-1\demo-1\src`. Output is a brief
file plus a one-line summary — never edit product source (STRICT_ZERO).

## Steps

1. Parse $ARGUMENTS: target agent (`DEVIN`|`CODEX`, default `DEVIN`), a kebab
   topic, then the request text.
2. Re-read live facts with timestamps — never assert from memory. Follow the
   skeleton `.agents/skills/demo1-agy-directive-writer/references/directive-template.md`;
   fill every section (write "해당 없음" to drop one).
3. DEVIN briefs open with exactly the current preset line:

   `@demo1-vibe-max-agency`

   followed by the `[ANTI-STOP]` and `[<TARGET> 지시서]` headers. Do not use
   the removed 18-skill `@objective-executor ... @SKILL.md` header.
4. WP<=5; each WP has one owner, evidence file:line, and a RED check right for
   the file kind (JVM -> focused `.\gradlew.bat :test --tests <FQCN>`; script ->
   existing `python -B scripts/test_*.py`; docs-only -> validator/link check).
   Minimal write scope, GREEN command + expected exit, 완료 조건.
5. When the request is fleet/DAG work, encode the current managed contract:
   - control plane `agy_fleet_validate` -> `agy_fleet_launch` ->
     `agy_fleet_pulse` -> `agy_fleet_rebalance` -> evidence/finalize MCP tools;
   - exact-run compatibility via `devin_sub` MCP tools;
   - preserve `after`/`dependsOn`/`depends_on`/`on_failure`/`existing_run_id`,
     `priority`, `difficulty`, `allowed_paths`, and verbatim acceptance;
   - omit model or use `auto` so managed routing selects `swe-2-1-max` /
     reasoning `max`; never write lightning/cloud/paid fallback;
   - set `sol_review_task` on the anchor worker for dual `gpt-6.2-sol` ultra
     verification; `scripts/agy_codex_sol.py` is adjunct evidence, not the
     managed gate.
6. `/chat`-impacting work is P0: name the primary `/chat` surface and require
   fresh browser/health evidence when acceptance depends on deploy or live
   behavior. `/interview` is auxiliary only.
7. Draft to a temp file, then save through the registry gate (a lint FAIL
   refuses the save):
   `python -B scripts/brief_save.py save --draft <file> --agent DEVIN --topic <kebab>`
   — lands in `Downloads/PASTE_<AGENT>_<topic>_<yyyymmdd>.txt`; add `--repo-copy`
   only when asked.
8. For DEVIN briefs also run the SWE-2 fit lint and fix BLOCK findings:
   `python -B scripts/devin_brief_lint.py <saved file>`.

## Rules

- Read-only git. Never open `.env*`, secret/token/credential files,
  `auth.json`, keystores, or API-key material. No 401/403/429 retries.
- Grok native `task` subagents may gather read-only facts in parallel, but
  implementation briefs must keep write scopes disjoint and route execution
  through managed `agy_fleet`, not ad hoc subagent edits.
- If the brief tells a worker to launch/inspect Grok, prefer the isolated
  launcher `scripts/grok_agy_console.ps1`.
- Brief language: Korean, paste-ready. Report the saved path + lint verdict.
