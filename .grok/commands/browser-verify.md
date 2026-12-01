---
name: browser-verify
description: Bounded browser verification alternative for Grok — use existing Playwright/MJS/MRBD gates for /chat, lens 600x600, and MRBD visual evidence instead of a generic authenticated browser subagent.
argument-hint: [chat|lens|mrbd|all] [public|loopback|source] [extra verifier args]
---

# /browser-verify — bounded browser evidence

Request: $ARGUMENTS

Grok does not provide Antigravity's desktop browser-driving subagent. Use the
repo's narrow, non-destructive verifier scripts as the default replacement.
They produce artifact paths, exit codes, and surface-specific evidence. Use a
project-scoped Playwright/Puppeteer MCP only for genuinely interactive browsing
not covered by these gates, and keep it allowlisted and non-destructive.

## 1. Choose the surface

Parse $ARGUMENTS as `chat`, `lens`, `mrbd`, or `all` (default `all` when no
surface is clear). `/chat` is the P0 primary surface; `/interview` is auxiliary
debug-only and never substitutes for `/chat`.

## 2. /chat primary surface verifier

Use `scripts/chat_public_browser_verify.mjs` for public or loopback `/chat`:

```powershell
node scripts/chat_public_browser_verify.mjs --url https://abandonwareai.kro.kr/chat --out var/chat-browser-verify/<run>/report.json --screenshot
node scripts/chat_public_browser_verify.mjs --url http://127.0.0.1:18180/chat --out var/chat-browser-verify/<run>/report.json --screenshot
```

Add `--with-chat-smoke` only when a real chat submission is explicitly in
scope. Add `--boot-jar <repo-relative jar>` or `--expected-js-sha` /
`--expected-css-sha` when proving served-asset freshness after a deploy.
Exit 0 is PASS, 3 is FAIL/ERROR, 2 is usage. Cite the report JSON and screenshot
paths.

## 3. Lens 600x600 real-render verifier

For Meta Display lens files (`main/resources/static/assets/display/meta/**`),
line/font budget changes, or receiver/css/html changes:

```powershell
node tools\lens_visual_check\lens_visual_check.cjs --serve-source
node tools\lens_visual_check\lens_visual_check.cjs
```

Use `--serve-source` when the live 18180 server does not yet serve the changed
source; run without it when 18180 does serve the change. Required evidence is
the 600x600 PNG plus `results.json` under the printed artifact folder. Without
LIVE_PASS evidence, report PARTIAL rather than DONE.

## 4. MRBD visual gate

For MRBD UI changes run before and after gates:

```powershell
python -B scripts\mrbd_visual_gate.py --quick --label before
python -B scripts\mrbd_visual_gate.py --quick --label after
```

When the receiver change is held in a staged patch, use:

```powershell
python -B scripts\mrbd_visual_gate.py --patch <STAGED.patch> --label staged
```

Cite the artifact folder, before->after HIGH counts, and at least one
screenshot PNG. Any remaining HIGH means the work is not DONE. A visible
screen defect must be fixed or handed off in the same run with a scoped
brief/patch; never report it as "observed only".

## 5. General interactive browser fallback

Only when click/type/navigation is required outside the verifier contracts:

1. Use a project-scoped Playwright or Puppeteer MCP server if configured.
2. Constrain it to the minimum required domain/actions; do not reuse an
   authenticated desktop browser profile.
3. Save artifacts (screenshot, trace, JSON) under a task-owned folder and cite
   command/tool plus exit/result.
4. Never treat `web_fetch` or `web_search` as browser verification; they are
   retrieval tools only.

## 6. Failure handoff alignment

When browser evidence proves a product defect rather than a test-environment
problem, do not patch outside this command's scope. Hand off the exact defect
through the normal managed path: an `@demo1-vibe-max-agency` preset brief,
`agy_fleet` validation/launch under `swe-2-1-max` managed policy, exact
`devin_sub` receipts, and dual SOL 6.2 review (`scripts/agy_codex_sol.py` only
as adjunct evidence). Read-only browser-result triage may use Grok native
`task` subagents; a fresh Grok lane should use `scripts/grok_agy_console.ps1`
for Codex isolation. `/chat` failures remain P0.

## Output contract

Report one compact block per surface:

- `surface=<chat|lens|mrbd|interactive>`
- `urlOrSource=<redacted URL or source mode>`
- `command/tool=<exact command or MCP tool>`
- `exit=<n>` / `result=<PASS|FAIL|PARTIAL>`
- `artifacts=<report/json/png paths>`

No git writes, no secret reads, no query strings/tokens/answer text in logs,
and no retry on 401/403/429.
