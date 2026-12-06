# D03 — Codex Sub-Dealer & Checkpoint Handoff Audit

## Verdict

**PASS** for the isolated synthetic roundtrip. The audited chain is:

`agy_continuous_engine.build_codex_subdealer_brief` → `orchestra_signal` continuation handoff → `codex_work_checkpoint` sealed postimage → verified Codex continuation report → `agy_continuous_engine.absorb_codex_deltas` → `task_completion_gate` session-end recovery.

Evidence command:

```powershell
python -B var/synergy-amp-poc/d03-codex-subdealer-handoff/verify_handoff_roundtrip.py
# exit 0; stdout: PASS: agy brief -> orchestra -> checkpoint -> verified absorb -> session recovery; wireBytes=1394
```

Machine receipt: `var/synergy-amp-poc/d03-codex-subdealer-handoff/handoff_roundtrip_receipt.json`.
Isolated runtime: `var/synergy-amp-poc/d03-codex-subdealer-handoff/runtime/run-20261205T154655667515Z`.

## What was verified

| Audit point | Result | Evidence |
|---|---:|---|
| Sub-dealer wire packet stays strictly below 1.6KB, even with intentionally long goal/acceptance input | PASS | `wireBytes=1394`, cap `1600`, schema `awx.codex-subdealer-brief.v1`: receipt lines 4-7 and 66-74 |
| Wave compaction card stays strictly below 1.6KB | PASS | `wireBytes=551`, schema `awx.agy-wave-compaction-card.v1`: receipt lines 59-65 |
| Exact wire packet survives the agy→codex orchestra notes roundtrip | PASS | `exactWireNotesRoundtrip=true`, parent `420a7fd77a6d`, child `52c86b227c0d`, `childRoundtrips=1`: receipt lines 40-49 |
| Packet preimage continues into checkpoint manifest preimage; apply/seal/finish preserve the same postimage | PASS | preimage `5d51eb2857a2...`; postimage `5085af2aef23...`; `finishStatus=verified`, exit `0`: receipt lines 31-39 |
| `absorb_codex_deltas` resolves only the verified Codex postimage | PASS | `inventoryComplete=true`, `taskStage=RESOLVED_BY_CODEX_SUBDEALER`, postimage matches checkpoint: receipt lines 22-30 |
| Compact/session-resume handoff is exact and digest-bound | PASS | automatic compact resume and explicit `AWX_RESUME` accepted while active: receipt lines 50-57 |
| Stale or completed session state cannot be resumed | PASS | `staleDigestRejected=true`, `completedSuppressesAutomaticResume=true`, `completedSuppressesExplicitResume=true`: receipt lines 53-57 |
| Audited production files were not mutated by the verification | PASS | before/after source SHA-256 set recorded in receipt lines 77-82; immutability assertion in script lines 400-401 |

## Source inspection anchors

Observed production-source anchors are recorded in the receipt at lines 83-113:

- `scripts/agy_continuous_engine.py`
  - `MAX_WIRE_BRIEF_BYTES = 1600` at observed line 55.
  - `build_codex_subdealer_brief` at observed line 1111; hard overflow failure `subdealer-brief-exceeds-wire-cap` at observed line 1163.
  - `absorb_codex_deltas` at observed line 921; terminal resolved stage marker at observed line 89.
  - `build_wave_compaction_card` at observed line 1656.
- `scripts/orchestra_signal.py`
  - inherited handoff fields at observed line 58; validator at observed line 135.
  - required continuation `fromTask`/`notes` validation at observed line 144.
  - content SHA-256 fingerprinting at observed line 291; lost-update conflict protection at observed line 374.
  - cross-agent link roundtrip count at observed line 526.
- `scripts/codex_work_checkpoint.py`
  - `begin` at observed line 1569, `seal` at observed line 1669, `finish` at observed line 1869.
  - postimage drift guard at observed line 1804; rollback verification guard at observed line 1819.
