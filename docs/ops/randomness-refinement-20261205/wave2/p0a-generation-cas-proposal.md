# P0a proposal: generation CAS for coordinator claims

Status: **PROPOSAL ONLY**. `scripts/central_exec_coordinator.py` is a protected `fixed_core` path; Codex SOL #02 applies this diff only after approval. No product source was edited for this proposal.

## Base and postimage identity

- Original working-tree base file: `scripts/central_exec_coordinator.py` (LF line endings), SHA-256 `1b271706cec5509a38b1fbce32f600c6e2bf64eb265546dd7457b4552182ec4a`, length `51126` bytes.
- This diff **stacks on the d07 Store durability proposal**, whose validated intermediate postimage is SHA-256 `ee7b0845df6802ecd0f87bd9106022bd9aac85f96b5f79c02d9bcd3a55a016b1`, length `53990` bytes.
- Validated d07+generation-CAS postimage SHA-256 (temporary copy only): `b07ec130699c6a9a1b76f5aea75c9587431559c9a8282930273d845f3447bee8`, length `62898` bytes.
- Unified-diff SHA-256: `56ac80a098e2c129e68d017b97910d2a30949fb0b8fb71c495512c717e653d93`.
- Apply validation: original base + `d07.patch` + this diff -> exit `0` for both `git apply --check` and `git apply`; applied bytes equal the tested temporary copy (`bytes_equal True`).

## Scope and foreign-block preservation proof

The diff touches only `scripts/central_exec_coordinator.py` in the temporary validation copy. It adds generation helpers before `_owner_live`, migrates one state field in `Store`, changes claim/release/completion/resolve fencing, makes run evidence visible to the reaper, labels expiry classes, and adds `--claim-gen` to `claim-edit`. It does **not** edit the foreign uncommitted reconcile/resolve-verify implementation.

Byte proof for the exact `def cmd_reconcile_verify(...)` block, using the d07 boundary (function body through its final newline, excluding the blank separator before `def cmd_reap_stale(...)`):

| Tree | File SHA-256 | Foreign block bytes | Foreign block SHA-256 |
| --- | --- | ---: | --- |
| original working tree | `1b271706cec5509a38b1fbce32f600c6e2bf64eb265546dd7457b4552182ec4a` | 3971 | `90d211215c7c91ca417646e36cc2b767dea09de2dc8fa6b57d41175503bebfde` |
| d07 postimage | `ee7b0845df6802ecd0f87bd9106022bd9aac85f96b5f79c02d9bcd3a55a016b1` | 3971 | `90d211215c7c91ca417646e36cc2b767dea09de2dc8fa6b57d41175503bebfde` |
| d07+this proposal postimage | `b07ec130699c6a9a1b76f5aea75c9587431559c9a8282930273d845f3447bee8` | 3971 | `90d211215c7c91ca417646e36cc2b767dea09de2dc8fa6b57d41175503bebfde` |

## Behavioral contract implemented by the diff

1. `state.json` gains a backward-compatible durable `claimGenerations` high-water table per worker. `Store._decode_state` migrates legacy in-memory state by scanning live claims before any lazy reap, so a worker reacquiring after release/reap receives a monotonically higher generation instead of resetting to generation 1.
2. Generation is an ownership epoch. Initial acquisition and run/task/process rebinding mint the next high-water generation. Same-run heartbeat/binding refreshes retain the epoch and preserve `acquiredAt`, so a current owner is not made stale by its own liveness update.
3. `claim-edit` accepts `--claim-gen`. Once the epoch has advanced, a heartbeat/refresh/bind attempt without a matching generation fails closed; a supplied stale generation returns exactly `claim-generation-mismatch` before mutating paths, expiry, runId, taskId, preimages, or process binding.
4. `release-edit` uses the same CAS before release. Legacy no-proof release remains available only for generation 1/high-water 1, where there is no older surviving epoch. After epoch advance, missing proof is ambiguous and denied; exact run/task/pid/acquisition proof retains the existing compatibility path, while correct current-generation release behavior is unchanged.
5. Completed-edit binding in `enqueue-verify` now returns the specific `claim-generation-mismatch` denial rather than the generic completion proof failure when the generation is stale. The ticket is not enqueued and `claim["runId"]` is not overwritten.
6. `resolve-verify` atomically pre-checks selected completed-edit tickets. A ticket minted by a stale generation is not resolved and no other ticket in that resolution batch is mutated; current-generation tickets resolve normally. Plain advisory tickets are unaffected.
7. Active worker-linked fleet evidence is visible to both the lazy reaper and explicit inspector. A pid=null preclaim with active fleet evidence survives TTL; when no run/active evidence exists, TTL expiry is explicitly only `local-wait-expiry` (`terminationEvidence: none`), never worker-death evidence. `terminal_run` and `dead_pid` are labeled as termination evidence. A preboot timestamp alone no longer kills an unexpired pid=null remote/headless preclaim.
8. Operational rule encoded by the contract: a pid=null preclaim must receive its runId binding (or have active worker-linked fleet evidence) before TTL expiry. If it does not, the expired object is only a local wait reservation; durable high-water CAS prevents that late worker from reclaiming or overwriting the newer epoch.

