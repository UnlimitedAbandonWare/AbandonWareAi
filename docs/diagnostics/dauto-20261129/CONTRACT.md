# D:\auto asset keeper contract (2026-11-29)

This file is the law for the dauto fleet. Analysts classify. The keeper moves.
Nothing is unlinked.

## Protect (never move, never edit)

- `D:\auto\auto-reinforce\` live files: `*.py`, `*.ps1`, `*.cmd`, `*.json`, `tick.cmd`, `README.md`, `DESIGN.md`
- Scheduled task `GrokBot-AutoReinforce-Tick` and any file its action runs
- Any `restore.ps1`, `REVERT.ps1`, `MANIFEST.json`, `MANIFEST.md`, `quarantine-manifest.json`
- Files changed in the last 7 days
- Paths referenced by the demo-1 repo, another project, a running process, or a scheduled task
- Secret-like names (`.env`, `auth.json`, `*token*`, `*secret*`). Do not open them. Record `hold` plus `secret-name` only.

Age alone is not a reason to quarantine. A useful old script stays `recover` or `hold`.

## Classes

- `protect`: live, referenced, or a restore handle
- `recover`: a script or doc that is still useful and missing or weaker in the live tree. Evidence required. Do not copy it into `main/java`.
- `merge`: two copies of the same job. Name the copy to keep and why. Do not delete the other in this wave.
- `quarantine`: unreferenced residue (old log, cache, superseded backup) with `refs=0` and an evidence string. Candidate only.
- `hold`: uncertain, sampled-only, or secret-named

`verdict` on a lane report is the single best label for that whole root.

## Report JSON

Path: `data/agent-handoff/dauto-20261129/<lane>/report.json`

Keys: `lane`, `root`, `verdict`, `protected`, `recover`, `merge`, `quarantine`, `hold`, `counts`, `evidence`.

`counts` is an object of integers. Each `quarantine` row has `path`, `why`, `refs` (0), `evidence`. Huge trees: count every child directory, then open at most 80 script files (`py`, `ps1`, `bat`, `cmd`, `js`). Set `evidence.sampled` true when you did not open every file.

## Keeper (scripts/dauto_keeper.py)

- Default is dry-run. It prints counts and writes nothing under `D:\auto`.
- `--apply` moves only rows that are class `quarantine`, `refs=0`, older than 7 days, outside every protect prefix, and not a scheduled-task or running-image path.
- Move with `shutil.move` into `D:\auto\_keeper-quarantine\<YYYYMMDD>\`, preserve the relative path, write `manifest.json` and `REVERT.ps1` that moves the file back.
- Never `os.remove`, `unlink`, or `rmdir` on a non-empty directory.
- Refuse every path under `D:\auto\auto-reinforce`.
- Tests use `tempfile` only. They must show dry-run moves nothing, apply moves one old fake file, apply refuses a protect prefix, apply refuses a 1-day-old file, and apply refuses a hold row.

## Apply gate

`APPLY_GATE=CLOSED` until `docs/diagnostics/dauto-20261129/CROSSCHECK.md` contains `VERDICT: PASS` and `scripts/dauto_board.py` reports zero protect/quarantine conflicts. This wave does not pass `--apply` against the real `D:\auto`.

## Out of scope

No git add/commit/push. No product Java edits. No 401/403/429 retry. No secret values in reports.