- `scripts/task_completion_gate.py`
  - `AWX_RESUME` marker at observed line 34.
  - exact digest-bound resume context at observed line 301; automatic session resume at observed line 330.
  - native compaction recording at observed line 364; distinct recovery probe selection at observed line 617.

## Roundtrip mechanics exercised

1. The verification script creates a synthetic isolated repo under `var/synergy-amp-poc/d03-codex-subdealer-handoff/runtime/`; no live source, lease, campaign, orchestra store, or checkpoint is touched (`verify_handoff_roundtrip.py` lines 200-207).
2. It initializes a campaign edit task with deliberately long goal and acceptance text, forces a verification failure, and emits a sub-dealer packet. The script asserts reported wire bytes equal actual UTF-8 serialization bytes and are strictly below 1600 (`verify_handoff_roundtrip.py` lines 209-244).
3. The exact packet JSON is embedded in an agy→codex orchestra signal and re-parsed unchanged (`verify_handoff_roundtrip.py` lines 246-258).
4. A synthetic target-scoped owner lease is created only inside the fixture. Checkpoint `begin/apply/seal/finish` then proves `packet.fileSha256` → manifest preimage → applied postimage → sealed postimage → verified live bytes (`verify_handoff_roundtrip.py` lines 260-292).
5. A codex→agy continuation patch report is linked back to the parent; the validator, parent-child backlink, task identity, and one cross-agent roundtrip are asserted (`verify_handoff_roundtrip.py` lines 294-325).
6. A verified `codex-subdealer` verify-queue ticket carrying the checkpoint postimage is absorbed; the failed campaign task becomes `RESOLVED_BY_CODEX_SUBDEALER` only because the verified ticket hash equals the live fixture postimage (`verify_handoff_roundtrip.py` lines 327-345).
7. The wave compaction card is serialized and measured as UTF-8 bytes (`verify_handoff_roundtrip.py` lines 347-353).
8. Completion-gate recovery is exercised both automatically (`SessionStart` with `source=compact`) and explicitly (`AWX_RESUME ... <sha256>`). A zeroed stale digest is rejected, and after verified completion both automatic and explicit resume paths close (`verify_handoff_roundtrip.py` lines 355-398).

## Audit notes / boundaries

- `orchestra_signal.py` validates continuation shape, task identity, secrets, parent-child consistency, and content fingerprints, but it does **not** itself impose a 1600-byte cap on arbitrary `notes`. The tested 1.6KB invariant is therefore a producer-side contract enforced by `build_codex_subdealer_brief`; callers must embed the generated packet rather than an unrestricted signal envelope or free-form notes.
- `build_wave_compaction_card` has a shrinking loop, but unlike the sub-dealer builder it has no final hard raise visible in the inspected anchor set. The synthetic card was only 551 bytes, so the normal path passes; adversarially large/unbounded custom stage labels are outside this fixture.
- `absorb_codex_deltas` is intentionally conservative: incomplete lease inventory is fail-closed, live foreign/Codex paths stay protected, and a failed task resolves only when every allowed path has a verified Codex ticket whose SHA-256 equals the live file. This is the correct safety direction, but partial multi-file fixes should not be expected to resolve a task prematurely.
- This was an isolated logic roundtrip, not a live 18180/server test and not a git-operation test. That is the appropriate scope for these stdlib handoff/checkpoint mechanisms.

## Acceptance mapping

1. **Isolated handoff roundtrip verification script & JSON receipt in `var/synergy-amp-poc/d03-codex-subdealer-handoff/`** — PASS:
   - script: `var/synergy-amp-poc/d03-codex-subdealer-handoff/verify_handoff_roundtrip.py`
   - receipt: `var/synergy-amp-poc/d03-codex-subdealer-handoff/handoff_roundtrip_receipt.json`
   - command exit: `0`
2. **Report in `docs/ops/synergy-amp-20261206/workers/d03-codex-subdealer-handoff.md`** — PASS: this file.
