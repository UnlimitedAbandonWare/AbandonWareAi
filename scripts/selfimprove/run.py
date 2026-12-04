"""Rule-first failure loop: one UTF-8 JSON line plus human summary; 0 PASS/1 FAIL/2 WARN."""
import argparse
from datetime import timedelta
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import time

if __package__ in (None, ""):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from selfimprove.classify import RULES, assist_unknown, catalog
from selfimprove.collect import collect
from selfimprove.common import bounded, digest, events, inspect_json_artifact, output_lock, read_json, utc, write_json, write_text
from selfimprove.measure import measure, measure_signals, signal_trial_binding
from selfimprove.prescribe import compile_signal_candidates, prescribe
from selfimprove.signals import classify_target_zone
from selfimprove.verdict import verdict

ALLOWED_CONFIG_KEYS = {
    "schema", "days", "max_seconds", "llm_enabled", "llm_budget",
    "auto_source_apply", "top", "revert_after_sessions",
    "promotionEnabled", "authorizedSinks", "trialExpiryDays",
    "rollbackOnGuardFail", "corruptArtifactPolicy",
    "signalMaxEvents", "signalMaxSeconds",
    "casTrialOwner", "casTrialTtlSeconds",
}
_HEALTH_FILES = ("cursor.json", "events.jsonl", "observations.json", "toggles.json")


def _validate_config(config):
    if not isinstance(config, dict):
        raise ValueError("unsupported-policy-or-budget")
    if set(config) - ALLOWED_CONFIG_KEYS:
        raise ValueError("unsupported-policy-or-budget")
    days = config.get("days", 7)
    seconds = config.get("max_seconds", 45)
    if (type(days) is not int or not 1 <= days <= 90
            or not isinstance(seconds, (int, float)) or not 0 < seconds <= 300):
        raise ValueError("invalid-budget")
    if (type(config.get("llm_enabled", False)) is not bool or config.get("auto_source_apply", False)
            or not 1 <= config.get("top", 5) <= 50 or not 3 <= config.get("revert_after_sessions", 3) <= 100):
        raise ValueError("unsupported-policy-or-budget")
    if config.get("promotionEnabled") is True:
        sinks = config.get("authorizedSinks")
        if not isinstance(sinks, list) or not sinks or not all(isinstance(s, str) and s.strip() for s in sinks):
            raise ValueError("unsupported-policy-or-budget")
    cas_owner = config.get("casTrialOwner", "selfimprove-scheduled-loop")
    cas_ttl = config.get("casTrialTtlSeconds", 300)
    if (not isinstance(cas_owner, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}", cas_owner)
            or type(cas_ttl) is not int or not 1 <= cas_ttl <= 86400):
        raise ValueError("unsupported-policy-or-budget")
    return days, seconds


def _collect_artifact_health(output):
    health = {}
    for name in _HEALTH_FILES:
        info = inspect_json_artifact(output / name, jsonl=(name.endswith(".jsonl")))
        health[name] = {
            "status": info.get("status"),
            "bytes": info.get("bytes", 0),
            "nulBytes": info.get("nulBytes", 0),
            "sha256": info.get("sha256"),
        }
    return health


