"""Cross-session SHA-256-fenced execution trace & counterexample reuse index.

Stdlib-only, append-only JSONL under ``var/central-coord/verified_trace_index.jsonl`` guarded by a
byte-range lock. Connects completed verified Devin/SOL receipts across Antigravity/Codex sessions
without adding a database, and classifies traces into the 6 V2 reuse states:
  DIRECT_REUSE | CONDITIONAL_REUSE | ADAPTABLE_PATTERN | REVERIFY_REQUIRED | DEPRECATED_CANDIDATE | UNCONFIRMED
"""
from __future__ import annotations

import contextlib
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time
from typing import Any

TRACE_INDEX_SCHEMA = "awx.verified-trace-index.v1"
TRACE_AUTO_SEED_ENV = "AWX_TRACE_AUTO_SEED"
_REPO_FILE_RE = re.compile(
    r"(?<![\w/\\.:-])((?:scripts|src|docs|configs|tools|\.agents|main[/\\](?:java|resources))"
    r"[/\\][A-Za-z0-9_./\\-]+\.(?:py|java|ps1|json|md|yml|yaml|toml|js|ts|html|css))"
)
_SECRET_SEG_RE = re.compile(
    r"(?:^|/)(?:\.git|\.?(?:secrets?|credentials?|tokens?|auth)(?:\.[^/]+)?"
    r"|(?:\.env|shared\.env)(?:\.[^/]*)?|[^/]+\.(?:pem|key|pfx|p12|jks|keystore))(?:$|/)",
    re.I,
)

