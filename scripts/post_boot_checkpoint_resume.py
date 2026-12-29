#!/usr/bin/env python3
"""Read-only post-boot checkpoint resume inventory for demo-1.

The collector inspects the durable fleet progress manifests, the central
execution coordinator state, the devin-sub tick runtime marker, and active work
journals.  It never writes those inputs, never releases or mutates a claim, and
emits only redacted metadata.  A checkpoint is marked ``resumable`` only when
it is unfinished and there is no live/unverified owner PID, no no-retry
auth/quota hold, and no overlapping live foreign central claim.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from datetime import datetime, timedelta, timezone
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
# A direct CLI launch also needs the project package used by devin_fleet_progress.
if str(SCRIPT_DIR.parent) not in sys.path:
    sys.path.insert(1, str(SCRIPT_DIR.parent))

import agent_scope_lease
import central_exec_coordinator as central_coord
import devin_fleet_progress as fleet_progress
import work_journal
from codex_parallel_lib import recent_journals
from post_boot_chat_readiness import redact_text as redact_transport_text
from post_boot_restart_guard import redact_text

SCHEMA = "awx.post-boot-checkpoint-resume/v1"
ROOT = Path(__file__).resolve().parents[1]
FLEET_DIR_REL = Path("data") / "agent-handoff" / "devin-fleet"
CENTRAL_STATE_REL = Path("var") / "central-coord" / "state.json"
JOURNAL_BASE_REL = work_journal.BASE
DEFAULT_TICK_RUNTIME = Path(r"C:\Users\nninn\grokbot-tools\devin-sub\tick-runtime.json")
TICK_RUNTIME_ENV = "POST_BOOT_CHECKPOINT_TICK_RUNTIME"
MAX_JSON_BYTES = 1024 * 1024
MAX_FLEET_FILES = 128
MAX_PATHS_IN_OUTPUT = 12
MAX_REASONS = 8
MAX_NATIVE_RUN_DIRS = 192
MAX_DISPATCH_RUN_DIRS = 96
MAX_RUN_EVIDENCE_ROWS = 6
MAX_PLAN_ITEMS = 2048
MAX_OWNERSHIP_FILES = 64
MAX_FILE_HASH_BYTES = 64 * 1024 * 1024
NATIVE_ACTIVE_FRESH_SEC = 300
NO_AUTO_RESUME_STAGES = {"ACCESS_HOLD", "REGISTRATION_HOLD", "RELEASE_HOLD"}
MANUAL_JOB_STATES = {"BLOCKED", "NEEDS_CONFIRM"}
FINALIZED = "FINALIZED"
CANONICAL_COMPLETED = "COMPLETED"
CANONICAL_ACTIVE_LIVE = "ACTIVE_LIVE"
CANONICAL_INTERRUPTED = "INTERRUPTED_BY_REBOOT"
CANONICAL_DELIVERY_UNKNOWN = "DELIVERY_UNKNOWN"
CANONICAL_FAILED = "FAILED"
CANONICAL_HOLD_NO_RETRY = "HOLD_NO_RETRY"
CANONICAL_PENDING = "CHECKPOINT_PENDING"
PRE_BOOT_DELIVERY_UNKNOWN = "PRE_BOOT_DELIVERY_UNKNOWN"
DELIVERY_UNKNOWN_POST_BOOT = "DELIVERY_UNKNOWN_POST_BOOT"
EXPIRED_STALE_LEASE = "EXPIRED_STALE_LEASE"
CANONICAL_STATES = frozenset({
    CANONICAL_COMPLETED,
    CANONICAL_ACTIVE_LIVE,
    CANONICAL_INTERRUPTED,
    CANONICAL_DELIVERY_UNKNOWN,
    CANONICAL_FAILED,
    CANONICAL_HOLD_NO_RETRY,
    CANONICAL_PENDING,
})
RUN_ACTIVE_STATES = frozenset({"PENDING", "QUEUED", "DISPATCHING", "RUNNING", "ACTIVE"})
RUN_SUCCESS_STATES = frozenset({"DONE", "PASS", "PASSED", "COMPLETED", "COMPLETE", "OK"})
RUN_FAILURE_STATES = frozenset({
    "FAIL", "FAILED", "BLOCKED", "CANCELLED", "STOPPED", "TIMEOUT", "PARTIAL",
})
RUN_UNKNOWN_STATES = frozenset({
    "DELIVERY_UNKNOWN", "UNOBSERVED", "NEEDS_CONFIRM", "NATIVE_WAIT", "SUBMITTING", "UNKNOWN",
})
RUN_MANIFEST_NAMES = ("sub-run.json", "state.json", "status.json", "run.json", "record.json")
DEVIN_SUB_RUNS_ENV = "POST_BOOT_CHECKPOINT_DEVIN_SUB_RUNS"
DISPATCH_RUNS_ENV = "POST_BOOT_CHECKPOINT_DISPATCH_RUNS"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_iso(value: datetime | None = None) -> str:
    return (value or utc_now()).isoformat()


def detect_boot_time() -> tuple[datetime | None, str | None]:
    try:
        import psutil

        boot = datetime.fromtimestamp(psutil.boot_time(), timezone.utc)
        if boot <= utc_now():
            return boot, "psutil"
    except (ImportError, OSError, RuntimeError, ValueError, OverflowError):
        pass
    # The coordinator reads Windows uptime with a 64-bit GetTickCount64.
    # Sample wall time at the uptime read, independent of inventory duration.
    boot = central_coord.windows_last_boot_time(utc_now())
    return boot, "GetTickCount64" if boot is not None else None


def clean_text(value: Any, limit: int = 180) -> str:
    return redact_transport_text(redact_text(value, limit=limit), limit=limit)


def clean_path_text(value: Any) -> str:
    text = str(value or "").replace("\\", "/").strip()
    while text.startswith("./"):
        text = text[2:]
    return text


def clean_paths(value: Any, limit: int = MAX_PATHS_IN_OUTPUT) -> list[str]:
    if not isinstance(value, list):
        return []
    rows = []
    for item in value[:limit]:
        if isinstance(item, str) and item.strip():
            rows.append(clean_text(clean_path_text(item), limit=240))
    return rows


def all_clean_paths(value: Any, limit: int = 64) -> list[str]:
    if not isinstance(value, list):
        return []
    rows = []
    for item in value[:limit]:
        if isinstance(item, str) and item.strip():
            rows.append(clean_path_text(item).lower())
    return rows


def display_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return str(path).replace("\\", "/")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_json_object(path: Path, *, max_bytes: int = MAX_JSON_BYTES) -> dict[str, Any]:
    info: dict[str, Any] = {
        "path": str(path).replace("\\", "/"),
        "exists": False,
        "bytes": 0,
        "sha256": None,
        "doc": None,
        "error": None,
    }
    try:
        if not path.is_file():
            return info
        data = path.read_bytes()
        info.update(exists=True, bytes=len(data), sha256=sha256_bytes(data))
        if len(data) > max_bytes:
            info["error"] = "json-oversize"
            return info
        doc = json.loads(data.decode("utf-8-sig", errors="replace"))
        if not isinstance(doc, dict):
            info["error"] = "json-root-not-object"
            return info
        info["doc"] = doc
    except (OSError, ValueError) as exc:
        info["error"] = clean_text(f"{exc.__class__.__name__}:read-failed", limit=120)
    return info


def coerce_pid(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    try:
        pid = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return pid if pid > 0 else 0


def entry_time_evidence(entry: dict[str, Any]) -> datetime | None:
    stamps = (parse_time_text(entry.get(key)) for key in (
        "updatedAt", "updatedAtUtc", "startedAt", "startedAtUtc", "registrationStartedAt",
        "acquiredAt", "enqueuedAt", "createdAt", "endedAt"))
    return max((stamp for stamp in stamps if stamp is not None), default=None)


def boot_relation(stamp: datetime | None, boot: datetime | None) -> str:
    if stamp is None or boot is None:
        return "UNKNOWN"
    return "PRE_BOOT" if stamp < boot else "POST_BOOT"


def combined_boot_relation(rows: list[dict[str, Any]], fallback: str = "UNKNOWN") -> str:
    relations = {row.get("bootRelation") for row in rows} | {fallback}
    if "POST_BOOT" in relations:
        return "POST_BOOT"
    return "PRE_BOOT" if "PRE_BOOT" in relations else "UNKNOWN"


def boot_classification(canonical: str, relation: str) -> str:
    if canonical == CANONICAL_DELIVERY_UNKNOWN:
        if relation == "PRE_BOOT":
            return PRE_BOOT_DELIVERY_UNKNOWN
        if relation == "POST_BOOT":
            return DELIVERY_UNKNOWN_POST_BOOT
    return canonical


def probe_entry(entry: dict[str, Any], cache: dict[tuple[Any, ...], dict[str, Any]]) -> dict[str, Any]:
    """Probe owner PID evidence, including legacy local rows without hostHash.

    Missing host identity is never proof of life.  It is nevertheless enough to
    prove a negative fact on this single-machine ledger: the PID no longer
    exists (or the recorded start tick proves reuse).  Live evidence still
    requires a matching pidStart; otherwise a live-but-unverified PID remains
    blocking because it may be a reused post-boot PID.
    """
    pid = coerce_pid(entry.get("pid"))
    if not pid:
        return {"bound": False, "state": "unbound", "live": False, "dead": False, "reused": False}
    host = str(entry.get("hostHash") or entry.get("ownerHostHash") or "").lower()
    time_keys = tuple(str(entry.get(key) or "") for key in (
        "updatedAt", "startedAt", "registrationStartedAt", "acquiredAt", "enqueuedAt", "createdAt"))
    key = (pid, entry.get("pidStart"), host, *time_keys)
    if key not in cache:
        try:
            probe = dict(central_coord._owner_probe(entry))
        except Exception:
            probe = {"bound": True, "state": "unknown", "live": False, "dead": False, "reused": False}
        if not host and probe.get("state") in {"unknown", "unbound"}:
            try:
                state, ticks = central_coord.pid_state(pid)
            except Exception:
                state, ticks = "unknown", None
            recorded = str(entry.get("pidStart") or "")
            if state == "exited":
                probe.update(bound=True, state="dead", live=False, dead=True, reused=False)
            elif state == "alive" and ticks and recorded.isdigit():
                if int(recorded) == ticks:
                    probe.update(bound=True, state="alive", live=True, dead=False, reused=False)
                else:
                    probe.update(bound=True, state="reused", live=False, dead=True, reused=True)
            elif state == "alive":
                # Without a recorded start tick a currently live PID may be a
                # reused post-boot PID.  That ambiguity must keep duplicate
                # protection closed; only a provably exited/reused PID is dead.
                probe.update(bound=True, state="unknown", live=False, dead=False, reused=False)
        cache[key] = probe
    return dict(cache[key])


def pid_blocking_reason(probe: dict[str, Any]) -> str | None:
    state = str(probe.get("state") or "")
    if probe.get("live") is True or state == "alive":
        return "active-pid-live"
    if state in {"unknown", "remote"}:
        return "active-pid-unverified"
    return None


def pid_reference(source: str, owner: str, entry: dict[str, Any],
                  cache: dict[tuple[Any, ...], dict[str, Any]]) -> dict[str, Any] | None:
    pid = coerce_pid(entry.get("pid"))
    if not pid:
        return None
    probe = probe_entry(entry, cache)
    blocking = pid_blocking_reason(probe)
    return {
        "pid": pid,
        "source": source,
        "owner": clean_text(owner or "-", limit=120),
        "state": str(probe.get("state") or "unknown"),
        "live": bool(probe.get("live")),
        "dead": bool(probe.get("dead")),
        "reused": bool(probe.get("reused")),
        "blocking": bool(blocking),
        "blockingReason": blocking,
    }


def merge_pid_observations(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[int, dict[str, Any]] = {}
    for row in rows:
        pid = coerce_pid(row.get("pid"))
        if not pid:
            continue
        current = merged.setdefault(pid, {
            "pid": pid,
            "sources": [],
            "owners": [],
            "state": str(row.get("state") or "unknown"),
            "live": False,
            "dead": False,
            "reused": False,
            "blocking": False,
            "blockingReasons": [],
        })
        for key, value in (("sources", row.get("source")), ("owners", row.get("owner"))):
            if value and value not in current[key]:
                current[key].append(value)
        current["live"] = current["live"] or bool(row.get("live"))
        current["dead"] = current["dead"] or bool(row.get("dead"))
        current["reused"] = current["reused"] or bool(row.get("reused"))
        current["blocking"] = current["blocking"] or bool(row.get("blocking"))
        if row.get("blocking"):
            current["state"] = str(row.get("state") or current["state"])
        reason = row.get("blockingReason")
        if reason and reason not in current["blockingReasons"]:
            current["blockingReasons"].append(reason)
    return [merged[pid] for pid in sorted(merged)]


def parse_time_text(value: Any) -> datetime | None:
    """Parse the ISO and ``YYYY-mm-dd HH:MM:SS KST`` stamps used by run ledgers."""
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith(" KST"):
        try:
            return datetime.strptime(text[:-4], "%Y-%m-%d %H:%M:%S").replace(
                tzinfo=timezone(timedelta(hours=9)))
        except ValueError:
            return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def seconds_since(value: Any, now: datetime) -> float | None:
    stamp = parse_time_text(value)
    if stamp is None:
        return None
    try:
        return (now - stamp).total_seconds()
    except (OverflowError, TypeError):
        return None


def stable_json_sha256(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def normalized_state_text(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip().upper()
        if text:
            return text
    return ""


def state_is_success(state: str) -> bool:
    return state in RUN_SUCCESS_STATES


def state_is_failure(state: str) -> bool:
    return state in RUN_FAILURE_STATES


def state_is_active(state: str) -> bool:
    return state in RUN_ACTIVE_STATES


def state_is_unknown(state: str) -> bool:
    return state in RUN_UNKNOWN_STATES


def safe_repo_relative_path(value: Any) -> str | None:
    text = clean_path_text(value)
    if not text or text.startswith("/") or text.startswith("//"):
        return None
    if len(text) >= 2 and text[1] == ":":
        return None
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." or part == ".git" for part in parts):
        return None
    return "/".join(parts).lower()


def secret_path_shape(relative_path: str) -> bool:
    parts = [part.lower() for part in relative_path.split("/") if part]
    if not parts:
        return True
    name = parts[-1]
    if ".git" in parts or ".secrets" in parts:
        return True
    if name.startswith(".env") or name == "auth.json":
        return True
    if "secret" in name or "token" in name or "credential" in name:
        return True
    return Path(name).suffix.lower() in {".key", ".pem", ".pfx", ".p12", ".jks"}


def make_file_observer(root: Path):
    """Return a bounded, memoized repo-file metadata observer.

    The observer hashes only ordinary repo-relative files.  Secret-shaped paths,
    absolute paths, traversal, links escaping the root, oversize files and
    unreadable files are never opened; they are marked uninspected so callers
    fail closed instead of treating them as clean.
    """
    root_path = Path(root).resolve()
    cache: dict[str, dict[str, Any]] = {}

    def observe(value: Any) -> dict[str, Any]:
        rel = safe_repo_relative_path(value)
        shown = clean_text(clean_path_text(value), limit=240) or "-"
        if rel is None:
            return {"path": shown, "status": "invalid-path", "exists": None,
                    "sha256": None, "bytes": None, "inspected": False}
        if rel in cache:
            return dict(cache[rel])
        row: dict[str, Any] = {"path": rel, "status": "missing", "exists": False,
                               "sha256": None, "bytes": 0, "inspected": True}
        if secret_path_shape(rel):
            row.update(status="protected-secret-path", exists=None, bytes=None, inspected=False)
            cache[rel] = row
            return dict(row)
        candidate = root_path / Path(rel)
        try:
            resolved = candidate.resolve()
            try:
                resolved.relative_to(root_path)
            except ValueError:
                row.update(status="link-outside-root", exists=None, bytes=None, inspected=False)
            else:
                if candidate.is_symlink():
                    row.update(status="link-uninspected", exists=None, bytes=None, inspected=False)
                elif candidate.is_file():
                    size = candidate.stat().st_size
                    row["bytes"] = size
                    if size > MAX_FILE_HASH_BYTES:
                        row.update(status="oversize-unhashed", exists=True, sha256=None, inspected=False)
                    else:
                        row.update(status="present", exists=True,
                                   sha256=sha256_bytes(candidate.read_bytes()))
                elif candidate.exists():
                    row.update(status="not-a-file", exists=True, bytes=None, inspected=False)
        except OSError:
            row.update(status="read-error", exists=None, bytes=None, inspected=False)
        cache[rel] = row
        return dict(row)

    return observe


def claim_matches_job(claim: dict[str, Any], worker: str, run_id: str | None) -> bool:
    if not isinstance(claim, dict):
        return False
    claim_run_id = str(claim.get("runId") or claim.get("run_id") or "")
    if claim_run_id:
        return claim_run_id == run_id
    return bool(worker and str(claim.get("worker") or "") == worker)


def _preimage_rows_from(container: Any) -> dict[str, Any]:
    if not isinstance(container, dict):
        return {}
    preimages = container.get("preimages")
    if isinstance(preimages, dict):
        return preimages
    for key in ("registrationBinding", "workBinding"):
        binding = container.get(key)
        if isinstance(binding, dict) and isinstance(binding.get("scopePreimages"), dict):
            return binding["scopePreimages"]
    return {}


def job_file_ownership(job: dict[str, Any], observe_file,
                       matching_claims: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Compare declared edit paths with recorded preimages without exposing file bytes.

    A missing baseline is clean only for a never-started job.  Once a run was
    started (or has a run id), an existing file with no preimage is ownership
    unproven and blocks automatic duplication.  Recorded preimages always win:
    created, changed, deleted, protected or unreadable files are protected.
    """
    paths = []
    for path in all_clean_paths(job.get("allowed_paths"), limit=MAX_OWNERSHIP_FILES):
        if path not in paths:
            paths.append(path)
    baselines: dict[str, tuple[bool, Any, str]] = {}
    sources: list[tuple[str, Any]] = [("job", job)]
    for key in ("registrationBinding", "workBinding", "claim"):
        if isinstance(job.get(key), dict):
            sources.append((key, job[key]))
    for claim in matching_claims or []:
        sources.append(("central-claim", claim))
    for source_name, container in sources:
        preimages = _preimage_rows_from(container)
        if source_name in {"registrationBinding", "workBinding"} and isinstance(container, dict):
            preimages = container.get("scopePreimages") if isinstance(container.get("scopePreimages"), dict) else preimages
        if source_name in {"job", "central-claim"} and isinstance(container, dict):
            preimages = container.get("preimages") if isinstance(container.get("preimages"), dict) else preimages
        if not isinstance(preimages, dict):
            continue
        for raw_path, baseline in preimages.items():
            rel = safe_repo_relative_path(raw_path)
            if rel and rel in paths and rel not in baselines:
                baselines[rel] = (True, baseline, source_name)

    started_or_registered = bool(job.get("started") or job.get("run_id") or job.get("runId"))
    rows: list[dict[str, Any]] = []
    changed = unknown = uninspected = 0
    for path in paths:
        observed = observe_file(path)
        has_baseline, baseline, baseline_source = baselines.get(path, (False, None, None))
        changed_from_baseline = False
        ownership_unknown = False
        comparison = "no-baseline"
        if has_baseline:
            if baseline in (None, ""):
                changed_from_baseline = observed.get("exists") is True
                comparison = "created-over-recorded-absent" if changed_from_baseline else "absent-matches-recorded-preimage"
            elif observed.get("sha256"):
                changed_from_baseline = str(observed["sha256"]).lower() != str(baseline).lower()
                comparison = "sha256-differs" if changed_from_baseline else "sha256-matches"
            elif observed.get("exists") is False:
                changed_from_baseline = True
                comparison = "recorded-file-missing"
            else:
                ownership_unknown = True
                comparison = "current-file-uninspected"
        elif observed.get("exists") is True and started_or_registered:
            ownership_unknown = True
            comparison = "baseline-missing-after-start"
        if observed.get("inspected") is False:
            uninspected += 1
            if has_baseline or started_or_registered:
                ownership_unknown = True
        changed += int(changed_from_baseline)
        unknown += int(ownership_unknown)
        rows.append({
            "path": path,
            "status": observed.get("status"),
            "exists": observed.get("exists"),
            "bytes": observed.get("bytes"),
            "currentSha256": observed.get("sha256"),
            "baselineSha256": str(baseline) if baseline not in (None, "") else None,
            "baselineSource": baseline_source,
            "comparison": comparison,
            "changedFromBaseline": bool(changed_from_baseline),
            "ownershipUnknown": bool(ownership_unknown),
        })

    existing = changed > 0
    unproven = unknown > 0
    return {
        "pathCount": len(paths),
        "files": rows[:MAX_PATHS_IN_OUTPUT],
        "changedCount": changed,
        "unknownCount": unknown,
        "uninspectedCount": uninspected,
        "existingSourceEdits": existing,
        "ownershipUnproven": unproven,
        "protectionRequired": bool(existing or unproven),
        "protectionHash": stable_json_sha256([
            [row.get("path"), row.get("baselineSha256"), row.get("currentSha256"),
             row.get("comparison"), row.get("status")] for row in rows
        ]) if rows else None,
    }


