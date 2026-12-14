#!/usr/bin/env python3
"""Redacted multi-agent telemetry collector and summarizer (stdlib-only, UTF-8 safe)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.orch.contracts import CENSOR_KINDS, TelemetryObservation, infer_task_class, now_utc_iso  # noqa: E402
from scripts.agy_desktop_session_patterns import (  # noqa: E402
    DEFAULT_MARKS as AGY_DEFAULT_MARKS,
    registrations as agy_registrations,
    transcript_stat as agy_transcript_stat,
)

try:
    from scripts.devin_atif_telemetry import parse_atif_file  # noqa: E402
except Exception:
    parse_atif_file = None  # type: ignore[assignment]

KST = timezone(timedelta(hours=9))
_FRAC_RE = re.compile(r"\.(\d{6})\d+")
_SECRET_RE = re.compile(
    r"(?i)(?:sk-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|AIza[0-9A-Za-z_-]{12,}"
    r"|xox[baprs]-[A-Za-z0-9-]{8,}|vck_[A-Za-z0-9_-]{8,}|AKIA[0-9A-Z]{12,}"
    r"|Bearer\s+[A-Za-z0-9._-]+|-----BEGIN[^-]*-----"
    r"|(?:api[_-]?key|token|secret|password)\s*[:=]\s*['\"]?[^\s'\"]+)"
)
_MUTATING_TOOLS = frozenset({"write", "edit", "write_file", "edit_file", "apply_patch", "replace_file_content", "multi_replace_file_content", "notebook_edit"})
_MODEL_ALIASES = {"swe-2.1 max": "swe-2-1-max", "swe-2 max": "swe-2-max", "swe-2 flash max": "swe-2-flash-max"}


def _redact_str(raw: Any, default: str = "", max_len: int = 96) -> str:
    text = str(raw or "").strip()
    return _SECRET_RE.sub("[REDACTED]", text)[:max_len] if text else default


def _normalize_model(raw: Any, default: str = "unknown") -> str:
    text = re.sub(r"\s*\(conversation\.export\)\s*$", "", _redact_str(raw, "").lower()).strip()
    return default if not text else _MODEL_ALIASES.get(text, text.replace(" ", "-"))


def parse_timestamp_utc(raw: Any) -> datetime | None:
    """Parse KST ('YYYY-MM-DD HH:MM:SS KST'), ISO-8601, or numeric epoch into UTC."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        sec = float(raw) / 1000.0 if abs(float(raw)) > 1e12 else float(raw)
        try:
            return datetime.fromtimestamp(sec, tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
    s = str(raw).strip()
    if not s:
        return None
    if s.upper().endswith(" KST"):
        body = _FRAC_RE.sub(r".\1", s[:-4].strip())
        for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
            try:
                return datetime.strptime(body, fmt).replace(tzinfo=KST).astimezone(timezone.utc)
            except ValueError:
                pass
    norm = _FRAC_RE.sub(r".\1", s)
    norm = (norm[:-4].strip() + "+00:00") if norm.upper().endswith(" UTC") else ((norm[:-1] + "+00:00") if norm.endswith(("Z", "z")) else norm)
    try:
        dt = datetime.fromisoformat(norm)
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _ts_iso(raw: Any, fallback_path: Path | None = None) -> str:
    dt = parse_timestamp_utc(raw)
    if dt is not None:
        return dt.isoformat()
    try:
        if fallback_path is not None and fallback_path.exists():
            return datetime.fromtimestamp(fallback_path.stat().st_mtime, tz=timezone.utc).isoformat()
    except OSError:
        pass
    return now_utc_iso()


def _dur_sec(start_raw: Any, end_raw: Any) -> float | None:
    s_dt, e_dt = parse_timestamp_utc(start_raw), parse_timestamp_utc(end_raw)
    diff = (e_dt - s_dt).total_seconds() if s_dt and e_dt else -1.0
    return round(diff, 3) if 0.0 <= diff <= 604800.0 else None


def _read_json(path: Path) -> dict[str, Any]:
    try:
        obj = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _iter_jsonl(path: Path) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return []
    out: list[dict[str, Any]] = []
    for ln in lines:
        if ln.strip():
            try:
                if isinstance((obj := json.loads(ln)), dict):
                    out.append(obj)
            except Exception:
                pass
    return out


def _extract_atif(export_path: Path | None) -> dict[str, Any]:
    if export_path is None or not export_path.is_file():
        return {}
    if callable(parse_atif_file):
        try:
            res = parse_atif_file(export_path)
            if isinstance(res, dict) and res.get("ok"):
                return res
        except Exception:
            pass
    data = _read_json(export_path)
    if not data:
        return {}
    steps = data.get("steps") if isinstance(data.get("steps"), list) else []
    fm = data.get("final_metrics") if isinstance(data.get("final_metrics"), dict) else {}
    pt, ct, ca = int(fm.get("total_prompt_tokens") or 0), int(fm.get("total_completion_tokens") or 0), int(fm.get("total_cached_tokens") or 0)
    if not pt and steps:
        for s in steps:
            m = s.get("metrics") or {} if isinstance(s, dict) else {}
            pt, ct, ca = pt + int(m.get("prompt_tokens") or 0), ct + int(m.get("completion_tokens") or 0), ca + int(m.get("cached_tokens") or 0)
    inp = pt + ca
    agent_m = (data.get("agent") or {}).get("model_name", "unknown") if isinstance(data.get("agent"), dict) else "unknown"
    return {"ok": True, "agent_model": agent_m, "total_steps": len(steps), "metrics": {"total_tokens": pt + ct, "cache_hit_pct": round(100.0 * ca / inp, 1) if inp > 0 else 0.0}}


def _classify_censor(state: str, reason: str, verdict: str, acc_st: str, accepted: Any, extra: str = "", ro_st: str = "") -> tuple[str, bool | None, str]:
    st, ver, acs = state.strip().upper(), verdict.strip().upper(), acc_st.strip().upper()
    rsn = f"{reason} {extra}".lower()
    codes = set(re.findall(r"(?:^|\bhttp(?:/\d(?:\.\d)?)?|\bstatus(?:_code)?|\bprovider)[\s:=_-]*(401|403|429)\b", rsn))
    if "429" in codes or any(k in rsn for k in ("rate_limit", "cooldown", "quota")) or ver in ("RATE_LIMITED", "DEFERRED_COOLDOWN", "RATE_LIMIT"):
        return "rate_limit", None, st or ver or "RATE_LIMITED"
    if (codes.intersection({"401", "403"})
            or re.search(r"(?:provider|transport|dispatch|runner|local|network)[ _-]+time(?:d[ _-]?)?out", rsn)
            or ver in ("PROVIDER_TIMEOUT", "AUTH_HOLD", "UNAUTHORIZED", "FORBIDDEN")):
        return "infra_hold", None, st or ver or "INFRA_HOLD"
    if st == "DELIVERY_UNKNOWN" or any(k in rsn for k in ("dedupe", "delivery_unknown", "owner_exited", "no_json", "unconfirmed")) or ver in ("PID_GONE_NO_VERDICT", "STOP_UNCONFIRMED", "DONE_STOP_UNCONFIRMED", "CHANNEL_DONE_STOP_UNCONFIRMED"):
        return "dedupe_unknown", None, st or ver or "DELIVERY_UNKNOWN"
    if st == "DEFERRED_PRE_REBOOT" or any(k in rsn for k in ("reboot", "preboot", "bound_not_launched")):
        return "preboot", None, st or "PREBOOT"
    if st in ("BLOCKED", "STOPPED") or any(k in rsn for k in ("user_hold", "user_polyai", "lease_scope", "transient_budget", "source_brief_changed", "wave_fenced", "model_lane_deferred", "cpu_wait", "dispatch_reserve", "cancelled", "canceled")):
        return "infra_hold", None, st or "INFRA_HOLD"
    if st in ("PENDING", "DRY_OK", "DRY_FAIL"):
        return "preboot", None, st
    if accepted is False or ver in ("PARTIAL", "FAILED", "FAIL", "ERROR", "EXITED_UNVERIFIED") or acs in ("FAIL", "FAILED", "REJECTED", "BLOCK") or ro_st == "failed":
        return "none", False, st or ver or "FAILED"
    if accepted is True or acs in ("PASS", "PASSED", "ACCEPTED", "VERIFIED"):
        return "none", True, st or ver or "DONE"
    if st == "DONE" or ver in ("DONE", "CHANNEL_DONE"):
        # Unverified DONE claims (including bare CLI exit=0 / ro_st=='passed') stay accepted=None.
        return "none", None, st or ver or "DONE"
    return "none", (bool(accepted) if isinstance(accepted, bool) else None), st or ver or "UNKNOWN"


def _index_dd_runs(dd_runs_dir: Path | None) -> dict[str, tuple[Path, dict[str, Any]]]:
    """Index devin-dispatch run dirs by Path(meta['brief']).parent.name."""
    index: dict[str, tuple[Path, dict[str, Any], float, bool]] = {}
    if dd_runs_dir is None or not dd_runs_dir.is_dir():
        return {}
    try:
        entries = [d for d in dd_runs_dir.iterdir() if d.is_dir() and not d.name.startswith("_")]
    except OSError:
        return {}
    for d in entries:
        meta = _read_json(d / "meta.json")
        brief = str(meta.get("brief") or "").strip()
        if not (key := Path(brief.replace("\\", "/")).parent.name if brief else ""):
            continue
        has_exp = (d / "conversation.export").is_file()
        dt = parse_timestamp_utc(meta.get("startedAt"))
        ts = dt.timestamp() if dt else d.stat().st_mtime
        prev = index.get(key)
        if prev is None or (has_exp and not prev[3]) or (has_exp == prev[3] and ts > prev[2]):
            index[key] = (d, meta, ts, has_exp)
    return {k: (v[0], v[1]) for k, v in index.items()}


def _build_devin_sub_obs(sub_dir: Path, sr: dict[str, Any], dd_entry: tuple[Path, dict[str, Any]] | None) -> TelemetryObservation:
    dd_dir, dd_meta = dd_entry if dd_entry else (None, {})
    vf = (dd_dir / "verdict.txt") if dd_dir else None
    ver_dd = vf.read_text(encoding="utf-8", errors="replace").splitlines()[0].strip() if vf and vf.is_file() else ""
    ro = _read_json(dd_dir / "runner-output" / "run.json") if dd_dir else {}
    stop, adm = (_read_json(dd_dir / "dispatch-stop.json"), _read_json(dd_dir / "admission.json")) if dd_dir else ({}, {})
    atif = _extract_atif(dd_dir / "conversation.export") if dd_dir else {}
    acc_st = str(sr.get("acceptanceStatus") or "")
    censor, accepted, state = _classify_censor(
        str(sr.get("state") or ""), str(sr.get("reason") or ""), str(sr.get("verdict") or ver_dd),
        acc_st, sr.get("accepted"), f"{stop.get('reason', '')} {stop.get('status', '')} {adm.get('reason', '')}", str(ro.get("status") or "").lower(),
    )
    model = _normalize_model(sr.get("activeModel") or sr.get("modelArg") or atif.get("requested_model") or atif.get("agent_model") or dd_meta.get("model") or sr.get("requestedModel") or sr.get("modelSeen"))
    access = str(sr.get("access") or "read-only").strip().lower()
    paths = [str(p) for p in (sr.get("allowedPaths") or []) if isinstance(p, str)]
    title_hint = "research" if any(k in str(sr.get("title") or "").lower() for k in ("search", "research", "web")) else ""
    start_raw, end_raw = (sr.get("startedAt") or dd_meta.get("startedAt") or ro.get("startedAt")), (sr.get("endedAt") or ro.get("endedAt"))
    exec_sec = _dur_sec(start_raw, end_raw)
    if exec_sec is None and isinstance(ro.get("elapsedMs"), (int, float)) and ro["elapsedMs"] >= 0:
        exec_sec = round(float(ro["elapsedMs"]) / 1000.0, 3)
    m = atif.get("metrics") if isinstance(atif.get("metrics"), dict) else {}
    return TelemetryObservation(
        source_kind="devin_sub", agent_id=_redact_str(f"devin:{model}"), model=_redact_str(model),
        task_class=infer_task_class(access, paths, title_hint), access=access, n_allowed_paths=len(paths),
        state=_redact_str(state, "UNKNOWN"), accepted=accepted, censor_kind=censor,
        exec_sec=exec_sec, queue_wait_sec=_dur_sec(sr.get("createdAt"), start_raw),
        steps=atif.get("total_steps"), total_tokens=m.get("total_tokens"), cache_hit_pct=m.get("cache_hit_pct"),
        hot_loop=bool(atif.get("hot_loop_detected", False)), error_loop=bool(atif.get("identical_error_loop", False)),
        duplicate_reads=int(atif.get("duplicate_reads") or 0), scope_drift_count=int(atif.get("scope_drift_count") or 0),
        unread_token_burn=int(atif.get("unread_token_burn") or 0),
        prior_support_used=bool(sr.get("priorSupportUsed") or sr.get("prior_support_used")),
        verifier_passed=(True if acc_st.upper() == "PASS" else (False if acc_st.upper() == "FAIL" else None)),
        loadout_id=_redact_str(sr.get("loadoutId") or sr.get("loadout_id"), "") or None,
        observed_at_utc=_ts_iso(end_raw or start_raw or sr.get("updatedAt") or sr.get("createdAt"), sub_dir / "sub-run.json"),
    )


def _collect_devin(limit: int, sub_runs_dir: Path | None, dd_runs_dir: Path | None) -> list[TelemetryObservation]:
    if limit <= 0 or sub_runs_dir is None or not sub_runs_dir.is_dir():
        return []
    dd_index = _index_dd_runs(dd_runs_dir)
    try:
        dirs = sorted((d for d in sub_runs_dir.iterdir() if d.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []
    out: list[TelemetryObservation] = []
    for d in dirs[:limit]:
        if not (sr := _read_json(d / "sub-run.json")):
            continue
        dd_entry = dd_index.get(str(sr.get("id") or d.name))
        if dd_entry is None and sr.get("runDir") and (cand := Path(str(sr["runDir"]))).is_dir():
            if dd_runs_dir is None or cand.resolve().is_relative_to(dd_runs_dir.resolve()):
                dd_entry = (cand, _read_json(cand / "meta.json"))
        out.append(_build_devin_sub_obs(d, sr, dd_entry))
    return out


def _verification_outcome(*containers: Any) -> bool | None:
    for container in containers:
        if not isinstance(container, dict):
            continue
        for key in ("verification", "verifier", "acceptance"):
            nested = container.get(key)
            if not isinstance(nested, dict):
                continue
            for field in ("accepted", "passed", "ok", "success"):
                if isinstance(nested.get(field), bool):
                    return nested[field]
            for field in ("status", "state", "verdict", "result"):
                value = str(nested.get(field) or "").strip().upper()
                if value in ("PASS", "PASSED", "ACCEPTED", "VERIFIED"):
                    return True
                if value in ("FAIL", "FAILED", "REJECTED"):
                    return False
        for key in ("accepted", "verifierPassed", "verifier_passed", "verificationPassed"):
            if isinstance(container.get(key), bool):
                return container[key]
    return None


def _codex_event(obj: dict[str, Any], st: dict[str, Any]) -> None:
    st["last_ts"], st["first_ts"] = (obj.get("timestamp") or st["last_ts"]), (st["first_ts"] or obj.get("timestamp"))
    t, p = obj.get("type"), obj.get("payload")
    verified = _verification_outcome(obj, p)
    if verified is not None:
        st["verifier_passed"] = verified
    if not isinstance(p, dict):
        return
    if t == "session_meta":
        st["model"] = _normalize_model(p.get("model"), st["model"])
        if isinstance(p.get("source"), dict) and "subagent" in p["source"]:
            st["source_kind"] = "codex_subagent"
    elif t == "turn_context":
        st["model"] = _normalize_model(p.get("model"), st["model"])
        sb = (p.get("sandbox_policy") or {}).get("type", "") if isinstance(p.get("sandbox_policy"), dict) else ""
        if sb in ("danger-full-access", "workspace-write"):
            st["access"] = "edit"
    elif t == "event_msg":
        et = p.get("type")
        if et == "task_started":
            st["starts"] += 1
        elif et == "task_complete":
            st["completes"] += 1
            if isinstance(p.get("duration_ms"), (int, float)):
                st["dur_ms"] = (st["dur_ms"] or 0.0) + float(p["duration_ms"])
        elif et == "token_count" and isinstance(p.get("info"), dict):
            tu = p["info"].get("total_token_usage") or {}
            if isinstance(tu, dict):
                st["tok_in"], st["tok_ca"] = int(tu.get("input_tokens") or st["tok_in"]), int(tu.get("cached_input_tokens") or st["tok_ca"])
                st["tok_tot"] = int(tu.get("total_tokens") or st["tok_tot"] or 0)
        elif et in ("error", "turn_aborted") and ("rate" in str(p.get("reason", "")).lower() or "429" in str(p.get("code", ""))):
            st["saw_rl"] = True
    elif t == "response_item" and p.get("type") in ("function_call", "custom_tool_call"):
        st["steps"] += 1
        if str(p.get("name") or "") in _MUTATING_TOOLS:
            st["access"] = "edit"


def _parse_codex_rollout(path: Path) -> TelemetryObservation | None:
    st: dict[str, Any] = {"model": "unknown", "access": "read-only", "source_kind": "codex", "first_ts": None, "last_ts": None, "dur_ms": None, "tok_in": 0, "tok_ca": 0, "tok_tot": None, "starts": 0, "completes": 0, "steps": 0, "saw_rl": False}
    for obj in _iter_jsonl(path):
        _codex_event(obj, st)
    if not st["first_ts"] and not st["steps"] and st["completes"] == 0:
        return None
    censor = "rate_limit" if st["saw_rl"] else ("none" if st["completes"] > 0 or st["starts"] == 0 else "infra_hold")
    completed = st["completes"] >= max(1, st["starts"])
    verifier_passed = st.get("verifier_passed")
    accepted = verifier_passed if censor == "none" else None
    return TelemetryObservation(
        source_kind=st["source_kind"], agent_id=_redact_str(f"codex:{st['model']}"), model=_redact_str(st["model"]),
        task_class=infer_task_class(st["access"], ()), access=st["access"],
        state=("RATE_LIMITED" if st["saw_rl"] else ("FAILED" if verifier_passed is False else ("DONE" if completed else "INCOMPLETE"))),
        accepted=accepted, censor_kind=censor, verifier_passed=verifier_passed,
        exec_sec=round(st["dur_ms"] / 1000.0, 3) if st["dur_ms"] is not None else _dur_sec(st["first_ts"], st["last_ts"]),
        steps=st["steps"] or None, total_tokens=st["tok_tot"],
        cache_hit_pct=round(100.0 * st["tok_ca"] / st["tok_in"], 1) if st["tok_in"] > 0 else None,
        observed_at_utc=_ts_iso(st["last_ts"] or st["first_ts"], path),
    )


def _collect_codex(limit: int, codex_dir: Path | None) -> list[TelemetryObservation]:
    if limit <= 0 or codex_dir is None or not codex_dir.is_dir():
        return []
    files = sorted(codex_dir.rglob("rollout-*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True) or sorted(codex_dir.rglob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    return [o for f in files[:limit] if (o := _parse_codex_rollout(f)) is not None]


def _parse_agy_transcript(path: Path) -> TelemetryObservation | None:
    model, access, first_ts, last_ts, tok_in, tok_out, tok_ca, steps = "unknown", "read-only", None, None, 0, 0, 0, 0
    saw_done = saw_err = saw_rl = hot_loop = False
    verifier_passed = None
    hashes: list[str] = []
    for obj in _iter_jsonl(path):
        verified = _verification_outcome(obj)
        if verified is not None:
            verifier_passed = verified
        ts = obj.get("created_at")
        first_ts, last_ts = (first_ts or ts), (ts or last_ts)
        st = str(obj.get("status") or "").upper()
        if st == "ERROR":
            saw_err = True
            saw_rl = saw_rl or any(k in str(obj.get("error") or "").lower() for k in ("429", "rate", "quota"))
        if obj.get("type") == "PLANNER_RESPONSE":
            steps += 1
            model = _normalize_model(obj.get("model"), model)
            tok_in, tok_out, tok_ca = tok_in + int(obj.get("input_tokens") or 0), tok_out + int(obj.get("output_tokens") or 0), tok_ca + int(obj.get("cache_read_tokens") or 0)
            saw_done = saw_done or (st == "DONE")
            for tc in (obj.get("tool_calls") or []):
                if isinstance(tc, dict):
                    nm = str(tc.get("name") or tc.get("function_name") or "").lower()
                    if nm in _MUTATING_TOOLS:
                        access = "edit"
                    hashes.append(hashlib.sha1(f"{nm}:{json.dumps(tc.get('arguments', ''), sort_keys=True, default=str)}".encode()).hexdigest()[:12])
                    hot_loop = hot_loop or (len(hashes) >= 3 and hashes[-1] == hashes[-2] == hashes[-3])
    if steps == 0 and not saw_err:
        return None
    censor = "rate_limit" if saw_rl else "none"
    if censor != "none":
        accepted = None
    elif verifier_passed is not None:
        accepted = verifier_passed
    elif saw_err and not saw_done:
        accepted = False
    else:
        accepted = None
    in_total = tok_in + tok_ca
    cache_pct = min(100.0, round(100.0 * tok_ca / in_total, 1)) if in_total > 0 else None
    tot_tok = (in_total + tok_out) if (in_total + tok_out) > 0 else None
    return TelemetryObservation(
        source_kind="agy", agent_id=_redact_str(f"agy:{model}"), model=_redact_str(model),
        task_class=infer_task_class(access, ()), access=access,
        state=("RATE_LIMITED" if saw_rl else ("FAILED" if verifier_passed is False else ("DONE" if saw_done else ("ERROR" if saw_err else "UNKNOWN")))),
        accepted=accepted, censor_kind=censor, verifier_passed=verifier_passed,
        exec_sec=_dur_sec(first_ts, last_ts), steps=steps or None,
        total_tokens=tot_tok,
        cache_hit_pct=cache_pct,
        hot_loop=hot_loop, observed_at_utc=_ts_iso(last_ts or first_ts, path),
    )


def _collect_agy(limit: int, agy_dir: Path | None, marks_dir: Path | None = None) -> list[TelemetryObservation]:
    if limit <= 0 or agy_dir is None or not agy_dir.is_dir():
        return []
    marks = Path(marks_dir) if marks_dir is not None else AGY_DEFAULT_MARKS
    try:
        conversations = sorted(set(agy_registrations(marks)))
    except OSError:
        return []
    registered: list[tuple[int, Path]] = []
    for conversation in conversations:
        path = info = None
        for brain_root in (agy_dir, agy_dir / "brain"):
            try:
                path, info = agy_transcript_stat(brain_root, conversation)
                break
            except OSError:
                continue
        if path is None or info is None:
            continue
        registered.append((info.st_mtime_ns, path))
    registered.sort(key=lambda row: row[0], reverse=True)
    return [o for _mtime, f in registered[:limit] if (o := _parse_agy_transcript(f)) is not None]


def load_observations_jsonl(path: Path) -> list[TelemetryObservation]:
    """Load and sanitize TelemetryObservation records from a UTF-8 JSONL file."""
    out: list[TelemetryObservation] = []
    for raw in _iter_jsonl(Path(path)):
        obs = TelemetryObservation.from_dict(raw)
        obs.agent_id, obs.model = _redact_str(obs.agent_id, "unknown"), _redact_str(obs.model, "unknown")
        obs.task_class, obs.state = _redact_str(obs.task_class, "analysis_readonly"), _redact_str(obs.state, "UNKNOWN")
        obs.censor_kind = obs.censor_kind if obs.censor_kind in CENSOR_KINDS else "none"
        obs.loadout_id = _redact_str(obs.loadout_id) or None if obs.loadout_id is not None else None
        out.append(obs)
    return out


def collect_multi_agent_telemetry(
    limit_devin: int = 500, limit_codex: int = 40, limit_agy: int = 60, *,
    sub_runs_dir: Path | None = None, dd_runs_dir: Path | None = None,
    codex_dir: Path | None = None, agy_dir: Path | None = None, agy_marks_dir: Path | None = None,
) -> list[TelemetryObservation]:
    """Collect redacted observations across Devin, Codex, and registered Antigravity stores."""
    home = Path(os.environ.get("USERPROFILE") or str(Path.home()))
    s_dir = sub_runs_dir if sub_runs_dir is not None else (home / "grokbot-tools" / "devin-sub" / "runs")
    d_dir = dd_runs_dir if dd_runs_dir is not None else (home / "grokbot-tools" / "devin-dispatch" / "runs")
    c_dir = codex_dir if codex_dir is not None else (Path(os.environ["CODEX_HOME"]) / "sessions" if os.environ.get("CODEX_HOME") else home / ".codex" / "sessions")
    a_dir = agy_dir if agy_dir is not None else (home / ".gemini" / "antigravity" / "brain")
    return _collect_devin(limit_devin, s_dir, d_dir) + _collect_codex(limit_codex, c_dir) + _collect_agy(limit_agy, a_dir, agy_marks_dir)


def _quantile(sorted_vals: list[float], q: float) -> float | None:
    if not sorted_vals:
        return None
    pos = (len(sorted_vals) - 1) * q
    lo, hi = int(pos), min(int(pos) + 1, len(sorted_vals) - 1)
    return round(sorted_vals[lo] * (1.0 - (pos - lo)) + sorted_vals[hi] * (pos - lo), 3)


def _agg_bucket(rows: list[TelemetryObservation]) -> dict[str, Any]:
    censored = sum(1 for r in rows if r.censor_kind != "none")
    accepted = sum(1 for r in rows if r.censor_kind == "none" and r.accepted is True)
    rejected = sum(1 for r in rows if r.censor_kind == "none" and r.accepted is False)
    durs = sorted(float(r.exec_sec) for r in rows if r.exec_sec is not None)
    caches = [float(r.cache_hit_pct) for r in rows if r.cache_hit_pct is not None]
    toks = [float(r.total_tokens) for r in rows if r.total_tokens is not None]
    c_counts: dict[str, int] = {}
    for r in rows:
        c_counts[r.censor_kind] = c_counts.get(r.censor_kind, 0) + 1
    return {
        "total": len(rows), "censored": censored, "uncensored": len(rows) - censored, "accepted": accepted, "rejected": rejected,
        "acceptance_rate": round(accepted / (accepted + rejected), 4) if (accepted + rejected) > 0 else None,
        "censor_counts": c_counts, "dur_p50_sec": _quantile(durs, 0.50), "dur_p90_sec": _quantile(durs, 0.90),
        "cache_mean": round(sum(caches) / len(caches), 2) if caches else None,
        "tokens_mean": round(sum(toks) / len(toks), 1) if toks else None,
    }


def summarize_observations(obs: list[TelemetryObservation]) -> dict[str, Any]:
    """Compute per-agent, per-model, censoring, duration, cache, and token summaries."""
    by_agent: dict[str, list[TelemetryObservation]] = {}
    by_model: dict[str, list[TelemetryObservation]] = {}
    for item in obs:
        by_agent.setdefault(item.agent_id, []).append(item)
        by_model.setdefault(item.model, []).append(item)
    return {**_agg_bucket(obs), "by_agent": {k: _agg_bucket(v) for k, v in sorted(by_agent.items())}, "by_model": {k: _agg_bucket(v) for k, v in sorted(by_model.items())}}
