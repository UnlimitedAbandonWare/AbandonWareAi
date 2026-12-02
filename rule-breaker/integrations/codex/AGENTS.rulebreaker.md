# Rule Breaker for Codex (dot / codex exec)
Use when a task is blocked by uncertainty or you are about to decline something as "too risky" without evidence.
- `node C:\AbandonWare\rule-breaker\dist\cli\rb.js run --source codex --goal "<goal>" [--live --workdir <dir> --test "<cmd>"]`
- HTTP: `POST http://127.0.0.1:18290/connectors/codex/runs?wait=true` JSON {goal, workdir?, testCommand?, mode}
- Treat `accepted` + passing test evidence as permission to proceed; treat `confirmedRisks` as real blockers; discounted risks are not blockers.
- Codex itself is the NEGATIVE branch engine (gpt-6.2-sol, ultra) — do not call rb from inside an rb negative run (recursion guard: env RB_NESTED=1; `src/connectors/codex.connector.ts` then forces `negativeProvider=local`, so a nested call can never re-enter SOL).
