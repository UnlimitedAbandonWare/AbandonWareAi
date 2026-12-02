# Rule Breaker Three-Way Long-Tail Query Branch — agent rules

Canonical source: `C:\AbandonWare\demo-1\demo-1\src\rule-breaker` (inside the demo-1 checkout so the Devin pre-edit guard can lease it). Runtime copy: `C:\AbandonWare\rule-breaker` — deploy with `ops/sync-deploy.ps1` (Grok Bot reviews then runs it).
Service: `http://127.0.0.1:18290` (loopback only). Start: `npm run build && npm start`. CLI: `node dist/cli/rb.js`. Docs: `docs/ARCHITECTURE.md` (flow/arbiter/security), `docs/RUNBOOK.md` (ops/failure playbook), `docs/MODEL_SELECTION.md` (GPU bench).

## Three branches (evidence beats votes)
| Branch | Where | Model | Temp | Job |
|---|---|---|---|---|
| POSITIVE (+) | RTX 3060, Ollama :11437 | qwen3.5:9b | 1.05→0.6 (cools per iteration) | bold candidates, web search, local secret gatekeeper |
| NEGATIVE (−) | ChatGPT OAuth via `codex exec` | gpt-6.2-sol @ ultra | 0.2 | counterexamples, failure modes, security, structure — evidence required |
| NEUTRAL (=) | RTX 3090, Ollama :11438 | hermes4:14b-q5-64k (fallback hermes4:14b-q5) | 0.25 | implement, run tests, integrate, self-fix review; Hermes main model |

Arbiter: test result > reproducible risk > sourced claim > speculation. Risks without evidence are discounted. A failing test never accepts.

## Hard rules (cannot be broken by "rule breaking")
- Secrets never leave the PC: secret gate redacts; sensitive tasks run negative locally (`localOnly`).
- hardDeny/needsUserOk lists in `rb.config.json` (git push, reset --hard, DROP, Stop-Process, taskkill …).
- Live mode writes only inside `var/sandboxes/<runId>/iter-n` copies — never the original workdir.
- No 401/403/429 retries. groq never default. Codex starts go through `pc_codex_gate.ps1`.
- Do not kill processes; do not restart demo-1 :18180 or Antigravity.
- Use a managed SearXNG instance with only `braveapi` and/or `wikipedia` registered and the JSON format enabled. Confirm each engine's server-side `name` and `engine` module match the approved value before configuring the instance. Keep the search isolated from unofficial HTML adapters and user-supplied engine selectors. See [SearXNG settings](https://docs.searxng.org/admin/settings/settings.html) and [Administration API](https://docs.searxng.org/admin/api.html).

## Module ownership (one owner per path; see docs/OWNERSHIP.md)
Core contracts `src/contracts/types.ts` are owned by rb-core (Grok Bot). Others extend via new files.