# Built-in counterexample catalog distilled from SOL-5 R1-R3 + d10/d13/d14 empirical failures.
COUNTEREXAMPLE_GUARDS: tuple[dict[str, Any], ...] = (
    {
        "id": "CE-SOL5-01",
        "targets": ("scripts/devin_fleet_supervisor_helper.py", "scripts/devin_fleet_progress.py"),
        "failure": "External headless count double-subtracts unstarted PENDING/DISPATCHING jobs when supervisor running counter is missing",
        "trigger": "observed_headless > 0 with own PENDING/DISPATCHING jobs and own_running=None",
        "guard": "Count os_running strictly from jobs with native state==RUNNING (never PENDING/DISPATCHING)",
        "test": "scripts/test_v2_trace_and_synergy.py::V2StressAndCounterexampleTests.test_08_external_headless_with_pending_dispatching_own_jobs_sol5_r3",
    },
    {
        "id": "CE-SOL5-02",
        "targets": ("scripts/devin_fleet_supervisor_helper.py",),
        "failure": "Crashed/exited supervisor with status==RUNNING or expired lease leaves ghost seat occupancy",
        "trigger": ".supervisor/state.json has status=RUNNING while pid is dead, or lease entry outlives excluded peer",
        "guard": "_supervisor_dead checks pid_alive(pid) unconditionally and fair_share_leases prunes peers absent from live scan once 45s lease expires",
        "test": "scripts/test_v2_trace_and_synergy.py::V2StressAndCounterexampleTests.test_07_dead_supervisor_pid_with_running_status_is_detected",
    },
    {
        "id": "CE-SOL5-03",
        "targets": ("scripts/devin_fleet_supervisor_helper.py", "scripts/devin_fleet_progress.py"),
        "failure": "Wall-clock rotation_epoch boundary or mid-submit lease expiry lets concurrent ticks exceed cap",
        "trigger": "Multiple supervisors ticking across 600s boundary or slow submit() spanning >45s lease TTL",
        "guard": "Mode C removes wall-clock epoch flipping, enforces prefetch=0, and gates each _claim_and_delegate via claim_fair_share_submission_slot",
        "test": "scripts/test_v2_trace_and_synergy.py::V2StressAndCounterexampleTests.test_09_epoch_boundary_and_concurrent_tick_lease_exclusivity",
    },
    {
        "id": "CE-SOL5-04",
        "targets": ("scripts/devin_fleet_supervisor_helper.py",),
        "failure": "Historical served=(50,0,0,0,0) starves group g0 beyond N single-seat returns",
        "trigger": "Unequal cumulative completions prior to a 1-seat contention window",
        "guard": "Mode C breaks ties by monotonic lastGrantSeq on contested seats so every active group wins within <=N returns",
        "test": "scripts/test_v2_trace_and_synergy.py::V2StressAndCounterexampleTests.test_10_skewed_historical_served_no_borrower_starvation_sol4",
    },
    {
        "id": "CE-SOL5-05",
        "targets": ("scripts/devin_fleet_supervisor_helper.py", "scripts/devin_fleet_progress.py"),
        "failure": "Host CPU/RAM holds masked by fair_share_wait or recovery ramp bypassed after CPU hold",
        "trigger": "fair_share_ceiling=0 simultaneous with CPU>=87% / RAM<4GB, or GRADUAL_RAMP_UP tick",
        "guard": "Evaluate provider/RAM/CPU holds before fair_share_wait; set fairShareBinding=False on GRADUAL_RAMP_UP",
        "test": "scripts/test_fleet_fair_share.py::BudgetIntegrationTests.test_binding_flag_only_when_fairness_sets_ceiling",
    },
    {
        "id": "CE-D01-INTAKE",
        "targets": ("scripts/devin_fleet_progress.py",),
        "failure": "Local delegate timeout after run record creation leaves non-campaign task in REGISTRATION_HOLD forever",
        "trigger": "sub_registration_owner_exited absent from ledger.json and shadowed by brief-* dirs when spec lacks campaign",
        "guard": "REGISTRATION_READER scans RUNS by -<hash[:6]> suffix with full binding verification and passive_hold_recovery",
        "test": "scripts/test_v2_trace_and_synergy.py::V2StressAndCounterexampleTests.test_06_orphan_registration_recovery_bypassing_brief_dir_shadowing",
    },
    {
        "id": "CE-D10-HOOK",
        "targets": ("scripts/agy_fleet_hook.py", "scripts/awx_auto_trigger_engine.py"),
        "failure": "183-218x repeated 'yield to Codex' prompt bloat on >12KB directives + broken vsr.resolve_ask call",
        "trigger": "Antigravity 5-session directive >12KB or agy-owned manifest; evaluate_trigger skill routing",
        "guard": "Promote agy-owned manifests & 5-session directives to ultra_direct; bound forced prompt-cap notices; call vsr.resolve",
        "test": "scripts/test_v2_trace_and_synergy.py::V2StressAndCounterexampleTests.test_12_agy_hook_prompt_bloat_cap_and_agy_manifest_owner",
    },
    {
        "id": "CE-D13-COORD",
        "targets": ("scripts/central_exec_coordinator.py",),
        "failure": "reap_stale rebuilds 92-manifest fleet_run_lookup per claim (21x = 597ms) and read-only status takes exclusive lock",
        "trigger": "5 sessions x 20 workers claiming/polling coordinator concurrently (88% state-lock-busy)",
        "guard": "Share one fleet_run_lookup per reap_stale call and read atomic state.json lock-free when read_only=True",
        "test": "scripts/test_v2_trace_and_synergy.py::V2StressAndCounterexampleTests.test_13_auto_trigger_skill_router_and_coordinator_lock_convoy_fix",
    },
)


def trace_auto_seed_enabled() -> bool:
    return str(os.environ.get(TRACE_AUTO_SEED_ENV, "0")).strip().lower() in {"1", "on", "true", "yes"}


def _canon_rel(path_str: str) -> str | None:
    if not isinstance(path_str, str):
        return None
    norm = path_str.replace("\\", "/").removeprefix("./")
    if (any(part in ("", ".", "..") or part.endswith((".", " ")) for part in norm.split("/"))
            or re.search(r'[:<>"|?*\x00-\x1f]', norm) or _SECRET_SEG_RE.search(norm)):
        return None
    return norm