## d04 late-writer window disposition

| d04 window | Disposition after this proposal | Reason/evidence |
| --- | --- | --- |
| W1 TTL expiry of pid=null preclaim admits foreign writer | **CLOSED for registered/active workers; authority closed otherwise** | Active worker-linked evidence retains the preclaim and foreign overlap remains a conflict. If evidence is absent, the local wait may expire, but the reacquired generation is monotonic and stale heartbeat/release/bind/resolve is denied. |
| W2 active fleet evidence invisible to lazy/default paths | **CLOSED** | `_owner_live` consults worker-linked lookup for unbound entries; explicit inspection constructs the lookup even without legacy `--verify-runs`. |
| W3 missing/ambiguous evidence collapses to `ttl_expired` | **HOLD (intentional local-wait contract)** | Central cannot prove an unobserved remote start from absence of evidence without abolishing the legacy TTL wait boundary. The safety invariant is still closed: expiry is labeled `local-wait-expiry`, not death, and generation CAS prevents overwrite authority. |
| W4 local reboot drops unexpired remote preclaim | **CLOSED** | Local boot time is no longer treated as death evidence for ownership-unbound remote/headless preclaims. |
| W5 same-worker pid=null run rebinding creates older live writer | **CLOSED when active evidence exists; otherwise HOLD under W3 evidence boundary** | Active run evidence blocks rebind with `run-id-active-conflict`; if the previous run is unobserved and a new epoch is admitted, stale generation operations are denied. |
| W6 terminal-run reap precedes completion verification/late publication | **HOLD** | A terminal run receipt is still termination evidence, and this central-only diff cannot know fleet late-publication state or rewrite fleet handoff timing. Rebinding/verification integration remains a fleet-side follow-up; stale generation cannot mutate the newer epoch after reacquisition. |
| W7 trusted recovery holes (`release --id`, absent release, loose proof) | **PARTLY CLOSED / recovery HOLD** | Loose post-epoch release without proof is denied. `release --id` remains an explicitly trusted operator escape hatch, and absent-release idempotency is retained for legacy fleet finalization; neither is represented as owner proof. |

## Exact unified diff

