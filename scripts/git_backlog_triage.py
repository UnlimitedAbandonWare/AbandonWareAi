"""Inventory the dirty backlog without staging, reading candidate contents, or taking leases."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path, PurePosixPath

import central_exec_coordinator as coordinator
from agent_scope_lease import claim_ref, load_claim, ScopeError
from git_auto_commit_policy import (
    CycleError, DOC_EXTENSIONS, MAX_DELETIONS, SOURCE_EXTENSIONS, area, classify_path,
    chunk_commit_units, emit, exact_root, gate, git, git_text, infer_verify_commands, run, selectable,
    safe_regular, tool_json, valid_path, write_json,
)

SCAN_ROOTS = ("scripts", "docs", ".agents/skills")
SCAN_SKIP = {".git", ".gradle", "__pycache__", "node_modules", "build", "var", "run",
             "_tmp_offline", ".secrets", ".pytest_cache", "confirm"}
MAX_SCANNED = 16000
MAX_UNTRACKED = 1500


def overlap(left, right):
    left, right = left.lower(), right.lower()
    return left == right or left.startswith(right + "/") or right.startswith(left + "/")


def owned_live_topics(repo, leases, task_id, agent):
    if not task_id or not agent:
        return set()
    topics = {row["topic"] for row in leases["claims"]
              if row.get("taskId") == task_id and row.get("agent") == agent
              and not row.get("released") and row.get("leaseLifecycle") == "live"}
    if not valid_path(task_id) or "/" in task_id:
        return topics
    task_hash = sha256(task_id.encode("utf-8")).hexdigest()
    for row in leases["leases"]:
        topic = row.get("topic")
        if (not topic or topic in topics or row.get("lifecycle") != "live"
                or row.get("taskIdHash") != task_hash
                or not safe_regular(repo, claim_ref(task_id, topic))):
            continue
        # Even the full view can exhaust the bounded global journal walk.
        try:
            claim = load_claim(repo, task_id, topic)
        except (ScopeError, TypeError, AttributeError):
            continue
        owner = claim.get("ownerId")
        if (isinstance(owner, str) and claim.get("agent") == agent and not claim.get("released")
                and claim.get("topic") == topic and claim.get("leaseId") == row.get("leaseId")
                and row.get("ownerHash") == sha256(owner.encode("utf-8")).hexdigest()):
            topics.add(topic)
    return topics


def ownership(repo, task_id=None, agent=None, live=False):
    # The matching claim may be beyond the compact view's first 32 rows.
    code, leases = tool_json(repo, "agent_scope_lease.py",
                             ["--root", str(repo), "who", "--json", "--all", "--no-cache"])
    if code or any(not isinstance(leases.get(k), list) or leases.get(k + "Omitted") != 0
                   for k in ("claims", "leases")):
        raise CycleError("lease-status-unavailable")
    owned_topics = owned_live_topics(repo, leases, task_id, agent)
    blocked = set()
    for row in leases["leases"]:
        if row.get("lifecycle") in {"stale", "archived"} or row.get("topic") in owned_topics:
            continue
        paths = row.get("targetPaths")
        if not paths or not all(valid_path(path) for path in paths):
            raise CycleError("blocking-lease-without-scope")
        blocked.update(paths)
    for row in leases["claims"]:
        if (row.get("released") or row.get("leaseLifecycle") == "stale"
                or row.get("topic") in owned_topics):
            continue
        paths = [*row.get("targets", []), *row.get("reservePaths", [])]
        if not paths or not all(valid_path(path) for path in paths):
            raise CycleError("blocking-claim-without-scope")
        blocked.update(paths)
    store = coordinator.Store(repo / "var" / "central-coord")
    if not all(safe_regular(repo, f"var/central-coord/{leaf}", missing=True)
               for leaf in ("state.json", "state.lock")):
        raise CycleError("coordinator-store-unsafe")
    if live:
        code, claims = tool_json(repo, "central_exec_coordinator.py",
                                 ["status", "--compact", "--store", str(store.dir)])
        if code:
            raise CycleError("coordinator-status-unavailable")
    else:
        # The status CLI can reap expired rows on disk. Triage/health use its
        # atomic state snapshot and apply the same lifecycle rules in memory.
        try:
            claims = store.load()
            coordinator.reap_stale(claims)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, coordinator.CoordError) as exc:
            raise CycleError("coordinator-status-unavailable") from exc
    if not isinstance(claims.get("claims"), list):
        raise CycleError("coordinator-status-unavailable")
    for row in claims["claims"]:
        if task_id and row.get("worker") == agent and row.get("runId") == task_id:
            continue
        paths = row.get("paths")
        if not paths or not all(valid_path(path) for path in paths):
            raise CycleError("blocking-claim-without-scope")
        blocked.update(paths)
    auth = claims.get("portAuth") or {}
    if auth.get("fenceWriters") and (not task_id or auth.get("worker") != agent):
        raise CycleError("coordinator-writer-fence")
    return blocked, leases["leaseCounts"], len(claims["claims"])


def tracked_entries(repo, paths=()):
    result = git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=no",
                 "--no-renames", "--", *paths)
    if result.returncode:
        raise CycleError("status-failed")
    rows = []
    for entry in result.stdout.split(b"\0"):
        if entry:
            code = entry[:2].decode("ascii")
            path = entry[3:].decode("utf-8", errors="surrogateescape")
            rows.append({"path": path, "status": code, "deleted": "D" in code})
    return rows


def bulk_areas(rows):
    counts = Counter(area(row["path"]) for row in rows if row["deleted"])
    if any(count > MAX_DELETIONS for count in counts.values()):
        # During a bulk deletion wave, ownership of small adjacent groups
        # cannot be inferred from directory names. Quarantine all deletions.
        return dict(counts)
    return {}


def scan_candidates(repo):
    """Walk known script/doc/skill roots. Record omissions and skip links and junctions."""
    pending = list(reversed(SCAN_ROOTS))
    candidates = []
    stats = {"scannedEntries": 0, "inaccessibleDirectories": 0, "truncated": False}
    while pending:
        path = pending.pop()
        directory = repo / path
        try:
            if not safe_regular(repo, path, directory=True):
                continue
            with os.scandir(directory) as items:
                for item in items:
                    stats["scannedEntries"] += 1
                    if stats["scannedEntries"] > MAX_SCANNED:
                        stats["truncated"] = True
                        return sorted(candidates), stats
                    lower = item.name.lower()
                    if lower in SCAN_SKIP or lower.startswith(("usersnninnappdatalocaltemp", ".bak")):
                        continue
                    rel = f"{path}/{item.name}"
                    if not valid_path(rel) or not selectable(rel):
                        continue
                    if item.is_dir(follow_symlinks=False):
                        pending.append(rel)
                    elif item.is_file(follow_symlinks=False) and PurePosixPath(lower).suffix in (
                            SOURCE_EXTENSIONS | DOC_EXTENSIONS):
                        candidates.append(rel)
        except FileNotFoundError:
            continue
        except OSError:
            stats["inaccessibleDirectories"] += 1
    return sorted(candidates), stats


def untracked_entries(repo):
    candidates, stats = scan_candidates(repo)
    tracked = git(repo, "ls-files", "-z", "--cached", "--", *SCAN_ROOTS)
    if tracked.returncode:
        raise CycleError("tracked-list-unavailable")
    known = {item.decode("utf-8", errors="surrogateescape").casefold()
             for item in tracked.stdout.split(b"\0") if item}
    pending = [path for path in candidates if path.casefold() not in known]
    if not pending:
        return [], stats
    proc = run([gate.git_exe(), "--no-optional-locks", "-c", "core.fsmonitor=false",
                "check-ignore", "-z", "--stdin"], repo,
               data=b"".join(path.encode("utf-8") + b"\0" for path in pending))
    if proc.returncode not in (0, 1):
        raise CycleError("ignore-check-failed")
    ignored = {item.decode("utf-8") for item in proc.stdout.split(b"\0") if item}
    visible = [p for p in pending if p not in ignored]
    stats["truncated"] |= len(visible) > MAX_UNTRACKED
    return [{"path": p, "status": "??", "deleted": False} for p in visible[:MAX_UNTRACKED]], stats


def _crlf_only_paths(repo, tracked):
    modified = {row["path"] for row in tracked if row["status"] == " M"}
    if not modified:
        return set()
    # Read HEAD/index blobs in one cat-file --batch stream instead of `git diff --ignore-cr-at-eol`,
    # which on Windows with core.autocrlf=true can still report EOL-only stat differences.
    stage_proc = git(repo, "ls-files", "--stage", "-z")
    if stage_proc.returncode:
        return set()
    oid_to_paths = {}
    for entry in stage_proc.stdout.split(b"\0"):
        if not entry or b"\t" not in entry:
            continue
        meta, raw_path = entry.split(b"\t", 1)
        rel = raw_path.decode("utf-8", errors="surrogateescape")
        if rel not in modified:
            continue
        parts = meta.split()
        if len(parts) >= 2:
            oid_to_paths.setdefault(parts[1].decode("ascii"), []).append(rel)
    if not oid_to_paths:
        return set()
    batch_input = "".join(f"{oid}\n" for oid in oid_to_paths).encode("ascii")
    cat_proc = run(
        [gate.git_exe(), "--no-optional-locks", "-c", "core.fsmonitor=false", "cat-file", "--batch"],
        repo,
        data=batch_input,
    )
    if cat_proc.returncode:
        return set()
    buf = cat_proc.stdout
    pos = 0
    crlf_only = set()
    while pos < len(buf):
        nl = buf.find(b"\n", pos)
        if nl == -1:
            break
        header = buf[pos:nl].decode("ascii", errors="replace").split()
        pos = nl + 1
        if len(header) >= 3 and header[1] == "blob":
            oid = header[0]
            size = int(header[2])
            blob = buf[pos:pos + size]
            pos += size + 1  # trailing LF after blob payload
            norm_blob = blob.replace(b"\r\n", b"\n")
            for rel in oid_to_paths.get(oid, ()):
                try:
                    disk = (repo / rel).read_bytes()
                except OSError:
                    continue
                if disk.replace(b"\r\n", b"\n") == norm_blob:
                    crlf_only.add(rel)
        elif len(header) >= 2 and header[1] == "missing":
            continue
        else:
            break
    return crlf_only


def write_resume_state(repo, report):
    rel = "var/git-autocommit/backlog-resume.json"
    if not safe_regular(repo, rel, missing=True):
        return None
    head = git_text(repo, "rev-parse", "--verify", "HEAD")
    pub_file = repo / "var/git-autocommit/publish-state.json"
    published_oid = None
    source_head = None
    if pub_file.is_file():
        try:
            import json
            pdoc = json.loads(pub_file.read_text(encoding="utf-8"))
            bdoc = (pdoc.get("branches") or {}).get(report.get("branch", ""), {})
            if isinstance(bdoc, dict):
                published_oid = bdoc.get("publishedOid")
                source_head = bdoc.get("sourceHead")
        except (OSError, ValueError):
            pass
    units = report.get("safeUnits") or []
    payload = {
        "schemaVersion": "awx.git-backlog-resume.v1",
        "updatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "branch": report.get("branch"),
        "head": head,
        "publishedOid": published_oid,
        "sourceHead": source_head,
        "unpublishedCommitsPending": bool(head and source_head and head != source_head),
        "safeUnitCount": len(units),
        "dailyEligibleCount": sum(1 for u in units if u.get("dailyEligible")),
        "deferredCrlfOnly": report.get("deferredCrlfOnly", 0),
        "deferredBulkDelete": report.get("deferredBulkDelete", 0),
        "deferredForeignLease": report.get("deferredForeignLease", 0),
        "excludedTempJunk": report.get("excludedTempJunk", 0),
        "excludedProtected": report.get("excludedProtected", 0),
        "deferredStagedOrUnmerged": report.get("deferredStagedOrUnmerged", 0),
        "nextSafeUnitPaths": units[0].get("paths", [])[:15] if units else [],
    }
    write_json(repo / rel, payload)
    return rel


def triage(repo):
    if not exact_root(repo):
        raise CycleError("not-repo-root")
    tracked = tracked_entries(repo)
    crlf_only = _crlf_only_paths(repo, tracked)
    blocked, lease_counts, claims = ownership(repo)
    unseen, scan = untracked_entries(repo)
    bulk = bulk_areas(tracked)
    buckets = Counter()
    safe = []
    for row in [*tracked, *unseen]:
        path, status = row["path"], row["status"]
        if status == " M" and path in crlf_only:
            buckets["deferredCrlfOnly"] += 1
        elif row["deleted"] and area(path) in bulk:
            buckets["deferredBulkDelete"] += 1
        elif any(overlap(path, owned) for owned in blocked):
            buckets["deferredForeignLease"] += 1
        elif classify_path(path) == "temp_junk":
            buckets["excludedTempJunk"] += 1
        elif not valid_path(path) or not selectable(path):
            buckets["excludedProtected"] += 1
        elif status not in {" M", " D", "??"}:
            buckets["deferredStagedOrUnmerged"] += 1
        else:
            safe.append(row)
    units = chunk_commit_units(safe)
    for unit in units:
        inferred = infer_verify_commands(repo, unit["paths"])
        unit.update(purpose=f"Preserve verified {unit['module']} changes", verifyAvailable=bool(inferred),
                    dailyEligible=bool(inferred) and all(
                        p.startswith(tuple(root + "/" for root in SCAN_ROOTS)) for p in unit["paths"]))
    branch = git(repo, "branch", "--show-current").stdout.decode("utf-8").strip()
    return {"outcome": "triaged", "branch": branch, "trackedCount": len(tracked), "untrackedCount": len(unseen),
            "safeUnits": units, "bulkByArea": bulk, "scan": scan, "leaseCounts": lease_counts,
            "coordinatorClaimCount": claims, **{key: buckets[key] for key in (
                "deferredCrlfOnly", "deferredBulkDelete", "deferredForeignLease", "excludedTempJunk",
                "excludedProtected", "deferredStagedOrUnmerged")}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".", type=Path)
    parser.add_argument("--write-resume-state", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        repo = args.repo.resolve()
        report = triage(repo)
        if args.write_resume_state:
            rel = write_resume_state(repo, report)
            if rel:
                report["resumeStatePath"] = rel
        return emit(report, 0)
    except CycleError as exc:
        return emit({"outcome": "deferred", "deferred": str(exc), "safeUnits": []}, 2)


if __name__ == "__main__":
    raise SystemExit(main())
