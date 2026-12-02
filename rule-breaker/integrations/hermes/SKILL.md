---
name: rule-breaker
description: Run the Rule Breaker three-way loop (positive 3060 / negative SOL / neutral 3090) on a task, read the evidence-based verdict, and improve Rule Breaker from its own metrics.
---
# Rule Breaker (Hermes Agent skill)
- Run: `node C:\AbandonWare\rule-breaker\dist\cli\rb.js run --source hermes --goal "<goal>" [--live --workdir <dir> --test "<cmd>"]`
- Metrics: `node C:\AbandonWare\rule-breaker\dist\cli\rb.js metrics` (explorationSuccessRate, codeVerificationPassRate, selfFixCount, failureCauses, tokens, gpuPeakMiB, completionRate).
- Self-improvement: when failureCauses repeat, propose a change to Rule Breaker (persona/temperature/arbiter weights) and verify it by running Rule Breaker on itself: `--live --workdir C:\AbandonWare\rule-breaker --test "npm test"`. Rule Breaker only writes into var\sandboxes; a human/owner agent applies accepted files.
- MCP (stdio): Rule Breaker also speaks MCP over stdio (tools `rb_run`, `rb_get`, `rb_metrics`). Hermes `config.yaml` example:

  ```yaml
  mcp_servers:
    rule-breaker:
      command: node
      args: ["C:\\AbandonWare\\rule-breaker\\dist\\cli\\rb.js", "mcp"]
      env:
        RB_URL: "http://127.0.0.1:18290"
  ```
