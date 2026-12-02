# agent-scope-lease — parallel-lane-addons

> SKILL.md 본문에서 이동된 상세(삭제 없음). skillopt-r4 2026-11-01.

## Parallel-lane preflight (additive)

When several chats may hold the same goal, run
`python -B scripts/codex_parallel_preflight.py --root . --goal-key <key>
--scope <paths> --agent <name> --json` **before the first edit**: it returns
`OWNER`/`VERIFIER`/`TAKEOVER`/`WAIT`, lists `UNCLAIMED_EDIT` / `STALE_CLAIM`
(dry-run) and `LANE_VIOLATION`, and prints the claim + writer-begin + quota
commands in `nextCommands`. See
`.agents/skills/demo1-codex-parallel-lanes/SKILL.md`.


## Overlapping lease = auto-resume, never a stop (additive)

An overlapping live lease must not end the session: lease-wait while doing non-overlapping work, then lease_resume_check.py exit code (0 continue / 10 re-plan+resume / 20 hold that file only). SSOT: $demo1-parallel-auto-resume (.agents/skills/demo1-parallel-auto-resume/SKILL.md).
