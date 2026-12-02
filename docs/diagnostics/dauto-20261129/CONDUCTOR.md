# D:\auto fleet conductor

```text
APPLY_GATE=CLOSED
PROTECT auto-reinforce
```

Run the phases in order under [CONTRACT.md](CONTRACT.md). Analysts classify and the keeper performs the dry-run.

## 1. Protect the live tick

Confirm the `GrokBot-AutoReinforce-Tick` scheduled task and the files its action runs. Record the live `D:\auto\auto-reinforce\` tree and those action paths as protected. Leave the task, its action targets, and the live tree in place. Protect restore scripts and manifests, files changed within seven days, and paths referenced by projects, running processes, or scheduled tasks. For secret-like names, record only `hold` with reason `secret-name`. If the task action or an actionable reference is uncertain, hold the affected candidate.

## 2. Classify

Publish one contract-shaped `report.json` per analyst lane under `data/agent-handoff/dauto-20261129/<lane>/`. Assign the root verdict and evidence-backed `protect`, `recover`, `merge`, `quarantine`, and `hold` entries. Explain why a recover item is useful and which merge copy should be kept. Keep uncertain or sampled-only items on hold. For huge trees, count every child directory, open at most 80 script files, and set `evidence.sampled=true` when coverage is incomplete.

Send the keeper only evidence-backed quarantine candidates with `refs=0`, older than seven days, outside protected prefixes, and clear of scheduled-task and running-image references. Keep all recover and merge assets in place during this wave.

## 3. Keeper dry-run

Run `scripts/dauto_keeper.py` in its default dry-run mode against the classified candidates. Report the counts and any refusals, and reconcile them with the board. Keep the gate closed unless [CROSSCHECK.md](CROSSCHECK.md) records `VERDICT: PASS` and `scripts/dauto_board.py` reports zero protect/quarantine conflicts. This wave is dry-run only against the real `D:\auto`, even if both gate conditions are met. Never unlink assets.
