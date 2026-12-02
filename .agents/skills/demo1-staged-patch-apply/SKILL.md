---
name: demo1-staged-patch-apply
description: "Use when installing a staged handoff patch (PROPOSED.patch / *.staged blob) into the live working tree under an apply brief · 스테이징 패치 적용"
---

# demo1-staged-patch-apply

A staged artifact already went GREEN in isolation — install its exact bytes/diff
to the live target without re-deriving anything. Grounded in
`devin-seal-e1e3-apply-1815-261031` and `devin-w4-apply-1815-261031`.

## Do

1. Gate: brief names the target; three-way preflight returns APPLY; live sha ==
   staged preimage sha (drift → stop, rebase first per `patch_rebase_check.py`).
2. Backup: copy target to `<file>.bak_<차수>` and record preimage sha256.
3. Normalize the patch to LF (`*-LF.patch`) — CRLF patch vs LF target fails
   `git apply --check`.
4. `git apply --check --whitespace=error-all <lf-patch>` then `git apply`
   (working tree only — never index/commit).
5. Re-normalize the target's own line endings after apply (`git apply` can
   rewrite CRLF); whole-file staged blob installs verify by sha256 == staged.
6. Same focused suite before AND after: identical counts + 0 new failures =
   pass; a new failure → restore `.bak_<차수>` first, then report.
7. Evidence into `data/agent-handoff/<task>/`: normalized patch, before/after
   logs, hash lines, empty `patched-vs-copy.diff` when applicable.

## Do not

- Apply without a `.bak_<차수>` preimage, skip the before-suite baseline, or
  claim GREEN from `--check` alone.
- Retry a refused payload; `git apply` failures report the hunk, no force flags.

## Boundary

PatchDrop v3 bundles -> `patchdrop-safe-patch-orchestrator`; candidate->live
promotion ladder/drift -> `codex-candidate-live-promotion`; directive work
order -> `demo1-staged-method`.
