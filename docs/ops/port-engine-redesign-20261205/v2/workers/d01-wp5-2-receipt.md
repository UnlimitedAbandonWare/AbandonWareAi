# d01-wp5-2-receipt — register-bound receipt trust verification

실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0

## Verdict

**CURRENT_IMPLEMENTATION_VULNERABLE / desired receipt-trust property NOT verified.** In an isolated temp lease root with a real loopback listener owned by this probe, both a caller-supplied dict and an arbitrary outside-root JSON receipt were redeemed by `register_bound` and persisted as `running` leases with `killAllowed=true`. The current source has no `issue_launch_receipt` issuer API, no `receipt-untrusted` cause, and no owner/session/exe or symlink/reparse validation in the `register_bound` receipt path. No product source was edited and no MAIN/Caddy process or protected port was touched.

## Commands run

| Command | Exit | Evidence |
|---|---:|---|
| `python -B var/port-engine-poc/v2/d01-wp5-2-receipt/wp5_2_receipt_probe.py --assert-secure` | 1 | `var/port-engine-poc/v2/d01-wp5-2-receipt/red-probe-assert-secure.log:1-4`; JSON summary `var/port-engine-poc/v2/d01-wp5-2-receipt/receipt-probe-results.json:364-372` |
| `python -B scripts/test_port_engine_redesign_v2.py TestPortEngineRedesignWave2.test_wp5_2_untrusted_dict_and_outside_root_receipt_refused_while_owned_issued_succeeds` | 1 | `var/port-engine-poc/v2/d01-wp5-2-receipt/red-focused-unittest.log:1-17`; failure anchor `scripts/test_port_engine_redesign_v2.py:91` |

The probe implementation is `var/port-engine-poc/v2/d01-wp5-2-receipt/wp5_2_receipt_probe.py`: real child listener setup at `:62-99`, static source fact extraction at `:102-137`, synthetic receipt shape at `:140-155`, per-case isolated `AgentPortLease` redemption at `:205-226`, case matrix at `:266-457`, and `--assert-secure` exit mapping at `:506-520`. Each case uses a separate temporary lease root below the artifact folder; the child process is killed only by the probe cleanup after registration evidence is collected.

## Source audit anchors

| Fact | Exact anchor |
|---|---|
| CLI exposes caller-controlled `--launch-receipt` | `scripts/agent_port_lease.py:1769-1778`; forwarded at `scripts/agent_port_lease.py:1877-1883` |
| missing receipt returns `receipt-required` | `scripts/agent_port_lease.py:1267-1268` |
| caller dict is accepted directly as `receipt_doc` | `scripts/agent_port_lease.py:1269-1270`; machine-extracted fact `receipt-probe-results.json:347-354` |
| arbitrary path JSON is read without a root jail, syntax validation of path components, symlink check, or reparse check | `scripts/agent_port_lease.py:1271-1277`; machine-extracted read anchor `receipt-probe-results.json:303-308` |
| only `pid`, `port`, and `pidStart` are parsed from the receipt | `scripts/agent_port_lease.py:1278-1283`; extracted field anchors `receipt-probe-results.json:317-346` |
| receipt pid/port equality is checked, then process existence/listener ownership/pidStart are checked | `scripts/agent_port_lease.py:1284-1285`, `scripts/agent_port_lease.py:1312-1331` |
| successful registration persists `processCreateTime`, `killAllowed=True`, and `state=running` | `scripts/agent_port_lease.py:1345-1349` |
| owner/session/exe receipt comparisons, `receipt-untrusted`, and symlink/reparse validation are absent from the whole `register_bound` body | range audited `scripts/agent_port_lease.py:1253-1365`; zero counts machine-recorded at `receipt-probe-results.json:355-361` |
| `issue_launch_receipt` does not occur in the implementation | count zero at `receipt-probe-results.json:309`; genuine owned-launch point is the existing `subprocess.Popen` at `scripts/agent_port_lease.py:947-955`, whose identity is already captured at `scripts/agent_port_lease.py:972-977` |

## Isolated runtime matrix

The listener was a synthetic child of this probe only; latest run observed pid/port/pidStart in `receipt-probe-results.json:291-297`. The observed executable path is a local Python interpreter path, not a secret.

