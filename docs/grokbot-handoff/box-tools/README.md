# Grok Bot demo-1 toolset (2026-10-04)
box:
- brief_new.sh <AGENT> <topic> [date]  → R7 skeleton in /workspace/briefs (R9/R11/R13/R20/R22 prefilled)
- brief_lint.py <file>                 → R5/R7/R7b/R9/R11/R13/R22 lint + size + sha12
PC (C:\Users\nninn\grokbot-tools, run with powershell -NoProfile -ExecutionPolicy Bypass -File):
- Find-Fact.ps1 -Pattern <re> [-Include] [-Sub] [-Max]  → read-only file:line search + HEAD (R8)
- Place-Brief.ps1 -Name <file> -Sha <sha12>             → move to Downloads + verify MATCH (R6)
skills: /home/box/agent-data/workflows (16 demo-1 skills; brief flow = demo1-agent-brief-writer)
handoff source: /workspace/handoff/grokbot-handoff-20261004/

