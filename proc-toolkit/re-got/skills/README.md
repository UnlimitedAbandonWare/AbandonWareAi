# re-got skill drafts

Use `re-backtrack-got-sol61/SKILL.md` for process/port backtracking and GOT decisions.
Use `devin-cli-headless-spec/SKILL.md` for stateless Devin fan-out and SOL 6.1 confirmation.
Resolve CLI source paths from the re-got root; keep raw storage at the repository-level var/re-store.
Read command examples as CONTRACT synopses, not literal shell invocations with brackets.
Keep verification dry-run only; supply temporary stores, queues, and outboxes.

Run from the repository root:
`python -B -m unittest discover -s proc-toolkit/re-got/skills/tests -p "test_*.py"`
Check frontmatter, line limits, layout references, verbatim CLI synopses, result keys and five fixture verdicts.
Validate paths against the declared CONTRACT layout; do not require another concurrent lane to have landed.

Judge exits: PASS=0; internal=1; RETRY=2; PROMOTE=3; ABANDON=4.
Runner exits: ok/dry_run=0; internal=1; failed/blocked/cap_full=2; timeout=3.
Probe exits: handled=0 (including detected errors); probe-internal crash=1.
Orchestrator exit: propagate the judge's exit.

Reuse: the read-only CONTRACT layout, CLI signatures, JSON fields, exit codes and fixture expectations.
Reuse: Python standard-library pathlib, re and unittest; add no packages or execution wrappers.
Preserve forced prehook injection, Devin fan-out, fixed gpt-6.1-sol/ultra confirmation and the 20-session cap.
Do not invent wrapper flags: CONTRACT specifies runner spec/result handoffs but no wrapper input option.
External model execution, live probes and runtime confirmation: NOT_RUN by design.
Goal tracking: unavailable in this headless session (goal tool requires a persistent thread).
BLOCKED: none