```diff
--- a/scripts/central_exec_coordinator.py
+++ b/scripts/central_exec_coordinator.py
@@ -214,22 +214,100 @@
         return None
 
 
+def _generation_value(value, default=0):
+    try:
+        generation = int(value)
+    except (TypeError, ValueError):
+        return default
+    return generation if generation > 0 else default
+
+
+def _generation_table(doc):
+    """Durable per-worker high-water generations, migrated in memory."""
+    table = doc.setdefault("claimGenerations", {})
+    if not isinstance(table, dict):
+        raise CoordError("state-corrupt:claimGenerations")
+    for claim in doc.get("claims", []):
+        if not isinstance(claim, dict):
+            continue
+        worker = claim.get("worker")
+        generation = _generation_value(claim.get("generation"))
+        if worker and generation:
+            table[worker] = max(_generation_value(table.get(worker)), generation)
+    return table
+
+
+def _claim_generation_highwater(doc, worker):
+    return _generation_value(_generation_table(doc).get(worker))
+
+
+def _record_claim_generation(doc, worker, generation):
+    generation = _generation_value(generation)
+    if worker and generation:
+        table = _generation_table(doc)
+        table[worker] = max(_generation_value(table.get(worker)), generation)
+
+
+def _generation_cas_failure(doc, claim, expected_gen, *, allow_identity_proof=False):
+    """Return a denial when the caller cannot prove the current claim epoch.
+
+    The first generation of a worker lineage remains legacy-compatible when no
+    proof is supplied: there is no older surviving epoch that caller could be.
+    Once the epoch advances (rebind, heartbeat migration, reap/reacquire), a
+    mutation without a matching generation is ambiguous and fails closed.  A
+    supplied stale generation always uses the exact claim-generation-mismatch
+    contract.
+    """
+    worker = claim.get("worker")
+    current = _generation_value(claim.get("generation"), 1)
+    highwater = max(_claim_generation_highwater(doc, worker), current)
+    expected = None if expected_gen is None else _generation_value(expected_gen, -1)
+    stale_highwater = current < highwater
+    mismatched = expected is not None and expected != current
+    ambiguous_legacy = (expected is None and not allow_identity_proof
+                        and not (current == 1 and highwater == 1))
+    if not (stale_highwater or mismatched or ambiguous_legacy):
+        return None
+    body = {"status": "denied", "reason": "claim-generation-mismatch",
+            "worker": worker, "expectedGen": expected,
+            "currentGen": current, "generationHighWater": highwater}
+    if expected is None:
+        body["generationRequired"] = True
+    return body
+
+
 def _owner_live(entry, now, boot=None):
-    if (entry.get("runId") or entry.get("run_id")) and _claim_run_state(entry) not in TERMINAL_RUN_STATES:
+    """Conservative ownership retention used by the lazy reaper.
+
+    A pid=null preclaim is only a local wait reservation.  Its TTL may expire
+    that reservation, but clock expiry is not worker-death evidence; durable
+    generation fencing in the mutating operations is what prevents a late
+    writer from using the reaped epoch.  Active worker-linked fleet evidence
+    still retains the claim here so a slow but registered start is not reaped
+    merely because the central runId backfill has not arrived yet.
+    """
+    probe = _owner_probe(entry)
+    run_bound = bool(entry.get("runId") or entry.get("run_id"))
+    run_state = None
+    if run_bound or not probe["bound"]:
+        run_state = _claim_run_state(entry)
+    if run_state in ACTIVE_RUN_STATES or run_state == "DELIVERY_UNKNOWN":
         return True
-    probe = _owner_probe(entry)
+    if run_bound and run_state not in TERMINAL_RUN_STATES:
+        return True
     if probe["dead"]:
         return False
-    if not probe["bound"] and boot is not None:
-        acquired = parse_iso(entry.get("acquiredAt"))
-        if acquired is not None and acquired.tzinfo is not None and acquired < boot - timedelta(seconds=5):
-            return False
+    if not probe["bound"] and run_state in TERMINAL_RUN_STATES:
+        return False
     expires = parse_iso(entry.get("expiresAt"))
     if expires is None or expires > now:
         return True
-    # TTL is only the fallback for entries with no process binding. Once a
-    # bound owner is not proven dead/reused, expiry is a stale observation --
-    # never proof that the writer stopped -- so the central claim stays fenced.
+    # A local boot is not termination evidence for an ownership-unbound
+    # remote/headless preclaim, so the old preboot drop is deliberately absent.
+    # TTL remains only a local-wait fallback for entries with no process
+    # binding.  Once a bound owner is not proven dead/reused, expiry is a stale
+    # observation -- never proof that the writer stopped -- so the central
+    # claim stays fenced.
     return bool(probe["bound"])
 
 
@@ -301,7 +379,8 @@
     @staticmethod
     def _default_state():
         return {"schemaVersion": SCHEMA, "claims": [],
-                "verifyQueue": [], "portAuth": None}
+                "verifyQueue": [], "portAuth": None,
+                "claimGenerations": {}}
 
     @staticmethod
     def _decode_state(raw):
@@ -309,8 +388,9 @@
         if not isinstance(doc, dict):
             raise ValueError("state-not-object")
         for key, default in (("claims", []), ("verifyQueue", []),
-                             ("portAuth", None)):
+                             ("portAuth", None), ("claimGenerations", {})):
             doc.setdefault(key, default)
+        _generation_table(doc)
         return doc
 
     @staticmethod
@@ -539,36 +619,66 @@
             return {"status": "conflict", "reason": "source-target-overlap",
                     "conflicts": hits}, 7
         claim = next((c for c in doc["claims"] if c["worker"] == worker), None)
-        if claim is None:
+        new_claim = claim is None
+        rebind_epoch = new_claim
+        if new_claim:
             claim = {"id": f"ce-{worker}", "worker": worker, "paths": [],
                      "generation": 0}
             doc["claims"].append(claim)
         else:
+            expected_gen = getattr(args, "claim_gen", None)
+            cas_failure = _generation_cas_failure(doc, claim, expected_gen)
+            if cas_failure is not None:
+                store.save(doc)
+                return cas_failure, 3
             prev_run = claim.get("runId")
-            if (run_id and prev_run and prev_run != run_id
-                    and claim.get("pid") and _owner_live(claim, now)):
-                store.save(doc)
-                return {"status": "conflict", "reason": "run-id-active-conflict",
-                        "ownerRunId": prev_run,
-                        "generation": int(claim.get("generation") or 1)}, 7
             prev_task = claim.get("taskId")
-            if (task_id and prev_task and prev_task != task_id
-                    and claim.get("pid") and _owner_live(claim, now)):
-                store.save(doc)
-                return {"status": "conflict", "reason": "task-id-active-conflict",
-                        "ownerTaskId": prev_task,
-                        "generation": int(claim.get("generation") or 1)}, 7
+            probe = _owner_probe(claim)
+            run_state = _claim_run_state(claim) if prev_run else None
+            owner_evidence_active = (
+                run_state in ACTIVE_RUN_STATES or run_state == "DELIVERY_UNKNOWN"
+                or probe["live"] or (probe["bound"] and not probe["dead"]
+                                     and run_state not in TERMINAL_RUN_STATES)
+            )
+            if run_id and prev_run and prev_run != run_id:
+                if owner_evidence_active:
+                    store.save(doc)
+                    return {"status": "conflict", "reason": "run-id-active-conflict",
+                            "ownerRunId": prev_run,
+                            "generation": int(claim.get("generation") or 1)}, 7
+                rebind_epoch = True
+            if task_id and prev_task and prev_task != task_id:
+                if owner_evidence_active:
+                    store.save(doc)
+                    return {"status": "conflict", "reason": "task-id-active-conflict",
+                            "ownerTaskId": prev_task,
+                            "generation": int(claim.get("generation") or 1)}, 7
+                rebind_epoch = True
+            if pid is not None and claim.get("pid") not in (None, pid):
+                rebind_epoch = True
         preimages = claim.setdefault("preimages", {})
         for path, sha in _claim_preimages(SCRIPT_DIR.parent, paths).items():
             preimages.setdefault(path, sha)
-        prev_gen = int(claim.get("generation") or 0)
+        prev_gen = _generation_value(claim.get("generation"))
+        prior_acquired_at = claim.get("acquiredAt")
+        highwater = max(_claim_generation_highwater(doc, worker), prev_gen)
         refreshed = _entry(worker, pid, args.ttl_sec, now, task_id)
         if pid is None and claim.get("pid"):
             # Extending a scope without a PID must keep its existing process binding.
             for key in ("pid", "pidStart", "hostHash"):
                 del refreshed[key]
         claim.update(refreshed)
-        claim["generation"] = prev_gen + 1
+        if not rebind_epoch and prior_acquired_at:
+            # A same-epoch heartbeat extends expiresAt; it does not move the
+            # acquisition fence that completion tickets already captured.
+            claim["acquiredAt"] = prior_acquired_at
+        # Generation is an ownership epoch, not a counter for routine lease
+        # heartbeats.  Initial acquisition and run/task/process rebinding mint
+        # the next durable high-water generation; same-run heartbeat/binding
+        # refreshes keep the current epoch so the current owner is not made
+        # stale by its own liveness update.
+        claim["generation"] = highwater + 1 if rebind_epoch or not prev_gen else prev_gen
+        _record_claim_generation(doc, worker, claim["generation"])
         if run_id:
             claim["runId"] = run_id
         claim.update(metadata)
@@ -593,13 +703,15 @@
         if claim is not None:
             cur_gen = int(claim.get("generation") or 1)
             cur_run = claim.get("runId")
+            identity_proof = (expected_acquired_at is not None or expected_run is not None
+                              or expected_task is not None or release_pid is not None)
+            cas_failure = _generation_cas_failure(
+                doc, claim, expected_gen, allow_identity_proof=identity_proof)
+            if cas_failure is not None:
+                store.save(doc)
+                return cas_failure, 3
             if expected_acquired_at is not None and claim.get("acquiredAt") != expected_acquired_at:
                 return {"status": "denied", "reason": "claim-acquisition-mismatch"}, 3
-            if expected_gen is not None and int(expected_gen) != cur_gen:
-                store.save(doc)
-                return {"status": "denied", "reason": "claim-generation-mismatch",
-                        "worker": worker, "expectedGen": int(expected_gen),
-                        "currentGen": cur_gen}, 3
             if expected_run and cur_run and expected_run != cur_run:
                 store.save(doc)
                 return {"status": "denied", "reason": "claim-run-id-mismatch",
@@ -637,18 +749,41 @@
             "released": released}, 0
 
 
-def _completion_binding(claim, args):
+def _completion_binding_error(claim, args, doc=None):
+    """Validate the completion bind and return (binding, denial-body)."""
     generation = getattr(args, "claim_gen", None)
     acquired_at = getattr(args, "claim_acquired_at", None)
     run_id = _run_id({"runId": getattr(args, "run_id", None)})
     task_id = getattr(args, "task_id", None)
     if not run_id or not acquired_at or type(generation) is not int or generation < 1:
-        return None
-    if (claim.get("generation") != generation or claim.get("acquiredAt") != acquired_at
-            or claim.get("runId") not in (None, run_id) or claim.get("taskId") != task_id):
-        return None
-    return {"claimGeneration": generation, "claimAcquiredAt": acquired_at, "runId": run_id,
-            "taskId": task_id}
+        return None, {"status": "denied", "reason": "completion-claim-unproven"}
+    current = _generation_value(claim.get("generation"), 1)
+    if claim.get("generation") != generation:
+        body = {"status": "denied", "reason": "claim-generation-mismatch",
+                "worker": claim.get("worker"), "expectedGen": generation,
+                "currentGen": current}
+        if doc is not None:
+            body["generationHighWater"] = max(
+                _claim_generation_highwater(doc, claim.get("worker")), current)
+        return None, body
+    if claim.get("acquiredAt") != acquired_at:
+        return None, {"status": "denied", "reason": "claim-acquisition-mismatch",
+                      "worker": claim.get("worker")}
+    if claim.get("runId") not in (None, run_id):
+        return None, {"status": "denied", "reason": "claim-run-id-mismatch",
+                      "worker": claim.get("worker"), "expectedRunId": run_id,
+                      "currentRunId": claim.get("runId")}
+    if claim.get("taskId") != task_id:
+        return None, {"status": "denied", "reason": "claim-task-id-mismatch",
+                      "worker": claim.get("worker"), "expectedTaskId": task_id,
+                      "currentTaskId": claim.get("taskId")}
+    return {"claimGeneration": generation, "claimAcquiredAt": acquired_at,
+            "runId": run_id, "taskId": task_id}, None
+
+
+def _completion_binding(claim, args):
+    binding, _ = _completion_binding_error(claim, args)
+    return binding
 
 
 def has_completed_edit_binding(ticket):
@@ -683,9 +818,9 @@
             claim = next((c for c in doc["claims"] if c["worker"] == worker), None)
             if not claim or not paths or any(p not in claim["paths"] for p in paths):
                 return {"status": "denied", "reason": "completion-scope-unproven"}, 3
-            binding = _completion_binding(claim, args)
+            binding, binding_error = _completion_binding_error(claim, args, doc)
             if binding is None:
-                return {"status": "denied", "reason": "completion-claim-unproven"}, 3
+                return binding_error, 3
             try:
                 expected = json.loads(getattr(args, "expected_postimages", None) or "{}")
             except (TypeError, ValueError):
@@ -772,6 +907,32 @@
     return body, 0 if allowed else 3
 
 
+def _completion_ticket_cas_failure(doc, ticket):
+    """Fail resolution of a completed-edit ticket minted by a stale epoch."""
+    binding = ticket.get("completion")
+    if not isinstance(binding, dict):
+        return None
+    worker = ticket.get("worker")
+    claim = next((c for c in doc.get("claims", []) if c.get("worker") == worker), None)
+    if claim is None:
+        return {"status": "denied", "reason": "completion-claim-unproven",
+                "worker": worker, "ticket": ticket.get("id")}
+    current = _generation_value(claim.get("generation"), 1)
+    expected = _generation_value(binding.get("claimGeneration"), -1)
+    highwater = max(_claim_generation_highwater(doc, worker), current)
+    if expected != current or current < highwater:
+        return {"status": "denied", "reason": "claim-generation-mismatch",
+                "worker": worker, "ticket": ticket.get("id"),
+                "expectedGen": expected, "currentGen": current,
+                "generationHighWater": highwater}
+    if (binding.get("claimAcquiredAt") != claim.get("acquiredAt")
+            or binding.get("runId") != claim.get("runId")
+            or binding.get("taskId") != claim.get("taskId")):
+        return {"status": "denied", "reason": "completion-claim-unproven",
+                "worker": worker, "ticket": ticket.get("id")}
+    return None
+
+
 def cmd_resolve_verify(store, args):
     role = str(args.role or "worker")
     if role != "coordinator":
@@ -787,11 +948,19 @@
         reap_stale(doc, now)
         if args.worker and (doc.get("portAuth") or {}).get("worker") != args.worker:
             return {"status": "denied", "reason": "not-port-auth-holder"}, 3
+        selected = []
         for t in doc["verifyQueue"]:
             if t.get("state") != "pending":
                 continue
             if ticket_ids and t.get("id") not in ticket_ids:
                 continue
+            selected.append(t)
+        for t in selected:
+            cas_failure = _completion_ticket_cas_failure(doc, t)
+            if cas_failure is not None:
+                store.save(doc)
+                return cas_failure, 3
+        for t in selected:
             t["state"] = verdict
             t["resolvedAt"] = now.isoformat()
             if cycle_id:
@@ -1034,12 +1203,23 @@
     buckets = {"reclaimable": [], "HOLD_AMBIGUOUS": [], "live": []}
     with nullcontext() if dry_run else store.mutex():
         doc = _inspection_state(store)
-        lookup = fleet_run_lookup(fleet_dir, run_state_fn, runs_root=runs_root) if verify_runs else None
+        # Run evidence is consulted even when the legacy --verify-runs flag is
+        # absent: without that link a pid=null active worker is indistinguishable
+        # from an abandoned local wait.  The flag remains accepted for CLI
+        # compatibility; run_state_fn/runs_root still isolate tests.
+        lookup = fleet_run_lookup(fleet_dir, run_state_fn, runs_root=runs_root)
         retained = []
         for entry in doc.get("claims", []):
             disposition, reason = inspect_claim_liveness(
                 entry, now=now, pid_alive_fn=pid_alive_fn, run_lookup=lookup)
-            buckets[disposition].append({**entry, "reason": reason, "classification": disposition})
+            detail = {"reason": reason, "classification": disposition}
+            if reason == "ttl_expired":
+                detail.update(expiryClass="local-wait-expiry", terminationEvidence="none")
+            elif reason == "terminal_run":
+                detail.update(expiryClass="worker-termination", terminationEvidence="terminal-run-receipt")
+            elif reason == "dead_pid":
+                detail.update(expiryClass="worker-termination", terminationEvidence="pid-exit-or-reuse")
+            buckets[disposition].append({**entry, **detail})
             if disposition != "reclaimable":
                 retained.append(entry)
         auth = doc.get("portAuth")
@@ -1159,6 +1339,7 @@
 
     add("claim-edit", cmd_claim_edit,
         [("--ttl-sec", {"type": int, "default": DEFAULT_TTL_SEC}),
+         ("--claim-gen", {"type": int, "default": None}),
          ("--run-id", {"default": None}),
          ("--task-id", {"default": None}),
          ("--symbols", {"action": "extend", "nargs": "+"}),
```