def _record_stop_receipt(output, session_id, collect_res, rows_count, health):
    corrupt_count = sum(1 for v in health.values() if v.get("status") == "corrupt")
    payload = {
        "schema": "awx.selfimprove-stop-receipt.v1",
        "sessionIdHash": digest((session_id or "unspecified").encode("utf-8"))[:16],
        "eventsCount": rows_count,
        "added": int((collect_res or {}).get("added", 0)),
        "partial": bool((collect_res or {}).get("partial", False)),
        "corruptArtifacts": corrupt_count,
    }
    stop_hash = digest(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8"))[:16]
    payload["stopHash"] = stop_hash
    path = output / "stop-receipts.jsonl"
    existing_hashes = set()
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines()[-64:]:
            try:
                existing_hashes.add(json.loads(line).get("stopHash"))
            except ValueError:
                pass
    if stop_hash in existing_hashes:
        return {"appended": False, "stopHash": stop_hash}
    prior = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    write_text(path, prior + json.dumps(payload, separators=(",", ":")) + "\n")
    return {"appended": True, "stopHash": stop_hash}


def compact_toggles(output, *, max_bytes=65536, dry_run=False):
    """Archive pre-compaction toggles.json with SHA-256 receipt and compact below 64KiB."""
    toggles_path = output / "toggles.json"
    if not toggles_path.is_file():
        return {"status": "SKIPPED", "reason": "toggles_missing", "restoreVerified": True}
    raw_bytes = toggles_path.read_bytes()
    orig_sha = digest(raw_bytes)
    toggles = json.loads(raw_bytes.decode("utf-8-sig"))
    if not isinstance(toggles, dict):
        raise ValueError("invalid-toggles-shape")
    already_compact = len(raw_bytes) <= max_bytes and all("baseline_ids" not in (v or {}) for v in toggles.values() if isinstance(v, dict))
    if already_compact:
        return {"status": "UNCHANGED", "beforeBytes": len(raw_bytes), "afterBytes": len(raw_bytes),
                "sha256": orig_sha, "entries": len(toggles), "restoreVerified": True}

    compacted = {}
    generations = {}
    for kind, state in sorted(toggles.items()):
        if not isinstance(state, dict):
            continue
        entry = dict(state)
        ids = entry.pop("baseline_ids", None)
        sessions = entry.pop("baseline_sessions", None)
        if isinstance(ids, list) or isinstance(sessions, list):
            gen_obj = {"baseline_ids": list(ids or ()), "baseline_sessions": list(sessions or ())}
            gen_bytes = (json.dumps(gen_obj, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
            gen_sha = digest(gen_bytes)
            gen_rel = f"baselines/gen-{gen_sha[:16]}.json"
            generations[gen_rel] = (gen_bytes, gen_sha, gen_obj)
            entry["baselineGen"] = {
                "path": gen_rel,
                "sha256": gen_sha,
                "idCount": len(gen_obj["baseline_ids"]),
                "sessionCount": len(gen_obj["baseline_sessions"]),
            }
        compacted[kind] = entry

    compacted_bytes = (json.dumps(compacted, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    if len(compacted_bytes) > max_bytes:
        raise ValueError("compacted-toggles-exceeds-cap")

    # Verify byte-for-byte reconstruction from compacted + generation map matches original JSON semantics & raw bytes in archive
    restored = {}
    for kind, entry in compacted.items():
        r_entry = dict(entry)
        ptr = r_entry.pop("baselineGen", None)
        if isinstance(ptr, dict) and ptr.get("path") in generations:
            g_obj = generations[ptr["path"]][2]
            r_entry["baseline_ids"] = list(g_obj["baseline_ids"])
            r_entry["baseline_sessions"] = list(g_obj["baseline_sessions"])
        restored[kind] = r_entry
    if json.dumps(restored, sort_keys=True) != json.dumps(toggles, sort_keys=True):
        raise ValueError("toggle-roundtrip-mismatch")

    archive_rel = f"baselines/archive/toggles-{orig_sha[:12]}.json"
    if not dry_run:
        arch_file = output / archive_rel
        arch_file.parent.mkdir(parents=True, exist_ok=True)
        if not arch_file.is_file():
            arch_file.write_bytes(raw_bytes)
        if digest(arch_file.read_bytes()) != orig_sha:
            raise ValueError("archive-sha256-mismatch")
        for gen_rel, (gen_bytes, gen_sha, _) in generations.items():
            gpath = output / gen_rel
            gpath.parent.mkdir(parents=True, exist_ok=True)
            if not gpath.is_file():
                gpath.write_bytes(gen_bytes)
            if digest(gpath.read_bytes()) != gen_sha:
                raise ValueError("generation-sha256-mismatch")
        receipt = {
            "schema": "awx.toggles-compaction.v1",
            "atUtc": utc().isoformat(),
            "archivePath": archive_rel,
            "originalBytes": len(raw_bytes),
            "originalSha256": orig_sha,
            "compactedBytes": len(compacted_bytes),
            "compactedSha256": digest(compacted_bytes),
            "entries": len(compacted),
        }
        rec_path = output / "baselines/archive/receipts.jsonl"
        prior_rec = rec_path.read_text(encoding="utf-8") if rec_path.is_file() else ""
        write_text(rec_path, prior_rec + json.dumps(receipt, separators=(",", ":")) + "\n")
        write_json(toggles_path, compacted)

    return {
        "status": "PASS",
        "beforeBytes": len(raw_bytes),
        "afterBytes": len(compacted_bytes),
        "archivePath": archive_rel,
        "archiveSha256": orig_sha,
        "compactedSha256": digest(compacted_bytes),
        "entries": len(compacted),
        "generations": len(generations),
        "restoreVerified": True,
        "dryRun": dry_run,
    }


CAS_SCHEMA = "awx.selfimprove-cas-trial.v1"
TRIAL_MAX_BYTES = 65536
TRIAL_PATH_PREFIXES = (
    "var/selfimprove/trials/",
    "var/selfimprove/trial-sandbox/",
    "sandbox/",
    "temp/",
    "tmp/",
)
_CAS_OWNER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")
_CAS_TX_RE = re.compile(r"cas-[0-9a-f]{24}")
_CAS_LABEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}")
_SECRET_VALUE_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{12,}|Bearer\s+\S+|(?:api[_-]?key|secret|password|passwd|authorization|cookie)\s*[\"']?\s*[:=])",
    re.I,
)
_FORBIDDEN_TRIAL_KEY_RE = re.compile(
    r"(secret|password|passwd|api_?key|authorization|bearer|cookie|raw_?prompt|prompt_?text|token)", re.I
)
_MISSING = object()


def _safe_reason(exc):
    text = str(exc).lower()
    return re.sub(r"[^a-z0-9_]+", "_", text).strip("_") or "invalid_trial_spec"


def _cas_response(tx, status, reason="", **extra):
    row = {
        "status": status,
        "txId": tx.get("txId"),
        "targetId": tx.get("targetId"),
        "kind": tx.get("kind"),
        "zone": tx.get("zone"),
        "path": tx.get("path"),
        "owner": tx.get("owner"),
        "generation": tx.get("generation"),
        "beforeSha256": tx.get("beforeSha256"),
        "afterSha256": tx.get("afterSha256"),
    }
    if reason:
        row["reason"] = reason
    row.update(extra)
    return row


def _clean_owner(owner):
    if not isinstance(owner, str) or not _CAS_OWNER_RE.fullmatch(owner):
        raise ValueError("invalid-owner")
    return owner


def _clean_label(value, fallback="manual"):
    if isinstance(value, str) and _CAS_LABEL_RE.fullmatch(value):
        return value
    return fallback


def _clean_guard_breaches(values):
    if values is None:
        return []
    if not isinstance(values, (list, tuple)) or len(values) > 16:
        raise ValueError("invalid-guard-breaches")
    clean = []
    for value in values:
        if not isinstance(value, str) or not _CAS_LABEL_RE.fullmatch(value):
            raise ValueError("invalid-guard-breaches")
        if value not in clean:
            clean.append(value)
    return clean


def _normalize_trial_relpath(value):
    if not isinstance(value, str):
        raise ValueError("invalid-trial-path")
    text = value.replace("\\", "/")
    if len(text) > 180 or not re.fullmatch(r"[A-Za-z0-9_./-]+", text):
        raise ValueError("invalid-trial-path")
    if text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise ValueError("invalid-trial-path")
    parts = text.split("/")
    if len(parts) < 2 or any(part in ("", ".", "..") for part in parts):
        raise ValueError("invalid-trial-path")
    return text


def _trial_path_allowed(rel):
    return any(rel.startswith(prefix) for prefix in TRIAL_PATH_PREFIXES)


def _scan_trial_json(value, depth=0, nodes=None):
    nodes = [0] if nodes is None else nodes
    nodes[0] += 1
    if nodes[0] > 256 or depth > 8:
        raise ValueError("trial-content-too-complex")
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or _FORBIDDEN_TRIAL_KEY_RE.search(key):
                raise ValueError("secret-like-content")
            _scan_trial_json(item, depth + 1, nodes)
    elif isinstance(value, list):
        if len(value) > 64:
            raise ValueError("trial-content-too-complex")
        for item in value:
            _scan_trial_json(item, depth + 1, nodes)
    elif isinstance(value, str):
        if len(value) > 4096 or _SECRET_VALUE_RE.search(value):
            raise ValueError("secret-like-content")
    elif isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("invalid-after-content")
    elif value is not None and not isinstance(value, (bool, int)):
        raise ValueError("invalid-after-content")


def _canonical_trial_content(content):
    if content is _MISSING:
        raise ValueError("missing-after-content")
    if isinstance(content, (dict, list)):
        _scan_trial_json(content)
        text = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    elif isinstance(content, str):
        if "\x00" in content or _SECRET_VALUE_RE.search(content):
            raise ValueError("secret-like-content")
        text = content
    else:
        raise ValueError("invalid-after-content")
    raw = text.encode("utf-8")
    if len(raw) > TRIAL_MAX_BYTES:
        raise ValueError("trial-content-too-large")
    return text, raw, digest(raw)


def _generation_doc(output):
    doc = read_json(Path(output) / "cas_generations.json", {})
    if not isinstance(doc, dict):
        raise ValueError("invalid-cas-generation-store")
    return doc


def _current_generation(output, target_id):
    value = _generation_doc(output).get(target_id, 0)
    if type(value) is not int or not 0 <= value <= 999999:
        raise ValueError("invalid-cas-generation-store")
    return value


def _write_generation(output, target_id, value):
    doc = dict(_generation_doc(output))
    doc[target_id] = value
    write_json(Path(output) / "cas_generations.json", doc)


def _cas_tx_path(output, tx_id):
    if not isinstance(tx_id, str) or not _CAS_TX_RE.fullmatch(tx_id):
        raise ValueError("invalid-tx-id")
    return Path(output) / "cas_trials" / (tx_id + ".json")


def _load_cas_tx(output, tx_id):
    doc = read_json(_cas_tx_path(output, tx_id), None)
    if not isinstance(doc, dict) or doc.get("schemaVersion") != CAS_SCHEMA:
        return None
    return doc


def _write_cas_tx(output, tx):
    write_json(_cas_tx_path(output, tx["txId"]), tx)


def _write_tx_artifact(path, text, expected_sha):
    write_text(Path(path), text)
    raw = Path(path).read_bytes() if Path(path).is_file() else b""
    if digest(raw) != expected_sha:
        raise ValueError("artifact-hash-mismatch")


def _read_tx_artifact(path, expected_sha):
    path = Path(path)
    if not path.is_file():
        raise ValueError("artifact-hash-mismatch")
    raw = path.read_bytes()
    if len(raw) > TRIAL_MAX_BYTES or digest(raw) != expected_sha:
        raise ValueError("artifact-hash-mismatch")
    return raw.decode("utf-8"), raw


def cas_prepare(root, output, spec, *, owner, now=None):
    """Prepare a reversible fluid-zone trial without mutating its allowlisted sandbox file."""
    root = Path(root).resolve()
    output = Path(output).resolve()
    owner = _clean_owner(owner)
    if not isinstance(spec, dict):
        raise ValueError("invalid-trial-spec")
    target_id = str(spec.get("targetId") or "").strip()
    kind = str(spec.get("kind") or "fluid_parameter").strip()
    zone = classify_target_zone(target_id, kind)
    if zone == "fixed_core":
        return {"status": "CONFLICT", "reason": "fixed_core_denied", "targetId": target_id, "zone": zone}
    if zone != "fluid_strategy":
        return {"status": "CONFLICT", "reason": "zone_not_trial_eligible", "targetId": target_id, "zone": zone}
    try:
        rel = _normalize_trial_relpath(spec.get("path"))
    except ValueError:
        return {"status": "CONFLICT", "reason": "invalid_trial_path", "targetId": target_id, "zone": zone}
    if not _trial_path_allowed(rel):
        return {"status": "CONFLICT", "reason": "path_not_allowlisted", "targetId": target_id, "zone": zone, "path": rel}
    try:
        target_path = bounded(root, rel)
    except ValueError:
        return {"status": "CONFLICT", "reason": "path_not_allowlisted", "targetId": target_id, "zone": zone, "path": rel}
    if not target_path.is_file():
        return {"status": "CONFLICT", "reason": "trial_file_missing", "targetId": target_id, "zone": zone, "path": rel}
    before_bytes = target_path.read_bytes()
    if len(before_bytes) > TRIAL_MAX_BYTES:
        return {"status": "CONFLICT", "reason": "trial_file_too_large", "targetId": target_id, "zone": zone, "path": rel}
    try:
        before_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return {"status": "CONFLICT", "reason": "non_utf8_trial_file", "targetId": target_id, "zone": zone, "path": rel}
    before_sha = digest(before_bytes)
    try:
        after_text, after_bytes, after_sha = _canonical_trial_content(spec.get("afterContent", _MISSING))
    except ValueError as exc:
        return {"status": "CONFLICT", "reason": _safe_reason(exc), "targetId": target_id, "zone": zone, "path": rel}
    if after_sha == before_sha:
        return {"status": "CONFLICT", "reason": "no_op_trial", "targetId": target_id, "zone": zone, "path": rel}

    current_generation = _current_generation(output, target_id)
    generation = spec.get("generation", current_generation)
    if type(generation) is not int or not 0 <= generation <= 999999:
        return {"status": "CONFLICT", "reason": "invalid_generation", "targetId": target_id, "zone": zone, "path": rel}
    if generation != current_generation:
        return {"status": "CONFLICT", "reason": "generation_drift", "targetId": target_id, "zone": zone,
                "path": rel, "currentGeneration": current_generation}
    ttl = spec.get("ttlSeconds", 300)
    if type(ttl) is not int or not 1 <= ttl <= 86400:
        return {"status": "CONFLICT", "reason": "invalid_ttl", "targetId": target_id, "zone": zone, "path": rel}

    prepared_at = utc(now)
    expires_at = prepared_at + timedelta(seconds=ttl)
    tx_payload = {
        "targetId": target_id,
        "kind": kind,
        "zone": zone,
        "path": rel,
        "owner": owner,
        "generation": generation,
        "beforeSha256": before_sha,
        "afterSha256": after_sha,
    }
    tx_id = "cas-" + digest(json.dumps(tx_payload, sort_keys=True, separators=(",", ":")).encode("utf-8"))[:24]
    if _cas_tx_path(output, tx_id).exists():
        return {"status": "CONFLICT", "reason": "duplicate_transaction", "targetId": target_id, "zone": zone,
                "path": rel, "txId": tx_id}
    before_text = before_bytes.decode("utf-8")
    artifact_dir = Path(output) / "cas_trials"
    _write_tx_artifact(artifact_dir / "preimages" / (tx_id + ".txt"), before_text, before_sha)
    _write_tx_artifact(artifact_dir / "postimages" / (tx_id + ".txt"), after_text, after_sha)
    tx = {
        "schemaVersion": CAS_SCHEMA,
        "state": "PREPARED",
        "txId": tx_id,
        "targetId": target_id,
        "kind": kind,
        "zone": zone,
        "path": rel,
        "owner": owner,
        "generation": generation,
        "ttlSeconds": ttl,
        "preparedAtUtc": prepared_at.isoformat(),
        "expiresAtUtc": expires_at.isoformat(),
        "beforeSha256": before_sha,
        "afterSha256": after_sha,
        "preimageArtifact": "cas_trials/preimages/" + tx_id + ".txt",
        "postimageArtifact": "cas_trials/postimages/" + tx_id + ".txt",
    }
    _write_cas_tx(output, tx)
    return _cas_response(tx, "PREPARED", expiresAtUtc=tx["expiresAtUtc"], ttlSeconds=ttl, ttlVerified=True)


def cas_commit(root, output, tx_id, *, owner, guard_breaches=None, now=None):
    """Compare generation/preimage/hash/TTL/guards, then swap one prepared sandbox file to its postimage."""
    root = Path(root).resolve()
    output = Path(output).resolve()
    owner = _clean_owner(owner)
    tx = _load_cas_tx(output, tx_id)
    if tx is None:
        return {"status": "CONFLICT", "reason": "trial_not_found", "txId": tx_id}
    if owner != tx.get("owner"):
        return _cas_response(tx, "CONFLICT", "forged_owner")
    if tx.get("state") != "PREPARED":
        return _cas_response(tx, "CONFLICT", "invalid_state", observedState=tx.get("state"))
    now_dt = utc(now)
    try:
        expires_at = utc(tx["expiresAtUtc"])
    except (KeyError, ValueError, TypeError):
        return _cas_response(tx, "CONFLICT", "invalid_tx")
    if now_dt >= expires_at:
        tx["state"] = "EXPIRED"
        tx["expiredAtUtc"] = now_dt.isoformat()
        _write_cas_tx(output, tx)
        return _cas_response(tx, "EXPIRED", "stale_ttl", expiresAtUtc=tx["expiresAtUtc"], ttlVerified=False)
    current_generation = _current_generation(output, tx["targetId"])
    if current_generation != tx["generation"]:
        return _cas_response(tx, "CONFLICT", "generation_drift", currentGeneration=current_generation)
    guards = _clean_guard_breaches(guard_breaches)
    if guards:
        return _cas_response(tx, "BLOCKED", "guard_breach", guardBreaches=guards)
    try:
        target_path = bounded(root, tx["path"])
    except ValueError:
        return _cas_response(tx, "CONFLICT", "path_not_allowlisted")
    if not target_path.is_file():
        return _cas_response(tx, "CONFLICT", "hash_drift", currentSha256=None)
    observed_before = target_path.read_bytes()
    if digest(observed_before) != tx["beforeSha256"]:
        return _cas_response(tx, "CONFLICT", "hash_drift", currentSha256=digest(observed_before))
    try:
        pre_text, pre_bytes = _read_tx_artifact(output / tx["preimageArtifact"], tx["beforeSha256"])
        post_text, post_bytes = _read_tx_artifact(output / tx["postimageArtifact"], tx["afterSha256"])
    except (ValueError, UnicodeDecodeError, KeyError):
        return _cas_response(tx, "CONFLICT", "artifact_hash_drift")
    write_result = write_text(target_path, post_text, expected=pre_bytes)
    if not isinstance(write_result, dict) or write_result.get("status") not in ("WRITTEN", "UNCHANGED"):
        return _cas_response(tx, "CONFLICT", "cas_write_rejected",
                             writeStatus=(write_result or {}).get("status") if isinstance(write_result, dict) else "unavailable",
                             writeReason=(write_result or {}).get("reason") if isinstance(write_result, dict) else None)
    observed_after = target_path.read_bytes()
    if digest(observed_after) != tx["afterSha256"]:
        restore = write_text(target_path, pre_text, expected=observed_after)
        restored = digest(target_path.read_bytes()) == tx["beforeSha256"]
        return _cas_response(tx, "ERROR_RECOVERY_REQUIRED", "postimage_hash_mismatch",
                             rollbackRestored=bool(restored),
                             restoreStatus=(restore or {}).get("status") if isinstance(restore, dict) else "unavailable")
    committed_generation = tx["generation"] + 1
    _write_generation(output, tx["targetId"], committed_generation)
    tx["state"] = "COMMITTED"
    tx["committedAtUtc"] = now_dt.isoformat()
    tx["committedGeneration"] = committed_generation
    _write_cas_tx(output, tx)
    return _cas_response(tx, "COMMITTED", committedGeneration=committed_generation, ttlVerified=True, guardBreaches=guards)


def cas_rollback(root, output, tx_id, *, owner, now=None, reason="manual", guard_breaches=None):
    """Restore a committed trial only when owner, generation, and postimage hash still match exactly."""
    root = Path(root).resolve()
    output = Path(output).resolve()
    owner = _clean_owner(owner)
    tx = _load_cas_tx(output, tx_id)
    if tx is None:
        return {"status": "CONFLICT", "reason": "trial_not_found", "txId": tx_id}
    if owner != tx.get("owner"):
        return _cas_response(tx, "CONFLICT", "forged_owner")
    if tx.get("state") != "COMMITTED":
        return _cas_response(tx, "CONFLICT", "invalid_state", observedState=tx.get("state"))
    guards = _clean_guard_breaches(guard_breaches)
    expected_generation = tx["generation"] + 1
    current_generation = _current_generation(output, tx["targetId"])
    if current_generation != expected_generation:
        return _cas_response(tx, "CONFLICT", "generation_drift", currentGeneration=current_generation,
                             expectedGeneration=expected_generation)
    try:
        target_path = bounded(root, tx["path"])
    except ValueError:
        return _cas_response(tx, "CONFLICT", "path_not_allowlisted")
    if not target_path.is_file():
        return _cas_response(tx, "CONFLICT", "hash_drift", currentSha256=None)
    observed_after = target_path.read_bytes()
    if digest(observed_after) != tx["afterSha256"]:
        return _cas_response(tx, "CONFLICT", "hash_drift", currentSha256=digest(observed_after))
    try:
        pre_text, pre_bytes = _read_tx_artifact(output / tx["preimageArtifact"], tx["beforeSha256"])
        _read_tx_artifact(output / tx["postimageArtifact"], tx["afterSha256"])
    except (ValueError, UnicodeDecodeError, KeyError):
        return _cas_response(tx, "CONFLICT", "artifact_hash_drift")
    write_result = write_text(target_path, pre_text, expected=observed_after)
    if not isinstance(write_result, dict) or write_result.get("status") not in ("WRITTEN", "UNCHANGED"):
        return _cas_response(tx, "CONFLICT", "cas_write_rejected",
                             writeStatus=(write_result or {}).get("status") if isinstance(write_result, dict) else "unavailable",
                             writeReason=(write_result or {}).get("reason") if isinstance(write_result, dict) else None)
    if digest(target_path.read_bytes()) != tx["beforeSha256"]:
        return _cas_response(tx, "ERROR_RECOVERY_REQUIRED", "rollback_hash_mismatch")
    rolled_generation = tx["generation"] + 2
    _write_generation(output, tx["targetId"], rolled_generation)
    now_dt = utc(now)
    tx["state"] = "ROLLED_BACK"
    tx["rolledBackAtUtc"] = now_dt.isoformat()
    tx["rollbackReason"] = _clean_label(reason)
    tx["rollbackGuardBreaches"] = guards
    tx["rolledBackGeneration"] = rolled_generation
    _write_cas_tx(output, tx)
    expired = False
    ttl_verified = True
    try:
        expired = now_dt >= utc(tx["expiresAtUtc"])
    except (KeyError, ValueError, TypeError):
        ttl_verified = False
    return _cas_response(tx, "ROLLED_BACK", deterministic=True, rolledBackGeneration=rolled_generation,
                         expired=expired, ttlVerified=ttl_verified, guardBreaches=guards)


def _fluid_trial_relpath(target_id):
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(target_id)).strip("._")[:80] or "trial"
    return "var/selfimprove/trials/" + slug + ".json"


def _fluid_baseline_content():
    return {"briefProfile": "standard", "contextWeights": {"fixed": 35, "fluid": 45, "exp": 20}, "readyBatchLimit": 5}


def _merged_fluid_trial_content(path, proposal):
    baseline = _fluid_baseline_content()
    try:
        current = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(current, dict):
            baseline.update(current)
    except (OSError, ValueError):
        pass
    allowed = {"readyBatchLimit", "briefProfile", "contextWeights"}
    unknown = set((proposal or {})) - allowed
    if unknown:
        raise ValueError("unknown_fluid_key")
    baseline.update(proposal or {})
    return baseline


def _activate_fluid_cas_candidate(root, output, candidate, config, *, guard_breaches=None):
    target_id = candidate["targetId"]
    rel = _fluid_trial_relpath(target_id)
    owner = config.get("casTrialOwner") or "selfimprove-scheduled-loop"
    ttl = config.get("casTrialTtlSeconds") or 300
    try:
        target_path = bounded(root, rel)
        if not target_path.is_file():
            target_path.parent.mkdir(parents=True, exist_ok=True)
            baseline_text = json.dumps(_fluid_baseline_content(), sort_keys=True, separators=(",", ":")) + "\n"
            write_text(target_path, baseline_text)
        after = _merged_fluid_trial_content(target_path, candidate.get("proposal"))
        prep = cas_prepare(root, output, {
            "targetId": target_id,
            "kind": candidate.get("kind") or "fluid_parameter",
            "path": rel,
            "afterContent": after,
            "ttlSeconds": ttl,
        }, owner=owner)
    except (OSError, ValueError) as exc:
        return {"action": "CAS_PREPARE_CONFLICT", "targetId": target_id, "candidateId": candidate.get("candidateId"),
                "zone": "fluid_strategy", "reason": _safe_reason(exc)}
    if prep.get("status") != "PREPARED":
        return {"action": "CAS_PREPARE_CONFLICT", "targetId": target_id, "candidateId": candidate.get("candidateId"),
                "zone": "fluid_strategy", "reason": prep.get("reason") or "prepare_rejected", "path": rel}
    commit = cas_commit(root, output, prep["txId"], owner=owner, guard_breaches=guard_breaches)
    action = {"action": "CAS_COMMITTED" if commit.get("status") == "COMMITTED" else "CAS_BLOCKED",
              "targetId": target_id, "candidateId": candidate.get("candidateId"), "zone": "fluid_strategy",
              "path": rel, "txId": prep["txId"], "commitStatus": commit.get("status"), "owner": owner}
    if commit.get("reason"):
        action["reason"] = commit["reason"]
    if commit.get("status") == "COMMITTED":
        action["beforeSha256"] = commit.get("beforeSha256")
        action["afterSha256"] = commit.get("afterSha256")
    return action


def _preserved_signal_binding(raw):
    """Keep trial/target binding across signals.validate's whitelist normalization."""
    try:
        trial_id, target_id = signal_trial_binding(raw)
    except (ValueError, TypeError):
        return {}
    out = {}
    if trial_id:
        out["trialId"] = trial_id
    if target_id:
        out["targetId"] = target_id
    return out


def _load_or_ingest_signals(output, *, signal_events=None, max_events=500):
    sig_path = output / "signals.jsonl"
    existing = []
    seen_ids = set()
    if sig_path.is_file():
        for line in sig_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                ev = json.loads(line)
                if isinstance(ev, dict) and ev.get("eventId"):
                    existing.append(ev)
                    seen_ids.add(ev["eventId"])
            except ValueError:
                pass
    added = 0
    if signal_events:
        try:
            from selfimprove import signals as sig_mod  # optional w2-04 module
        except ImportError:
            sig_mod = None
        new_lines = []
        for raw in list(signal_events)[:max_events]:
            binding = _preserved_signal_binding(raw)
            ev = sig_mod.validate(raw) if (sig_mod and hasattr(sig_mod, "validate")) else raw
            if not isinstance(ev, dict) or not ev.get("eventId"):
                continue
            ev.update(binding)
            if ev["eventId"] in seen_ids:
                continue
            seen_ids.add(ev["eventId"])
            existing.append(ev)
            new_lines.append(json.dumps(ev, separators=(",", ":")))
            added += 1
        if new_lines:
            prior = sig_path.read_text(encoding="utf-8", errors="replace") if sig_path.is_file() else ""
            write_text(sig_path, prior + "\n".join(new_lines) + "\n")
    return existing, added


def _active_trial_measurement_id(target_id, trial):
    if isinstance(trial, dict):
        for key in ("trialId", "candidateId"):
            value = trial.get(key)
            if isinstance(value, str) and _CAS_LABEL_RE.fullmatch(value):
                return value
    return str(target_id)


def _strict_trial_harm_measurements(all_signals, active_trials, *, min_pairs, min_pairs_per_stratum):
    measurements = {}
    harm_targets = []
    for target_id, trial in (active_trials or {}).items():
        trial_id = _active_trial_measurement_id(target_id, trial)
        measured = measure_signals(
            all_signals, output=None, trial_id=trial_id, target_id=target_id,
            strict_binding=True, min_pairs=min_pairs,
            min_pairs_per_stratum=min_pairs_per_stratum)
        measurements[target_id] = {
            "trialId": trial_id,
            "verdict": measured.get("verdict"),
            "matchedPairs": measured.get("matchedPairs"),
            "coverageMet": (measured.get("coverageThreshold") or {}).get("met"),
            "foreignEvents": (measured.get("binding") or {}).get("foreignEvents"),
        }
        if measured.get("verdict") == "HARM_DETECTED":
            harm_targets.append(target_id)
    return harm_targets, measurements


def _legacy_single_trial_harm_fallback(measured, active_trials):
    """Preserve legacy unbound-signal behavior only when one trial owns unbound breaches."""
    if len(active_trials or {}) != 1:
        return []
    sole, sole_trial = next(iter(active_trials.items()))
    active_trial_id = _active_trial_measurement_id(sole, sole_trial)
    details = [d for d in (measured.get("guardBreachDetails") or []) if isinstance(d, dict)]
    bound_targets = {str(d.get("targetId")) for d in details if d.get("targetId")}
    bound_trials = {str(d.get("trialId")) for d in details if d.get("trialId")}
    binding = measured.get("binding") or {}
    matched_trials = {str(t) for t in (binding.get("matchedTrialIds") or []) if t}
    if bound_targets and sole not in bound_targets:
        return []
    if bound_trials and active_trial_id not in bound_trials:
        return []
    if matched_trials and active_trial_id not in matched_trials and int(binding.get("unboundEvents") or 0) == 0:
        return []
    return [sole]


def run_scheduled_loop(root, output, config, *, signal_events=None, proposals=None, min_pairs=12, min_pairs_per_stratum=3, rollback_on_breach=True, collect_live=False, dyn_capability=False):
    """Bounded scheduled seven-signal cycle: ingest -> measure_signals -> compile_signal_candidates -> gated activation/rollback."""
    if signal_events is None and collect_live:
        try:
            from selfimprove import signals as sig_mod
            signal_events = sig_mod.collect_seven_signals(root, output)
        except (ImportError, OSError, ValueError, TypeError):
            signal_events = None
    max_ev = min(500, int(config.get("signalMaxEvents", 500)))
    all_signals, added = _load_or_ingest_signals(output, signal_events=signal_events, max_events=max_ev)
    measured = measure_signals(all_signals, output=output, min_pairs=min_pairs, min_pairs_per_stratum=min_pairs_per_stratum)
    existing_trials_doc = read_json(output / "active_trials.json", {})
    active_trials = existing_trials_doc if isinstance(existing_trials_doc, dict) else {}
    if proposals is None and all_signals:
        try:
            from selfimprove import signals as sig_mod
            proposals = sig_mod.propose_candidates_from_signals(all_signals)
        except (ImportError, OSError, ValueError, TypeError):
            proposals = ()
    dyn_summary = None
    if dyn_capability:
        try:
            root_path = Path(root).resolve()
            if str(root_path) not in sys.path:
                sys.path.insert(0, str(root_path))
            from scripts.orch.dyn.bridges import emit_capability_prescriptions
            from scripts.orch.dyn.capability import CapabilityStore
            from scripts.orch.dyn.telemetry import collect_multi_agent_telemetry
            dyn_obs = collect_multi_agent_telemetry(limit_devin=120, limit_codex=30, limit_agy=40) if collect_live else []
            cap_store = CapabilityStore(store_path=Path(output) / "dyn_capability_store.json")
            for obs in dyn_obs:
                cap_store.record_outcome(obs, save=False)
            if dyn_obs:
                cap_store.save()
            dyn_props = emit_capability_prescriptions(dyn_obs)
            proposals = list(proposals or ()) + dyn_props
            dyn_summary = {"observations": len(dyn_obs), "proposals": len(dyn_props), "profilesCount": len(cap_store.all_profiles())}
        except (ImportError, OSError, ValueError, TypeError) as exc:
            dyn_summary = {"observations": 0, "proposals": 0, "error": type(exc).__name__}
    compiled = compile_signal_candidates(proposals or (), measurement=measured, output=output, existing_trials=active_trials.keys())
    promo_enabled = bool(config.get("promotionEnabled", False))
    sinks = set(config.get("authorizedSinks") or ())
    actions = []
    zone_gating = {"fixedCoreDenied": 0, "fluidCasCommitted": 0, "advisoryOnly": 0, "casConflicts": 0}
    for raw in list(proposals or []):
        if isinstance(raw, dict) and classify_target_zone(raw.get("targetId"), raw.get("kind")) == "fixed_core":
            zone_gating["fixedCoreDenied"] += 1
    cas_owner = config.get("casTrialOwner") or "selfimprove-scheduled-loop"
    trial_measurements = {}
    harm_targets = []
    if rollback_on_breach and active_trials and config.get("rollbackOnGuardFail", True):
        harm_targets, trial_measurements = _strict_trial_harm_measurements(
            all_signals, active_trials, min_pairs=min_pairs,
            min_pairs_per_stratum=min_pairs_per_stratum)
        if measured["verdict"] == "HARM_DETECTED" and not harm_targets:
            harm_targets = _legacy_single_trial_harm_fallback(measured, active_trials)
        if measured["verdict"] == "HARM_DETECTED" and active_trials and not harm_targets:
            actions.append({"action": "ROLLBACK_ATTRIBUTION_REQUIRED",
                            "reason": "harm_trial_unattributed",
                            "activeTrials": sorted(active_trials)[:8]})
        for tid in harm_targets:
            trial = active_trials.get(tid)
            if not isinstance(trial, dict):
                continue
            tx_id = str(trial.get("txId") or "")
            action = {"action": "ROLLED_BACK", "targetId": tid, "txId": trial.get("txId"), "reason": "guard_breach"}
            if tx_id.startswith("cas-"):
                try:
                    rollback = cas_rollback(root, output, tx_id, owner=str(trial.get("owner") or cas_owner), reason="guard_breach",
                                            guard_breaches=measured.get("guardBreaches"))
                except (OSError, ValueError) as exc:
                    rollback = {"status": "ERROR_RECOVERY_REQUIRED", "reason": _safe_reason(exc)}
                action["rollbackStatus"] = rollback.get("status")
                if rollback.get("reason"):
                    action["rollbackReason"] = rollback["reason"]
                if rollback.get("status") == "ROLLED_BACK":
                    active_trials.pop(tid, None)
                else:
                    zone_gating["casConflicts"] += 1
            else:
                active_trials.pop(tid, None)
                action["rollbackStatus"] = "ADVISORY_REMOVED"
            actions.append(action)
        if harm_targets:
            write_json(output / "active_trials.json", active_trials)
    if not harm_targets and promo_enabled and measured["verdict"] == "IMPROVED":
        for cand in compiled["candidates"]:
            if not cand["activationReady"] or cand["targetId"] not in sinks:
                continue
            zone = classify_target_zone(cand["targetId"], cand.get("kind"))
            if zone == "fixed_core":
                zone_gating["fixedCoreDenied"] += 1
                actions.append({"action": "BLOCKED", "targetId": cand["targetId"], "candidateId": cand["candidateId"],
                                "zone": zone, "reason": "fixed_core_denied"})
                continue
            if zone != "fluid_strategy":
                zone_gating["advisoryOnly"] += 1
                actions.append({"action": "ADVISORY_ONLY", "targetId": cand["targetId"], "candidateId": cand["candidateId"],
                                "zone": zone, "reason": "zone_not_trial_eligible"})
                continue
            cas_action = _activate_fluid_cas_candidate(root, output, cand, config, guard_breaches=measured.get("guardBreaches"))
            actions.append(cas_action)
            if cas_action["action"] == "CAS_COMMITTED":
                active_trials[cand["targetId"]] = {
                    "candidateId": cand["candidateId"],
                    "txId": cas_action["txId"],
                    "zone": zone,
                    "owner": cas_action.get("owner"),
                    "path": cas_action.get("path"),
                    "beforeSha256": cas_action.get("beforeSha256"),
                    "afterSha256": cas_action.get("afterSha256"),
                }
                zone_gating["fluidCasCommitted"] += 1
            else:
                zone_gating["casConflicts"] += 1
        write_json(output / "active_trials.json", active_trials)
    loop_res = {
        "schemaVersion": "awx.selfimprove-loop.v1",
        "signalsTotal": len(all_signals),
        "signalsAdded": added,
        "measureVerdict": measured["verdict"],
        "compiledCount": compiled["compiledCount"],
        "promotionEnabled": promo_enabled,
        "zoneGating": zone_gating,
        "trialMeasurements": trial_measurements,
        "actions": actions,
    }
    if dyn_summary is not None:
        loop_res["dynCapability"] = dyn_summary
    write_json(output / "scheduled_loop.json", loop_res)
    return loop_res


REPORT_TYPES = {name for name, _ in RULES} | {"UNCLASSIFIED"}


def report_incidents(rows):
    grouped = {}
    for row in rows:
        kind = row["type_id"]
        if kind not in REPORT_TYPES:
            continue
        stamp = utc(row["ts"])
        incident = grouped.setdefault(kind, {"type": kind, "count": 0, "firstAt": stamp, "lastAt": stamp})
        incident["count"] += 1
        incident["firstAt"] = min(incident["firstAt"], stamp)
        incident["lastAt"] = max(incident["lastAt"], stamp)
    incidents = sorted(grouped.values(), key=lambda row: (-row["count"], row["type"]))[:5]
    for incident in incidents:
        incident["firstAt"] = incident["firstAt"].isoformat()
        incident["lastAt"] = incident["lastAt"].isoformat()
    return incidents


def has_pending_records(sessions, scan_output):
    # The collector leaves an unfinished line at the last committed offset.
    files = read_json(scan_output / "cursor.json")["files"]
    for source, cursor in files.items():
        path = sessions / source.removeprefix("sessions/")
        try:
            if path.stat().st_size != cursor["offset"]:
                return True
        except OSError:
            return True
    return False


def scheduled_report(root, sessions, hours, max_seconds):
    end = utc()
    report = {"schemaVersion": "awx.session-report.v1", "status": "WARN",
              "windowStart": (end - timedelta(hours=hours)).isoformat(),
              "windowEnd": end.isoformat(), "files": 0, "incidents": []}
    try:
        if not 0 < max_seconds <= 300:
            raise ValueError("invalid-budget")
        if not sessions.is_dir():
            return 2, report
        with output_lock(bounded(root, "var/selfimprove")):
            # Short windows would prune shared analysis history and advance its cursor.
            with TemporaryDirectory(prefix="awx-session-report-") as scratch:
                scan_output = Path(scratch)
                scan = collect(root, sessions, scan_output, days=hours / 24, now=end, max_seconds=max_seconds)
                report["files"] = scan["files"]
                report["incidents"] = report_incidents(events(scan_output))
                incomplete = any(scan[key] for key in ("partial", "malformed", "oversized", "unreadable"))
                if incomplete or has_pending_records(sessions, scan_output):
                    return 2, report
        report["status"] = "PASS"
        return 0, report
    except BlockingIOError:
        return 2, report
    except (OSError, ValueError, TypeError, KeyError):
        report["status"] = "FAIL"
        return 1, report


def main(argv=None):
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,"reconfigure"):
            stream.reconfigure(encoding="utf-8",errors="strict")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command",choices=("all","collect","classify","prescribe","verdict","measure","end-hook","scheduled-report","compact-toggles","scheduled-loop"))
    parser.add_argument("--root",default=str(Path(__file__).resolve().parents[2]))
    parser.add_argument("--sessions-dir",default=str(Path.home()/".codex/sessions"))
    parser.add_argument("--feedback-file", help="Explicit local receipt and journal linkage index; advisory projection only")
    parser.add_argument("--days",type=int)
    parser.add_argument("--hours", type=int, choices=(1, 24), help="scheduled-report window in hours (default: 24)")
    parser.add_argument("--max-seconds",type=float)
    parser.add_argument("--session-id", default=None, help="Optional current session identifier for Stop receipt binding")
    parser.add_argument("--dry-run", action="store_true", help="Run compact-toggles without modifying files")
    parser.add_argument("--collect-live", action="store_true", help="Ingest sanitized seven-signal telemetry before scheduled-loop")
    parser.add_argument("--dyn-capability", action="store_true", help="Update dynamic CapabilityStore and emit 3-zone proposals during scheduled-loop")
    parser.add_argument("--hook-stop",action="store_true",help="Codex Stop protocol; preserve analysis verdict in hook.json without requesting continuation")
    args = parser.parse_args(argv)
    if args.command == "scheduled-report":
        if args.days is not None or args.feedback_file or args.hook_stop:
            parser.error("scheduled-report uses --hours and ordinary JSON output")
        code, report = scheduled_report(Path(args.root), Path(args.sessions_dir), args.hours or 24,
                                        args.max_seconds if args.max_seconds is not None else 45)
        print(json.dumps(report, separators=(",", ":")))
        return code
    if args.hours is not None:
        parser.error("--hours requires scheduled-report")
    if args.feedback_file and args.hook_stop:
        parser.error("feedback completion requires ordinary CLI output; hook transport is not completion")
    root = Path(args.root).resolve()
    result = {}
    started = time.monotonic()
    labels = {"classify":"분류","collect":"수집","prescribe":"처방","verdict":"판정","measure":"측정","all":"전체 실행","end-hook":"종료 수집","compact-toggles":"토글 압축","scheduled-loop":"예약 루프"}
    try:
        output = bounded(root,"var/selfimprove")
        with output_lock(output):
            config = read_json(bounded(root,"configs/selfimprove.yaml"),{})
            cfg_days, cfg_seconds = _validate_config(config)
            days = args.days if args.days is not None else cfg_days
            seconds = args.max_seconds if args.max_seconds is not None else cfg_seconds
            if (type(days) is not int or not 1 <= days <= 90
                    or not isinstance(seconds, (int, float)) or not 0 < seconds <= 300):
                raise ValueError("invalid-budget")
            if args.command == "compact-toggles":
                comp = compact_toggles(output, dry_run=args.dry_run)
                health = _collect_artifact_health(output)
                corrupt_any = any(v.get("status") == "corrupt" for v in health.values())
                code = 2 if corrupt_any or comp.get("status") not in ("PASS", "UNCHANGED", "SKIPPED") else 0
                summary = {
                    "status": "WARN" if code == 2 else "PASS",
                    "command": args.command,
                    "exit": code,
                    "compaction": comp,
                    "artifactHealth": health,
                    "source_edits": 0,
                    "artifact": "var/selfimprove",
                }
            elif args.command == "scheduled-loop":
                loop_res = run_scheduled_loop(root, output, config, collect_live=args.collect_live, dyn_capability=args.dyn_capability)
                health = _collect_artifact_health(output)
                corrupt_any = any(v.get("status") == "corrupt" for v in health.values())
                code = 2 if corrupt_any or loop_res.get("measureVerdict") == "HARM_DETECTED" else 0
                summary = {
                    "status": "WARN" if code == 2 else "PASS",
                    "command": args.command,
                    "exit": code,
                    "scheduledLoop": loop_res,
                    "artifactHealth": health,
                    "source_edits": 0,
                    "artifact": "var/selfimprove",
                }
            else:
                if args.command in ("all","collect","end-hook"):
                    sessions = Path(args.sessions_dir).resolve()
                    if not sessions.is_dir():
                        raise ValueError("sessions-dir-missing")
                    collect_budget = min(seconds, 1.0) if args.command == "end-hook" else seconds
                    result["collect"] = collect(root,sessions,output,days=days,max_seconds=collect_budget)
                rows = events(output)
                feedback_input = None
                if args.feedback_file:
                    if args.command not in ("all", "prescribe"):
                        raise ValueError("feedback-requires-prescribe")
                    from selfimprove.feedback import load_input
                    feedback_input = load_input(root, args.feedback_file)
                if args.command in ('all','classify','prescribe','measure'):
                    result['llm'] = assist_unknown(rows,output,enabled=config.get('llm_enabled',False),
                        budget=config.get('llm_budget',500),propose=args.command in ('all','classify'))
                    rows = result['llm']['rows']
                    cursor = read_json(output/'cursor.json',{})
                    if cursor.get('classification_projection',cursor.get('schema',0))!=result['llm']['projection']:
                        cursor['classification_projection'] = result['llm']['projection']
                        write_json(output/'cursor.json',cursor)
                if args.command in ("all","classify"):
                    result["classify"] = catalog(rows,output,llm_calls=result.get('llm',{}).get('llm_calls',0))
                if args.command in ("all","prescribe"):
                    result["prescribe"] = prescribe(root,rows,output,top=config.get("top",5),
                        llm_calls=result.get('llm',{}).get('llm_calls',0), feedback=feedback_input)
                if args.command in ("all","verdict"):
                    result["verdict"] = verdict(root,output,days=days,max_seconds=seconds)
                if args.command in ("all","measure"):
                    result["measure"] = measure(rows,output,after_sessions=config.get("revert_after_sessions",3))
                health = _collect_artifact_health(output)
                stop_receipt = None
                if args.command == "end-hook":
                    stop_receipt = _record_stop_receipt(output, args.session_id, result.get("collect"), len(rows), health)
                corrupt_any = any(v.get("status") == "corrupt" for v in health.values())
                warn = (not rows or corrupt_any or result.get("collect",{}).get("partial") or result.get("collect",{}).get("oversized",0)
                        or result.get("collect",{}).get("unreadable",0) or result.get("collect",{}).get("malformed",0)
                        or result.get("verdict",{}).get("partial") or result.get("verdict",{}).get("unreadable",0)
                        or result.get('llm',{}).get('unavailable'))
                code = 2 if warn else 0
                summary = {"status":"WARN" if warn else "PASS","command":args.command,"exit":code,
                           "events":len(rows),"types":len(result.get("classify",{}).get("types",[])),
                           "sessions_adjudicated":result.get("verdict",{}).get("session_count",0),
                           "contradictions":result.get("verdict",{}).get("contradictions",0),
                           "partial":bool(result.get("collect",{}).get("partial")),
                           "llm_calls":result.get('llm',{}).get('llm_calls',0),
                           "outbound_calls":result.get('llm',{}).get('outbound_calls',0),
                           "llm_reason":result.get('llm',{}).get('reason','not_requested'),"source_edits":0,
                           "llm_output_failure":result.get('llm',{}).get('output_failure'),
                           "artifactHealth":health,
                           "artifact":"var/selfimprove"}
                if stop_receipt is not None:
                    summary["stopReceipt"] = stop_receipt
            if "prescribe" in result:
                summary["analysisStatus"] = summary["status"]
                publication = result["prescribe"].get("queuePublication")
                if not isinstance(publication, dict):
                    publication = {}
                summary["queuePublication"] = {
                    "status": publication.get("status", "UNKNOWN"),
                    "counts": publication.get("counts", {})}
            if args.feedback_file:
                from selfimprove.feedback import completion_contract
                projection = result.get("prescribe",{}).get("feedback",{})
                summary["analysisStatus"] = summary["status"]
                summary["feedback"] = projection.get("metrics")
                summary["feedbackCompletion"] = completion_contract(projection, analysis_pass=summary["analysisStatus"] == "PASS")
                summary["productCompletion"] = "NOT_PROVEN"
                if not summary["feedbackCompletion"]["canDeclareFeedbackComplete"]:
                    code = 2 if code == 0 else code
                    summary.update(status="WARN" if code == 2 else summary["status"], exit=code, partial=True)
    except BlockingIOError:
        code = 2
        summary = {"status":"WARN","exit":2,"reason":"analysis-busy"}
    except (OSError,ValueError,TypeError,KeyError) as error:
        code = 1
        summary = {"status":"FAIL","exit":code,"reason":"input-or-storage-error","error_class":type(error).__name__}
    if args.hook_stop:
        try:
            write_json(bounded(root,"var/selfimprove/hook.json"),summary)
        except (OSError,ValueError):
            summary = {"status":"FAIL","exit":1,"reason":"hook-artifact-unavailable"}
        message = {} if summary["status"]=="PASS" else {"systemMessage":"Self-improvement analysis "+summary["status"]+"; inspect var/selfimprove/hook.json. This is not a product verdict."}
        print(json.dumps(message,separators=(",",":")))
        return 0  # Hook transport succeeded; analysis exit remains in hook.json.
    print(json.dumps(summary,ensure_ascii=False,separators=(",",":")))
    print(labels[args.command]+": "+summary["status"],file=sys.stderr)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
