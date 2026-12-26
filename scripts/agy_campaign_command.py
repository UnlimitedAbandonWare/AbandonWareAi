"""Command ownership and manual handoff for an existing continuous campaign."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from stat import FILE_ATTRIBUTE_REPARSE_POINT


def has_campaign_wave(plan):
    return isinstance(plan, dict) and any(key in plan for key in ("campaignStatePath", "waveId"))


def campaign_store_for_wave(plan, plan_path, root):
    """Resolve campaign state from an actual wave, including a wave with stripped metadata."""
    from agy_continuous_engine import CampaignStore

    campaigns_root = root.resolve() / "data/agent-handoff/agy-campaigns"
    in_campaign = plan_path.is_relative_to(campaigns_root)
    if not in_campaign and not has_campaign_wave(plan):
        return None
    relative = plan_path.relative_to(campaigns_root).parts if in_campaign else ()
    if (len(relative) != 3 or relative[1] != "waves"
            or not isinstance(plan, dict) or plan.get("campaignId") != relative[0]
            or relative[2] != f"{plan.get('waveId')}.plan.json"):
        raise ValueError("campaign-wave-path-mismatch")
    store = CampaignStore(relative[0], campaigns_root=campaigns_root)
    supplied = root / str(plan.get("campaignStatePath") or "")
    if supplied.resolve() != store.state_path:
        raise ValueError("campaign-wave-state-mismatch")
    return store


def _safe_local_path(path):
    """Check drive-local inventory entries without traversing symlinks or junctions."""
    try:
        metadata = path.stat(follow_symlinks=False)
        return not path.is_symlink() and not getattr(metadata, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT
    except OSError:
        return False


def _legacy_manifest_files(store, root):
    handoff_root = root / "data/agent-handoff"
    for folder in (store.dir / "waves", handoff_root / "devin-fleet", handoff_root / "codex-autonomy"):
        if not _safe_local_path(folder) or not folder.is_dir():
            continue
        yield from folder.glob("*.json" if folder.name == "devin-fleet" else "*.fleet-progress.json")
        if folder.name == "waves":
            continue
        for child in folder.iterdir():
            if _safe_local_path(child) and child.is_dir():
                yield from child.glob("*.fleet-progress.json")


def _legacy_manifest_payload(path, relevant_names):
    if not _safe_local_path(path) or not path.is_file():
        return {}
    if re.search(r"(?:^|[-_.])(auth|token|secret|credentials?)(?:$|[-_.])", path.name, re.I):
        return {}
    try:
        with path.open("rb") as stream:
            lead = stream.read(2048)
            if not any(f'"{schema}"'.encode() in lead for schema in
                       ("devin-fleet-progress/v1", "devin-fleet-orchestrate/v1")):
                return {}
            if path.stat().st_size > 2 * 1024 * 1024:
                raise ValueError("legacy-manifest-too-large")
            return json.loads(lead + stream.read())
    except (OSError, ValueError):
        if path.name in relevant_names:
            raise ValueError("campaign-wave-manifest-inventory-unreadable") from None
        return {}


def _migrate_wave_bindings(store, doc, root):
    """Bind exact known previous runs without treating a missing legacy manifest as unused."""
    unresolved = {(root / wave["planPath"]).resolve(): wave for wave in doc["waves"]
                  if not wave.get("commandManaged") and not wave.get("progressManifest")}
    if not unresolved:
        return
    wave_names = {f"{wave['waveId']}.fleet-progress.json" for wave in unresolved.values()}
    found = {}
    for path in _legacy_manifest_files(store, root):
        saved = _legacy_manifest_payload(path, wave_names)
        if not isinstance(saved, dict) or not isinstance(saved.get("plan"), str):
            continue
        wave = unresolved.get((root / saved["plan"]).resolve())
        if wave is None or saved.get("dryRun") is True:
            continue
        if saved.get("schema") == "devin-fleet-progress/v1" and saved.get("planSha256") == wave["planSha256"]:
            route = "progressManifest"
        elif saved.get("schema") == "devin-fleet-orchestrate/v1":
            route = "legacyManifest"
        else:
            continue
        if wave["waveId"] in found:
            raise ValueError("campaign-wave-manifest-ambiguous")
        found[wave["waveId"]] = route, str(path)
    for wave in unresolved.values():
        if match := found.get(wave["waveId"]):
            field, value = match
            wave[field] = value
            if field == "progressManifest":
                wave["commandManaged"] = True
    if found:
        store.save(doc)


def load_usage_receipt(path):
    """Read a small operator-supplied JSON observation without loading credential files."""
    from agy_continuous_engine import FORBIDDEN_FILE_NAMES

    if (path.suffix.lower() != ".json" or path.name.lower() in FORBIDDEN_FILE_NAMES
            or re.search(r"(?:^|[-_.])(auth|token|secret|credentials?)(?:$|[-_.])", path.name, re.I)
            or not _safe_local_path(path) or not path.is_file() or path.resolve() != path.absolute()):
        raise ValueError("usage-receipt-path-invalid")
    try:
        with path.open("rb") as stream:
            raw = stream.read(8193)
        if len(raw) <= 8192:
            decoded = json.loads(raw)
            if isinstance(decoded, dict):
                return decoded
    except (OSError, ValueError):
        pass
    raise ValueError("usage-receipt-invalid")


def _observation_fields(observation):
    from agy_continuous_engine import SECRET_GUARD_RE

    if not isinstance(observation, dict):
        return {}
    result = {}
    for key in ("source", "observedAtUtc", "validUntilUtc", "selectedModel", "observedModel"):
        val = observation.get(key)
        if isinstance(val, str) and 0 < len(val) <= 64 and not SECRET_GUARD_RE.search(val):
            result[key] = val
    for key in ("fiveHourRemainingPct", "weeklyRemainingPct"):
        value = observation.get(key)
        if type(value) in (int, float) and 0 <= value <= 100:
            result[key] = value
    for key in ("neonAvailable", "carbonAvailable", "hydrogenAvailable", "sharedGeminiExhausted"):
        if type(observation.get(key)) is bool:
            result[key] = observation[key]
    return result


def check_supervisor_owner(root, plan, manifest):
    """Declare Codex as receiver only after the campaign accepted the exact ACK."""
    if not plan.is_relative_to(root.resolve() / "data/agent-handoff/agy-campaigns"):
        return
    plan_bytes = plan.read_bytes()
    payload = json.loads(plan_bytes.decode("utf-8-sig"))
    store = campaign_store_for_wave(payload, plan, root)
    if store is None:
        return
    with store.lock_store.mutex():
        doc = bound_wave_state(store, payload, hashlib.sha256(plan_bytes).hexdigest(), manifest, root, commander="codex")
        if blocked := campaign_submission_block(doc, "codex", root=root):
            raise ValueError(blocked)


def bound_wave_state(store, plan, signature, manifest, root, *, commander):
    """Bind a wave to its original progress manifest under the campaign mutex."""
    from devin_fleet_progress import handoff_path, SCHEMA

    doc = store.load()
    _migrate_wave_bindings(store, doc, root)
    if doc["campaignId"] != store.campaign_id:
        raise ValueError("campaign-id-mismatch")
    wave = next((row for row in doc["waves"] if row["waveId"] == plan["waveId"]), None)
    if not wave or wave.get("planSha256") != signature:
        raise ValueError("campaign-wave-plan-mismatch")
    sibling_manifest = store.dir / "waves" / f"{plan['waveId']}.fleet-progress.json"
    if manifest != sibling_manifest and not handoff_path(root, manifest):
        raise ValueError("campaign-wave-manifest-scope")
    bound = wave.get("progressManifest")
    if bound and Path(bound) != manifest:
        raise ValueError("wave-manifest-already-bound")
    if not bound:
        blocked = campaign_submission_block(doc, commander, root=root)
        observe_existing = blocked in {"campaign-desktop-provider-stopped", "campaign-user-stopped"}
        if blocked and not (observe_existing and manifest.is_file()):
            raise ValueError(blocked)
        if wave.get("legacyManifest") or (not wave.get("commandManaged") and not manifest.is_file()):
            raise ValueError("campaign-wave-legacy-run-requires-reconcile")
        if manifest.is_file():
            saved = json.loads(manifest.read_bytes())
            if (not isinstance(saved, dict) or saved.get("schema") != SCHEMA
                    or saved.get("planSha256") != signature):
                raise ValueError("campaign-wave-manifest-plan-mismatch")
        wave["progressManifest"] = str(manifest)
        store.save(doc)
    return doc


def campaign_submission_block(doc, commander, *, root):
    if doc.get("status") == "STOPPED" or doc.get("cycleStage") == "USER_STOPPED":
        return "campaign-user-stopped"
    if _pending(doc):
        return "campaign-handoff-awaiting-ack"
    if doc.get("executionOwner", "agy") != commander:
        return "campaign-commander-mismatch"
    if commander == "agy" and _desktop_stop(doc, root):
        return "campaign-desktop-provider-stopped"
    return ""


def _pending(doc):
    handoff = doc.get("commandHandoff") or {}
    return handoff if handoff.get("status") == "AWAITING_ACK" else None


def _desktop_stop(doc, root):
    """Read the current official-client checkpoint for this exact campaign task."""
    import work_journal as journal_store
    from agy_dot_relay import acknowledged_resume, fast_git_anchor

    task = doc["campaignId"]
    try:
        _, journal = journal_store.load(root, task, locked=False)
    except (OSError, ValueError, journal_store.ck.CheckpointError):
        return None
    stop = journal.get("desktopInterruption")
    if (journal.get("agent") not in ("agy", "antigravity", "antigravity_desktop")
            or not journal.get("desktopContinuity") or not isinstance(stop, dict)
            or stop.get("kind") not in ("QUOTA", "RATE_LIMIT") or stop.get("replay") is not False):
        return None
    try:
        at = datetime.fromisoformat(stop["at"].replace("Z", "+00:00"))
        if at.utcoffset() is None:
            return None
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    if acknowledged_resume(root, journal, fast_git_anchor(root)[1]):
        return None
    return {"source": "desktop-stop", "taskId": task, "observedAtUtc": stop["at"], "kind": stop["kind"]}


def _snapshot_source(doc, root):
    from agy_continuous_engine import current_head, scoped_hashes

    base_commit = str(doc.get("baseCommit") or "")
    fallback_commit = base_commit if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", base_commit) else ""
    return {
        "localCommit": current_head(root) or fallback_commit, "directiveRevision": doc["directiveRevision"],
        "intentSha256": doc["intentSha256"],
        "openPatchUnits": sorted(name for name, row in (doc.get("patchTransactions") or {}).items()
                                 if row.get("status") == "OPEN"),
        "postimageSha256": scoped_hashes(root, sorted(doc.get("baselineHashes") or {})),
        "waveIdentity": [
            {key: wave.get(key) for key in ("waveId", "planSha256", "progressManifest", "legacyManifest")}
            for wave in doc["waves"]
        ],
    }


def _snapshot_waves(doc):
    from devin_fleet_progress import SCHEMA

    results = []
    for wave in doc["waves"]:
        saved = {}
        path = wave.get("progressManifest")
        legacy_path = wave.get("legacyManifest")
        binding = "BOUND" if path else "NEW" if wave.get("commandManaged") else "UNRESOLVED"
        if legacy_path:
            binding = "LEGACY_RAW"
            legacy = json.loads(Path(legacy_path).read_bytes())
            if not isinstance(legacy, dict) or legacy.get("schema") != "devin-fleet-orchestrate/v1":
                raise ValueError("campaign-wave-legacy-manifest-mismatch")
            saved["jobs"] = {row["worker"]: row for row in legacy.get("workers", []) if "worker" in row}
        if path and Path(path).is_file():
            saved = json.loads(Path(path).read_bytes())
            if (not isinstance(saved, dict) or saved.get("schema") != SCHEMA
                    or saved.get("planSha256") != wave.get("planSha256")):
                raise ValueError("campaign-wave-manifest-plan-mismatch")
        jobs = {
            name: {key: row[key] for key in (
                "run_id", "stage", "state", "executor", "claimGen", "released",
                "requestedModel", "modelArg", "reasoningEffort", "modelSeen", "observedModel",
                "verifyTicketId", "resultSha256", "verdict",
                "allowed_paths", "solFallback", "sol2Verification", "terminal", "accepted",
            ) if key in row}
            for name, row in (saved.get("jobs") or {}).items()
        }
        results.append({"waveId": wave["waveId"], "taskIds": wave["taskIds"],
                        "bindingStatus": binding, "manifest": path or legacy_path, "jobs": jobs,
                        "solReviewRunId": (saved.get("solReview") or {}).get("run_id")})
    return results


def _snapshot_work(doc):
    return {
        "intentReference": {
            "campaignId": doc["campaignId"], "directiveRevision": doc["directiveRevision"],
            "sha256": doc["intentSha256"], "fields": ["goal", "acceptance", "constraints"],
        },
        "leaseInventoryComplete": doc.get("leaseInventoryComplete"),
        "protectedCodexPaths": doc.get("protectedCodexPaths", {}),
        "taskState": {
            name: {key: row[key] for key in ("stage", "run_id", "access", "assignedDealer", "model",
                                             "allowed_paths", "completedChecks", "remainingAcceptance",
                                             "verifiedEvidence", "preimageSha256", "postimageSha256") if key in row}
            for name, row in doc["tasks"].items()
        },
        "solRoles": {
            name: {key: row[key] for key in ("threadId", "status", "artifactSha256", "model",
                                             "effort", "observedModel") if key in row}
            for name, row in doc["solRoles"].items()
        },
        "verifiedReceipts": doc.get("verifiedReceipts", {}),
        "remainingAcceptance": list(doc["acceptance"]),
        "preimageSha256": doc.get("baselineHashes", {}),
    }


def _cancel_pending(doc, handoff, reason):
    from agy_continuous_engine import utc_now_iso

    handoff.update(status="CANCELLED", cancellationReason=reason, cancelledAtUtc=utc_now_iso())
    return {"ok": True, "executionOwner": doc.get("executionOwner", "agy"), "handoff": handoff}


def _newer_observation(observation, pending, *, now=None, observed_now=False):
    try:
        new = datetime.fromisoformat(observation["observedAtUtc"].replace("Z", "+00:00"))
        old = datetime.fromisoformat(pending["observation"]["observedAtUtc"].replace("Z", "+00:00"))
        if new <= old or new.utcoffset() is None or old.utcoffset() is None:
            return False
        reference = now or datetime.now(timezone.utc)
        if reference.utcoffset() is None:
            return False
        if "validUntilUtc" not in observation:
            return bool(observed_now and new == reference)
        expires = datetime.fromisoformat(observation["validUntilUtc"].replace("Z", "+00:00"))
        if expires.utcoffset() is None:
            return False
        return new <= reference < expires
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def cancel_handoff(store, handoff_id, *, commander):
    """The current commander can release a frozen handoff by its exact unaccepted ID."""
    with store.lock_store.mutex():
        doc = store.load()
        owner = doc.get("executionOwner", "agy")
        handoff = doc.get("commandHandoff") or {}
        if (handoff.get("id") != handoff_id or handoff.get("from") != commander
                or owner != commander or handoff.get("status") not in ("AWAITING_ACK", "CANCELLED")):
            raise ValueError("handoff-cancel-mismatch")
        if handoff["status"] == "CANCELLED":
            return {"ok": True, "executionOwner": owner, "handoff": handoff}
        result = _cancel_pending(doc, handoff, "operator_cancelled")
        store.save(doc)
        return result


def request_handoff(store, observation, *, repo_root: Path, remote_commit: str,
                    safe_boundary=False, now: datetime | None = None, observed_now=False):
    """Record observed usage and freeze new registration before emitting a request."""
    from agy_native_policy import OBSERVATION_SOURCES, evaluate_native_policy
    from agy_continuous_engine import utc_now_iso
    from fleet_exec_trace import redact_obj

    stop_reference = observation if isinstance(observation, dict) and observation.get("source") == "desktop-stop" else None
    observation = _observation_fields(observation)
    with store.lock_store.mutex():
        doc = store.load()
        owner = doc.get("executionOwner", "agy")
        has_open_patch = any(row.get("status") == "OPEN" for row in (doc.get("patchTransactions") or {}).values())
        policy_now = now or datetime.now(timezone.utc)
        decision = evaluate_native_policy(observation, current_commander=owner, safe_boundary=safe_boundary and not has_open_patch,
                                          now=policy_now, observed_now=observed_now)
        if stop_reference is not None:
            stop = _desktop_stop(doc, repo_root)
            if owner != "agy" or stop is None or stop_reference != stop:
                raise ValueError("handoff-desktop-stop-evidence-mismatch")
            observation = stop
            decision.update(recommendedCommander="codex", reason="desktop-provider-stop-observed")
        advised = decision["recommendedCommander"]
        pending = _pending(doc)
        if advised == owner:
            valid_source = observation.get("source") in OBSERVATION_SOURCES
            model_exec = decision.get("modelExecutionPolicy") or {}
            active_model = model_exec.get("activeModel")
            is_neon = active_model == "gemini-4-neon"
            lead_ok = (observation.get("neonAvailable") is True) if is_neon else (observation.get("carbonAvailable") is True)
            recovered = (valid_source and owner == "agy" and decision["reason"] == "quota_above_or_at_threshold"
                         and lead_ok
                         and active_model != "gemini-4-hydrogen")
            nonrestricted_evidence = valid_source and (
                decision.get("remainingPct") is not None
                or str(model_exec.get("policySource") or "").startswith("runtime_")
                or observation.get("neonAvailable") is True
                or observation.get("carbonAvailable") is True
                or observation.get("hydrogenAvailable") is True
                or observation.get("sharedGeminiExhausted") is False
            )
            stale_neon_handoff = (
                pending
                and pending.get("reason") == "neon_excluded_codex_takeover"
                and owner == "agy"
                and decision["reason"] in {"quota_unknown", "quota_above_or_at_threshold"}
                and nonrestricted_evidence
            )
            still_restricted = owner == "codex" and decision["reason"] in {
                "quota_below_threshold", "shared_gemini_exhausted", "carbon_unavailable",
                "neon_unavailable", "hydrogen_selected_codex_commander", "hydrogen_unavailable",
            }
            if pending and (recovered or stale_neon_handoff or still_restricted) and _newer_observation(observation, pending, now=policy_now, observed_now=observed_now):
                cancel_reason = "neon_exclusion_revoked" if stale_neon_handoff else "newer_contrary_observation"
                result = _cancel_pending(doc, pending, cancel_reason)
                store.save(doc)
                return {"decision": decision, **result}
            return {"ok": True, "decision": decision, "handoff": pending}
        if not isinstance(remote_commit, str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", remote_commit):
            raise ValueError("handoff-remote-commit-required")
        _migrate_wave_bindings(store, doc, repo_root)
        src = _snapshot_source(doc, repo_root)
        if not src["localCommit"]:
            raise ValueError("handoff-local-commit-required")
        if (pending and pending["from"] == owner and pending["to"] == advised
                and pending["snapshot"]["source"] == src and pending["snapshot"]["remoteCommit"] == remote_commit
                and pending["observation"] == observation):
            return {"ok": True, "decision": decision, "handoff": pending}
        snapshot = {"source": src, "remoteCommit": remote_commit,
                    "waves": redact_obj(_snapshot_waves(doc)), **redact_obj(_snapshot_work(doc))}
        handoff = {
            "from": owner, "to": advised, "campaignId": store.campaign_id, "status": "AWAITING_ACK",
            "createdAtUtc": utc_now_iso(), "reason": decision["reason"], "snapshot": snapshot,
            "observation": observation, "oneShotObservation": stop_reference is not None or (observed_now and "validUntilUtc" not in observation),
        }
        handoff["id"] = hashlib.sha256(json.dumps(handoff, sort_keys=True).encode()).hexdigest()
        doc["commandHandoff"] = handoff
        store.save(doc)
        return {"ok": True, "decision": decision, "handoff": handoff}


def _ack_reference_provenance(handoff):
    if handoff["status"] != "ACKNOWLEDGED":
        return {}
    return {"receiverRefProvenance": "caller-supplied", "nativeReceiptVerifiedByAck": False}


def acknowledge_handoff(store, handoff_id, *, receiver, receiver_ref, repo_root: Path,
                        now: datetime | None = None, observation=None, observed_now=False):
    """Accept a local acknowledgement of the exact snapshot and designated receiver."""
    from agy_continuous_engine import SECRET_GUARD_RE, utc_now_iso
    from agy_native_policy import OBSERVATION_SOURCES, evaluate_native_policy

    if (not isinstance(receiver_ref, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{2,95}", receiver_ref)
            or SECRET_GUARD_RE.search(receiver_ref)):
        raise ValueError("handoff-receiver-reference-invalid")
    with store.lock_store.mutex():
        doc = store.load()
        handoff = doc.get("commandHandoff") or {}
        if handoff.get("id") != handoff_id or handoff.get("to") != receiver:
            raise ValueError("handoff-ack-mismatch")
        if handoff.get("status") == "ACKNOWLEDGED":
            if handoff.get("receiverRef") != receiver_ref:
                raise ValueError("handoff-ack-reference-mismatch")
            return {"ok": True, "executionOwner": doc.get("executionOwner"),
                    "handoff": handoff | _ack_reference_provenance(handoff)}
        if handoff.get("status") != "AWAITING_ACK" or handoff.get("from") != doc.get("executionOwner", "agy"):
            raise ValueError("handoff-ack-mismatch")
        current_source = _snapshot_source(doc, repo_root)
        if current_source["openPatchUnits"]:
            raise ValueError("handoff-patch-unit-still-open")
        if handoff["snapshot"]["source"] != current_source:
            raise ValueError("handoff-snapshot-changed")
        if handoff["observation"].get("source") == "desktop-stop" and _desktop_stop(doc, repo_root) != handoff["observation"]:
            raise ValueError("handoff-desktop-stop-evidence-mismatch")
        require_current = receiver == "agy" or observation is not None or not handoff.get("oneShotObservation")
        if require_current:
            receipt = handoff["observation"] if observation is None else _observation_fields(observation)
            decision = evaluate_native_policy(receipt, current_commander=handoff["from"], safe_boundary=True, now=now,
                                              observed_now=observed_now and observation is not None)
            if decision["recommendedCommander"] != receiver:
                reason = "handoff-recovery-observation-expired" if receiver == "agy" else "handoff-low-observation-expired"
                raise ValueError(reason)
            handoff["receivingObservation"] = receipt
        handoff.update(status="ACKNOWLEDGED", acknowledgedBy=receiver, receiverRef=receiver_ref,
                       acknowledgedAtUtc=utc_now_iso())
        doc.update(executionOwner=receiver, subDealer="agy" if receiver == "codex" else "codex")
        store.save(doc)
        return {"ok": True, "executionOwner": receiver,
                "handoff": handoff | _ack_reference_provenance(handoff)}


def command_status(doc):
    handoff = doc.get("commandHandoff")
    if not handoff:
        return None
    return {key: handoff[key] for key in ("id", "from", "to", "reason", "status")} | _ack_reference_provenance(handoff)
