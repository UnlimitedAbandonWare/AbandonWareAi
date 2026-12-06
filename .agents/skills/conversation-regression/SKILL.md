---
name: conversation-regression
description: 'Save verified PASS virtual-chat conversation baselines and verify post-fix runs preserve all passing capabilities without regression.'
---

# Conversation Regression Gate

Preserve verified `/chat` multi-turn successes in `data/virtual-chat-baselines/` and run post-fix regression checks via `scripts/virtual_chat_cli.py`.

## Workflow

1. Save a verified green run summary as a baseline:
```powershell
python -B scripts/virtual_chat_cli.py regression-save --summary var/virtual-chat-runs/<runId>/summary.json --name baseline-v1
```
2. After Codex patches source and promotes a candidate/main build (`demo1-chat-deploy-verify`), re-run the baseline scenarios and compare:
```powershell
python -B scripts/virtual_chat_cli.py run --base http://127.0.0.1:18180 --driver browser --run-id post-fix-verify
python -B scripts/virtual_chat_cli.py regression-check --summary var/virtual-chat-runs/post-fix-verify/summary.json --baseline data/virtual-chat-baselines/baseline-v1.json
```
3. Verdict rules:
   - `REGRESSION_PASS`: all baseline PASS scenarios and passing dimensions stay PASS.
   - `REGRESSION_DETECTED`: any prior PASS scenario or dimension regressed to FAIL/ERROR.
   - `PARTIAL_UNVERIFIED`: baseline cases were skipped (`NOT_RUN`); never report as full PASS.
