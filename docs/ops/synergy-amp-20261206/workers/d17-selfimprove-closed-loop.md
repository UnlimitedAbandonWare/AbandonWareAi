# D17 self-correction and CAS rollback

The isolated closed-loop check passed against the current working-tree Python modules at HEAD `34c9f5ee38e1017ab8883c1baa5a00e3cc9d6ceb`. Synthetic Antigravity Desktop and Devin records produced a pacing candidate. Matched evidence enabled one CAS commit to a sandbox file. A clean follow-up retained the postimage, and a later trial-bound Devin no-replay guard breach restored the original bytes. Five identical follow-up ticks created zero new signals, actions, transactions, or task queues.

## Signal paths

- The legacy incident path in [`collect.py`](../../../../scripts/selfimprove/collect.py#L58) accepts structured failed tool results, records controlled signatures from [`classify.py`](../../../../scripts/selfimprove/classify.py#L40), and deduplicates session records. [`prescribe.py`](../../../../scripts/selfimprove/prescribe.py#L39) issues advisory cards after repeated observations. [`verdict.py`](../../../../scripts/selfimprove/verdict.py#L11) checks source identity and receipt binding for acceptance. The fixture produced one `PROVIDER_AUTH_FAIL`, added zero incidents on reread, and returned `NOT_RUN` for an unbound zero-exit command receipt.
- The dynamic path reads Antigravity transcripts for registered conversations and classifies Devin evidence using state, reason, and acceptance fields. The fixtures distinguished a Desktop planner error, a Desktop rate limit, a Devin `cpu_wait` admission hold, a Devin rate limit, uncertain delivery, and failed verification. The admission hold, rate limits, and uncertain delivery carried `accepted=null`. The fixture's unregistered Desktop transcript was excluded and the raw error marker was absent from the normalized records. [`telemetry.py`](../../../../scripts/orch/dyn/telemetry.py#L148), [`telemetry.py`](../../../../scripts/orch/dyn/telemetry.py#L349)
- Fleet manifests separately feed the seven-signal `devin_lifecycle` rollup. The fixture counted four requests, three launches, two terminal records, zero accepted receipts, and one rate limit. The optional scheduled `--dyn-capability` path turns redacted observations into candidates through `emit_capability_prescriptions`. The test passed the real bridge output directly to the existing `run_scheduled_loop` API so the collector used only explicit fixture directories. [`signals.py`](../../../../scripts/selfimprove/signals.py#L371), [`bridges.py`](../../../../scripts/orch/dyn/bridges.py#L482), [`run.py`](../../../../scripts/selfimprove/run.py#L784)
- The Codex Desktop correction scheduler tracks local probe failures through its own case state. It requires consecutive matching failures and allows one claimed case at a time. This exercise used registered Antigravity transcript fixtures as its Desktop input. [`desktop_cycle.py`](../../../../scripts/selfimprove/desktop_cycle.py#L140), [`desktop_cycle.py`](../../../../scripts/selfimprove/desktop_cycle.py#L202)

## Observed closed loop

| Check | Result |
| --- | --- |
| Prescribe | The bridge emitted `fluid.dyn_pacing_and_brief` with `readyBatchLimit=10` and a shared-memory candidate. A separate compiler exercise suppressed a duplicate and capped seven distinct valid proposals at five. |
| Verify gates | Treatment-only compatible records yielded `INSUFFICIENT_COVERAGE`. The full isolated snapshot lacked its policy pack and yielded `INCOMPATIBLE`. Disabled promotion and a missing sink allowlist entry each produced zero actions even with an improved canary. |
| Apply | Twelve synthetic matched pairs across two strata yielded `IMPROVED`. The allowlisted fluid target committed once at generation 1. The recorded before/after SHA-256 values matched the on-disk bytes. |
| Keep | Twelve clean follow-up pairs bound to the active candidate yielded `NO_IMPROVEMENT` with coverage met. The same transaction remained active and its postimage was retained. |
| Roll back | A synthetic measured Devin `noReplayBreaches=1` event triggered `devin_no_replay_breach` with 24 cumulative bound pairs and coverage met. The transaction reached `ROLLED_BACK` at generation 2, its active entry cleared, and the restored SHA-256 equalled the baseline SHA-256. |
| Replay | Five identical replays each added zero signals and produced zero actions. Exactly one transaction remained. The generation and restored bytes stayed stable and the fixture task queue was absent. The harness rejects child-process and network calls during execution. |

The default configuration has `promotionEnabled=false` and `rollbackOnGuardFail=true`. Activation requires an explicit sink, a permitted fluid candidate, sufficient evidence, and an `IMPROVED` guard-clean aggregate verdict. The scheduled loop measures active trial harm by trial and target binding and applies the existing single-trial fallback for compatible legacy evidence. CAS rollback checks owner, committed generation, postimage, and artifact hashes before restoring the preimage. The `rollbackStatus` field records whether restoration succeeded. [`selfimprove.yaml`](../../../../configs/selfimprove.yaml#L9), [`prescribe.py`](../../../../scripts/selfimprove/prescribe.py#L195), [`measure.py`](../../../../scripts/selfimprove/measure.py#L268), [`run.py`](../../../../scripts/selfimprove/run.py#L539)

## Integration boundary

Automatic collection defaults to the treatment arm. A production trial needs explicit, comparable control and treatment observations with receipt evidence and trial/target identifiers. The capability bridge can propose pacing from a broad group of observations, and activation currently checks an aggregate verdict. Bind the canary evidence to the specific candidate and workload before using that verdict to authorize production promotion. The replay result covers repeated identical inputs and sandbox task generation. Provider calls, real registered-session processing, and any runtime consumer applying these pacing values were outside this isolated exercise. The existing compiler caps each invocation, and the ingestion cap applies to new records per invocation. The accumulated signal history is read again on later ticks. [`signals.py`](../../../../scripts/selfimprove/signals.py#L578), [`bridges.py`](../../../../scripts/orch/dyn/bridges.py#L482), [`run.py`](../../../../scripts/selfimprove/run.py#L673), [`run.py`](../../../../scripts/selfimprove/run.py#L848)

## Reproduction

From the repository root, run the fixture with Python 3.11. The command exited 0 and wrote [`evidence.json`](../../../../var/synergy-amp-poc/d17-selfimprove-closed-loop/evidence.json) with the transaction ID, full file hashes, guard evidence, and replay counts. All fixture inputs and transient CAS state were created in a temporary directory below the requested artifact path. The evidence file retains the working-tree module hashes from the run.

```powershell
python -B var/synergy-amp-poc/d17-selfimprove-closed-loop/verify_closed_loop.py
```

Seven existing focused CAS tests also passed. They cover forbidden targets, forged owners, TTL and guard rejection, generation and postimage drift, bound versus unattributed harm, sparse unrelated evidence, and harm isolated from an offsetting trial.