## Temporary-copy validation evidence

Validation used the temporary root `C:\Users\nninn\AppData\Local\Temp\devin05-gencas-work`; `COORD_MODULE_PATH` pointed at the patched temporary coordinator for the new contract tests, and `PYTHONPATH` used the temporary scripts directory first plus the repository scripts directory only for helper imports.

| Command | Exit | Exact observed count |
| --- | ---: | --- |
| `git -c core.autocrlf=false apply --check generation-cas.patch`; `git -c core.autocrlf=false apply generation-cas.patch` after applying d07 | 0 | applied SHA-256 `b07ec130699c6a9a1b76f5aea75c9587431559c9a8282930273d845f3447bee8`; `bytes_equal True` |
| `python -B -m pytest -q test_central_exec_coordinator.py --basetemp=<tmp>/final-main` | 0 | `28 passed` |
| `python -B -m pytest -q test_central_coord_liveness.py --basetemp=<tmp>/final-live` | 0 | `10 passed, 3 subtests passed` |
| `python -B -m pytest -q test_central_coord_store_durability.py --basetemp=<tmp>/final-d07` | 0 | `6 passed, 1 skipped, 2 xpassed` |
| `COORD_MODULE_PATH=<tmp>/scripts/central_exec_coordinator.py python -B -m pytest -q scripts/test_central_coord_generation_cas.py --basetemp=<tmp>/final-gencas` | 0 | `7 passed` |

The generation-CAS test proves the concrete stale-write case: generation 1 is reaped, reacquisition mints generation 2, and stale generation-1 release, heartbeat, completed-edit bind, and completed-ticket resolution are denied with `claim-generation-mismatch` while the generation-2 claim, runId, paths, and pending ticket remain unchanged.
