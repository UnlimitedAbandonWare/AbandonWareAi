---
name: rule-breaker
description: Delegate a hard coding/decision task to Rule Breaker (3-way positive/negative/neutral self-fix loop on local GPUs + SOL verifier) and use its evidence-based verdict.
---
# Rule Breaker sub-agent (Devin)
1. Check: `node C:\AbandonWare\rule-breaker\dist\cli\rb.js health` (ok:true).
2. Dry design review: `node C:\AbandonWare\rule-breaker\dist\cli\rb.js run --source devin --goal "<goal>" --max 2`
3. Code + tests (sandboxed copy, original untouched): `... run --source devin --live --workdir <abs dir> --test "<one test cmd>" --max 4`
4. Read `status` (accepted/escalated/failed/blocked), `lastVerdict.failureCauses`, `confirmedRisks`. Apply the accepted files from `C:\AbandonWare\rule-breaker\var\sandboxes\<runId>\iter-<n>` yourself inside your own 수정 허용 files only.
Never pass secret values in --goal; say "uses DB password from env X" instead.