def _sha256_file(path: Path, *, source_root: Path | None = None) -> str | None:
    try:
        if source_root is not None:
            relative = path.relative_to(source_root).as_posix()
            if _canon_rel(relative) != relative:
                return None
            # Check each lexical component before following it. resolve() hides junctions.
            component = source_root
            for part in relative.split("/"):
                component /= part
                info = component.lstat()
                if (stat.S_ISLNK(info.st_mode)
                        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                    return None
            if not stat.S_ISREG(info.st_mode):
                return None
        elif path.is_symlink() or not path.is_file():
            return None
        with path.open("rb") as fh:
            return hashlib.file_digest(fh, "sha256").hexdigest()
    except (OSError, ValueError):
        return None


def _norm_text_sha(text: str) -> str:
    """Exact case- and interior-whitespace-preserving SHA-256 (CRLF normalized, outer whitespace trimmed)."""
    normalized = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _acceptance_sha(acceptance: list[str] | tuple[str, ...] | None) -> str:
    items = [str(x).replace("\r\n", "\n").replace("\r", "\n").strip() for x in (acceptance or []) if str(x or "").strip()]
    return hashlib.sha256(json.dumps(items, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def _canon_allowed_paths(spec: dict[str, Any]) -> list[str]:
    return sorted({c for p in (spec.get("allowed_paths") or spec.get("allowedPaths") or []) if (c := _canon_rel(p))})


def _resolve_result_path(result_dir: str, repo_root: Path) -> Path | None:
    raw = str(result_dir or "").strip()
    if not raw:
        return None
    p = Path(raw)
    if not p.is_absolute():
        p = (Path(repo_root) / p).resolve()
    else:
        p = p.resolve()
    return p


def _collect_result_artifact_hashes(result_dir: str, repo_root: Path) -> dict[str, str]:
    target = _resolve_result_path(result_dir, repo_root)
    if target is None or target.is_symlink():
        return {}
    if target.is_file():
        sha = _sha256_file(target)
        return {target.name: sha} if sha else {}
    if not target.is_dir():
        return {}
    out: dict[str, str] = {}
    for name in ("result.json", "result.md", "verdict.txt", "output.md"):
        cand = target / name
        sha = _sha256_file(cand)
        if sha:
            out[name] = sha
    if not out:
        for child in sorted(target.iterdir())[:4]:
            if child.is_file() and not child.is_symlink():
                sha = _sha256_file(child)
                if sha:
                    out[child.name] = sha
    return out


def _result_json_evidence(result_dir: str, repo_root: Path) -> tuple[str, str, str] | None:
    target = _resolve_result_path(result_dir, repo_root)
    if target is None or target.is_symlink():
        return None
    rj = target if (target.is_file() and target.suffix.lower() == ".json") else (target / "result.json" if target.is_dir() else None)
    if rj is not None and rj.is_file() and not rj.is_symlink():
        try:
            raw = rj.read_bytes()
            parsed = json.loads(raw)
            canonical = json.dumps(parsed, sort_keys=True, ensure_ascii=True).encode("utf-8")
            return hashlib.sha256(canonical).hexdigest(), rj.name, hashlib.sha256(raw).hexdigest()
        except (OSError, ValueError, TypeError):
            return None
    return None


def _canonical_result_digest(result_dir: str, repo_root: Path) -> str | None:
    evidence = _result_json_evidence(result_dir, repo_root)
    return evidence[0] if evidence else None


def _result_artifacts_verified(rec: dict[str, Any], repo_root: Path) -> bool:
    exp_res_sha = str(rec.get("resultSha256") or "").strip().lower()
    if len(exp_res_sha) != 64 or any(c not in "0123456789abcdef" for c in exp_res_sha):
        return False
    rdir = str(rec.get("resultDir") or "").strip()
    if not rdir:
        return False
    recorded_art = rec.get("resultArtifactsSha256")
    if not isinstance(recorded_art, dict) or not recorded_art:
        return False
    live_art = _collect_result_artifact_hashes(rdir, repo_root)
    if not live_art or not all(live_art.get(k) == v for k, v in recorded_art.items()):
        return False
    canon_sha = _canonical_result_digest(rdir, repo_root)
    return canon_sha is not None and canon_sha == exp_res_sha


def _inspected_paths(spec: dict[str, Any]) -> set[str]:
    candidates = set(_canon_allowed_paths(spec))
    blob = f"{spec.get('goal') or ''}\n{spec.get('context') or ''}"
    for m in _REPO_FILE_RE.finditer(blob):
        c = _canon_rel(m.group(1))
        if c:
            candidates.add(c)
    return candidates


def extract_inspected_file_hashes(spec: dict[str, Any], repo_root: Path) -> dict[str, str]:
    """Hash concrete existing repo files referenced in allowed_paths or goal/context."""
    root = Path(repo_root).resolve()
    hashes: dict[str, str] = {}
    for rel in sorted(_inspected_paths(spec)):
        digest = _sha256_file(root / rel, source_root=root)
        if digest is not None:
            hashes[rel] = digest
    return hashes


@contextlib.contextmanager
def _index_lock(index_path: Path, timeout_sec: float = 2.0):
    index_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = index_path.with_suffix(index_path.suffix + ".lock")
    fh = lock_path.open("a+b")
    locked = False
    try:
        fh.seek(0, os.SEEK_END)
        if fh.tell() < 1:
            fh.write(b"\0")
            fh.flush()
        fh.seek(0)
        if os.name == "nt":
            import msvcrt
            deadline = time.monotonic() + timeout_sec
            while True:
                try:
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("trace-index-lock-busy")
                    time.sleep(0.01)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            locked = True
        yield
    finally:
        if locked:
            try:
                fh.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()


def default_index_path(repo_root: Path) -> Path:
    return Path(repo_root) / "var" / "central-coord" / "verified_trace_index.jsonl"


def _latest_rows(index: Path) -> dict[str, dict[str, Any]]:
    rows = {}
    for line in index.read_text(encoding="utf-8", errors="replace").splitlines():
        with contextlib.suppress(ValueError):
            row = json.loads(line)
            if isinstance(row, dict) and row.get("schema") == TRACE_INDEX_SCHEMA and isinstance(row.get("runId"), str):
                rows.pop(row["runId"], None)
                rows[row["runId"]] = row
    return rows


def _supplement_pass(previous, entry, repo_root, recorded_sources, live_sources) -> dict[str, Any] | None:
    contract = ("goalSha256", "contextSha256", "acceptanceSha256", "allowedPaths", "access")
    if any(previous.get(key) != entry[key] for key in contract):
        return None
    merged = dict(previous)
    for key in ("baseCommit", "fleetId", "worker", "resultSha256", "resultDir"):
        prior, supplied = previous.get(key), entry[key]
        if prior and supplied and prior != supplied:
            return None
        if supplied:
            merged[key] = supplied

    prior_sources = previous.get("inspectedFilesSha256") or {}
    source_hashes = recorded_sources or prior_sources
    if any(source_hashes.get(path) != digest for path, digest in prior_sources.items()):
        return None
    if live_sources is not None and any(live_sources.get(path) != digest for path, digest in source_hashes.items()):
        return None
    merged["inspectedFilesSha256"] = source_hashes

    rdir = merged.get("resultDir") or ""
    result = _result_json_evidence(rdir, repo_root)
    if result is None or result[0] != merged.get("resultSha256"):
        return None
    prior_artifacts = previous.get("resultArtifactsSha256") or {}
    if prior_artifacts:
        live_artifacts = _collect_result_artifact_hashes(rdir, repo_root)
        if any(live_artifacts.get(name) != digest for name, digest in prior_artifacts.items()):
            return None
    merged["resultArtifactsSha256"] = {**prior_artifacts, result[1]: result[2]}
    if merged == previous:
        return None
    return merged


def record_verified_pass(
    *,
    repo_root: Path,
    spec: dict[str, Any],
    job: dict[str, Any],
    run_id: str | None = None,
    fleet_id: str = "",
    manifest_path: Path | str | None = None,
    base_commit: str = "",
    index_path: Path | None = None,
    capture_live_source: bool = True,
) -> dict[str, Any] | None:
    """Append a first PASS observation or a stronger compatible receipt for the same run."""
    job_run_id = str(job.get("run_id") or "").strip()
    eff_run_id = str(run_id or job_run_id).strip()
    if not eff_run_id or (job_run_id and job_run_id != eff_run_id) or job.get("stage") != "PASS":
        return None
    eff_fleet_id = str(fleet_id or (Path(manifest_path).stem if manifest_path else "") or "")
    idx = Path(index_path) if index_path else default_index_path(repo_root)
    recorded_sources = job.get("inspectedFilesSha256")
    if recorded_sources is not None and (
        not isinstance(recorded_sources, dict)
        or not recorded_sources.keys() <= _inspected_paths(spec)
        or any(not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha) for sha in recorded_sources.values())
    ):
        return None
    live_sources = extract_inspected_file_hashes(spec, repo_root) if capture_live_source else None
    rdir = str(job.get("resultDir") or "")
    entry = {
        "schema": TRACE_INDEX_SCHEMA,
        "runId": eff_run_id,
        "fleetId": eff_fleet_id,
        "worker": str(spec.get("worker") or job.get("worker") or ""),
        "access": str(spec.get("access") or job.get("access") or "edit").lower(),
        "baseCommit": str(base_commit or ""),
        "goalSha256": _norm_text_sha(spec.get("goal") or ""),
        "contextSha256": _norm_text_sha(spec.get("context") or ""),
        "acceptanceSha256": _acceptance_sha(spec.get("acceptance")),
        "allowedPaths": _canon_allowed_paths(spec),
        "inspectedFilesSha256": recorded_sources if recorded_sources is not None else (live_sources or {}),
        "resultDir": rdir,
        "resultSha256": str(job.get("resultSha256") or ""),
        "resultArtifactsSha256": {},
        "verifiedAtUtc": datetime.now(timezone.utc).isoformat(),
    }
    try:
        with _index_lock(idx):
            previous = _latest_rows(idx).get(eff_run_id) if idx.is_file() else None
            if previous is not None:
                entry = _supplement_pass(previous, entry, repo_root, recorded_sources, live_sources)
                if entry is None:
                    return None
            elif capture_live_source:
                entry["resultArtifactsSha256"] = _collect_result_artifact_hashes(rdir, repo_root)
            else:
                result = _result_json_evidence(rdir, repo_root)
                if not recorded_sources or result is None or result[0] != entry["resultSha256"]:
                    return None
                entry["resultArtifactsSha256"] = {result[1]: result[2]}
            with idx.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n")
    except (OSError, TimeoutError):
        return None
    return entry


def lookup_reusable_trace(
    spec: dict[str, Any],
    repo_root: Path,
    *,
    index_path: Path | None = None,
) -> dict[str, Any]:
    """Classify a candidate spec into the 6 V2 trace-application categories against live source hashes."""
    goal_text = f"{spec.get('goal') or ''}\n{spec.get('context') or ''}"
    if str(spec.get("provider") or "").lower() == "mcp_cli" and _REPO_FILE_RE.search(goal_text):
        return {"classification": "DEPRECATED_CANDIDATE", "reason": "mcp_cli_lacks_repo_access", "matches": []}

    idx = Path(index_path) if index_path else default_index_path(repo_root)
    guards = lookup_counterexample_guards(
        [*(spec.get("allowed_paths") or []), *(m.group(1) for m in _REPO_FILE_RE.finditer(goal_text))]
    )
    if not idx.is_file():
        return {"classification": "UNCONFIRMED", "reason": "index_empty", "counterexampleGuards": guards}

    root = Path(repo_root).resolve()
    live_hashes = extract_inspected_file_hashes(spec, root)
    live_paths = live_hashes.keys()
    extra_hashes: dict[str, str | None] = {}
    goal_sha = _norm_text_sha(spec.get("goal") or "")
    ctx_sha = _norm_text_sha(spec.get("context") or "")
    acc_sha = _acceptance_sha(spec.get("acceptance"))
    canon_allowed = _canon_allowed_paths(spec)
    access = str(spec.get("access") or "edit").lower()

    try:
        rows = _latest_rows(idx).values()
    except OSError:
        return {"classification": "UNCONFIRMED", "reason": "index_unreadable", "counterexampleGuards": guards}

    exact_live_hits: list[dict[str, Any]] = []
    drifted_exact_hits: list[dict[str, Any]] = []
    missing_artifact_hits: list[dict[str, Any]] = []
    conditional_hits: list[dict[str, Any]] = []
    adaptable_hits: list[dict[str, Any]] = []

    for rec in rows:
        rec_files = rec.get("inspectedFilesSha256") or {}
        if not isinstance(rec_files, dict) or not rec_files:
            continue
        overlap = live_paths & rec_files.keys()
        same_files = live_paths == rec_files.keys()
        rec_allowed = sorted(_canon_rel(p) for p in (rec.get("allowedPaths") or []) if _canon_rel(p))
        rec_ctx = rec.get("contextSha256")
        has_full_v2_fields = (
            isinstance(rec_ctx, str)
            and len(rec_ctx) == 64
            and isinstance(rec.get("resultArtifactsSha256"), dict)
            and bool(rec.get("resultArtifactsSha256"))
        )
        same_contract = (
            has_full_v2_fields
            and rec.get("goalSha256") == goal_sha
            and rec.get("acceptanceSha256") == acc_sha
            and rec_ctx == ctx_sha
            and rec_allowed == canon_allowed
            and same_files
        )
        legacy_same_goal = (
            not has_full_v2_fields
            and rec.get("goalSha256") == goal_sha
            and rec.get("acceptanceSha256") == acc_sha
            and rec_allowed == canon_allowed
        )
        same_scope_acc = same_files and rec.get("acceptanceSha256") == acc_sha
        if not (same_contract or legacy_same_goal or same_scope_acc or overlap):
            continue

        all_files_current = False
        for rel, sha in rec_files.items():
            current = live_hashes.get(rel)
            if rel not in live_hashes and _canon_rel(rel) == rel:
                if rel not in extra_hashes:
                    extra_hashes[rel] = _sha256_file(root / rel, source_root=root)
                current = extra_hashes[rel]
            if current is None or current != sha:
                break
        else:
            all_files_current = True

        if same_contract:
            if not all_files_current:
                drifted_exact_hits.append(rec)
            elif not _result_artifacts_verified(rec, repo_root):
                missing_artifact_hits.append(rec)
            else:
                exact_live_hits.append(rec)
        elif all_files_current:
            conditional_hits.append(rec)
        elif overlap:
            adaptable_hits.append(rec)

    if len(exact_live_hits) == 1 and access == "read-only":
        hit = exact_live_hits[0]
        return {
            "classification": "DIRECT_REUSE",
            "reason": "exact_contract_and_live_sha256_verified",
            "runId": hit["runId"],
            "resultDir": hit.get("resultDir") or "",
            "inspectedFileCount": len(hit.get("inspectedFilesSha256") or {}),
            "counterexampleGuards": guards,
        }
    if len(exact_live_hits) > 1:
        # Fail-closed on ambiguous multi-run match unless deduplicated to latest
        latest = sorted(exact_live_hits, key=lambda r: str(r.get("verifiedAtUtc") or ""))[-1]
        return {
            "classification": "CONDITIONAL_REUSE",
            "reason": "multiple_exact_receipts_review_latest",
            "runId": latest["runId"],
            "candidateCount": len(exact_live_hits),
            "counterexampleGuards": guards,
        }
    if exact_live_hits and access != "read-only":
        hit = exact_live_hits[-1]
        return {
            "classification": "CONDITIONAL_REUSE",
            "reason": "edit_task_requires_ownership_and_postimage_check",
            "runId": hit["runId"],
            "counterexampleGuards": guards,
        }
    if drifted_exact_hits:
        hit = drifted_exact_hits[-1]
        return {
            "classification": "REVERIFY_REQUIRED",
            "reason": "inspected_source_sha256_drifted",
            "priorRunId": hit["runId"],
            "counterexampleGuards": guards,
        }
    if missing_artifact_hits:
        hit = missing_artifact_hits[-1]
        return {
            "classification": "REVERIFY_REQUIRED",
            "reason": "result_artifact_missing_or_drifted",
            "priorRunId": hit["runId"],
            "counterexampleGuards": guards,
        }
    if conditional_hits:
        hit = conditional_hits[-1]
        return {
            "classification": "CONDITIONAL_REUSE",
            "reason": "overlapping_verified_files_current_sha256",
            "priorRunId": hit["runId"],
            "resultDir": hit.get("resultDir") or "",
            "counterexampleGuards": guards,
        }
    if adaptable_hits or guards:
        return {
            "classification": "ADAPTABLE_PATTERN",
            "reason": "historical_pattern_or_counterexample_guard_available",
            "priorRunId": adaptable_hits[-1]["runId"] if adaptable_hits else None,
            "counterexampleGuards": guards,
        }
    return {"classification": "UNCONFIRMED", "reason": "no_matching_verified_trace", "counterexampleGuards": []}


def lookup_counterexample_guards(target_paths: list[str] | tuple[str, ...] | None) -> list[dict[str, Any]]:
    norm_targets = {_canon_rel(p) for p in (target_paths or []) if _canon_rel(p)}
    if not norm_targets:
        return []
    matched: list[dict[str, Any]] = []
    for g in COUNTEREXAMPLE_GUARDS:
        if norm_targets.intersection(g["targets"]):
            matched.append(dict(g))
    return matched


def backfill_from_manifest(manifest_path: Path, repo_root: Path, *, index_path: Path | None = None) -> int:
    """Populate the trace index from already-PASS jobs in an existing fleet-progress manifest."""
    m = Path(manifest_path)
    if not m.is_file():
        return 0
    doc = json.loads(m.read_text(encoding="utf-8-sig"))
    plan_ref = str(doc.get("plan") or "")
    if not plan_ref:
        return 0
    plan_path = Path(repo_root) / plan_ref
    if not plan_path.is_file():
        return 0
    plan_bytes = plan_path.read_bytes()
    if hashlib.sha256(plan_bytes).hexdigest() != doc.get("planSha256"):
        return 0
    plan_doc = json.loads(plan_bytes)
    tasks_by_worker = {str(t.get("worker") or ""): t for t in (plan_doc.get("tasks") or []) if isinstance(t, dict)}
    added = 0
    fleet_id = str(plan_doc.get("fleetId") or m.stem)
    for wname, job in (doc.get("jobs") or {}).items():
        if not isinstance(job, dict) or job.get("stage") != "PASS" or not job.get("run_id"):
            continue
        spec = tasks_by_worker.get(wname)
        if not spec:
            continue
        job_for_rec = dict(job)
        if not job_for_rec.get("resultDir"):
            cand_dir = Path(repo_root) / "data" / "agent-handoff" / "devin-sub" / str(job["run_id"])
            if cand_dir.is_dir():
                job_for_rec["resultDir"] = f"data/agent-handoff/devin-sub/{job['run_id']}"
        if record_verified_pass(
            repo_root=repo_root,
            run_id=str(job["run_id"]),
            spec=spec,
            job=job_for_rec,
            fleet_id=fleet_id,
            index_path=index_path,
            capture_live_source=False,
        ):
            added += 1
    return added


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="SHA-256 verified execution-trace & counterexample index")
    ap.add_argument("--repo-root", default=str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--index-path", default="")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_bf = sub.add_parser("backfill", help="Backfill verified PASS jobs from fleet-progress manifests")
    p_bf.add_argument("--manifest", action="append", required=True)

    p_lu = sub.add_parser("lookup", help="Classify candidate task spec against verified traces")
    p_lu.add_argument("--goal", required=True)
    p_lu.add_argument("--context", default="")
    p_lu.add_argument("--accept", action="append", default=[])
    p_lu.add_argument("--allow", action="append", default=[])
    p_lu.add_argument("--access", default="read-only")
    p_lu.add_argument("--provider", default="")

    p_gd = sub.add_parser("guards", help="Lookup counterexample guards for target paths")
    p_gd.add_argument("--path", action="append", required=True)

    ns = ap.parse_args(argv)
    root = Path(ns.repo_root).resolve()
    idx = Path(ns.index_path).resolve() if ns.index_path else None
    if ns.cmd == "backfill":
        total = 0
        per_manifest: dict[str, int] = {}
        for mf in ns.manifest:
            mp = Path(mf)
            if not mp.is_absolute():
                mp = (root / mp).resolve()
            cnt = backfill_from_manifest(mp, root, index_path=idx)
            per_manifest[mp.name] = cnt
            total += cnt
        print(json.dumps({"ok": True, "indexedCount": total, "manifests": per_manifest,
                          "indexPath": str(idx or default_index_path(root))}, ensure_ascii=False))
        return 0
    if ns.cmd == "lookup":
        spec = {
            "goal": ns.goal,
            "context": ns.context,
            "acceptance": ns.accept,
            "allowed_paths": ns.allow,
            "access": ns.access,
            "provider": ns.provider,
        }
        print(json.dumps(lookup_reusable_trace(spec, root, index_path=idx), ensure_ascii=False))
        return 0
    if ns.cmd == "guards":
        print(json.dumps({"ok": True, "guards": lookup_counterexample_guards(ns.path)}, ensure_ascii=False))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
