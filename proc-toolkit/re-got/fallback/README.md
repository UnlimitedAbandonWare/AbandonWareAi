# re-got fallback enqueue

`enqueue.py` uses Python 3.11 stdlib only and never starts an agent.

Usage (from the repository root; use temporary queue/outbox for tests):
```text
python -B proc-toolkit/re-got/fallback/enqueue.py --verdict verdict.json --graph graph.json --run case-1 --fanout 3 --cap 20 --assume-no-slot --dry-run --outbox TEMP/outbox --queue TEMP/queue.md
```
Arguments follow CONTRACT.md, including `--outbox` and `--assume-no-slot`.
Defaults: fanout 1, cap 20, fallback/outbox/, data/agent-queue/devin.md.
Without `--assume-no-slot`, available capacity returns `slot_available`.
Fanout is bounded by 20, requested cap minus live Devin roots, and suspect count.
At full capacity: `cap_full`, zero briefs/queue entries; never launch/kill agents.
`--assume-no-slot` forces preparation but never bypasses the live-cap check.
Dry-run writes briefs/specs only; other preparation appends N QUEUED #50 lines.
Existing files use exclusive reservation and suffixes -2, -3; queue is append-only.
Suspects are partitioned, with probe evidence and local RAG pointers in each brief.
Adjacent `.spec.json` files implement the CONTRACT headless Devin runner spec.
The runner must still apply its mandatory prehook before executing any brief.

Exit codes: 0 prepared/dry_run/slot_available; 2 blocked/schema/cap_full;
1 unexpected internal failure. Fallback-specific JSON keys/exits are not specified
by CONTRACT.md; these follow its runner convention. Stdout is one JSON object:
`run_id,status,briefs,specs,queued,live,cap,available,error_class,reason`.
Errors are redacted; process census fails closed, without retries.

Reused: CONTRACT.md CLI, headless spec, markers and five error classes;
existing queue format and SOL 6.1 CLI verification requirement. No sibling imports.
Named skill draft and external brief_lint.py were absent during implementation;
local `lint_brief` checks every contract marker and headless section instead.
Tests also run external brief_lint.py when that script is installed.

Test: `python -B -m unittest discover -s proc-toolkit/re-got/fallback/tests -p "test_*.py"`
All queue/outbox tests use temporary directories and mock the process census.
No live models, paid APIs, real queues, Git writes, or process changes are needed.
Goal bookkeeping is unavailable in this headless session (no persistent thread).
BLOCKED: none
