# demoreview (Lane B, 2026-11-01 Grok Bot, user pt2u)
Hourly fan-out of 10-20 read-only Devin review shards (지시서·데모 감수) from 16:00 KST.
- tick: `powershell -NoProfile -ExecutionPolicy Bypass -File tools\demoreview\tick.ps1 -N 12 [-DryRun]`
- gen.py (shards.json, ORDER) -> Downloads\PASTE_DEVIN_demoreview-<yyyymmdd-hh>-sNN_20261101.txt (상태: QUEUED #9, 레인: REVIEW)
- outputs: data\agent-handoff\demoreview-<yyyymmdd-hh>\shard-<k>\REPORT-h<hh>.md, FINDINGS-h<hh>.jsonl
- compact.py -> data\agent-handoff\demoreview-memory\MEMORY.md (<=6KB), CONTEXT_PACK.md (<=6KB, + docopt index), memory.json
- aggregate.py -> <hour>\HOUR_SUMMARY.md + up to 3 fix briefs PASTE_DEVIN_demoreview-fix-<fp8>_20261101.txt (QUEUED #5)
- public sends: shard 3 (1) + shard 13 (2) = 3/hour max. URLs only in targets.txt.
- resource guard: awx_tick_lib.slots(): free RAM - 4GB / 1.2GB per run, CPU < 90%, global cap 20 (dispatch.config.json).
Rollback: delete tools\demoreview and the generated briefs; nothing else is modified.
