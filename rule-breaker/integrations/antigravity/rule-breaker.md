# Rule Breaker (Antigravity workspace rule)

Antigravity agents may call Rule Breaker as a sub-agent from the terminal. No Antigravity restart is needed to use or edit this rules file — restarting Antigravity is user-only and forbidden for agents.

## Call it from the terminal

```powershell
# submit and wait for the verdict (preferred)
node C:\AbandonWare\rule-breaker\dist\cli\rb.js run --source antigravity --goal "<goal>" --workdir "<abs path>" --test "npm test" --max 3 --wait
```

or HTTP:

```
POST http://127.0.0.1:18290/connectors/antigravity/runs?wait=true
{"goal":"...","workdir":"...","testCommand":"...","mode":"dry"}
```

Notes:

- `mode` defaults to `dry` (plan only, no writes). Pass `mode:"live"` / `--live` only when the task explicitly wants sandbox writes.
- `maxIterations` is clamped to 4 for the antigravity source — asking for more does not extend the loop.
- Rule Breaker never writes to the original workdir; live mode writes inside `var/sandboxes/<runId>/iter-n` copies.

## Reading the result

| `status` | Meaning | What to do |
|---|---|---|
| `accepted` | Verdict accepted; iteration evidence is in the record | Read `iterations[*].verdict.rationale` and `finalVerify` |
| `failed` | Loop finished without accept | Read `verdict.failureCauses` (e.g. `test_failed`), fix, resubmit |
| `escalated` | Arbiter escalated to a human/heavier lane | Do not retry blindly; report the escalation |
| `blocked` | Policy gate denied the goal/command | Rephrase the goal; do not work around the gate |
| `error` | Infrastructure failure (LLM, fs, parse) | Retry once after checking the service is up |
| `queued`/`running` | Async submit without `?wait=true` | Poll `GET /runs/<runId>` until terminal |

Evidence rules: a failing test is never accepted; risks without evidence are discounted; secrets in the goal are redacted and force `localOnly`.
