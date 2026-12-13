# D03 / WP5-2 execution generation consistency

**Verdict: FAIL for the current `scripts/agent_port_lease.py`; integration is not ready.** The isolated matrix executed completely and reproducibly, but it **disproves** the required stale-health invariant rather than proving it. The final run recorded **19 PASS / 8 FAIL out of 27 checks**. The failing set includes the exact WP5-2 acceptance surface: a stale `health()` observation can mark a newer running generation `unhealthy`, and neither CLI `health` nor CLI `verify` accepts `--expected-generation`.

Observed source under test: `scripts/agent_port_lease.py`, SHA-256 `74264811cfcf4a7eac6f347feff9b888fff62ccd22357a7ff852168b4b4c7b1c`, byte-identical before and after the matrix. Evidence: [generation-matrix-results.json](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-results.json#L6-L8). No product/source file was edited by this worker. MAIN 18180-18182 and system Caddy were not touched.

## Executed command and artifacts

| Item | Evidence |
|---|---|
| Matrix command | `python -B var\port-engine-poc\v2\d03-wp5-2-generation\generation_matrix.py` -> exit `1` because required contracts failed |
| Runner | [generation_matrix.py](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation_matrix.py#L50) |
| JSON receipt | [generation-matrix-results.json](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-results.json#L1-L9) |
| Run stdout | [generation-matrix-run.log](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-run.log) |
| Isolated dynamic roots | `var/port-engine-poc/v2/d03-wp5-2-generation/case-roots/20261205T144555Z/` |
| Result totals | [27 checks, 19 PASS, 8 FAIL](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-results.json#L1022-L1035) |

Harness SHA-256 after the final run: `generation_matrix.py` = `d576e93c015f1bd61f5becbcfcdac509d271b259fe7b8267b7520855f37a8dc5`; `generation-matrix-results.json` = `3fbba1c402d61051027cc97cb99b064aa78834140e93e8d89a89224845cac34d`.

## Acceptance mapping

| Acceptance check | Result | Evidence |
|---|---|---|
| Isolated test matrix in `var/port-engine-poc/v2/d03-wp5-2-generation/` proving stale `health()` cannot mark running lease unhealthy | **FAIL** | Matrix exists and ran, but current code violates the invariant: stale `health()` ended with `stateAfter="unhealthy"`, `generationAfter=2`, `staleReported=false`. [results](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-results.json#L637-L649) |
| Verify CLI `--expected-generation` on health and verify subcommands | **FAIL** | Both commands exited `2` with `unrecognized arguments`; heartbeat positive/stale controls passed, so the CLI fixture itself was functional. [health](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-results.json#L827-L847), [verify](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-results.json#L850-L870), [heartbeat control](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-results.json#L817-L824) |
| Report in `docs/ops/port-engine-redesign-20261205/v2/workers/d03-wp5-2-generation.md` | **PASS** | This report. |

## What passed

| Contract | Result | Evidence |
|---|---|---|
| Normal generation monotonicity | Three acquisitions for one logical service received generations `[1,2,3]`; counter retained `3`. | [results](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-results.json#L56-L86) |
| Initial stale-generation fencing | `start`, `heartbeat`, `stop`, `release`, and `close` returned `stale-generation` / exit `3` before mutating their reserved leases. | [start example](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-results.json#L104-L113); implementation checks at `scripts/agent_port_lease.py:899-908`, `:730-737`, `:815-821`, `:701-706`, `:826-830` |
| Correct-generation controls | `stop`, `release`, `close`, synthetic `start`, and `heartbeat` all preserved normal behavior with the correct generation. | [control rows](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-results.json#L419-L483) |
| `reap` fencing | Wrong generation skipped the expired lease unchanged; correct generation closed it. | [results](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-results.json#L490-L535) |
| `reap-stale` fencing | Wrong generation skipped the stale lease unchanged; correct generation reaped exactly one expired isolated lease. | [results](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-results.json#L536-L610) |
| v1 owner lookup compatibility | Default `lookup_port_owner()` returned exactly `port, owner, session, service, pid, state, leaseId, expiresAtUtc` (8 keys); v2 metadata appeared only with `include_v2=True`. | [results](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-results.json#L873-L899); implementation `scripts/agent_port_lease.py:1625-1648` |

## Failing gaps that integration must close

1. **Corrupt generation state can reuse generation 1.** In the isolated corruption case the first generation was `1`, `generations.json` was replaced with invalid JSON, and the next acquisition also received generation `1`. This violates monotonic generation. [results](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-results.json#L89-L101). The cause is the fail-open parse path in `scripts/agent_port_lease.py:495-503`: JSON failure resets `counters` to `{}`, after which `:503-507` increments from zero and atomically writes the reused value.

2. **`health()` has no generation fence at all.** Its signature at `scripts/agent_port_lease.py:1059` has no `expected_generation`; the matrix confirms this as a signature failure. [results](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-results.json#L613-L622). After a failed probe it reacquires the lock and checks only owner/session plus `state=="running"` before writing `unhealthy` at `scripts/agent_port_lease.py:1069-1075`; it never compares the pre-probe generation or process identity.

3. **`verify()` inherits the same defect.** Its signature at `scripts/agent_port_lease.py:1083-1084` has no `expected_generation`, and the no-argv mode delegates directly to `health()` at `:1086-1088`. The matrix observed the same stale overwrite through `verifyMode="health-confirm"`. [results](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-results.json#L690-L740).

4. **The CLI surface rejects the required flags.** Parser blocks `scripts/agent_port_lease.py:1708-1719` define `health` and `verify` without `--expected-generation`; dispatch at `:1835-1843` cannot pass such a value. Actual isolated CLI exits were `2` with `unrecognized arguments`. [health results](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-results.json#L827-L847), [verify results](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-results.json#L850-L870), static scan [results](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-results.json#L28-L52).

5. **`start()` checks stale input only before the asynchronous section.** It performs the initial check at `scripts/agent_port_lease.py:904-908`, releases the allocation lock for process creation and probing, then commits probe state at `:1007-1014` without a final generation comparison. The synthetic no-real-child fixture advanced the generation during the probe; the old probe result still committed `failed` to generation `2`. [results](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation-matrix-results.json#L743-L794).

## Race-fixture meaning and limits

The health/verify fixture uses an interposed `http_probe` to model the exact F19 ordering required by the inherited design: the probe starts while the lease is generation N, the store advances to generation N+1 before the delayed response is committed, and the response is a failure. This is a deterministic contract fixture, not a claim that the current public API itself advances a lease's generation in-place. Its purpose is to test the required commit-time guard described in `docs/ops/port-engine-redesign-20261205/v2/sol04-recovery-perf-v2.md:687-698`. The fixture implementation is in [generation_matrix.py](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation_matrix.py#L421-L482).

The start fixture uses a synthetic `Popen` object with the harness PID, so `process_identity()` refuses it and no real child process or kill signal is involved. It tests only generation commit ordering. [generation_matrix.py](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation_matrix.py#L304-L333), [stale-start case](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation_matrix.py#L484-L534). Real process lifecycle, real socket health, and OS-level multi-process behavior were **NOT_RUN** in this worker.

## Integration minimum implied by the evidence

1. Make corrupt `generations.json` fail closed; never silently restart a logical service generation at `1` after a parse failure.
2. Add `expected_generation` to `health()` and `verify()` and to both CLI subcommands; propagate it through dispatch and through verify's health-confirm delegation.
3. In `health()`, snapshot at least lease ID, owner, session, generation, PID, and process creation time under the allocation lock; probe outside the lock; reacquire and compare before any state write. Treat both success and failure as unattributable when the tuple changed, and return an explicit stale cause.
4. Apply the same final compare-and-commit rule to `start()` after its asynchronous process/probe section.
5. Preserve default `lookup_port_owner()` as exactly the v1 eight keys; keep generation and other v2 fields opt-in.

## Isolation incident and remediation

The first revision of this worker's harness placed `--root` before the CLI subcommand. The observed subprocesses used the repository `var/agent-port-lease` store rather than the intended isolated root, creating two synthetic `d03-cli` lease files, one synthetic generation key, and two synthetic trace lines. This was a worker harness error, not a product behavior test result.

Remediation completed in this run: the exact two synthetic lease files (`apl-51d6ea4916cf`, `apl-3f24b9433fbf`) were removed, only the `d03-cli-logical` generation key was removed, and exactly two `d03-cli` trace lines were filtered out. Backup copies and the cleanup receipt are under `var/port-engine-poc/v2/d03-wp5-2-generation/contamination-cleanup-backup/20261205T144518Z/`; cleanup exited `0` with `traceLinesBefore=3719`, `traceLinesAfter=3717`, `traceLinesRemoved=2`. Post-check of the active store returned `d03LeaseFiles=[]`, `d03GenerationKeyPresent=false`, `d03TraceLines=0`.

The final harness passes `--root` after the subcommand in [generation_matrix.py](../../../../../var/port-engine-poc/v2/d03-wp5-2-generation/generation_matrix.py#L572-L580). The final CLI fixture generation was `1` in the isolated store, and the active repository store post-check showed zero `d03-cli` residue. No other active-store bytes were intentionally modified.
