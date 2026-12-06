# d10 — State-driven conditional relay and dependency handoff

Machine-readable companion: `data/agent-handoff/randomness-refinement-20261205/workers/d10-relay-dag.json`.

## 1. Contract

This worker formalizes the relay rules for the SOL 6.2 + Devin rotation. It does **not** create another queue, database, or runtime store. The authoritative stores remain:

- Agent Eye snapshots and their 13 canonical states (`scripts/orch/eye/schema.py:19-33`).
- Commander SQLite rollback-journal 13-signal protocol (`scripts/orch/commander_state.py:47-61`, schema at `:141-240`).
- FleetProgress `devin-fleet-progress/v1` manifests (`scripts/devin_fleet_progress.py:23-25`).
- The normalized 10-state rotation vocabulary in `scripts/randomness_refinement/engine.py:34-45` and the ownership fence in `:815-917`.

The normalized state is a **projection at decision time**, not persisted truth. If the sources disagree, the stricter ownership/receipt evidence wins and the task stays `WAITING`, `RECOVERING`, or `BLOCKED`; no event is invented.

## 2. Zero-sleep relay rule

A state transition may fire only from one of these committed events:

1. Commander signal committed in SQLite with idempotency receipt (`commander_state.py:566-597`, `:1004-1010`), optionally followed by named-pipe wakeup (`:1014-1015`).
2. Exact Devin run-id terminal status plus result receipt and digest (`devin_fleet_progress.py:725-824`).
3. Dependency/finding materialization from parent `PASS`, exact `run_id`, `resultSha256`, and optional finding code (`:893-944`, `:1006-1028`).
4. SOL 6.2 wave completion observed through `as_completed` completion events (`:1428-1435`).
5. Ownership fence decision from generation/preimage/live-owner evidence (`engine.py:815-917`).

`time.sleep` in a supervisor loop is only a liveness/reconciliation backstop (`devin_fleet_progress.py:1748-1782`, `:1801-1814`). It is never evidence that a dependency was satisfied, a worker finished, a lease was released, or a cooldown ended successfully. A missing event means `WAITING`; it never means success.

## 3. Projection of the three existing schemas

### 3.1 Eye 13 states → 10 rotation states

| Eye state | Rotation projection | Required interpretation |
| --- | --- | --- |
| `RUNNING` | `RUNNING` / `ANALYZING` | Edit/write execution is `RUNNING`; read-only execution is `ANALYZING` (`engine.py:806-807`, Eye classifier `state_classifier.py:125-132`). |
| `IDLE` | `READY` / `PLANNING` | `READY` when a scope plan exists; otherwise `PLANNING` (`engine.py:804,810`). |
| `QUEUED` | `WAITING` | Admission or dispatch is pending; no duplicate taskKey launch. |
| `WAITING` | `WAITING` | Dependency, response, lease, or capacity event unresolved. |
| `BLOCKED` | `BLOCKED` | Policy/access/lease/scope conflict evidence exists. |
| `RATE_LIMITED` | `WAITING` | Cooldown is explicit; same-call retry remains forbidden. |
| `UNRESPONSIVE` | `RECOVERING` / `BLOCKED` | Recover only from checkpoint/receipt evidence; without one, block. |
| `DELIVERY_UNKNOWN` | `WAITING` / `RECOVERING` / `BLOCKED` | Keep exact run/session binding; reconcile before replacement. |
| `RETURNED` | `HANDOFF` / `VERIFYING` | Worker returned, but independent acceptance and release are still gates. |
| `VERIFYING` | `VERIFYING` | Independent review is active; owner self-review is not evidence. |
| `COMPLETED` | `COMPLETED` only when accepted and not handoff-pending | Otherwise it remains `VERIFYING` or `HANDOFF`. |
| `FAILED` | `BLOCKED` / `RECOVERING` | Failure is terminal until a bounded repair edge is admitted. |
| `UNKNOWN` | `RECOVERING` / `BLOCKED` | Reconcile exact execution evidence before any new `RUNNING`/`RESERVED`. |

### 3.2 Commander 13 signals → 10 rotation states