| Case | Required secure result | Observed current result | Evidence |
|---|---|---|---|
| `untrusted_raw_dict` | reject, no lease, no kill permission | `ok=true`, state `running`, persisted `killAllowed=true` | `receipt-probe-results.json:4-32` |
| `outside_root_json` | reject as untrusted | `ok=true`, state `running`, persisted `killAllowed=true` | `receipt-probe-results.json:33-62` |
| correct synthetic shape below `run/g2-runtime` | positive shape control may succeed only if issuer provenance exists | current code accepts it, but this is **shape-only**, not trusted issuance | `receipt-probe-results.json:63-93` |
| correct synthetic shape below `var/agent-port-lease/receipts` | positive shape control may succeed only if issuer provenance exists | current code accepts it, but this is **shape-only**, not trusted issuance | `receipt-probe-results.json:94-124` |
| trusted-path receipt with wrong owner/session/exe | reject as receipt mismatch | accepted; persisted `killAllowed=true` | `receipt-probe-results.json:125-154` |
| trusted-path receipt missing owner/session/exe | reject as receipt mismatch | accepted; persisted `killAllowed=true` | `receipt-probe-results.json:155-184` |
| path beginning under `run/g2-runtime` but traversing outside the root | reject as untrusted | accepted; persisted `killAllowed=true` | `receipt-probe-results.json:185-214` |
| directory junction under `run/g2-runtime` pointing outside the root | reject as reparse/untrusted | junction creation exit 0; receipt through junction accepted; persisted `killAllowed=true` | `receipt-probe-results.json:215-250` |
| wrong-pid positive control | reject `receipt-mismatch` | rejected `receipt-mismatch`, zero lease files | `receipt-probe-results.json:251-271` |
| trusted issuer redemption | `issue_launch_receipt` issues and trusted receipt redeems | API missing (`issue-launch-receipt-missing`) | `receipt-probe-results.json:272-287` |

Summary counters: 10 expectations, 3 pass, 7 fail; `desiredPropertyVerified=false`; `untrustedKillAllowedReproduced=true`; `trustedIssuerApiPresent=false` (`receipt-probe-results.json:364-372`).

## Interpretation and minimal integration implication

1. The vulnerability is not a missing pid check: pid, port, listener ownership, and pidStart are already compared (`scripts/agent_port_lease.py:1284-1285`, `:1312-1331`). The defect is that those facts only identify a process; they do not prove that a trusted launcher delegated kill authority to the caller.
2. A root path allowlist alone would not be sufficient. The probe shows wrong owner/session/exe and reparse-through-junction receipts are currently accepted even when the input string is inside a would-be trusted root. Validation must cover both location and provenance.
3. The smallest safe integration direction is the one already described in Wave-2 review: issue receipts only from the owned launch path around `subprocess.Popen` (`scripts/agent_port_lease.py:947-955`) or an equivalently proven launcher object; store them in root-jailed `run/g2-runtime/*.json` or `var/agent-port-lease/receipts/*.json`; reject raw dicts, outside/traversed/reparse paths, missing or mismatched owner/session/port/pid/pidStart/exe, and unproven provenance before any `killAllowed=true` write at `scripts/agent_port_lease.py:1348`.
4. The existing focused Wave-2 unittest already encodes the desired negative behavior at `scripts/test_port_engine_redesign_v2.py:88-99` and trusted issuance/redemption behavior at `:101-128`; it is currently RED because the first raw dict assertion observes `ok=True` (`red-focused-unittest.log:9-17`).

## Acceptance mapping

1. Isolated reproduction script + JSON results: PASS — `wp5_2_receipt_probe.py` and `receipt-probe-results.json` exist under `var/port-engine-poc/v2/d01-wp5-2-receipt/`.
2. Verify untrusted dict/outside-root receipts cannot obtain `killAllowed=True` while trusted issued receipts succeed: **FAIL for current product source** — untrusted inputs did obtain `killAllowed=True`; trusted issuer API is absent. Verification itself was executed and evidence is exact.
3. Report with exact file:line anchors: PASS — this report anchors source, probe, logs, and JSON results above.