def evidence_time(row: dict[str, Any]) -> str | None:
    for key in ("updatedAt", "endedAt", "startedAt", "createdAt", "mtimeUtc"):
        if row.get(key):
            return str(row.get(key))
    return None


def run_id_from_text(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text or len(text) > 180 or "/" in text or "\\" in text or text in {".", ".."}:
        return None
    return text


def run_id_from_brief(value: Any) -> str | None:
    name = Path(str(value or "")).name
    prefix = "PASTE_DEVIN_codexsub-"
    if name.startswith(prefix) and name.endswith(".txt"):
        return run_id_from_text(name[len(prefix):-4])
    return None


def _recent_subdirs(directory: Path, cap: int) -> tuple[list[Path], dict[str, Any]]:
    info = {"path": str(directory).replace("\\", "/"), "exists": directory.is_dir(),
            "scanned": 0, "cap": cap, "truncated": False, "error": None}
    if not info["exists"]:
        return [], info
    try:
        # On Windows directory enumeration already provides type and mtime.
        # Preserve the full inventory, stable tie order and previous error policy.
        with os.scandir(directory) as entries:
            rows = [(item.stat().st_mtime, item.name) for item in entries if item.is_dir()]
        rows.sort(key=lambda row: row[0], reverse=True)
    except OSError as exc:
        info["error"] = clean_text(f"{exc.__class__.__name__}:scan-failed", limit=120)
        return [], info
    info["scanned"] = min(len(rows), cap)
    info["truncated"] = len(rows) > cap
    return [directory / name for _, name in rows[:cap]], info


def _json_doc_or_empty(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    info = read_json_object(path, max_bytes=512 * 1024)
    doc = info.get("doc") if isinstance(info.get("doc"), dict) else {}
    return doc, info


def native_evidence_row(root: Path, directory: Path, kind: str,
                        cache: dict[tuple[Any, ...], dict[str, Any]], now: datetime,
                        boot: datetime | None) -> dict[str, Any] | None:
    manifest_doc: dict[str, Any] = {}
    manifest_info: dict[str, Any] | None = None
    manifest_name = None
    for name in RUN_MANIFEST_NAMES:
        candidate = directory / name
        if candidate.is_file():
            manifest_doc, manifest_info = _json_doc_or_empty(candidate)
            manifest_name = name
            break
    result_doc, result_info = _json_doc_or_empty(directory / "result.json")
    meta_doc, meta_info = _json_doc_or_empty(directory / "meta.json")
    if manifest_info is None and not result_doc and not meta_doc:
        return None

    primary_doc = manifest_doc or meta_doc or result_doc
    run_id = run_id_from_text(primary_doc.get("id") or primary_doc.get("run_id") or primary_doc.get("runId"))
    if run_id is None:
        run_id = run_id_from_brief(meta_doc.get("brief"))
    if run_id is None:
        run_id = run_id_from_text(directory.name)
    state = normalized_state_text(
        manifest_doc.get("state"), manifest_doc.get("status"), manifest_doc.get("verdict"),
        meta_doc.get("state"), meta_doc.get("status"))
    result_status = normalized_state_text(result_doc.get("status"), result_doc.get("state"), result_doc.get("verdict"))
    if not state and result_status:
        state = result_status

    try:
        stat = directory.stat()
        mtime = datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat()
    except OSError:
        mtime = None
    stamp = entry_time_evidence(primary_doc) or entry_time_evidence(meta_doc)
    age = seconds_since(stamp or mtime, now)
    relation = boot_relation(stamp, boot)
    pid_value = coerce_pid(manifest_doc.get("pid") or meta_doc.get("pid"))
    pid_ref = pid_reference(kind, str(primary_doc.get("worker") or primary_doc.get("id") or run_id or "native-run"),
                            {**primary_doc, "pid": pid_value}, cache) if pid_value else None
    terminal = bool(
        state_is_success(state) or state_is_failure(state) or
        (result_status and (state_is_success(result_status) or state_is_failure(result_status))) or
        str(manifest_doc.get("endedAt") or "").strip()
    )
    active_declared = state_is_active(state) and not terminal
    unknown_declared = state_is_unknown(state) or state_is_unknown(result_status)
    fresh = age is not None and 0 <= age <= NATIVE_ACTIVE_FRESH_SEC
    pid_blocking = bool(pid_ref and pid_ref.get("blocking"))
    pid_dead = bool(pid_ref and pid_ref.get("dead"))
    preboot = relation == "PRE_BOOT"
    interrupted_by_reboot = active_declared and preboot and not unknown_declared and not pid_blocking
    live = bool((pid_ref and pid_ref.get("live")) or (
        active_declared and not unknown_declared and relation == "POST_BOOT" and not pid_dead))
    ambiguous = bool(
        not terminal and not interrupted_by_reboot
        and (unknown_declared or ((pid_blocking or active_declared) and not live)))
    state_evidence = bool(manifest_info is not None or result_doc)

    evidence_paths = []
    for name, info in ((manifest_name, manifest_info), ("result.json", result_info), ("meta.json", meta_info)):
        if name and isinstance(info, dict) and info.get("exists"):
            evidence_paths.append(display_path(Path(str(info.get("path"))), root))
    if not evidence_paths:
        evidence_paths.append(display_path(directory, root))
    work_identity = clean_text(manifest_doc.get("workIdentity") or "", limit=160) or None
    return {
        "type": "runEvidence",
        "kind": kind,
        "runId": run_id,
        "path": evidence_paths[0],
        "evidencePaths": evidence_paths[:4],
        "sha256": (manifest_info or result_info or meta_info or {}).get("sha256"),
        "error": (manifest_info or {}).get("error") or result_info.get("error") or meta_info.get("error"),
        "state": state or None,
        "resultStatus": result_status or None,
        "pid": pid_value or None,
        "pidObservation": pid_ref,
        "pidBlocking": pid_blocking,
        "pidDead": pid_dead,
        "terminal": terminal,
        "activeDeclared": active_declared,
        "unknownDeclared": unknown_declared,
        "interruptedByReboot": interrupted_by_reboot,
        "stateEvidence": state_evidence,
        "preBootEvidence": preboot,
        "bootRelation": relation,
        "fresh": fresh,
        "ageSeconds": round(age, 3) if age is not None else None,
        "live": live,
        "ambiguous": ambiguous,
        "startedAt": clean_text(manifest_doc.get("startedAt") or meta_doc.get("startedAt") or "", limit=80) or None,
        "updatedAt": clean_text(manifest_doc.get("updatedAt") or "", limit=80) or None,
        "endedAt": clean_text(manifest_doc.get("endedAt") or "", limit=80) or None,
        "mtimeUtc": mtime,
        "runDir": clean_text(clean_path_text(manifest_doc.get("runDir") or meta_doc.get("runDir") or ""), limit=260) or None,
        "workIdentity": work_identity,
        "access": clean_text(manifest_doc.get("access") or "", limit=40) or None,
    }


def scan_native_run_dirs(root: Path, cache: dict[tuple[Any, ...], dict[str, Any]],
                         now: datetime, boot: datetime | None) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """Scan bounded native devin-sub/dispatch run directories as evidence only."""
    root_path = Path(root).resolve()
    tools_root = Path(os.environ.get("AWX_TOOLS_ROOT", str(Path.home() / "grokbot-tools")))
    repo_devin_sub = root_path / "data" / "agent-handoff" / "devin-sub"
    external_devin_sub = Path(os.environ.get(DEVIN_SUB_RUNS_ENV, str(tools_root / "devin-sub" / "runs")))
    dispatch_runs = Path(os.environ.get(DISPATCH_RUNS_ENV, str(tools_root / "devin-dispatch" / "runs")))
    real_root = root_path == ROOT.resolve()
    scan_specs: list[tuple[str, Path, int, bool]] = [
        ("repo-devin-sub", repo_devin_sub, MAX_NATIVE_RUN_DIRS, True),
        ("native-devin-sub-run", external_devin_sub, MAX_NATIVE_RUN_DIRS, real_root or DEVIN_SUB_RUNS_ENV in os.environ),
        ("dispatch-run-dir", dispatch_runs, MAX_DISPATCH_RUN_DIRS, real_root or DISPATCH_RUNS_ENV in os.environ),
    ]
    evidence: dict[str, list[dict[str, Any]]] = {}
    roots_info = []
    errors = []
    total = 0
    for kind, directory, cap, enabled in scan_specs:
        if not enabled:
            roots_info.append({"kind": kind, "path": str(directory).replace("\\", "/"),
                               "enabled": False, "scanned": 0})
            continue
        rows, info = _recent_subdirs(directory, cap)
        info["kind"] = kind
        info["enabled"] = True
        roots_info.append(info)
        if info.get("error"):
            errors.append(info["error"])
        for row_dir in rows:
            try:
                row = native_evidence_row(root_path, row_dir, kind, cache, now, boot)
            except Exception as exc:
                errors.append(clean_text(f"{exc.__class__.__name__}:native-evidence-failed", limit=120))
                continue
            if row is None:
                continue
            run_id = row.get("runId") or row_dir.name
            bucket = evidence.setdefault(str(run_id), [])
            if len(bucket) < MAX_RUN_EVIDENCE_ROWS:
                bucket.append(row)
            total += 1
    return evidence, {
        "roots": roots_info,
        "runCount": len(evidence),
        "evidenceRows": total,
        "errors": errors[:MAX_REASONS],
        "truncated": any(bool(row.get("truncated")) for row in roots_info),
    }


def canonical_job_state(stage: str, state_text: str, checkpoint_state: str,
                        boundary: str | None, finished: bool, relation: str,
                        active_evidence: bool) -> str:
    state_upper = normalized_state_text(state_text)
    stage_upper = normalized_state_text(stage)
    if checkpoint_state == "ACTIVE_DUPLICATE_GUARD":
        return CANONICAL_ACTIVE_LIVE if active_evidence else CANONICAL_DELIVERY_UNKNOWN
    if checkpoint_state == "BLOCKED_FOREIGN_CLAIM":
        return CANONICAL_ACTIVE_LIVE
    if boundary or checkpoint_state == "HOLD_NO_RETRY" or stage_upper in NO_AUTO_RESUME_STAGES:
        return CANONICAL_HOLD_NO_RETRY
    if finished:
        if stage_upper == "FAIL" or state_is_failure(state_upper):
            return CANONICAL_FAILED
        return CANONICAL_COMPLETED
    if (checkpoint_state == CANONICAL_DELIVERY_UNKNOWN or state_is_unknown(state_upper)
            or stage_upper in {"UNOBSERVED", "SUBMITTING", "HOLD_REVIEW_DELIVERY_UNKNOWN"}):
        return CANONICAL_DELIVERY_UNKNOWN
    if checkpoint_state in {"INVALID"} or state_upper in {"FAILED", "BLOCKED"} or stage_upper == "FAIL":
        return CANONICAL_FAILED
    return CANONICAL_INTERRUPTED if relation == "PRE_BOOT" else CANONICAL_PENDING


def canonical_simple_state(granular_state: str, *, terminal: bool = False,
                           failed: bool = False, relation: str = "UNKNOWN") -> str:
    if granular_state in {"ACTIVE_DUPLICATE_GUARD", "BLOCKED_FOREIGN_CLAIM"}:
        return CANONICAL_ACTIVE_LIVE
    if granular_state == "HOLD_NO_RETRY":
        return CANONICAL_HOLD_NO_RETRY
    if terminal:
        return CANONICAL_FAILED if failed else CANONICAL_COMPLETED
    if granular_state in {"INVALID", "FAILED"} or failed:
        return CANONICAL_FAILED
    if granular_state == CANONICAL_DELIVERY_UNKNOWN:
        return CANONICAL_DELIVERY_UNKNOWN
    return CANONICAL_INTERRUPTED if relation == "PRE_BOOT" else CANONICAL_PENDING


def canonical_counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    counts = {state: 0 for state in sorted(CANONICAL_STATES)}
    for row in rows:
        state = str(row.get("canonicalState") or "")
        if state in counts:
            counts[state] += 1
    return counts


def aggregate_fleet_canonical(jobs: list[dict[str, Any]], granular_state: str,
                              final_incomplete: bool) -> str:
    states = [str(job.get("canonicalState") or "") for job in jobs]
    if not jobs:
        return CANONICAL_FAILED
    if granular_state == "COMPLETE" and all(state == CANONICAL_COMPLETED for state in states):
        return CANONICAL_COMPLETED
    if CANONICAL_ACTIVE_LIVE in states:
        return CANONICAL_ACTIVE_LIVE
    if CANONICAL_DELIVERY_UNKNOWN in states:
        return CANONICAL_DELIVERY_UNKNOWN
    if CANONICAL_HOLD_NO_RETRY in states:
        return CANONICAL_HOLD_NO_RETRY
    if CANONICAL_INTERRUPTED in states:
        return CANONICAL_INTERRUPTED
    if granular_state == "FINALIZATION_INCOMPLETE" or CANONICAL_PENDING in states:
        return CANONICAL_PENDING
    if CANONICAL_FAILED in states or granular_state == "COMPLETE_WITH_FAILURES":
        return CANONICAL_FAILED
    return CANONICAL_COMPLETED if not final_incomplete else CANONICAL_PENDING


def terminal_evidence_run_ids(run_evidence: dict[str, list[dict[str, Any]]]) -> set[str]:
    terminal_ids: set[str] = set()
    for run_id, rows in (run_evidence or {}).items():
        terminal = any(
            row.get("terminal") is True and (evidence_has_success(row) or evidence_has_failure(row))
            for row in rows)
        contested = any(row.get("live") is True or row.get("ambiguous") is True for row in rows)
        if terminal and not contested:
            terminal_ids.add(str(run_id))
    return terminal_ids


def central_claim_rows(doc: dict[str, Any] | None, now: datetime,
                       cache: dict[tuple[Any, ...], dict[str, Any]],
                       boot: datetime | None,
                       terminal_run_ids: set[str] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    live_rows: list[dict[str, Any]] = []
    pid_rows: list[dict[str, Any]] = []
    if not isinstance(doc, dict):
        return rows, live_rows, pid_rows
    for index, claim in enumerate(doc.get("claims") or []):
        if not isinstance(claim, dict):
            continue
        paths = all_clean_paths(claim.get("paths"))
        probe = probe_entry(claim, cache)
        try:
            live = bool(central_coord._owner_live(claim, now, boot))
        except Exception:
            live = True
        claim_run_id = clean_text(claim.get("runId") or claim.get("run_id") or "", limit=120) or None
        if claim_run_id and terminal_run_ids and claim_run_id in terminal_run_ids and not pid_blocking_reason(probe):
            # Exact native terminal evidence settles the run side of the claim.
            # Keep a live/unknown PID fenced, but do not let an unexpired TTL
            # make a completed writer look like an active post-boot writer.
            live = False
        elif not live and not coerce_pid(claim.get("pid")):
            expires = parse_time_text(claim.get("expiresAt"))
            if expires is not None and expires > now:
                # A no-PID claim cannot be proved to belong to a process killed
                # by the reboot.  Until its TTL expires it remains a fenced
                # ownership observation; this is conservative and never strips
                # a writer's existing edit claim during recovery.
                live = True
        worker = clean_text(claim.get("worker") or f"claim-{index}", limit=120)
        row = {
            "id": clean_text(claim.get("id") or f"claim-{index}", limit=120),
            "worker": worker,
            "paths": clean_paths(claim.get("paths")),
            "pathCount": len(paths),
            "generation": claim.get("generation"),
            "pid": coerce_pid(claim.get("pid")) or None,
            "ownerState": str(probe.get("state") or "unknown"),
            "active": live,
            "acquiredAt": clean_text(claim.get("acquiredAt") or "", limit=80),
            "expiresAt": clean_text(claim.get("expiresAt") or "", limit=80),
            "runId": claim_run_id,
            "taskId": clean_text(claim.get("taskId") or "", limit=120) or None,
        }
        relation = boot_relation(entry_time_evidence(claim), boot)
        row["bootRelation"] = relation
        row["canonicalState"] = (CANONICAL_ACTIVE_LIVE if live else
                                 canonical_simple_state("RESUMABLE", relation=relation))
        row["ownershipProtection"] = "active-coordinator-claim" if live else "inactive-or-unproven-claim"
        rows.append(row)
        if live:
            live_rows.append({**row, "pathsAll": paths})
        ref = pid_reference("central-claim", worker, claim, cache)
        if ref:
            pid_rows.append(ref)
    auth = doc.get("portAuth")
    if isinstance(auth, dict):
        ref = pid_reference("central-port-auth", str(auth.get("worker") or "port-auth"), auth, cache)
        if ref:
            pid_rows.append(ref)
    return rows, live_rows, pid_rows


def overlap_any(paths: list[str], other_paths: list[str]) -> bool:
    return any(first and second and central_coord.overlap(first, second)
               for first in paths for second in other_paths)


def foreign_claim_conflicts(worker: str, paths: list[str], live_claims: list[dict[str, Any]],
                            *, self_task_id: str | None = None,
                            self_run_id: str | None = None) -> list[dict[str, Any]]:
    conflicts = []
    for claim in live_claims:
        same_task = self_task_id and claim.get("taskId") == self_task_id
        if same_task or claim_matches_job(claim, worker, self_run_id):
            continue
        claim_paths = list(claim.get("pathsAll") or [])
        if overlap_any(paths, claim_paths):
            conflicts.append({
                "claimId": claim.get("id"),
                "worker": claim.get("worker"),
                "ownerState": claim.get("ownerState"),
                "pathCount": claim.get("pathCount", len(claim_paths)),
            })
    return conflicts[:MAX_REASONS]


def no_retry_boundary(job: dict[str, Any]) -> str | None:
    signal = " ".join(str(job.get(key) or "") for key in ("reason", "blockerReason", "verdict", "state"))
    return fleet_progress.boundary_reason(signal)


def fleet_job_row(name: str, job: dict[str, Any], live_claims: list[dict[str, Any]],
                  cache: dict[tuple[Any, ...], dict[str, Any]], *, observe_file=None,
                  all_claims: list[dict[str, Any]] | None = None,
                  run_evidence: dict[str, list[dict[str, Any]]] | None = None,
                  boot: datetime | None = None) -> dict[str, Any]:
    stage = str(job.get("stage") or "UNKNOWN")
    state_text = str(job.get("state") or "")
    worker = clean_text(job.get("worker") or name, limit=140)
    run_id = clean_text(job.get("run_id") or "", limit=140) or None
    access = str(job.get("access") or "edit")
    paths = all_clean_paths(job.get("allowed_paths"))
    ref = pid_reference("fleet-job", worker, job, cache)
    pid_reason = pid_blocking_reason(probe_entry(job, cache)) if ref else None
    boundary = no_retry_boundary(job)
    manual_stage = stage in NO_AUTO_RESUME_STAGES or state_text in MANUAL_JOB_STATES
    conflicts = [] if access == "read-only" else foreign_claim_conflicts(
        worker, paths, live_claims, self_run_id=run_id)
    finished = stage in fleet_progress.FINISHED

    evidence_rows = list((run_evidence or {}).get(run_id or "", []))
    native_live = any(row.get("live") is True for row in evidence_rows)
    native_ambiguous = any(row.get("ambiguous") is True for row in evidence_rows)
    native_terminal = any(row.get("terminal") is True for row in evidence_rows)
    job_relation = boot_relation(entry_time_evidence(job), boot)
    relation = combined_boot_relation(evidence_rows, job_relation)
    delivery_unknown = state_is_unknown(normalized_state_text(state_text)) or stage in {
        "UNOBSERVED", "SUBMITTING", "HOLD_REVIEW_DELIVERY_UNKNOWN"}
    post_boot_active = (job_relation == "POST_BOOT" and not native_terminal and not delivery_unknown
                        and not manual_stage and not boundary and not (ref and ref.get("dead"))
                        and (state_is_active(normalized_state_text(state_text)) or stage == "ACTIVE"))
    native_paths = []
    for evidence in evidence_rows:
        for evidence_path in evidence.get("evidencePaths") or [evidence.get("path")]:
            if evidence_path and evidence_path not in native_paths:
                native_paths.append(evidence_path)

    matching_claims = [claim for claim in (all_claims or []) if claim_matches_job(claim, worker, run_id)]
    ownership = job_file_ownership(job, observe_file, matching_claims) if observe_file is not None else {
        "pathCount": len(paths), "files": [], "changedCount": 0, "unknownCount": 0,
        "uninspectedCount": 0, "existingSourceEdits": False, "ownershipUnproven": False,
        "protectionRequired": False, "protectionHash": None,
    }
    ownership_blocked = bool(access != "read-only" and ownership.get("protectionRequired"))

    reasons: list[str] = []
    if finished:
        status = "TERMINAL"
        reasons.append("terminal-stage")
    elif pid_reason or native_live or post_boot_active:
        status = "ACTIVE_DUPLICATE_GUARD"
        if pid_reason:
            reasons.append(pid_reason)
        if native_live:
            reasons.append("native-run-active-live")
        if post_boot_active:
            reasons.append("post-boot-active-checkpoint")
    elif boundary:
        status = "HOLD_NO_RETRY"
        reasons.append("no-retry-boundary:" + str(boundary))
    elif delivery_unknown or (native_ambiguous and not native_terminal):
        status = CANONICAL_DELIVERY_UNKNOWN
        reasons.append("native-run-delivery-unconfirmed")
    elif manual_stage:
        status = "HOLD_MANUAL_REVIEW"
        reasons.append("manual-checkpoint-state")
    elif conflicts:
        status = "BLOCKED_FOREIGN_CLAIM"
        reasons.append("foreign-active-claim-overlap")
    elif ownership_blocked:
        status = "HOLD_EXISTING_EDITS"
        if ownership.get("existingSourceEdits"):
            reasons.append("existing-source-edits-protected")
        if ownership.get("ownershipUnproven"):
            reasons.append("file-ownership-unproven")
    elif run_id and not native_terminal and (not evidence_rows or relation != "PRE_BOOT"):
        status = CANONICAL_DELIVERY_UNKNOWN
        reasons.append("run-completion-or-preboot-evidence-needed")
    else:
        status = "RESUMABLE"
        reasons.append("unfinished-stage:" + stage[:48])

    canonical = canonical_job_state(stage, state_text, status, boundary, finished, relation,
                                    native_live or post_boot_active or pid_reason == "active-pid-live")
    return {
        "name": clean_text(name, limit=120),
        "worker": worker,
        "runId": run_id,
        "access": access,
        "stage": stage,
        "state": state_text or None,
        "started": bool(job.get("started")),
        "released": bool(job.get("released")),
        "pathCount": len(paths),
        "paths": clean_paths(job.get("allowed_paths")),
        "terminal": finished,
        "unfinished": not finished,
        "checkpointState": status,
        "canonicalState": canonical,
        "bootRelation": relation,
        "bootClassification": boot_classification(canonical, relation),
        "resumable": status == "RESUMABLE",
        "reasons": reasons[:MAX_REASONS],
        "pid": ref,
        "foreignClaimConflicts": conflicts,
        "fileOwnership": ownership,
        "nativeRun": {
            "evidenceCount": len(evidence_rows),
            "live": bool(native_live),
            "ambiguous": bool(native_ambiguous),
            "terminal": bool(native_terminal),
            "evidencePaths": native_paths[:MAX_PATHS_IN_OUTPUT],
        },
        "workIdentity": clean_text(job.get("workIdentity") or "", limit=160) or None,
        "devinRunDir": clean_text(clean_path_text(job.get("devin_run_dir") or ""), limit=260) or None,
        "resultDir": clean_text(clean_path_text(job.get("resultDir") or ""), limit=260) or None,
        "reason": clean_text(job.get("reason") or "", limit=180) or None,
        "blockerReason": clean_text(job.get("blockerReason") or "", limit=180) or None,
    }


def fleet_file_row(path: Path, root: Path, live_claims: list[dict[str, Any]],
                   cache: dict[tuple[Any, ...], dict[str, Any]], *, observe_file=None,
                   all_claims: list[dict[str, Any]] | None = None,
                   run_evidence: dict[str, list[dict[str, Any]]] | None = None,
                   boot: datetime | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    fleet_id = path.name[:-len(".fleet-progress.json")]
    info = read_json_object(path)
    row: dict[str, Any] = {
        "type": "fleet",
        "id": clean_text(fleet_id, limit=160),
        "file": display_path(path, root),
        "fileSha256": info.get("sha256"),
        "schema": None,
        "state": "INVALID",
        "canonicalState": CANONICAL_FAILED,
        "resumable": False,
        "unfinished": True,
        "reasons": [],
        "counts": {"jobs": 0, "terminalJobs": 0, "unfinishedJobs": 0, "resumableJobs": 0},
        "jobs": [],
        "finalization": {"status": None, "ok": False},
        "activePids": [],
    }
    pid_rows: list[dict[str, Any]] = []
    if info.get("error"):
        row["reasons"] = ["input-unreadable:" + str(info["error"])]
        return row, pid_rows
    doc = info.get("doc")
    if not isinstance(doc, dict) or doc.get("schema") != fleet_progress.SCHEMA:
        row["reasons"] = ["fleet-schema-mismatch"]
        return row, pid_rows
    jobs_doc = doc.get("jobs")
    if not isinstance(jobs_doc, dict):
        row["schema"] = doc.get("schema")
        row["reasons"] = ["fleet-jobs-missing"]
        return row, pid_rows

    jobs = []
    for name in sorted(jobs_doc):
        job = jobs_doc[name]
        if not isinstance(job, dict):
            jobs.append({
                "name": clean_text(name, limit=120), "stage": "INVALID", "terminal": False,
                "unfinished": True, "checkpointState": "INVALID", "canonicalState": CANONICAL_FAILED,
                "resumable": False,
                "reasons": ["job-not-object"], "paths": [], "pathCount": 0,
                "foreignClaimConflicts": [], "pid": None,
            })
            continue
        job_row = fleet_job_row(
            name, job, live_claims, cache, observe_file=observe_file,
            all_claims=all_claims, run_evidence=run_evidence, boot=boot)
        jobs.append(job_row)
        if job_row.get("pid"):
            pid_rows.append(job_row["pid"])

    terminal = sum(1 for job in jobs if job.get("terminal"))
    unfinished_rows = [job for job in jobs if job.get("unfinished")]
    resumable_rows = [job for job in unfinished_rows if job.get("resumable")]
    final = doc.get("finalization") if isinstance(doc.get("finalization"), dict) else {}
    final_status = str(final.get("status") or "") or None
    final_ok = final.get("ok") is True or final_status == FINALIZED
    final_incomplete = not final_ok

    blocking_states = {job.get("checkpointState") for job in unfinished_rows}
    if not jobs:
        state = "INVALID"
        reasons = ["fleet-jobs-empty"]
        resumable = False
    elif unfinished_rows:
        if "ACTIVE_DUPLICATE_GUARD" in blocking_states:
            state = "ACTIVE_DUPLICATE_GUARD"
        elif "HOLD_NO_RETRY" in blocking_states:
            state = "HOLD_NO_RETRY"
        elif CANONICAL_DELIVERY_UNKNOWN in blocking_states:
            state = CANONICAL_DELIVERY_UNKNOWN
        elif "BLOCKED_FOREIGN_CLAIM" in blocking_states:
            state = "BLOCKED_FOREIGN_CLAIM"
        elif "HOLD_EXISTING_EDITS" in blocking_states:
            state = "HOLD_EXISTING_EDITS"
        elif "HOLD_MANUAL_REVIEW" in blocking_states or "INVALID" in blocking_states:
            state = "HOLD_MANUAL_REVIEW"
        else:
            state = "RESUMABLE"
        reasons = sorted({reason for job in unfinished_rows for reason in job.get("reasons", [])})[:MAX_REASONS]
        resumable = state == "RESUMABLE" and bool(resumable_rows) and len(resumable_rows) == len(unfinished_rows)
    elif final_incomplete:
        failed = any(job.get("stage") == "FAIL" for job in jobs)
        state = "FINALIZATION_INCOMPLETE" if not failed else "COMPLETE_WITH_FAILURES"
        reasons = ["finalization-incomplete"] if not failed else ["terminal-failure-manual-review", "finalization-incomplete"]
        resumable = not failed
    else:
        state = "COMPLETE"
        reasons = ["all-jobs-terminal-finalized"]
        resumable = False

    canonical_fleet = aggregate_fleet_canonical(jobs, state, final_incomplete)
    relation = combined_boot_relation([job for job in jobs if job.get("canonicalState") == canonical_fleet])
    active_pids = [job["pid"] for job in jobs if isinstance(job.get("pid"), dict) and job["pid"].get("blocking")]
    row.update(
        schema=doc.get("schema"),
        state=state,
        canonicalState=canonical_fleet,
        bootRelation=relation,
        bootClassification=boot_classification(canonical_fleet, relation),
        canonicalCounts=canonical_counts(jobs),
        resumable=resumable,
        unfinished=bool(unfinished_rows) or final_incomplete,
        reasons=reasons,
        counts={
            "jobs": len(jobs),
            "terminalJobs": terminal,
            "unfinishedJobs": len(unfinished_rows),
            "resumableJobs": len(resumable_rows),
        },
        jobs=jobs,
        finalization={
            "status": final_status,
            "ok": bool(final.get("ok") is True),
            "verifiedAtUtc": clean_text(final.get("verifiedAtUtc") or "", limit=80) or None,
        },
        activePids=active_pids,
        planSha256=doc.get("planSha256"),
        executionOwner=clean_text(doc.get("executionOwner") or "", limit=80) or None,
    )
    return row, pid_rows


def collect_fleets(root: Path, live_claims: list[dict[str, Any]],
                   cache: dict[tuple[Any, ...], dict[str, Any]], *, observe_file=None,
                   all_claims: list[dict[str, Any]] | None = None,
                   run_evidence: dict[str, list[dict[str, Any]]] | None = None,
                   boot: datetime | None = None) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    directory = root / FLEET_DIR_REL
    info: dict[str, Any] = {
        "path": display_path(directory, root),
        "exists": directory.is_dir(),
        "filesScanned": 0,
        "filesPresent": 0,
        "fileCap": MAX_FLEET_FILES,
        "truncated": False,
        "errors": [],
    }
    rows: list[dict[str, Any]] = []
    pid_rows: list[dict[str, Any]] = []
    if not directory.is_dir():
        return rows, info, pid_rows
    try:
        paths = sorted(directory.glob("*.fleet-progress.json"))
    except OSError as exc:
        info["errors"].append(clean_text(f"{exc.__class__.__name__}:scan-failed", limit=120))
        return rows, info, pid_rows
    info["filesPresent"] = len(paths)
    info["truncated"] = len(paths) > MAX_FLEET_FILES
    for path in paths[:MAX_FLEET_FILES]:
        row, refs = fleet_file_row(
            path, root, live_claims, cache, observe_file=observe_file,
            all_claims=all_claims, run_evidence=run_evidence, boot=boot)
        rows.append(row)
        pid_rows.extend(refs)
    info["filesScanned"] = len(rows)
    return rows, info, pid_rows


def collect_verify_queue(doc: dict[str, Any] | None, live_claims: list[dict[str, Any]],
                         cache: dict[tuple[Any, ...], dict[str, Any]],
                         boot: datetime | None) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    pid_rows: list[dict[str, Any]] = []
    tickets = doc.get("verifyQueue") if isinstance(doc, dict) else []
    if not isinstance(tickets, list):
        tickets = []
    pending = [ticket for ticket in tickets if isinstance(ticket, dict) and ticket.get("state") == "pending"]
    for ticket in pending:
        worker = clean_text(ticket.get("worker") or "-", limit=140)
        paths = all_clean_paths(ticket.get("paths"))
        ref = pid_reference("verify-queue", worker, ticket, cache)
        if ref:
            pid_rows.append(ref)
        pid_reason = pid_blocking_reason(probe_entry(ticket, cache)) if ref else None
        conflicts = foreign_claim_conflicts(worker, paths, live_claims)
        reasons = ["pending-verify-ticket"]
        if pid_reason:
            state = "ACTIVE_DUPLICATE_GUARD"
            reasons.append(pid_reason)
        elif conflicts:
            state = "BLOCKED_FOREIGN_CLAIM"
            reasons.append("foreign-active-claim-overlap")
        else:
            state = "RESUMABLE"
        postimages = ticket.get("postimages")
        relation = boot_relation(entry_time_evidence(ticket), boot)
        rows.append({
            "type": "verifyQueue",
            "id": clean_text(ticket.get("id") or "-", limit=140),
            "worker": worker,
            "state": state,
            "canonicalState": canonical_simple_state(state, relation=relation),
            "bootRelation": relation,
            "resumable": state == "RESUMABLE",
            "unfinished": True,
            "reasons": reasons[:MAX_REASONS],
            "note": clean_text(ticket.get("note") or "", limit=220),
            "paths": clean_paths(ticket.get("paths")),
            "pathCount": len(paths),
            "enqueuedAt": clean_text(ticket.get("enqueuedAt") or "", limit=80),
            "pid": ref,
            "postimageCount": len(postimages) if isinstance(postimages, dict) else 0,
            "foreignClaimConflicts": conflicts,
        })
    summary = {
        "total": len(tickets),
        "pending": len(pending),
        "nonPending": len(tickets) - len(pending),
    }
    return rows, summary, pid_rows


def collect_active_journals(root: Path, live_claims: list[dict[str, Any]],
                            boot: datetime | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    base = root / JOURNAL_BASE_REL
    info: dict[str, Any] = {
        "path": JOURNAL_BASE_REL,
        "exists": base.is_dir(),
        "activeCount": 0,
        "rowsReturned": 0,
        "rowCap": work_journal.MAX_JOURNALS,
        "discovery": {},
        "errors": [],
    }
    rows: list[dict[str, Any]] = []
    if not base.is_dir():
        return rows, info
    discovery: dict[str, Any] = {}
    try:
        journals = list(recent_journals(root, work_journal.MAX_JOURNALS, active_only=True, diagnostics=discovery))
        info["discovery"] = discovery
    except Exception as exc:
        info["errors"].append(clean_text(f"{exc.__class__.__name__}:list-failed", limit=120))
        return rows, info
    info["activeCount"] = len(journals)
    for journal in journals:
        if not isinstance(journal, dict):
            continue
        task_id = str(journal.get("taskId") or "")
        scope = all_clean_paths(journal.get("plannedScope"))
        agent = clean_text(journal.get("agent") or "-", limit=120)
        conflicts = foreign_claim_conflicts(agent, scope, live_claims, self_task_id=task_id)
        reasons = ["journal-in-progress", "owner-pid-not-recorded"]
        if conflicts:
            state = "BLOCKED_FOREIGN_CLAIM"
            reasons.append("foreign-active-claim-overlap")
        else:
            state = "RESUMABLE"
        relation = boot_relation(entry_time_evidence(journal), boot)
        rows.append({
            "type": "workJournal",
            "id": clean_text(task_id or "-", limit=140),
            "agent": agent,
            "status": clean_text(journal.get("status") or "in_progress", limit=40),
            "result": clean_text(journal.get("result") or "", limit=60) or None,
            "state": state,
            "canonicalState": canonical_simple_state(state, relation=relation),
            "bootRelation": relation,
            "resumable": state == "RESUMABLE",
            "unfinished": True,
            "reasons": reasons[:MAX_REASONS],
            "purpose": clean_text(journal.get("purpose") or "", limit=180),
            "pathCount": len(scope),
            "paths": clean_paths(journal.get("plannedScope")),
            "eventCount": len(journal.get("events") or []),
            "startedAtUtc": clean_text(journal.get("startedAtUtc") or "", limit=80),
            "updatedAtUtc": clean_text(journal.get("updatedAtUtc") or "", limit=80),
            "foreignClaimConflicts": conflicts,
            "loadError": None,
        })
    info["rowsReturned"] = len(rows)
    return rows, info


def tick_runtime_summary(path: Path, cache: dict[tuple[Any, ...], dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    info = read_json_object(path, max_bytes=256 * 1024)
    doc = info.get("doc") if isinstance(info.get("doc"), dict) else {}
    ref = pid_reference("devin-sub-tick", "devin-sub", doc, cache) if doc else None
    row = {
        "path": str(path).replace("\\", "/"),
        "exists": bool(info.get("exists")),
        "sha256": info.get("sha256"),
        "error": info.get("error"),
        "pid": coerce_pid(doc.get("pid")) or None,
        "startedAt": clean_text(doc.get("startedAt") or "", limit=80) or None,
        "indexVersion": doc.get("indexVersion"),
        "loadedSourceSha256": doc.get("loadedSourceSha256"),
        "loadedFallbackSha256": doc.get("loadedFallbackSha256"),
        "pidObservation": ref,
        "duplicateGuard": bool(ref and ref.get("blocking")),
    }
    return row, [ref] if ref else []


def evidence_has_success(row: dict[str, Any]) -> bool:
    return state_is_success(normalized_state_text(row.get("state"))) or state_is_success(normalized_state_text(row.get("resultStatus")))


def evidence_has_failure(row: dict[str, Any]) -> bool:
    return state_is_failure(normalized_state_text(row.get("state"))) or state_is_failure(normalized_state_text(row.get("resultStatus")))


def job_has_success(row: dict[str, Any]) -> bool:
    stage = normalized_state_text(row.get("stage"))
    state = normalized_state_text(row.get("state"))
    return bool(row.get("terminal") and (stage in {"PASS", "SKIPPED"} or state_is_success(state)))


def job_has_failure(row: dict[str, Any]) -> bool:
    stage = normalized_state_text(row.get("stage"))
    state = normalized_state_text(row.get("state"))
    return bool(stage == "FAIL" or state_is_failure(state))


def append_unique(rows: list[str], values: list[Any], limit: int = MAX_PATHS_IN_OUTPUT) -> list[str]:
    for value in values:
        text = clean_text(clean_path_text(value), limit=260) if value else ""
        if text and text not in rows and len(rows) < limit:
            rows.append(text)
    return rows


def protection_action(canonical_state: str, resume_allowed: bool) -> str:
    if resume_allowed:
        return "resume-existing-run-or-checkpoint"
    if canonical_state == CANONICAL_ACTIVE_LIVE:
        return "protect-active-run-no-duplicate"
    if canonical_state == CANONICAL_DELIVERY_UNKNOWN:
        return "reconcile-exact-run-before-any-retry"
    if canonical_state == CANONICAL_HOLD_NO_RETRY:
        return "hold-no-retry-auth-quota-or-manual-boundary"
    if canonical_state == CANONICAL_FAILED:
        return "inspect-failure-no-automatic-retry"
    if canonical_state == CANONICAL_COMPLETED:
        return "none-completed"
    return "reconcile-file-ownership-before-resume"


def next_action(canonical_state: str) -> str:
    if canonical_state == CANONICAL_DELIVERY_UNKNOWN:
        return "reconcile-status"
    if canonical_state in {CANONICAL_ACTIVE_LIVE, CANONICAL_HOLD_NO_RETRY}:
        return "hold"
    return "inspect"


def build_run_inventory(root: Path, fleet_rows: list[dict[str, Any]],
                        run_evidence: dict[str, list[dict[str, Any]]],
                        central_claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Reconcile exact run IDs across fleet rows and native run directories."""
    links: dict[str, list[dict[str, Any]]] = {}
    for fleet in fleet_rows:
        for job in fleet.get("jobs") or []:
            if not isinstance(job, dict):
                continue
            run_id = str(job.get("runId") or "").strip()
            if not run_id:
                continue
            links.setdefault(run_id, []).append({
                "fleetId": fleet.get("id"),
                "fleetFile": fleet.get("file"),
                "jobName": job.get("name"),
                "job": job,
            })

    run_ids = sorted(set(links) | set(run_evidence))
    rows: list[dict[str, Any]] = []
    for run_id in run_ids:
        linked = links.get(run_id, [])
        jobs = [entry["job"] for entry in linked]
        evidence_rows = list(run_evidence.get(run_id) or [])
        relation = combined_boot_relation(evidence_rows + jobs)
        workers = sorted({str(job.get("worker") or "") for job in jobs if job.get("worker")})
        active_claims = [claim for claim in central_claims if claim.get("active") is True and (
            claim.get("runId") == run_id or (not claim.get("runId") and claim.get("worker") in workers))]
        verified_claim_owner = any(claim.get("runId") == run_id and claim.get("ownerState") == "alive"
                                   for claim in active_claims)
        active_evidence = any(row.get("live") is True for row in evidence_rows)
        active_jobs = any(row.get("checkpointState") == "ACTIVE_DUPLICATE_GUARD"
                          and row.get("canonicalState") == CANONICAL_ACTIVE_LIVE for row in jobs)
        unknown_evidence = any(row.get("ambiguous") is True for row in evidence_rows)
        interrupted_evidence = any(row.get("interruptedByReboot") is True for row in evidence_rows)
        state_evidence = any(row.get("stateEvidence") is True for row in evidence_rows)
        started_jobs = any(row.get("started") is True for row in jobs)
        missing_state_evidence = bool((evidence_rows and not state_evidence) or (started_jobs and not evidence_rows))
        unknown_jobs = any(
            row.get("canonicalState") == CANONICAL_DELIVERY_UNKNOWN
            or state_is_unknown(normalized_state_text(row.get("state")))
            or normalized_state_text(row.get("stage")) in {"UNOBSERVED", "SUBMITTING", "HOLD_REVIEW_DELIVERY_UNKNOWN"}
            for row in jobs)
        hold_no_retry = any(row.get("canonicalState") == CANONICAL_HOLD_NO_RETRY for row in jobs)
        success = any(job_has_success(row) for row in jobs) or any(evidence_has_success(row) for row in evidence_rows)
        failure = any(job_has_failure(row) for row in jobs) or any(evidence_has_failure(row) for row in evidence_rows)
        terminal_evidence = success or failure or any(row.get("terminal") is True for row in evidence_rows)
        active = active_evidence or active_jobs or verified_claim_owner
        conflicting_terminal = (success and failure) or (active and terminal_evidence)

        reasons: list[str] = []
        if conflicting_terminal:
            canonical = CANONICAL_DELIVERY_UNKNOWN
            reasons.append("conflicting-active-and-terminal-evidence")
        elif active:
            canonical = CANONICAL_ACTIVE_LIVE
            reasons.append("live-or-unverified-active-owner-evidence")
        elif hold_no_retry:
            canonical = CANONICAL_HOLD_NO_RETRY
            reasons.append("no-retry-boundary")
        elif unknown_evidence or unknown_jobs:
            canonical = CANONICAL_DELIVERY_UNKNOWN
            reasons.append("delivery-unconfirmed-no-duplicate")
        elif success:
            canonical = CANONICAL_COMPLETED
            reasons.append("terminal-success-evidence")
        elif failure:
            canonical = CANONICAL_FAILED
            reasons.append("terminal-failure-evidence")
        elif missing_state_evidence:
            canonical = CANONICAL_DELIVERY_UNKNOWN
            reasons.append("native-state-evidence-missing")
        elif interrupted_evidence and relation == "PRE_BOOT":
            canonical = CANONICAL_INTERRUPTED
            reasons.append("preboot-active-run-no-live-owner")
        else:
            canonical = CANONICAL_DELIVERY_UNKNOWN
            reasons.append("unfinished-run-delivery-unconfirmed")

        foreign_conflicts = [conflict for job in jobs for conflict in (job.get("foreignClaimConflicts") or [])]
        ownership_required = any((job.get("fileOwnership") or {}).get("protectionRequired") for job in jobs)
        existing_edits = any((job.get("fileOwnership") or {}).get("existingSourceEdits") for job in jobs)
        ownership_unknown = any((job.get("fileOwnership") or {}).get("ownershipUnproven") for job in jobs)
        protections: list[str] = []
        if active:
            protections.append("active-pid-or-native-run")
        if active_claims:
            protections.append("active-coordinator-edit-claim")
        if foreign_conflicts:
            protections.append("foreign-active-claim-overlap")
        if canonical == CANONICAL_DELIVERY_UNKNOWN:
            protections.append("delivery-unknown-no-duplicate")
        if canonical == CANONICAL_HOLD_NO_RETRY:
            protections.append("no-retry-boundary")
        if existing_edits:
            protections.append("existing-source-edits")
        if ownership_unknown:
            protections.append("file-ownership-unproven")

        evidence_paths: list[str] = []
        for evidence in evidence_rows:
            append_unique(evidence_paths, list(evidence.get("evidencePaths") or []) + [evidence.get("path")])
        for entry in linked:
            job = entry["job"]
            append_unique(evidence_paths, [entry.get("fleetFile"), job.get("devinRunDir"), job.get("resultDir")])
            append_unique(evidence_paths, list((job.get("nativeRun") or {}).get("evidencePaths") or []))

        allowed_paths = sorted({path for job in jobs for path in (job.get("paths") or [])})
        ownership_hashes = sorted({str((job.get("fileOwnership") or {}).get("protectionHash"))
                                   for job in jobs if (job.get("fileOwnership") or {}).get("protectionHash")})
        work_identities = sorted({str(job.get("workIdentity")) for job in jobs if job.get("workIdentity")} |
                                 {str(row.get("workIdentity")) for row in evidence_rows if row.get("workIdentity")})
        duplicate_material = {
            "runId": run_id,
            "fleetJobs": sorted("{}:{}".format(entry.get("fleetId"), entry.get("jobName")) for entry in linked),
            "workers": workers,
            "allowedPaths": allowed_paths,
            "workIdentities": work_identities,
            "ownershipHashes": ownership_hashes,
            "evidence": sorted([
                [row.get("path"), row.get("sha256"), row.get("state"), bool(row.get("terminal"))]
                for row in evidence_rows
            ], key=str),
            "activeClaims": sorted([
                [claim.get("id"), claim.get("generation"), claim.get("worker"), list(claim.get("paths") or [])]
                for claim in active_claims
            ], key=str),
        }
        duplicate_hash = stable_json_sha256(duplicate_material)
        ownership_protected = bool(ownership_required or foreign_conflicts or active_claims)
        resume_allowed = bool(canonical == CANONICAL_INTERRUPTED and not ownership_protected)
        if canonical == CANONICAL_INTERRUPTED and ownership_protected:
            reasons.append("ownership-protection-blocks-automatic-resume")
        rows.append({
            "type": "run",
            "id": run_id,
            "runId": run_id,
            "exactRunId": run_id,
            "state": normalized_state_text((evidence_rows[0] or {}).get("state") if evidence_rows else None,
                                           (jobs[0] or {}).get("state") if jobs else None) or None,
            "canonicalState": canonical,
            "bootRelation": relation,
            "bootClassification": boot_classification(canonical, relation),
            "nextAction": next_action(canonical),
            "resumable": resume_allowed,
            "unfinished": canonical not in {CANONICAL_COMPLETED, CANONICAL_FAILED},
            "reasons": reasons[:MAX_REASONS],
            "fleetJobs": [{
                "fleetId": entry.get("fleetId"),
                "jobName": entry.get("jobName"),
                "worker": entry["job"].get("worker"),
                "stage": entry["job"].get("stage"),
                "state": entry["job"].get("state"),
                "canonicalState": entry["job"].get("canonicalState"),
                "checkpointState": entry["job"].get("checkpointState"),
            } for entry in linked[:MAX_REASONS]],
            "evidence": evidence_rows[:MAX_RUN_EVIDENCE_ROWS],
            "evidencePaths": evidence_paths,
            "activeClaims": [{
                "id": claim.get("id"), "worker": claim.get("worker"),
                "generation": claim.get("generation"), "pathCount": claim.get("pathCount"),
                "ownerState": claim.get("ownerState"),
            } for claim in active_claims[:MAX_REASONS]],
            "ownershipProtection": {
                "protected": bool(ownership_protected),
                "existingSourceEdits": bool(existing_edits),
                "ownershipUnproven": bool(ownership_unknown),
                "foreignConflictCount": len(foreign_conflicts),
                "activeClaimCount": len(active_claims),
            },
            "protections": protections[:MAX_REASONS],
            "duplicatePreventionHash": duplicate_hash,
            "resumeAction": protection_action(canonical, resume_allowed),
        })
    return rows


def plan_item_from_run(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "run",
        "id": row.get("id"),
        "runId": row.get("runId"),
        "exactRunId": row.get("exactRunId"),
        "canonicalState": row.get("canonicalState"),
        "bootClassification": row.get("bootClassification"),
        "nextAction": row.get("nextAction"),
        "action": row.get("resumeAction"),
        "resumeAllowed": bool(row.get("resumable")),
        "evidencePaths": list(row.get("evidencePaths") or [])[:MAX_PATHS_IN_OUTPUT],
        "duplicatePreventionHash": row.get("duplicatePreventionHash"),
        "protections": list(row.get("protections") or []),
        "ownershipProtection": row.get("ownershipProtection"),
        "requiredBeforeResume": [] if row.get("resumable") else list(row.get("protections") or [])[:MAX_REASONS],
    }


def build_unbound_fleet_job_items(fleet_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for fleet in fleet_rows:
        for job in fleet.get("jobs") or []:
            if not isinstance(job, dict) or job.get("runId"):
                continue
            ownership = job.get("fileOwnership") or {}
            protections: list[str] = []
            if job.get("checkpointState") == "ACTIVE_DUPLICATE_GUARD":
                protections.append("active-pid-or-native-run")
            if job.get("foreignClaimConflicts"):
                protections.append("foreign-active-claim-overlap")
            if ownership.get("existingSourceEdits"):
                protections.append("existing-source-edits")
            if ownership.get("ownershipUnproven"):
                protections.append("file-ownership-unproven")
            if job.get("canonicalState") == CANONICAL_DELIVERY_UNKNOWN:
                protections.append("delivery-unknown-no-duplicate")
            if job.get("canonicalState") == CANONICAL_HOLD_NO_RETRY:
                protections.append("no-retry-boundary")
            canonical = str(job.get("canonicalState") or "")
            allowed = bool(job.get("resumable") and canonical in {CANONICAL_PENDING, CANONICAL_INTERRUPTED}
                           and not ownership.get("protectionRequired"))
            material = {
                "type": "fleetJob",
                "fleetId": fleet.get("id"),
                "jobName": job.get("name"),
                "worker": job.get("worker"),
                "allowedPaths": sorted(job.get("paths") or []),
                "workIdentity": job.get("workIdentity"),
                "ownershipHash": ownership.get("protectionHash"),
            }
            evidence_paths: list[str] = []
            append_unique(evidence_paths, [fleet.get("file"), job.get("devinRunDir"), job.get("resultDir")])
            append_unique(evidence_paths, list((job.get("nativeRun") or {}).get("evidencePaths") or []))
            items.append({
                "type": "fleetJob",
                "id": "{}:{}".format(fleet.get("id"), job.get("name")),
                "fleetId": fleet.get("id"),
                "jobName": job.get("name"),
                "runId": None,
                "exactRunId": None,
                "canonicalState": job.get("canonicalState"),
                "bootClassification": job.get("bootClassification") or canonical,
                "nextAction": next_action(canonical),
                "action": protection_action(canonical, allowed),
                "resumeAllowed": allowed,
                "evidencePaths": evidence_paths,
                "duplicatePreventionHash": stable_json_sha256(material),
                "protections": protections,
                "ownershipProtection": {
                    "protected": bool(ownership.get("protectionRequired") or job.get("foreignClaimConflicts")),
                    "existingSourceEdits": bool(ownership.get("existingSourceEdits")),
                    "ownershipUnproven": bool(ownership.get("ownershipUnproven")),
                    "foreignConflictCount": len(job.get("foreignClaimConflicts") or []),
                },
                "requiredBeforeResume": [] if allowed else protections,
            })
    return items


def build_simple_plan_item(row: dict[str, Any], item_type: str) -> dict[str, Any]:
    canonical = str(row.get("canonicalState") or CANONICAL_PENDING)
    protections: list[str] = []
    if row.get("state") == "ACTIVE_DUPLICATE_GUARD":
        protections.append("active-pid-or-native-run")
    if row.get("foreignClaimConflicts"):
        protections.append("foreign-active-claim-overlap")
    allowed = bool(row.get("resumable") and canonical in {CANONICAL_PENDING, CANONICAL_INTERRUPTED})
    material = {
        "type": item_type,
        "id": row.get("id"),
        "worker": row.get("worker") or row.get("agent"),
        "paths": sorted(row.get("paths") or []),
        "startedAtUtc": row.get("startedAtUtc") or row.get("enqueuedAt"),
    }
    evidence = ["data/agent-handoff/codex-autonomy/{}/journal.json".format(row.get("id"))] if item_type == "workJournal" else ["var/central-coord/state.json"]
    return {
        "type": item_type,
        "id": row.get("id"),
        "runId": None,
        "exactRunId": None,
        "canonicalState": canonical,
        "bootClassification": boot_classification(canonical, str(row.get("bootRelation") or "UNKNOWN")),
        "nextAction": next_action(canonical),
        "action": protection_action(canonical, allowed),
        "resumeAllowed": allowed,
        "evidencePaths": evidence,
        "duplicatePreventionHash": stable_json_sha256(material),
        "protections": protections,
        "ownershipProtection": {"protected": bool(row.get("foreignClaimConflicts"))},
        "requiredBeforeResume": [] if allowed else protections,
    }


def build_resume_plan(report: dict[str, Any]) -> dict[str, Any]:
    """Build a read-only resumption plan; it never launches or mutates anything."""
    items = [plan_item_from_run(row) for row in report.get("runs") or []]
    items.extend(build_unbound_fleet_job_items(report.get("fleets") or []))
    items.extend(build_simple_plan_item(row, "verifyQueue") for row in report.get("verifyQueue") or [])
    items.extend(build_simple_plan_item(row, "workJournal") for row in report.get("workJournals") or [])
    priority = {
        CANONICAL_ACTIVE_LIVE: 0,
        CANONICAL_DELIVERY_UNKNOWN: 1,
        CANONICAL_HOLD_NO_RETRY: 2,
        CANONICAL_INTERRUPTED: 3,
        CANONICAL_PENDING: 4,
        CANONICAL_FAILED: 5,
        CANONICAL_COMPLETED: 6,
    }
    # Date-prefixed run IDs sort newest-first before the stable protection
    # priority pass, so compact/truncated views keep current writers first.
    items.sort(key=lambda row: str(row.get("id") or ""), reverse=True)
    items.sort(key=lambda row: priority.get(str(row.get("canonicalState") or ""), 9))
    total_items = len(items)
    truncated = total_items > MAX_PLAN_ITEMS
    all_items = list(items)
    items = items[:MAX_PLAN_ITEMS]
    counts = {
        "items": total_items,
        "includedItems": len(items),
        "resumeAllowed": sum(1 for row in all_items if row.get("resumeAllowed")),
        "protected": sum(1 for row in all_items if not row.get("resumeAllowed")),
        "activeLive": sum(1 for row in all_items if row.get("canonicalState") == CANONICAL_ACTIVE_LIVE),
        "deliveryUnknown": sum(1 for row in all_items if row.get("canonicalState") == CANONICAL_DELIVERY_UNKNOWN),
        "preBootDeliveryUnknown": sum(1 for row in all_items if row.get("bootClassification") == PRE_BOOT_DELIVERY_UNKNOWN),
        "deliveryUnknownPostBoot": sum(1 for row in all_items if row.get("bootClassification") == DELIVERY_UNKNOWN_POST_BOOT),
        "pendingCheckpoints": sum(1 for row in all_items if row.get("canonicalState") == CANONICAL_PENDING),
        "holdNoRetry": sum(1 for row in all_items if row.get("canonicalState") == CANONICAL_HOLD_NO_RETRY),
        "completed": sum(1 for row in all_items if row.get("canonicalState") == CANONICAL_COMPLETED),
        "failed": sum(1 for row in all_items if row.get("canonicalState") == CANONICAL_FAILED),
        "interrupted": sum(1 for row in all_items if row.get("canonicalState") == CANONICAL_INTERRUPTED),
    }
    plan_hash = stable_json_sha256([
        [row.get("type"), row.get("id"), row.get("runId"), row.get("canonicalState"),
         row.get("action"), row.get("duplicatePreventionHash")] for row in all_items
    ])
    return {
        "schema": "awx.post-boot-resume-plan/v1",
        "generatedAtUtc": report.get("generatedAtUtc"),
        "readOnly": True,
        "spawnsPaidCalls": False,
        "duplicatesInFlightOrUnknownDelivery": False,
        "revokesActiveCoordinatorClaims": False,
        "counts": counts,
        "items": items,
        "truncated": truncated,
        "planSha256": plan_hash,
        "duplicatePrevention": {
            "algorithm": "sha256(exactRunId+workIdentity+allowedPaths+ownershipHashes+nativeEvidence+activeClaims)",
            "exactRunIdsOnly": True,
            "unknownDeliveryRetryAllowed": False,
        },
    }


def compact_plan_lines(plan: dict[str, Any], *, max_rows: int = 24) -> list[str]:
    counts = plan.get("counts") or {}
    lines = [
        "RESUME_PLAN items={items} resumeAllowed={resumeAllowed} protected={protected} "
        "activeLive={activeLive} deliveryUnknown={deliveryUnknown} holdNoRetry={holdNoRetry} sha256={sha} "
        "preBootDeliveryUnknown={preBoot} deliveryUnknownPostBoot={postBoot} interrupted={interrupted}".format(
            items=counts.get("items", 0), resumeAllowed=counts.get("resumeAllowed", 0),
            protected=counts.get("protected", 0), activeLive=counts.get("activeLive", 0),
            deliveryUnknown=counts.get("deliveryUnknown", 0), holdNoRetry=counts.get("holdNoRetry", 0),
            sha=str(plan.get("planSha256") or "")[:16],
            preBoot=counts.get("preBootDeliveryUnknown", 0),
            postBoot=counts.get("deliveryUnknownPostBoot", 0),
            interrupted=counts.get("interrupted", 0))
    ]
    for row in (plan.get("items") or [])[:max_rows]:
        lines.append("PLAN {} {} runId={} canonical={} action={} resumeAllowed={} hash={} "
                     "bootClassification={} nextAction={}".format(
            row.get("type") or "item",
            # A composite fleet:job label can look like a credential. Keep exact run IDs.
            ("job-" + stable_json_sha256(row.get("id"))[:16] if row.get("type") == "fleetJob"
             else clean_text(row.get("id") or "-", limit=100)),
            clean_text(row.get("exactRunId") or row.get("runId") or "-", limit=120),
            row.get("canonicalState") or "UNKNOWN",
            row.get("action") or "none",
            str(bool(row.get("resumeAllowed"))).lower(),
            str(row.get("duplicatePreventionHash") or "")[:16],
            row.get("bootClassification") or "UNKNOWN",
            row.get("nextAction") or "inspect",
        ))
    if len(plan.get("items") or []) > max_rows:
        lines.append("MORE_PLAN_ITEMS={}".format(len(plan.get("items") or []) - max_rows))
    return lines


def build_receipt(report: dict[str, Any]) -> dict[str, Any]:
    inputs = report.get("inputs") or {}
    fleet_input = inputs.get("fleetProgress") or {}
    central_input = inputs.get("centralState") or {}
    tick_input = inputs.get("devinSubTickRuntime") or {}
    plan = report.get("resumePlan") or {}
    return {
        "schema": "awx.post-boot-checkpoint-resume-receipt/v1",
        "generatedAtUtc": report.get("generatedAtUtc"),
        "root": report.get("root"),
        "summary": report.get("summary"),
        "canonicalCounts": (report.get("summary") or {}).get("canonicalCounts"),
        "canonicalByType": (report.get("summary") or {}).get("canonicalByType"),
        "inputEvidence": {
            "fleetProgress": {"path": fleet_input.get("path"), "filesScanned": fleet_input.get("filesScanned"),
                              "truncated": fleet_input.get("truncated")},
            "centralState": {"path": central_input.get("path"), "sha256": central_input.get("sha256"),
                             "exists": central_input.get("exists")},
            "devinSubTickRuntime": {"path": tick_input.get("path"), "sha256": tick_input.get("sha256"),
                                    "exists": tick_input.get("exists")},
            "nativeRuns": inputs.get("nativeRuns"),
            "sourceLeases": inputs.get("sourceLeases"),
            "bootTime": inputs.get("bootTime"),
        },
        "resumePlan": {"schema": plan.get("schema"), "sha256": plan.get("planSha256"),
                       "counts": plan.get("counts"), "readOnly": plan.get("readOnly")},
        "safety": report.get("safety"),
    }


def write_json_atomic(path: Path, doc: dict[str, Any]) -> dict[str, Any]:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8") + b"\n"
    temporary = None
    try:
        with NamedTemporaryFile(dir=target.parent, prefix=target.name + ".", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(encoded)
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
    return {"path": str(target).replace("\\", "/"), "bytes": len(encoded), "sha256": sha256_bytes(encoded)}


def validate_receipt_destination(path: Path, report: dict[str, Any]) -> None:
    root = Path(report["root"])
    inputs = report["inputs"]
    protected = [root / CENTRAL_STATE_REL.parent, root / FLEET_DIR_REL, root / JOURNAL_BASE_REL]
    protected.extend(root / "__patch_drop__" / name for name in (
        "source-edit-locks", "source-edit-heartbeats", "source-edit-scopes"))
    protected.extend(Path(row["path"]) for row in inputs["nativeRuns"]["roots"] if row["enabled"])
    protected.append(Path(inputs["devinSubTickRuntime"]["path"]))
    if any(path.resolve().is_relative_to(item.resolve()) for item in protected):
        raise ValueError("receipt-overlaps-checkpoint-input")


def collect_source_lease_summary(root: Path) -> dict[str, Any]:
    counts = {CANONICAL_ACTIVE_LIVE: 0, EXPIRED_STALE_LEASE: 0, "UNVERIFIED_LEASE": 0}
    classes = {"live": CANONICAL_ACTIVE_LIVE, "stale": EXPIRED_STALE_LEASE}
    try:
        # The normal status cache may write a snapshot. Read the live rows without it.
        leases = agent_scope_lease.fast_lease_summary(root, use_cache=False)
    except (agent_scope_lease.ScopeError, OSError, ValueError):
        return {"classificationCounts": None, "error": "lease-evidence-unavailable"}
    for row in leases["sourceLeases"]:
        lifecycle = agent_scope_lease.lease_lifecycle(row)
        counts[classes.get(lifecycle, "UNVERIFIED_LEASE")] += 1
    return {"classificationCounts": counts, "error": None}


def summary_next_actions(summary: dict[str, Any], central_error: str | None) -> dict[str, str]:
    expired = summary["expiredLeases"]
    lease_action = "hold" if expired is None else "reclaim-dry-run" if expired else "inspect"
    queue_action = "reconcile-status" if summary["verifyQueuePending"] else "inspect"
    return {
        "expiredLeases": lease_action,
        "verifyQueuePending": "hold" if central_error else queue_action,
        "resumableFleets": "inspect" if summary["resumableFleets"] or not summary["unfinishedFleets"] else "hold",
    }


def collect_resumable_checkpoints(root=None) -> dict:
    """Collect read-only post-boot checkpoint resume evidence.

    ``root`` defaults to the repository root containing this script.  The return
    value is JSON-serializable and contains no event bodies, command lines,
    credentials, preimage/postimage maps, or raw journal text.
    """
    root_path = Path(root).resolve() if root is not None else ROOT
    boot, boot_source = detect_boot_time()
    now = utc_now()
    cache: dict[tuple[Any, ...], dict[str, Any]] = {}

    observe_file = make_file_observer(root_path)
    run_evidence, native_info = scan_native_run_dirs(root_path, cache, now, boot)

    central_path = root_path / CENTRAL_STATE_REL
    central_info = read_json_object(central_path)
    central_doc = central_info.get("doc") if isinstance(central_info.get("doc"), dict) else None
    claim_rows, live_claims, central_pid_rows = central_claim_rows(
        central_doc, now, cache, boot, terminal_run_ids=terminal_evidence_run_ids(run_evidence))
    raw_claims = central_doc.get("claims") if isinstance(central_doc, dict) and isinstance(central_doc.get("claims"), list) else []

    tick_path = Path(os.environ.get(TICK_RUNTIME_ENV, str(DEFAULT_TICK_RUNTIME)))
    tick_row, tick_pid_rows = tick_runtime_summary(tick_path, cache)

    fleet_rows, fleet_info, fleet_pid_rows = collect_fleets(
        root_path, live_claims, cache, observe_file=observe_file,
        all_claims=raw_claims, run_evidence=run_evidence, boot=boot)
    verify_rows, verify_summary, verify_pid_rows = collect_verify_queue(central_doc, live_claims, cache, boot)
    journal_rows, journal_info = collect_active_journals(root_path, live_claims, boot)
    lease_info = collect_source_lease_summary(root_path)
    run_rows = build_run_inventory(root_path, fleet_rows, run_evidence, claim_rows)

    native_pid_rows = [
        row["pidObservation"]
        for rows in run_evidence.values() for row in rows
        if isinstance(row.get("pidObservation"), dict)
    ]
    pid_observations = merge_pid_observations(
        central_pid_rows + tick_pid_rows + fleet_pid_rows + verify_pid_rows + native_pid_rows)
    active_pids = [row for row in pid_observations if row.get("blocking")]

    checkpoints = []
    for row in fleet_rows:
        if row.get("state") != "COMPLETE":
            checkpoints.append(row)
    checkpoints.extend(verify_rows)
    checkpoints.extend(journal_rows)

    canonical_by_type = {
        "fleet": canonical_counts(fleet_rows),
        "run": canonical_counts(run_rows),
        "verifyQueue": canonical_counts(verify_rows),
        "workJournal": canonical_counts(journal_rows),
    }
    canonical_all = {state: 0 for state in sorted(CANONICAL_STATES)}
    for counts in canonical_by_type.values():
        for state, count in counts.items():
            canonical_all[state] = canonical_all.get(state, 0) + count

    summary = {
        "fleetsScanned": len(fleet_rows),
        "unfinishedFleets": sum(1 for row in fleet_rows if row.get("unfinished")),
        "resumableFleets": sum(1 for row in fleet_rows if row.get("resumable")),
        "invalidFleets": sum(1 for row in fleet_rows if row.get("state") == "INVALID"),
        "runsTracked": len(run_rows),
        "resumableRuns": sum(1 for row in run_rows if row.get("resumable")),
        "verifyPending": len(verify_rows),
        "verifyQueuePending": len(verify_rows),
        "expiredLeases": (lease_info.get("classificationCounts") or {}).get(EXPIRED_STALE_LEASE),
        "resumableVerifyTickets": sum(1 for row in verify_rows if row.get("resumable")),
        "activeJournals": len(journal_rows),
        "resumableJournals": sum(1 for row in journal_rows if row.get("resumable")),
        "checkpointCount": len(checkpoints),
        "resumableCheckpoints": sum(1 for row in checkpoints if row.get("resumable")),
        "activeOrUnverifiedPids": len(active_pids),
        "liveCentralClaims": sum(1 for row in claim_rows if row.get("active")),
        "canonicalStates": sorted(CANONICAL_STATES),
        "canonicalCounts": canonical_all,
        "canonicalByType": canonical_by_type,
    }
    summary["nextActions"] = summary_next_actions(summary, central_info.get("error"))

    report = {
        "schema": SCHEMA,
        "generatedAtUtc": utc_iso(now),
        "root": str(root_path).replace("\\", "/"),
        "summary": summary,
        "inputs": {
            "bootTime": {"bootAtUtc": utc_iso(boot) if boot is not None else None, "source": boot_source},
            "sourceLeases": lease_info,
            "fleetProgress": fleet_info,
            "centralState": {
                "path": display_path(central_path, root_path),
                "exists": bool(central_info.get("exists")),
                "bytes": central_info.get("bytes"),
                "sha256": central_info.get("sha256"),
                "error": central_info.get("error"),
                "schemaVersion": (central_doc or {}).get("schemaVersion"),
                "counts": {
                    "claims": len(claim_rows),
                    "liveClaims": summary["liveCentralClaims"],
                    "verifyTotal": verify_summary.get("total", 0),
                    "verifyPending": verify_summary.get("pending", 0),
                },
            },
            "devinSubTickRuntime": tick_row,
            "workJournals": journal_info,
            "nativeRuns": native_info,
        },
        "pidObservations": pid_observations,
        "activePids": active_pids,
        "centralClaims": claim_rows,
        "fleets": fleet_rows,
        "runs": run_rows,
        "verifyQueue": verify_rows,
        "workJournals": journal_rows,
        "checkpoints": checkpoints,
        "safety": {
            "readOnly": True,
            "mutatedForeignClaims": False,
            "retriesAuthOrQuota": False,
            "spawnsPaidCalls": False,
            "duplicatesInFlightOrUnknownDelivery": False,
            "revokesActiveCoordinatorClaims": False,
            "secretRedaction": "redacted-key-token-patterns-and-bounded-text",
            "duplicatePidGuard": "live-or-unverified-owner-pids-block-resume",
            "nativeRunGuard": "active-or-ambiguous-native-run-evidence-blocks-duplicates",
            "fileOwnershipGuard": "coordinator-claims-and-recorded-preimages-protect-existing-edits",
        },
    }
    report["resumePlan"] = build_resume_plan(report)
    return report


def compact_lines(report: dict[str, Any], *, max_rows: int = 24) -> list[str]:
    summary = report.get("summary") or {}
    lines = [
        "POST_BOOT_CHECKPOINT_RESUME fleets={fleetsScanned} resumableFleets={resumableFleets} "
        "verifyPending={verifyPending} resumableVerify={resumableVerifyTickets} "
        "activeJournals={activeJournals} resumableJournals={resumableJournals} "
        "checkpoints={checkpointCount} resumable={resumableCheckpoints} activePids={activeOrUnverifiedPids}".format(
            **{key: summary.get(key, 0) for key in (
                "fleetsScanned", "resumableFleets", "verifyPending", "resumableVerifyTickets",
                "activeJournals", "resumableJournals", "checkpointCount", "resumableCheckpoints",
                "activeOrUnverifiedPids")})
    ]
    actions = summary.get("nextActions") or {}
    inputs = report.get("inputs") or {}
    lines[0] += (" expiredLeases={} verifyQueuePending={} leaseAction={} verifyQueueAction={} fleetAction={} "
                 "bootSource={} nativeRunScanTruncated={}".format(
        summary.get("expiredLeases") if summary.get("expiredLeases") is not None else "unknown",
        summary.get("verifyQueuePending", 0), actions.get("expiredLeases", "hold"),
        actions.get("verifyQueuePending", "hold"), actions.get("resumableFleets", "hold"),
        (inputs.get("bootTime") or {}).get("source") or "unknown",
        str(bool((inputs.get("nativeRuns") or {}).get("truncated"))).lower()))
    checkpoints = report.get("checkpoints") or []
    for row in checkpoints[:max_rows]:
        reason_text = ",".join(str(reason) for reason in (row.get("reasons") or [])[:3]) or "-"
        lines.append("{} {} state={} resumable={} reasons={}".format(
            str(row.get("type") or "checkpoint").upper(),
            clean_text(row.get("id") or "-", limit=100),
            row.get("state") or row.get("checkpointState") or "UNKNOWN",
            str(bool(row.get("resumable"))).lower(),
            clean_text(reason_text, limit=160),
        ))
    if len(checkpoints) > max_rows:
        lines.append("MORE_CHECKPOINTS={}".format(len(checkpoints) - max_rows))
    return lines


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="post_boot_checkpoint_resume.py",
        description="Read-only post-boot fleet/verifyQueue/journal checkpoint inventory")
    parser.add_argument("--root", help="repository root (default: script parent root)")
    parser.add_argument("--json", action="store_true", help="print full JSON report (default)")
    parser.add_argument("--compact", action="store_true", help="print bounded grep-able summary lines")
    parser.add_argument("--plan-resume", action="store_true",
                        help="print the read-only safe resumption plan with exact run IDs and duplicate-prevention hashes")
    parser.add_argument("--export-receipt", metavar="PATH",
                        help="atomically write a bounded JSON receipt for this reconciliation report")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    args = build_parser().parse_args(argv)
    report = collect_resumable_checkpoints(args.root)
    if args.export_receipt:
        try:
            destination = Path(args.export_receipt)
            validate_receipt_destination(destination, report)
            receipt = build_receipt(report)
            report["receiptExport"] = write_json_atomic(destination, receipt)
        except (OSError, ValueError) as exc:
            print(json.dumps({
                "status": "error",
                "reason": "receipt-export-failed",
                "errorType": exc.__class__.__name__,
            }, ensure_ascii=False, sort_keys=True), file=sys.stderr)
            return 2
    if args.compact and not args.json:
        lines = compact_lines(report)
        if args.plan_resume:
            lines.extend(compact_plan_lines(report.get("resumePlan") or {}))
        if args.export_receipt:
            lines.append("RECEIPT_EXPORT path={} sha256={}".format(
                (report.get("receiptExport") or {}).get("path"),
                str((report.get("receiptExport") or {}).get("sha256") or "")[:16]))
        for line in lines:
            print(line)
    else:
        print(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
