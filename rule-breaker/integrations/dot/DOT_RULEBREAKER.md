# Rule Breaker for DOT (Codex dot orchestrator)
DOT may hand a judge item to Rule Breaker and attach the run JSON as evidence:
`node C:\AbandonWare\rule-breaker\dist\cli\rb.js run --source dot --goal "<judge item>" --full > var\rb-<item>.json`
Channel line after use: `dot -> grok | RB_RUN | <item> | runId=<id> status=<status> | var\rb-<item>.json`

## Connector module (`src/connectors/dot.connector.ts`)
- Inbound: `POST http://127.0.0.1:18290/connectors/dot/runs?wait=true {"goal":"...","workdir":"...","testCommand":"...","mode":"dry|live"}` or the CLI above (`--source dot`). `normalize()` fixes `source='dot'` and defaults `requester` to `dot`; `mode` is `live` only when `mode:'live'`.
- `channelLine(run, item?)` returns the channel line above as a string — it never writes the channel file (caller appends via `chan.py`). `<item>` defaults to `task.id` then `runId`, slugged to `[A-Za-z0-9._-]` <=48 chars; the whole line is <=300 chars and secret patterns are scrubbed to `[REDACTED]` before return.
- `delegate(run)` resolves `{ ok: true, ref: <channel line> }` — the outbound hook for `GET /connectors`; still no file write.
- Keep `var\rb-<item>.json` next to the run so the trailing path in the line resolves.
