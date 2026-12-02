#!/usr/bin/env python3
"""Bounded redacted empirical telemetry extractor for Devin sub-runs and ATIF exports."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.orch.contracts import TelemetryObservation, infer_task_class, now_utc_iso  # noqa: E402
from scripts.devin_atif_telemetry import parse_atif_file  # noqa: E402

KST = timezone(timedelta(hours=9))
DEFAULT_LIMIT = 500
MAX_SCAN_MULTIPLIER = 2
FRAC_RE = re.compile(r"\.(\d{6})\d+")
SECRET_RE = re.compile(
    r"(?i)(?:sk-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|AIza[0-9A-Za-z_-]{12,}"
    r"|xox[baprs]-[A-Za-z0-9-]{8,}|vck_[A-Za-z0-9_-]{8,}|AKIA[0-9A-Z]{12,}"
    r"|Bearer\s+[A-Za-z0-9._-]+|-----BEGIN[^-]*-----"
    r"|(?:api[_-]?key|token|secret|password)\s*[:=]\s*['\"]?[^\s'\"]+)"
)
MODEL_ALIASES = {"swe-2.1 max": "swe-2-1-max", "swe-2 max": "swe-2-max", "swe-2 flash max": "swe-2-flash-max"}
RATE_LIMIT_MARKERS = ("rate_limit", "ratelimit", "rate limit", "429", "quota", "cooldown")
DEDUPE_VERDICTS = frozenset({"PID_GONE_NO_VERDICT", "STOP_UNCONFIRMED", "DONE_STOP_UNCONFIRMED",
    "TIMEOUT_STOP_UNCONFIRMED", "CHANNEL_DONE_STOP_UNCONFIRMED", "EXITED_UNVERIFIED", "TIMEOUT_DONE"})
PREBOOT_STATES = frozenset({"PENDING", "DISPATCHING", "DRY_WAIT", "DRY_OK", "DRY_FAIL", "DEFERRED_PRE_REBOOT"})
FAILURE_VERDICTS = frozenset({"PARTIAL", "FAILED", "FAIL", "ERROR", "TIMEOUT", "EXITED_UNVERIFIED"})
DONE_VERDICTS = frozenset({"DONE", "CHANNEL_DONE", "PASS", "PASSED"})
INFRA_HOLD_MARKERS = ("user_hold", "user_polyai", "lease_scope", "scope_unproven", "transient_budget",
    "source_brief_changed", "wave_fenced", "model_lane_deferred", "cpu_wait", "cpu_peg",
    "dispatch_reserve", "cancelled", "canceled", "learning_intent_blocked", "auth_no_retry")

def redact_text(raw: Any, default: str = "", max_len: int = 96) -> str:
    text = str(raw or "").strip()
    return SECRET_RE.sub("[REDACTED]", text)[:max_len] if text else default

def normalize_model(raw: Any, default: str = "unknown") -> str:
    text = re.sub(r"\s*\(conversation\.export\)\s*$", "", redact_text(raw).lower()).strip()
    return default if not text else MODEL_ALIASES.get(text, text.replace(" ", "-"))

def parse_timestamp_utc(raw: Any) -> datetime | None:
    """Parse KST, ISO-8601, datetime, or epoch input as an aware UTC datetime."""
    if raw is None or isinstance(raw, bool): return None
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=timezone.utc) if raw.tzinfo is None else raw.astimezone(timezone.utc)
    if isinstance(raw, (int, float)):
        sec = float(raw) / 1000.0 if abs(float(raw)) > 1e12 else float(raw)
        try:
            return datetime.fromtimestamp(sec, tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
    text = str(raw).strip()
    if not text: return None
    if text.upper().endswith(" KST"):
        body = FRAC_RE.sub(r".\1", text[:-4].strip())
        for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
            try:
                return datetime.strptime(body, fmt).replace(tzinfo=KST).astimezone(timezone.utc)
            except ValueError:
                pass
    norm = FRAC_RE.sub(r".\1", text)
    if norm.upper().endswith(" UTC"):
        norm = norm[:-4].strip() + "+00:00"
    elif norm.endswith(("Z", "z")):
        norm = norm[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(norm)
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)

def duration_sec(start_raw: Any, end_raw: Any) -> float | None:
    start, end = parse_timestamp_utc(start_raw), parse_timestamp_utc(end_raw)
    diff = (end - start).total_seconds() if start and end else -1.0
    return round(diff, 3) if 0.0 <= diff <= 604800.0 else None

def iso_time(raw: Any, fallback_path: Path | None = None) -> str:
    parsed = parse_timestamp_utc(raw)
    if parsed is not None: return parsed.isoformat()
    try:
        if fallback_path is not None and fallback_path.exists():
            return datetime.fromtimestamp(fallback_path.stat().st_mtime, tz=timezone.utc).isoformat()
    except OSError:
        pass
    return now_utc_iso()

def decay_weight(delta_sec: Any, half_life_days: float = 14.0) -> float:
    """Exponential half-life weight for an age in seconds; future ages have weight one."""
    try:
        half_life = max(0.1, float(half_life_days))
        age = max(0.0, float(delta_sec))
    except (TypeError, ValueError):
        return 0.0
    return 0.5 ** (age / (86400.0 * half_life))

def half_life_weight(observed_at: Any, now_utc: Any = None, half_life_days: float = 14.0, *, delta_sec: Any = None) -> float:
    """Weight one observation by recency, accepting the same timestamp forms as the extractor."""
    if delta_sec is not None: return decay_weight(delta_sec, half_life_days)
    observed = parse_timestamp_utc(observed_at)
    now = parse_timestamp_utc(now_utc) if now_utc is not None else datetime.now(timezone.utc)
    if observed is None or now is None: return 0.0
    return decay_weight((now - observed).total_seconds(), half_life_days)

def read_json_dict(path: Path) -> dict[str, Any]:
    try:
        obj = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
    except Exception:
        return {}
    return obj if isinstance(obj, dict) else {}

def read_first_line(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()[0].strip()
    except Exception:
        return ""

def safe_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0

def normalize_access(raw: Any) -> str:
    text = str(raw or "read-only").strip().lower()
    if text.startswith("read"): return "read-only"
    return "edit" if text in ("write", "edit") else (text or "read-only")

def int_or_none(raw: Any) -> int | None:
    return int(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else None

def float_or_none(raw: Any) -> float | None:
    return float(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else None

def _state_label(state: str, verdict: str, runner_status: str) -> str:
    return state or verdict or runner_status.upper() or "UNKNOWN"

def classify_censor_kind(state: Any = "", reason: Any = "", verdict: Any = "", acceptance_status: Any = "",
                         accepted: Any = None, extra: Any = "", runner_status: Any = "") -> tuple[str, bool | None, str]:
    """Classify infra censoring before execution outcomes so non-runs are not fake failures."""
    st = str(state or "").strip().upper()
    ver = str(verdict or "").strip().upper()
    acs = str(acceptance_status or "").strip().upper()
    ro = str(runner_status or "").strip().lower()
    blob = f"{reason or ''} {extra or ''}".lower()
    label = _state_label(st, ver, ro)
    if any(k in blob for k in RATE_LIMIT_MARKERS) or ver in ("RATE_LIMITED", "DEFERRED_COOLDOWN", "RATE_LIMIT"):
        return "rate_limit", None, label
    if st in ("DELIVERY_UNKNOWN", "NEEDS_CONFIRM") or ver in DEDUPE_VERDICTS:
        return "dedupe_unknown", None, label
    if any(k in blob for k in ("dedupe", "delivery_unknown", "owner_exited", "no_json", "unconfirmed")):
        return "dedupe_unknown", None, label
    if st in PREBOOT_STATES or any(k in blob for k in ("reboot", "preboot", "bound_not_launched")):
        return "preboot", None, label
    if st in ("BLOCKED", "STOPPED") or any(k in blob for k in INFRA_HOLD_MARKERS):
        return "infra_hold", None, label
    if acs == "PASS" or accepted is True:
        return "none", True, label
    if acs == "FAIL" or ver in FAILURE_VERDICTS or ver.startswith("PARTIAL") or ro == "failed":
        return "none", False, label
    if st == "DONE" or ver in DONE_VERDICTS or ro == "passed":
        if acs in ("UNKNOWN", "NOT_RUN") and accepted is not True:
            return "none", None, label
        return "none", True, label
    if ro in ("running", "interrupted") or st in ("RUNNING", "DISPATCHING"):
        return "none", None, label
    return "none", (bool(accepted) if isinstance(accepted, bool) else None), label

classify_censor = classify_censor_kind

def extract_atif(export_path: Path | None) -> dict[str, Any]:
    if export_path is None or not export_path.is_file(): return {}
    try:
        parsed = parse_atif_file(export_path)
    except Exception:
        return {}
    return parsed if isinstance(parsed, dict) and parsed.get("ok") else {}

def load_dispatch_evidence(run_dir: Path, meta: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "dir": run_dir,
        "meta": meta if meta is not None else read_json_dict(run_dir / "meta.json"),
        "runner": read_json_dict(run_dir / "runner-output" / "run.json"),
        "stop": read_json_dict(run_dir / "dispatch-stop.json"),
        "admission": read_json_dict(run_dir / "admission.json"),
        "verdict": read_first_line(run_dir / "verdict.txt"),
        "atif": extract_atif(run_dir / "conversation.export"),
    }

def dispatch_key_from_brief(meta: dict[str, Any]) -> str:
    brief = str(meta.get("brief") or "").strip()
    return Path(brief.replace("\\", "/")).parent.name if brief else ""

def index_dispatch_runs(dispatch_runs_dir: Path | None) -> dict[str, tuple[Path, dict[str, Any]]]:
    """Index dispatch runs by the devin-sub run id encoded as the brief parent directory."""
    if dispatch_runs_dir is None or not dispatch_runs_dir.is_dir(): return {}
    try:
        entries = [d for d in dispatch_runs_dir.iterdir() if d.is_dir() and not d.name.startswith("_")]
    except OSError: return {}
    chosen: dict[str, tuple[Path, dict[str, Any], float, bool]] = {}
    for run_dir in entries:
        meta = read_json_dict(run_dir / "meta.json")
        key = dispatch_key_from_brief(meta)
        if not key: continue
        started = parse_timestamp_utc(meta.get("startedAt"))
        stamp = started.timestamp() if started else safe_mtime(run_dir)
        has_export = (run_dir / "conversation.export").is_file()
        prev = chosen.get(key)
        if prev is None or (has_export and not prev[3]) or (has_export == prev[3] and stamp > prev[2]):
            chosen[key] = (run_dir, meta, stamp, has_export)
    return {key: (value[0], value[1]) for key, value in chosen.items()}

def path_key(path: Path) -> str:
    try:
        return os.path.normcase(str(path.resolve()))
    except OSError:
        return os.path.normcase(str(path))

def is_inside_dir(path: Path, root: Path | None) -> bool:
    if root is None: return True
    try:
        return path.resolve().is_relative_to(root.resolve())
    except (OSError, ValueError):
        return False

def find_dispatch_for_sub(sub_id: str, sub_record: dict[str, Any], index: dict[str, tuple[Path, dict[str, Any]]],
                          dispatch_root: Path | None) -> tuple[Path, dict[str, Any]] | None:
    raw_dir = str(sub_record.get("runDir") or "").strip()
    if raw_dir:
        candidate = Path(raw_dir)
        if candidate.is_dir() and is_inside_dir(candidate, dispatch_root): return candidate, read_json_dict(candidate / "meta.json")
    return index.get(sub_id)

def list_value(raw: Any) -> list[str]:
    if not isinstance(raw, list): return []
    return [str(item) for item in raw if isinstance(item, str) and item.strip()]

def atif_metric_values(atif: dict[str, Any]) -> tuple[int | None, int | None, float | None]:
    metrics = atif.get("metrics") if isinstance(atif.get("metrics"), dict) else {}
    return int_or_none(atif.get("total_steps")), int_or_none(metrics.get("total_tokens")), float_or_none(metrics.get("cache_hit_pct"))

def pick_model(sub_record: dict[str, Any], meta: dict[str, Any], atif: dict[str, Any]) -> str:
    candidates = (sub_record.get("activeModel"), sub_record.get("modelArg"), atif.get("requested_model"), atif.get("agent_model"),
                  meta.get("model"), meta.get("requestedModel"), sub_record.get("requestedModel"), sub_record.get("modelSeen"))
    for candidate in candidates:
        model = normalize_model(candidate, "")
        if model: return model
    return "unknown"

def exec_seconds(start_raw: Any, end_raw: Any, runner: dict[str, Any]) -> float | None:
    elapsed = duration_sec(start_raw, end_raw)
    if elapsed is not None: return elapsed
    ms = runner.get("elapsedMs")
    return round(float(ms) / 1000.0, 3) if isinstance(ms, (int, float)) and not isinstance(ms, bool) and ms >= 0 else None

def build_sub_observation(sub_dir: Path, sub_record: dict[str, Any],
                          dispatch_entry: tuple[Path, dict[str, Any]] | None) -> TelemetryObservation:
    dd_dir, dd_meta = dispatch_entry if dispatch_entry else (None, {})
    dd = load_dispatch_evidence(dd_dir, dd_meta) if dd_dir else {"meta": {}, "runner": {}, "stop": {}, "admission": {}, "verdict": "", "atif": {}}
    runner, stop, admission, atif = dd["runner"], dd["stop"], dd["admission"], dd["atif"]
    verdict = str(sub_record.get("verdict") or dd["verdict"] or "")
    extra = f"{stop.get('reason', '')} {stop.get('status', '')} {admission.get('reason', '')}"
    censor, accepted, state = classify_censor_kind(sub_record.get("state"), sub_record.get("reason"), verdict,
                                                    sub_record.get("acceptanceStatus"), sub_record.get("accepted"), extra, runner.get("status"))
    access = normalize_access(sub_record.get("access"))
    paths = list_value(sub_record.get("allowedPaths"))
    title_hint = "research" if any(k in str(sub_record.get("title") or "").lower() for k in ("search", "research", "web")) else ""
    start_raw = sub_record.get("startedAt") or dd["meta"].get("startedAt") or runner.get("startedAt")
    end_raw = sub_record.get("endedAt") or runner.get("endedAt")
    steps, total_tokens, cache_pct = atif_metric_values(atif)
    model = pick_model(sub_record, dd["meta"], atif)
    acceptance = str(sub_record.get("acceptanceStatus") or "").upper()
    return TelemetryObservation(
        source_kind="devin_sub", agent_id=redact_text(f"devin:{model}"), model=redact_text(model, "unknown"),
        task_class=infer_task_class(access, paths, title_hint), access=access, n_allowed_paths=len(paths),
        state=redact_text(state, "UNKNOWN"), accepted=accepted, censor_kind=censor,
        exec_sec=exec_seconds(start_raw, end_raw, runner), queue_wait_sec=duration_sec(sub_record.get("createdAt"), start_raw),
        steps=steps, total_tokens=total_tokens, cache_hit_pct=cache_pct,
        hot_loop=bool(atif.get("hot_loop_detected", False)), error_loop=bool(atif.get("identical_error_loop", False)),
        duplicate_reads=int(atif.get("duplicate_reads") or 0), scope_drift_count=int(atif.get("scope_drift_count") or 0),
        unread_token_burn=int(atif.get("unread_token_burn") or 0),
        prior_support_used=bool(sub_record.get("priorSupportUsed") or sub_record.get("prior_support_used")),
        verifier_passed=(True if acceptance == "PASS" else (False if acceptance == "FAIL" else None)),
        loadout_id=redact_text(sub_record.get("loadoutId") or sub_record.get("loadout_id")) or None,
        observed_at_utc=iso_time(end_raw or start_raw or sub_record.get("updatedAt") or sub_record.get("createdAt"), sub_dir / "sub-run.json"),
    )

def build_dispatch_observation(run_dir: Path, meta: dict[str, Any] | None = None) -> TelemetryObservation:
    dd = load_dispatch_evidence(run_dir, meta)
    runner, stop, admission, atif = dd["runner"], dd["stop"], dd["admission"], dd["atif"]
    meta_admission = dd["meta"].get("admission") if isinstance(dd["meta"].get("admission"), dict) else {}
    access = normalize_access(admission.get("access") or meta_admission.get("access"))
    paths = list_value(admission.get("files") or meta_admission.get("files"))
    extra = f"{stop.get('reason', '')} {stop.get('status', '')} {admission.get('reason', '')}"
    censor, accepted, state = classify_censor_kind(runner.get("status"), "", dd["verdict"], "", None, extra, runner.get("status"))
    start_raw = dd["meta"].get("startedAt") or runner.get("startedAt")
    process_exit = runner.get("processExit") if isinstance(runner.get("processExit"), dict) else {}
    end_raw = runner.get("endedAt") or process_exit.get("observedAt")
    steps, total_tokens, cache_pct = atif_metric_values(atif)
    model = pick_model({}, dd["meta"], atif)
    return TelemetryObservation(
        source_kind="devin_dispatch", agent_id=redact_text(f"devin:{model}"), model=redact_text(model, "unknown"),
        task_class=infer_task_class(access, paths), access=access, n_allowed_paths=len(paths),
        state=redact_text(state, "UNKNOWN"), accepted=accepted, censor_kind=censor,
        exec_sec=exec_seconds(start_raw, end_raw, runner), steps=steps, total_tokens=total_tokens,
        cache_hit_pct=cache_pct, hot_loop=bool(atif.get("hot_loop_detected", False)),
        error_loop=bool(atif.get("identical_error_loop", False)), duplicate_reads=int(atif.get("duplicate_reads") or 0),
        scope_drift_count=int(atif.get("scope_drift_count") or 0), unread_token_burn=int(atif.get("unread_token_burn") or 0),
        observed_at_utc=iso_time(end_raw or start_raw, run_dir / "meta.json"),
    )

def default_roots() -> tuple[Path, Path]:
    home = Path(os.environ.get("USERPROFILE") or str(Path.home()))
    return home / "grokbot-tools" / "devin-sub" / "runs", home / "grokbot-tools" / "devin-dispatch" / "runs"

def sorted_dirs(root: Path) -> list[Path]:
    try:
        return sorted((d for d in root.iterdir() if d.is_dir() and not d.name.startswith("_")), key=safe_mtime, reverse=True)
    except OSError:
        return []

def collect_sub_observations(sub_root: Path, dispatch_root: Path | None, index: dict[str, tuple[Path, dict[str, Any]]],
                             limit: int) -> tuple[list[TelemetryObservation], set[str]]:
    observations: list[TelemetryObservation] = []
    used_dispatch: set[str] = set()
    if not sub_root.is_dir(): return observations, used_dispatch
    scan_cap = max(1, limit * MAX_SCAN_MULTIPLIER)
    for sub_dir in sorted_dirs(sub_root)[:scan_cap]:
        sub_record = read_json_dict(sub_dir / "sub-run.json")
        if not sub_record: continue
        sub_id = str(sub_record.get("id") or sub_dir.name)
        entry = find_dispatch_for_sub(sub_id, sub_record, index, dispatch_root)
        if entry is not None: used_dispatch.add(path_key(entry[0]))
        observations.append(build_sub_observation(sub_dir, sub_record, entry))
        if len(observations) >= limit: break
    return observations, used_dispatch

def collect_orphan_dispatch(dispatch_root: Path | None, sub_root: Path, limit_remaining: int,
                            used_dispatch: set[str]) -> list[TelemetryObservation]:
    if limit_remaining <= 0 or dispatch_root is None or not dispatch_root.is_dir(): return []
    observations: list[TelemetryObservation] = []
    for run_dir in sorted_dirs(dispatch_root):
        if len(observations) >= limit_remaining: break
        if path_key(run_dir) in used_dispatch: continue
        meta = read_json_dict(run_dir / "meta.json")
        parent_key = dispatch_key_from_brief(meta)
        if parent_key and (sub_root / parent_key / "sub-run.json").is_file(): continue
        observations.append(build_dispatch_observation(run_dir, meta))
    return observations

def observation_time_key(obs: TelemetryObservation) -> float:
    parsed = parse_timestamp_utc(obs.observed_at_utc)
    return parsed.timestamp() if parsed is not None else 0.0


def extract_devin_telemetry(sub_runs_dir: Path | str | None = None, dispatch_runs_dir: Path | str | None = None,
                            limit: int = DEFAULT_LIMIT, include_orphan_dispatch: bool = True) -> list[TelemetryObservation]:
    """Extract bounded redacted observations, joining sub-run records to dispatch/ATIF evidence."""
    default_sub, default_dispatch = default_roots()
    sub_root = Path(sub_runs_dir) if sub_runs_dir is not None else default_sub
    dispatch_root = Path(dispatch_runs_dir) if dispatch_runs_dir is not None else default_dispatch
    try:
        bounded_limit = max(0, int(limit))
    except (TypeError, ValueError):
        bounded_limit = DEFAULT_LIMIT
    if bounded_limit == 0:
        return []
    index = index_dispatch_runs(dispatch_root)
    observations, used = collect_sub_observations(sub_root, dispatch_root, index, bounded_limit)
    if include_orphan_dispatch:
        orphans = collect_orphan_dispatch(dispatch_root, sub_root, bounded_limit, used)
        observations = sorted(observations + orphans, key=observation_time_key, reverse=True)
    return observations[:bounded_limit]

extract_observations = extract_devin_telemetry
