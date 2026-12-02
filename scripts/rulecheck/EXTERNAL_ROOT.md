# Explicit offline external-root inspection

The original CLI still uses the project root. Absolute and outside `--files`
inputs remain blocked. The additive external mode authorizes inspection only;
it does not authorize edits, dispatch, provider calls or external report writes.

Use it only for an explicitly authorized external tool root. First verify that
root's closest instructions, native scope lease and pinned source preimages.
Use the **same root used to acquire the native lease**, and read the actual
`ownerId` from its `scope-claim-<topic>.json`; an agent/display label is not an
owner identity. Pass file names relative to that root, even in external mode.

```powershell
python -X utf8 -B scripts/rulecheck/run.py --external-root C:/Users/nninn/grokbot-tools --lease-owner <acquired-ownerId> --files codex-loop/codex_loop.py codex-loop/wave_runner.py codex-loop/test_codex_loop_deferral.py --json var/rulecheck/f12-external.json --md var/rulecheck/f12-external.md --enforce
```

`<acquired-ownerId>` is a placeholder, not literal PowerShell syntax. Substitute
the actual owner from the successful claim, or supply a variable containing it.
For a native claim already acquired for the current task:

```powershell
$claim = Get-Content -LiteralPath '<verified-root>/data/agent-handoff/codex-autonomy/<taskId>/scope-claim-<topic>.json' -Encoding utf8 | ConvertFrom-Json
$leaseOwner = $claim.ownerId
python -X utf8 -B scripts/rulecheck/run.py --external-root C:/Users/nninn/grokbot-tools --lease-owner $leaseOwner --files codex-loop/codex_loop.py codex-loop/wave_runner.py codex-loop/test_codex_loop_deferral.py --json var/rulecheck/f12-external.json --md var/rulecheck/f12-external.md --enforce
```

Both options are required together. External mode requires `--files`, rejects
`--fix`, staged/worktree modes, protected root names, missing/relative roots and
roots reached through a symlink or Windows reparse point. Existing input checks
also reject protected names, traversal, absolute inputs and linked children
before opening them. Reports remain constrained to the original project root.

The lease detector receives the selected inspection root and supplied owner for
this invocation only. External mode uses that root's native lease ledger and
ignores inherited lease-directory overrides; unrelated or wrong-owner leases
remain findings. All inherited lease environment values are restored afterward.
The frozen core contract and detector implementations are unchanged.

JSON retains `rulecheck.report.v1` and adds `inspectionRoot`,
`inspectedFileCount` and `leaseOwnerHash` in external mode. Findings are actual
detector results; exit 0 alone does not prove inspection. Exit 1 is an enforced
BLOCK and exit 2 is an inspection error. Record source hashes before and after
the command and bind them to the report hash to produce a source-bound receipt.
Preserve any detector BLOCK and remediate only in its authorized owning lane.

Focused regression:

```powershell
python -X utf8 -B -m pytest -q -p no:cacheprovider --basetemp var/rulecheck/external-test-tmp scripts/rulecheck/tests/test_external.py
```

Choose a fresh task-owned `--basetemp` path. This avoids relying on another
session's Windows Temp pytest directories. Test fixtures make no Git, process,
network or provider calls. Native lease acquisition is separately recorded by
the caller; synthetic lease fixtures do not prove a live acquisition.
