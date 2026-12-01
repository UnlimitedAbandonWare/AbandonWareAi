---
name: agy-browser-alternative
description: Use when Grok needs browser evidence for /chat, Meta Ray-Ban Display, or lens rendering — prefer bounded Playwright verifier scripts with artifact/exit evidence over a general browser subagent; use project-scoped browser MCP only for truly interactive cases.
---

# Grok browser alternative

Grok CLI does not provide Antigravity's desktop browser-driving subagent with
account/session reuse. Do not emulate that broadly. Port the concrete demo-1
browser jobs as narrow, non-destructive verifier lanes that produce artifacts
and exit codes.

`/chat` remains the P0 primary surface: public
`https://abandonwareai.kro.kr/chat` and local `http://127.0.0.1:18180/chat`.
Interview/debug pages are auxiliary evidence only.

## Tier A — default verification lane

Use these first whenever the question is "does the surface render/behave
correctly?":

```powershell
node scripts/chat_public_browser_verify.mjs
node tools/lens_visual_check/lens_visual_check.cjs --serve-source
python -B scripts/mrbd_visual_gate.py --quick
```

- `/chat` browser proof must name the exact URL/surface, exit code, and output
  artifact/log. Follow `demo1-test-model-policy` for model choice; do not use
  the page default blindly.
- Lens/MRBD proof must include the 600x600 PNG and `results.json` or numbered
  visual-gate artifact paths. LIVE_PASS absence means at most PARTIAL for lens
  work, never DONE.
- MRBD UI edits require before/after `mrbd_visual_gate.py` evidence; a screen
  defect is fixed or handed off in the same run, never "observed only".
- Browser scripts are evidence producers, not permission to restart services.
  Restart 18180 only under the active brief's rules and only after the focused
  build is green.

## Tier B — genuinely interactive browsing

Use only when the required click/type/navigation path is not covered by the
existing verifiers:

1. Configure a project-scoped Playwright/Puppeteer MCP server in
   `.grok/config.toml` (separate config task; this skill does not authorize or
   perform that edit).
2. Expose the minimum tools needed, keep shell/network/domain access allowlisted,
   and require artifact-producing output for every run.
3. Treat the MCP browser as read-only/non-destructive unless the user explicitly
   authorizes the exact action. Never use it to scrape secrets, cookies, or
   account tokens.

## Tier C — deliberate parity loss

Do not port use cases that depend on Antigravity desktop browser identity,
side-pane control, or account continuity. Treat them as a parity loss or build
a separate desktop/browser host. Grok `web_fetch`/search is retrieval only, not
an interactive browser subagent.

## Evidence contract

Every browser lane reports one compact row:

```text
surface=<url-or-artifact> command=<exact command> exit=<n> artifact=<png/json/log> verdict=PASS|FAIL|PARTIAL|NOT_RUN limitation=<none-or-explicit-gap>
```

A claim without an artifact path and exit code is `NOT_RUN` or `확인 필요`.
Never fabricate browser success from static file reads, server health, or a
synthetic fixture alone.