| Signal | Rotation projection | Relay meaning |
| --- | --- | --- |
| `REQUEST` | `READY` | Candidate request is registered only after acyclic dependency and unique taskKey checks (`commander_state.py:661-723`). |
| `RESERVED` | `PLANNING` | Capacity/reservation exists, but execution has not started (`:727-760`). |
| `ACK` | `HANDOFF` | Ownership transfer only when it strictly answers the exact `HANDOFF` (`:787-803`). |
| `RUNNING` | `RUNNING` / `ANALYZING` | Exact execution row and attempt exist; read-only projects to `ANALYZING`. |
| `HEARTBEAT` | same active execution projection | Refreshes an existing active row only; never creates a phantom execution (`:893-899`). |
| `THROTTLED` | `WAITING` | Cooldown/retry timestamp is explicit; no same-call retry. |
| `UNKNOWN` | `RECOVERING` | Must be reconciled before more execution (`:727-735`, `:768-781`). |
| `HANDOFF` | `HANDOFF` | Target must differ from sender; ownership does not move until strict `ACK`. |
| `COMPLETED` | `VERIFYING` | Worker terminal declaration is not independent acceptance. |
| `VERIFIED` | `VERIFYING` | Non-empty independent evidence exists, awaiting acceptance (`:783-817`). |
| `ACCEPTED` | `COMPLETED` | Same-attempt, same-epoch independent verification is bound (`:804-817`). |
| `FAILED` | `BLOCKED` | Terminal failure evidence; repair requires a separate legal edge. |
| `CANCELLED` | `BLOCKED` | Terminal cancellation; dependents may not treat it as pass. |

### 3.3 FleetProgress stages → 10 rotation states

| FleetProgress stage | Rotation projection | Relay meaning |
| --- | --- | --- |
| `READY` | `READY` | Dependencies/findings satisfied and no overlapping writer (`devin_fleet_progress.py:1024-1028`, `:1181-1188`). |
| `AWAITING_FINDING` | `WAITING` | Exact parent result receipt and finding code are not yet committed. |
| `DEPENDENCY_HOLD` | `WAITING` / `BLOCKED` | Named dependency failure is being repaired, or no legal repair exists. |
| `CLAIM_WAIT` | `WAITING` | Ownership conflict unresolved; TTL is not owner-death proof. |
| `SUBMITTING` | `WAITING` | Registration/run-id receipt not yet bound. |
| `ACTIVE` | `RUNNING` / `ANALYZING` | Exact run id is active; access decides read/write projection. |
| `UNOBSERVED` | `WAITING` / `RECOVERING` | Late publication or missing observation requires exact reconciliation. |
| `REVIEW` | `VERIFYING` | Terminal row returned and exact result receipt is under evaluation. |
| `NO_RESULT` | `RECOVERING` | Terminal status without result must be reconciled before replacement. |
| `RUNTIME_REVIEW` | `VERIFYING` | Runtime-affecting edit awaits runtime verification before release. |
| `RELEASE_PENDING` | `HANDOFF` | Terminal edit outcome is known but lease release is not yet proven. |
| `RELEASE_HOLD` | `BLOCKED` | Claim generation/release proof missing; ownership is not free. |
| `REGISTRATION_HOLD` | `BLOCKED` | Scope/binding/continuity evidence invalid or unavailable. |
| `ACCESS_HOLD` | `BLOCKED` | 401/403/429 or provider-policy boundary; no retry. |
| `SOL_DELIVERY_HOLD` | `WAITING` / `RECOVERING` | SOL delivery unreconciled; do not duplicate the fallback worker. |
| `PASS` | `COMPLETED` with `acceptanceCredit=true` | Exact accepted receipt, digest, and PASS evidence (`:596-617`, `:820-824`). |
| `FAIL` | `BLOCKED` | Terminal failure; repair is isolated behind failure evidence. |
| `SKIPPED` | `COMPLETED` lane-terminal with `acceptanceCredit=false` | Branch deliberately not taken; it can release a lane but never satisfies a PASS dependency. |

## 4. State transition preconditions

The machine-readable DAG encodes the full transition list. The non-negotiable gates are:

1. `READY → PLANNING`: scope paths, acyclic dependencies, acceptance contract, provider/model pins, and candidate capacity are explicit.
2. `PLANNING → READY`: a committed candidate/FleetProgress binding exists; execution has not been launched.
3. `READY → ANALYZING`: read-only admission event; no write lease.
4. `READY → RUNNING`: exact unique run id, file-scoped ownership, disjoint writer scope, matching generation/preimages, and live capacity.
5. `RUNNING/ANALYZING → WAITING`: only a committed throttle/rate-limit/dependency/capacity/delivery/claim event.
6. `WAITING → READY`: exact dependency/finding/capacity/release receipt; never elapsed time.
7. `RUNNING/ANALYZING → VERIFYING`: terminal returned status and exact result receipt agree.
8. `VERIFYING → HANDOFF`: independent verification exists and ownership release/transfer is required.
9. `VERIFYING → COMPLETED`: independent `VERIFIED` plus `ACCEPTED`, or FleetProgress `PASS` with exact digest.
10. `HANDOFF → READY`: strict `HANDOFF+ACK` or `release-edit status=released` is observed; the old owner can no longer write.
11. Nonterminal → `RECOVERING`: unknown/unresponsive/delivery/boot/context evidence is preserved and replacement is bounded.
12. `RECOVERING → READY`: dead-owner proof, generation bump, and preimage match (or quarantine) exist.
13. Any nonterminal → `BLOCKED`: auth/quota boundary, scope conflict, stale generation, preimage drift, missing evidence, or terminal failure.
14. `BLOCKED → RECOVERING`: only through a reviewed repair edge with linked prior failure receipt and isolated ownership.

## 5. Ownership release receipts

No downstream task or replacement may inherit write authority until one of these receipts exists:

- **Fleet terminal edit release**: `release-edit` returns `status=released`; runtime-affecting edits first record runtime verification enqueue proof (`devin_fleet_progress.py:695-702`, `:973-1003`).
- **Commander ownership transfer**: strict `HANDOFF` + `ACK` matching sender, target, owner, task, attempt, and `ownershipEpoch`; the epoch increments exactly once (`commander_state.py:787-823`).
- **Independent acceptance**: non-empty `VERIFIED` evidence from an independent verifier followed by same-attempt/same-epoch `ACCEPTED` (`:783-817`).
- **Exact result receipt**: status/result run id, acceptance state, checklist, and `resultSha256` agree (`devin_fleet_progress.py:596-617`).
- **Finding activation**: parent `PASS` + exact `run_id` + `resultSha256` + finding code materializes `activatedBy` (`:893-944`).
- **Proven-dead-owner reclaim**: owner is proven exited/reused and terminal in fleet; generation is bumped; preimage drift is quarantined (`engine.py:838-917`).

TTL expiry, `pid=null`, a missing process, or elapsed time alone is never a release receipt.

## 6. Failure-isolation boundaries

Failures stay inside the smallest boundary that can prove them:

| Boundary | Required isolation |
| --- | --- |
| Provider/auth/quota | `ACCESS_HOLD`/`BLOCKED` or cooldown `WAITING`; no same-call retry after 401/403/429 (`devin_fleet_progress.py:772-781`). |
| Write scope | Overlapping writer waits for strict release or proven-dead-owner reclaim (`:1181-1188`). |
| Late writer / preimage | Quarantine stale generation or drifted patch; preserve current tree (`engine.py:838-856`). |
| Dependency failure | Hold or skip only dependent branches; independent branches continue (`devin_fleet_progress.py:1006-1028`). |
| Unknown execution | Reconcile exact run/session before any new admission (`commander_state.py:727-781`, `:1019-1079`). |
| Registration binding | `REGISTRATION_HOLD`; never reuse a run id or invent a receipt (`devin_fleet_progress.py:1126-1177`). |
| Fleet circuit/admission | Stop new admissions while circuit/capacity evidence is closed or zero (`:1064-1078`, `:1537-1560`). |

## 7. SOL 6.2 ↔ Devin wave relay

- **Devin wave admission**: only `READY` jobs with satisfied dependencies/findings, no write overlap, live capacity, and legal binding enter submission (`devin_fleet_progress.py:1059-1178`).
- **Devin → SOL 6.2**: fallback requires classified eligibility, continuity handoff recording, pool capacity after verifier reservation, and exact job binding (`:1308-1439`). Delivery exceptions become `SOL_DELIVERY_HOLD`/`WAITING`, not silent duplication.
- **SOL 6.2 → Devin**: the continuity ledger handoff must exist and rebuild the original constrained spec; missing or invalid evidence becomes `REGISTRATION_HOLD` (`:1109-1125`).
- **Independent SOL verification**: anchor `PASS` plus exact digest submits verifier slots; wrong or missing verifier model evidence holds acceptance (`:522-593`).
- **Runtime verification before release**: runtime-affecting edits enqueue verification before lease release; absent proof means no release (`:973-1003`).
- **Wave completion**: parallel SOL read-only lanes complete through `as_completed` events (`:1428-1435`); edit lanes remain serialized by ownership/scope.

These rules preserve the existing SOL 5 / Devin 20 wave split in `05-sol5-devin20-rotation-ledger.md:20-23` while making the handoff causal: an event/receipt moves the DAG; a timer only schedules another look.
