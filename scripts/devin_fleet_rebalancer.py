"""ATIF-aware Devin fleet health triage, context compaction, and safe replacement."""
from __future__ import annotations

import argparse
from collections import deque
from contextlib import ExitStack
from functools import wraps
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
TOOLS_SUB = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "grokbot-tools" / "devin-sub"
TOOLS_RUNS = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "grokbot-tools" / "devin-dispatch" / "runs"

for _p in (str(SCRIPTS_DIR), str(TOOLS_SUB)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import central_exec_coordinator as coord  # noqa: E402
import devin_atif_telemetry as atif  # noqa: E402
import devin_context_reset_plan as reset_plan  # noqa: E402
import devin_orch_router as router  # noqa: E402
import devin_sol_evidence_packet as pkt  # noqa: E402
from devin_free_model_policy import managed_model_id  # noqa: E402

try:
    import devin_sub as ds  # noqa: E402
except ImportError:
    ds = None  # type: ignore[assignment]

try:
    from build_error_mitigator import classify_spring_cycle_failure
except ImportError:
    classify_spring_cycle_failure = None

LIVE_STATES = frozenset({"PENDING", "QUEUED", "DISPATCHING", "RUNNING"})
TERMINAL_STATES = frozenset({"DONE", "FAILED", "EXITED_UNVERIFIED", "BLOCKED", "STOPPED", "NEEDS_CONFIRM", "CANCELLED"})
SPRING_RECOVERY_HINTS = {
    "gradle_lock_busy": "Check the Gradle lock owner before one retry.",
    "compile_error": "Fix the first compiler error before rebuilding.",
    "port_in_use": "Check agent_port_lease.py owner-of and select a fresh isolated port.",
    "stale_jar_mismatch": "Check artifact identity with build_freshness_probe.py before launching.",
    "jvm_startup_crash": "Inspect the first owned JVM startup error before restarting.",
    "health_timeout": "Check the owned JVM and readiness log before rerunning isolated smoke.",
}
PROVIDER_HTTP_STOP = re.compile(
    r"\b(?:https?(?:/\d+(?:\.\d+)?|[ _-]?(?:status|error))?|"
    r"status(?:[ _-]?code)?|response(?:[ _-]code)?)"
    r"[\s\"':=_(-]+(401|403|429)\b|"
    r"\b(401)(?=\s+unauthorized)|\b(403)(?=\s+forbidden)|\b(429)(?=\s+too many requests)",
    re.IGNORECASE,
)


def _utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_pid_alive(pid: Any) -> bool:
    if pid is None:
        return False
    try:
        pid_i = int(pid)
    except (TypeError, ValueError):
        return False
    if pid_i <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid_i)
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
                return bool(ok and code.value == 259)
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid_i, 0)
        return True
    except OSError:
        return False


def _normalized_cache_pct(metrics: dict[str, Any]) -> float:
    prompt = float(metrics.get("prompt_tokens") or 0)
    cached = float(metrics.get("cached_tokens") or 0)
    if prompt <= 0:
        return float(metrics.get("cache_hit_pct") or 100.0)
    if cached <= prompt:
        return round(min(100.0, (cached / prompt) * 100.0), 1)
    return round(float(metrics.get("cache_hit_pct") or 0.0), 1)


def _dispatch_state_path() -> Path:
    return TOOLS_RUNS.parent / "state.json"


def _locate_via_devin_sub_ledger(
    run_id: str,
    sub_runs_dir: Path | None = None,
    dispatch_state: Path | None = None,
) -> Path | None:
    """O(1) ledger lookup: devin-sub/runs/<id>/sub-run.json -> runDir /
    dispatchReceipt.hash -> devin-dispatch/state.json runs[hash].runDir."""
    sub_runs = Path(sub_runs_dir) if sub_runs_dir else TOOLS_SUB / "runs"
    rec_f = sub_runs / run_id / "sub-run.json"
    if not rec_f.is_file():
        return None
    try:
        rec = json.loads(rec_f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(rec, dict) or rec.get("id") != run_id:
        return None
    rd = str(rec.get("runDir") or "").strip()
    if rd:
        exp = Path(rd) / "conversation.export"
        if exp.is_file():
            return exp
    receipt = rec.get("dispatchReceipt")
    h = str(receipt.get("hash") or "").strip() if isinstance(receipt, dict) else ""
    if h:
        state_f = Path(dispatch_state) if dispatch_state else _dispatch_state_path()
        try:
            st = json.loads(state_f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            st = {}
        runs = st.get("runs") if isinstance(st, dict) else None
        entry = runs.get(h) if isinstance(runs, dict) else None
        if isinstance(entry, dict):
            erd = str(entry.get("runDir") or "").strip()
            if erd:
                exp = Path(erd) / "conversation.export"
                if exp.is_file():
                    return exp
    return None


_RUNS_INDEX_TTL_SEC = 60.0
_RUNS_INDEX_CACHE: dict[str, tuple[float, dict[str, Path]]] = {}


def _dispatch_runs_index(base: Path, ttl_sec: float = _RUNS_INDEX_TTL_SEC) -> dict[str, Path]:
    """name -> dir index of run dirs under base, archive-aware.

    Follows _archive subtrees to depth<=3 (_archive/<lane>/<run-dir>) and is
    TTL-cached per base path so a triage pass pays one scan instead of one
    per worker. Replaces the old 40-newest-dirs blind cutoff.
    """
    key = os.path.normcase(str(base))
    now = time.monotonic()
    hit = _RUNS_INDEX_CACHE.get(key)
    if hit and (now - hit[0]) < ttl_sec:
        return hit[1]
    idx: dict[str, Path] = {}
    try:
        children = [p for p in base.iterdir() if p.is_dir()]
    except OSError:
        children = []
    for sub in children:
        idx.setdefault(sub.name, sub)
        if sub.name != "_archive":
            continue
        frontier = [sub]
        for _depth in range(3):
            nxt: list[Path] = []
            for parent in frontier:
                try:
                    for p in parent.iterdir():
                        if p.is_dir():
                            idx.setdefault(p.name, p)
                            nxt.append(p)
                except OSError:
                    continue
            if not nxt:
                break
            frontier = nxt
    _RUNS_INDEX_CACHE[key] = (now, idx)
    return idx


def _dir_mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def locate_atif_export(
    status_row: dict[str, Any],
    runs_dir: Path | None = None,
    *,
    sub_runs_dir: Path | None = None,
    dispatch_state: Path | None = None,
) -> Path | None:
    """Resolve conversation.export path: status row run_dir keys first, then
    the O(1) devin-sub ledger, then the archive-aware runs directory index."""
    for key in ("devin_run_dir", "runDir", "run_dir"):
        raw = str(status_row.get(key) or "").strip()
        if raw:
            cand = Path(raw) / "conversation.export"
            if cand.is_file():
                return cand
    run_id = str(status_row.get("run_id") or "").strip()
    if not run_id:
        return None
    via_ledger = _locate_via_devin_sub_ledger(
        run_id, sub_runs_dir=sub_runs_dir, dispatch_state=dispatch_state)
    if via_ledger is not None:
        return via_ledger
    base = runs_dir or TOOLS_RUNS
    if not base.is_dir():
        return None
    matches = [p for name, p in _dispatch_runs_index(base).items() if run_id in name]
    for sub in sorted(matches, key=_dir_mtime, reverse=True):
        cand = sub / "conversation.export"
        if cand.is_file():
            return cand
    return None


def _locate_live_run_dir(status_row: dict[str, Any], runs_dir: Path | None = None, *, sub_runs_dir: Path | None = None, dispatch_state: Path | None = None) -> Path | None:
    for key in ("devin_run_dir", "runDir", "run_dir"):
        raw = str(status_row.get(key) or "").strip()
        if raw and Path(raw).is_dir():
            return Path(raw)
    run_id = str(status_row.get("run_id") or "").strip()
    if not run_id:
        return None
    sub_runs = Path(sub_runs_dir) if sub_runs_dir else TOOLS_SUB / "runs"
    rec_f = sub_runs / run_id / "sub-run.json"
    if rec_f.is_file():
        try:
            rec = json.loads(rec_f.read_text(encoding="utf-8-sig"))
            rd = str(rec.get("runDir") or "").strip()
            if rd and Path(rd).is_dir():
                return Path(rd)
            h = str((rec.get("dispatchReceipt") or {}).get("hash") or "").strip()
            if h:
                st_f = Path(dispatch_state) if dispatch_state else _dispatch_state_path()
                st = json.loads(st_f.read_text(encoding="utf-8-sig"))
                erd = str(((st.get("runs") or {}).get(h) or {}).get("runDir") or "").strip()
                if erd and Path(erd).is_dir():
                    return Path(erd)
        except (OSError, ValueError, TypeError):
            pass
    base = runs_dir or TOOLS_RUNS
    if base.is_dir():
        matches = [p for name, p in _dispatch_runs_index(base).items() if run_id in name]
        if matches:
            return sorted(matches, key=_dir_mtime, reverse=True)[0]
    return None


def _spring_failure_class(text, exit_code=None):
    if not classify_spring_cycle_failure:
        return None
    try:
        failure_class = classify_spring_cycle_failure(text, exit_code=exit_code).get("failureClass")
        return failure_class if failure_class in SPRING_RECOVERY_HINTS else None
    except Exception:
        # An optional diagnostic must never decide whether fleet recovery can run.
        return None


def _atif_tool_observations(step):
    observation = step.get("observation")
    if isinstance(observation, dict) and isinstance(observation.get("results"), list):
        yield from observation["results"]
        return
    calls = step.get("tool_calls") or []
    for call in calls:
        if isinstance(call, dict):
            result = next((call[key] for key in atif._TC_ERROR_KEYS if call.get(key)), None)
            if result is not None:
                yield result
            elif len(calls) == 1:
                yield atif._first_text(step, atif._STEP_OBS_KEYS)
    if not calls and step.get("source") == "tool" and observation:
        yield observation


def _atif_spring_signals(export):
    """Keep only an allowlisted diagnosis and a normalized provider stop code."""
    trace = atif._read_json_dict(export) or {}
    recent = deque(maxlen=24)
    for step in trace.get("steps") or ():
        if not isinstance(step, dict) or step.get("source") not in ("agent", "tool"):
            continue
        for observation in _atif_tool_observations(step):
            if isinstance(observation, dict):
                text = atif._first_text(observation, ("content", "stderr", "stdout", "error", "message", "output"))
                code = next((observation[key] for key in ("httpStatus", "http_status", "statusCode", "status_code", "exit_code")
                             if type(observation.get(key)) is int), None)
            else:
                text, code = observation if isinstance(observation, str) else "", None
            if code in reset_plan.STOP_CODES:
                return {"atif_provider_stop": f"http_{code}"}
            stop = PROVIDER_HTTP_STOP.search(text)
            if stop:
                return {"atif_provider_stop": f"http_{next(code for code in stop.groups() if code)}"}
            if text or code is not None:
                recent.append((text[:4096], code))
    if len(recent) < 2:
        return {}
    last = _spring_failure_class(*recent[-1])
    if last and last == _spring_failure_class(*recent[-2]):
        return {"spring_failure_class": last}
    return {}


def read_atif_telemetry(status_row: dict[str, Any], runs_dir: Path | None = None, stall_sec: float = 300.0,
                        pid_alive_fn: Callable[[Any], bool] | None = None) -> dict[str, Any] | None:
    exp = locate_atif_export(status_row, runs_dir=runs_dir)
    export_present = bool(exp)
    unparseable_err: str | None = None
    if exp:
        parsed = atif.parse_atif_file(exp, stall_threshold_sec=stall_sec)
        if parsed.get("ok"):
            metrics = parsed.get("metrics") or {}
            parsed["normalized_cache_pct"] = (metrics["cached_prompt_pct"]
                                               if "cached_prompt_pct" in metrics
                                               else _normalized_cache_pct(metrics))
            parsed["export_path"] = str(exp)
            parsed["export_present"] = True
            parsed["deferred_export"] = False
            parsed.update(_atif_spring_signals(exp))
            return parsed
        unparseable_err = str(parsed.get("error") or "unparseable_export")

    def _probe_alive() -> bool | None:
        if status_row.get("pid") is None:
            return None
        probe = pid_alive_fn or _safe_pid_alive
        try:
            return bool(probe(status_row.get("pid")))
        except Exception:
            return None

    state = str(status_row.get("state") or "").upper()
    if state in LIVE_STATES:
        rdir = _locate_live_run_dir(status_row, runs_dir=runs_dir)
        if rdir:
            for rel in ("runner-output/command.live.log", "stdout.txt"):
                lf = rdir / rel
                if lf.is_file():
                    idle = max(0.0, time.time() - lf.stat().st_mtime)
                    return {
                        "ok": unparseable_err is None,
                        "source": "live_log_mtime",
                        "total_steps": 0,
                        "metrics": {},
                        "normalized_cache_pct": None,
                        "hot_loop_detected": False,
                        "idle_seconds": round(idle, 1),
                        "export_path": str(lf),
                        "export_present": export_present,
                        "deferred_export": not export_present,
                        "process_alive": _probe_alive(),
                        **({"error": unparseable_err} if unparseable_err else {}),
                    }
    if exp:
        idle = max(0.0, time.time() - exp.stat().st_mtime) if exp.is_file() else 0.0
        return {
            "ok": False,
            "source": "conversation.export",
            "total_steps": 0,
            "metrics": {},
            "normalized_cache_pct": None,
            "hot_loop_detected": False,
            "idle_seconds": round(idle, 1),
            "export_path": str(exp),
            "export_present": True,
            "deferred_export": False,
            "process_alive": _probe_alive(),
            "error": unparseable_err or "unparseable_export",
        }
    return None


def _check_pollution_signals(
    tel: dict[str, Any] | None,
    *,
    is_live: bool,
    stall_sec: float,
    step_limit: int,
    token_limit: int,
    cache_min_pct: float,
    process_alive: bool | None = None,
) -> list[str]:
    if not tel:
        return []
    signals: list[str] = []
    if tel.get("hot_loop_detected"):
        signals.append("hot_loop_detected")
    def _fnum(val: Any, default: float = 0.0) -> float:
        if val is None or isinstance(val, bool):
            return default
        try:
            fval = float(val)
        except (TypeError, ValueError, OverflowError):
            return default
        return fval if fval == fval and abs(fval) < 1e15 else default

    idle = max(0.0, _fnum(tel.get("idle_seconds"), 0.0))
    steps = max(0, int(_fnum(tel.get("total_steps"), 0.0)))
    export_present = tel.get("export_present")
    if export_present is None:
        export_present = tel.get("source") != "live_log_mtime"
    if process_alive is None:
        process_alive = tel.get("process_alive")
    deferred_export = bool(is_live and steps == 0 and export_present is False and process_alive is True)
    if is_live and ((idle > stall_sec and not deferred_export) or (deferred_export and idle > max(stall_sec * 2.5, 900.0))):
        signals.append(f"live_stall_{int(idle)}s")
    if steps >= step_limit:
        signals.append(f"step_bloat_{steps}")
    prompt_tok = max(0, int(_fnum((tel.get("metrics") or {}).get("prompt_tokens"), 0.0)))
    if prompt_tok >= token_limit:
        signals.append(f"token_bloat_{prompt_tok}")
    raw_cache = tel.get("normalized_cache_pct")
    norm_cache = _fnum(raw_cache, -1.0) if raw_cache is not None else None
    if steps >= 25 and norm_cache is not None and 0.0 <= norm_cache < cache_min_pct:
        signals.append(f"cache_drop_{norm_cache}pct")
    return signals


def _read_archived_receipt(run_id: str, runs_dir: Path | None = None, *, sub_runs_dir: Path | None = None) -> dict[str, Any]:
    """Read local receipt/result JSON read-only from cold run dirs without mutating state."""
    if not run_id:
        return {}
    candidates: list[Path] = []
    if sub_runs_dir is not None:
        candidates.append(Path(sub_runs_dir) / run_id / "result.json")
    if runs_dir is not None:
        candidates.append(Path(runs_dir) / run_id / "result.json")
    else:
        candidates.append(TOOLS_SUB / "runs" / run_id / "result.json")
    for p in candidates:
        try:
            if p.is_file():
                obj = json.loads(p.read_text(encoding="utf-8", errors="replace"))
                if isinstance(obj, dict):
                    return obj
        except (OSError, ValueError):
            continue
    return {}


def _provider_stop_reason(row: dict[str, Any]) -> str | None:
    stop = reset_plan.decide(row).get("reallocationRecommendation")
    return stop["reason"] if stop else None


def evaluate_worker_health(
    worker: dict[str, Any],
    status_row: dict[str, Any] | None = None,
    telemetry: dict[str, Any] | None = None,
    *,
    receipt_row: dict[str, Any] | None = None,
    stall_sec: float = 300.0,
    step_limit: int = 95,
    token_limit: int = 2_500_000,
    cache_min_pct: float = 45.0,
    pid_alive_fn: Callable[[Any], bool] = _safe_pid_alive,
) -> dict[str, Any]:
    """Classify worker health, receipt/snapshot conflicts, and deterministic next action."""
    s = status_row if isinstance(status_row, dict) else {}
    r_rec = receipt_row if isinstance(receipt_row, dict) else {}
    wid = str(worker.get("worker") or worker.get("title") or "")
    run_id = str(worker.get("run_id") or s.get("run_id") or r_rec.get("run_id") or "")
    if worker.get("executor") == "sol62_fallback" and worker.get("stage") == "SOL_DELIVERY_HOLD":
        return {
            "worker": wid, "run_id": run_id, "state": worker.get("state") or "DELIVERY_UNKNOWN",
            "action": "RECONCILE_DELIVERY", "signals": ["sol_delivery_unreconciled"],
            "retrySafe": False, "readyToRespawn": False, "pidAlive": None,
            "reason": worker.get("reason") or "sol_delivery_unreconciled",
            "snapshotDrift": False, "receiptConflict": False,
        }
    replacement_stop = worker.get("replacementStopReason")
    sol_stop = None
    if worker.get("executor") == "sol62_fallback" and worker.get("terminal") and worker.get("accepted") is not True:
        sol_stop = _provider_stop_reason(worker) or _provider_stop_reason(worker.get("solFallback") or {})
    atif_stop = (telemetry or {}).get("atif_provider_stop")
    recorded_stop = replacement_stop or sol_stop or (r_rec and _provider_stop_reason(r_rec)) or atif_stop
    if not recorded_stop and not run_id and str(worker.get("stage") or "").upper() == "READY" and (
        "jobId" in worker or "after" in worker or "dependsOn" in worker or "depends_on" in worker or "repairs" in worker
    ):
        return {
            "worker": wid, "run_id": "", "state": "READY",
            "action": "WAIT_IN_FLIGHT", "signals": ["awaiting_upstream_dependency"],
            "retrySafe": False, "readyToRespawn": False, "pidAlive": None,
            "reason": "awaiting_upstream_dependency", "snapshotDrift": False, "receiptConflict": False,
        }
    route = router.classify_failure_action(worker, s)
    if route["action"] == "HOLD_STATUS_UNOBSERVED" and not recorded_stop:
        return {
            "worker": wid, "run_id": run_id, "state": "UNKNOWN",
            "action": route["action"], "signals": [], "retrySafe": False,
            "readyToRespawn": False, "pidAlive": None, "reason": route["reason"],
            "snapshotDrift": False, "receiptConflict": False,
        }
    manifest_state = str(worker.get("state") or "").upper()
    manifest_accepted = bool(worker.get("accepted")) if "accepted" in worker else None
    live_state = str(s.get("state") or "").upper()
    rec_state = str(r_rec.get("state") or "").upper()
    state = "BLOCKED" if replacement_stop else live_state or rec_state or manifest_state or "UNKNOWN"
    accepted = bool(s.get("accepted") if "accepted" in s else (r_rec.get("accepted") if "accepted" in r_rec else worker.get("accepted")))
    acc_status = str(s.get("acceptanceStatus") or r_rec.get("acceptanceStatus") or worker.get("acceptanceStatus") or "").upper()
    reason = str(worker.get("reason") if sol_stop else (s.get("reason") or r_rec.get("reason") or worker.get("reason") or ""))
    verdict = str(s.get("verdict") or r_rec.get("verdict") or "").upper()
    pid = s.get("pid", worker.get("pid"))
    alive = pid_alive_fn(pid)

    snapshot_drift = bool(manifest_state and live_state and (manifest_state != live_state or (manifest_accepted is not None and manifest_accepted != accepted)))
    receipt_conflict = bool(
        (manifest_accepted is True and live_state in ("FAILED", "BLOCKED", "STOPPED", "DELIVERY_UNKNOWN"))
        or (s.get("accepted") is True and rec_state in ("FAILED", "BLOCKED") and r_rec.get("accepted") is False)
        or (r_rec.get("accepted") is True and live_state == "DONE" and s.get("accepted") is False and acc_status in ("FAIL", "ERROR"))
    )

    def _clean_tel(obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: _clean_tel(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [_clean_tel(v) for v in obj]
        if isinstance(obj, float) and (obj != obj or abs(obj) >= 1e15):
            return None
        return obj

    tel_clean = _clean_tel(telemetry) if telemetry is not None else None

    def _attach_hazard(item: dict[str, Any]) -> dict[str, Any]:
        if item["action"] in ("RECOMMEND_COMPACT_REPLACE", "COMPACT_AND_RESPAWN"):
            signals = item.get("signals") or ()
            alternative = _loop_alternative(signals)
            if alternative:
                item["alternative"] = alternative
            diagnosis = (tel_clean or {}).get("spring_failure_class")
            if not diagnosis and any(signal.startswith("identical_error_loop_") for signal in signals):
                diagnosis = _spring_failure_class(reason[:4096])
            if diagnosis in SPRING_RECOVERY_HINTS:
                item["springFailureClass"] = diagnosis
        try:
            if str(ROOT) not in sys.path:
                sys.path.insert(0, str(ROOT))
            from scripts.orch.dyn import resilience_governor as _gov
            fdiag = _gov.classify_failure({**worker, **s, "reason": item.get("reason") or reason}, telemetry=tel_clean, pid_alive=alive)
            item.setdefault("failureClass", fdiag["failureClass"])
            if fdiag.get("retryAfterSec") is not None:
                item.setdefault("retryAfterSec", fdiag["retryAfterSec"])
            if fdiag.get("resetAtUtc"):
                item.setdefault("resetAtUtc", fdiag["resetAtUtc"])
        except Exception:
            pass
        try:
            if str(ROOT) not in sys.path:
                sys.path.insert(0, str(ROOT))
            from scripts.orch.dyn.bridges import enrich_rebalance_health
            return enrich_rebalance_health(worker, s, item, telemetry=tel_clean)
        except (ImportError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            return item

    def _finish(item: dict[str, Any]) -> dict[str, Any]:
        item["snapshotDrift"] = snapshot_drift
        item["receiptConflict"] = receipt_conflict
        return _attach_hazard(item)

    try:
        _pt_raw = float((tel_clean or {}).get("metrics", {}).get("prompt_tokens") or 0)
        _ctx_tok = int(_pt_raw) if _pt_raw == _pt_raw and abs(_pt_raw) < 1e15 else 0
    except (TypeError, ValueError, OverflowError):
        _ctx_tok = 0

    reset_verdict = reset_plan.decide({
        **s,
        "previousRunId": run_id,
        "reason": reason or verdict,
        "context_tokens": _ctx_tok,
        "repeated_errors": int(bool((tel_clean or {}).get("hot_loop_detected"))) * 2,
        "telemetry": tel_clean,
    })

    stop = reset_verdict.get("reallocationRecommendation") or {}
    stop_reason = recorded_stop or stop.get("reason")
    if stop_reason or route["action"] == "HOLD_RATELIMIT_NEEDS_CONFIRM":
        return _finish({
            "worker": wid, "run_id": run_id, "state": state, "action": "STOP_NO_RETRY",
            "signals": ["no_retry_401_403_429_or_limit"], "retrySafe": False,
            "readyToRespawn": False, "pidAlive": alive,
            "reason": recorded_stop or reason or verdict or stop_reason or "rate_limit",
            "stopReason": stop_reason or "rate_limit",
        })

    if receipt_conflict:
        return _finish({
            "worker": wid, "run_id": run_id, "state": state, "action": "RECONCILE_CONFLICT",
            "signals": ["receipt_status_conflict"], "retrySafe": False,
            "readyToRespawn": False, "pidAlive": alive,
            "reason": reason or f"manifest={manifest_state}/acc={manifest_accepted}_vs_live={state}",
        })

    awaiting_publication = s.get("awaitingLatePublication") is True
    if run_id and (state == "DELIVERY_UNKNOWN" or awaiting_publication):
        return _finish({
            "worker": wid, "run_id": run_id, "state": state,
            "action": "RECONCILE_DELIVERY", "signals": ["exact_id_receipt_required"],
            "retrySafe": False, "readyToRespawn": False, "pidAlive": alive,
            "reason": "awaiting_late_publication" if awaiting_publication else (reason or "native_start_unobserved"),
        })

    if state == "DONE" and accepted:
        return _finish({
            "worker": wid, "run_id": run_id, "state": state, "action": "KEEP_ACCEPTED",
            "signals": ["stale_manifest_snapshot"] if snapshot_drift else [], "retrySafe": False,
            "readyToRespawn": False, "pidAlive": False, "reason": "verified_done",
        })

    if run_id and state == "DEFERRED_PRE_REBOOT":
        return _finish({
            "worker": wid, "run_id": run_id, "state": state,
            "action": "WAIT_DEFERRED_RECHECK", "signals": ["deferred_pre_reboot_preserve_id"],
            "retrySafe": False, "readyToRespawn": False, "pidAlive": False,
            "reason": reason or "deferred_pre_reboot",
        })

    if run_id and state in ("PENDING", "QUEUED", "DISPATCHING"):
        return _finish({
            "worker": wid, "run_id": run_id, "state": state, "action": "WAIT_IN_FLIGHT",
            "signals": ["queued_admission_wait"], "retrySafe": False,
            "readyToRespawn": False, "pidAlive": False, "reason": reason,
        })

    if route["action"] == "FALLBACK_FLASH_PRELAUNCH":
        return _attach_hazard({
            "worker": wid, "run_id": run_id, "state": state, "action": "HOLD_RATELIMIT_NEEDS_CONFIRM",
            "signals": ["prelaunch_model_cooldown"], "retrySafe": False, "readyToRespawn": False,
            "targetModel": managed_model_id(), "pidAlive": False, "reason": reason,
        })

    is_live = state in LIVE_STATES
    signals = _check_pollution_signals(
        tel_clean, is_live=is_live, stall_sec=stall_sec,
        step_limit=step_limit, token_limit=token_limit, cache_min_pct=cache_min_pct,
        process_alive=alive,
    )
    for rsig in reset_verdict.get("signals") or ():
        if any(rsig.startswith(p) for p in ("tool_repeat_streak_", "identical_error_loop_", "scope_drift_", "unread_token_burn_")):
            if rsig not in signals:
                signals.append(rsig)

    if state == "DONE" and not accepted and acc_status in ("", "UNKNOWN", "UNVERIFIED", "NONE"):
        return _attach_hazard({
            "worker": wid, "run_id": run_id, "state": state, "action": "VERIFY_UNCONFIRMED_DONE",
            "signals": signals, "retrySafe": True, "readyToRespawn": False,
            "pidAlive": alive, "reason": "done_missing_verifier_receipt",
        })

    if state == "NEEDS_CONFIRM" and acc_status not in ("FAIL", "ERROR"):
        return _attach_hazard({
            "worker": wid, "run_id": run_id, "state": state, "action": "VERIFY_UNCONFIRMED_DONE",
            "signals": signals, "retrySafe": True, "readyToRespawn": False,
            "pidAlive": alive, "reason": reason or verdict or "needs_confirm_missing_verifier_receipt",
        })

    severe = bool(signals) and (
        "hot_loop_detected" in signals
        or any(sig.startswith("live_stall_") for sig in signals)
        or any(sig.startswith(("identical_error_loop_", "tool_repeat_streak_", "unread_token_burn_")) for sig in signals)
        or (any(sig.startswith("step_bloat_") for sig in signals) and any(sig.startswith("cache_drop_") for sig in signals))
    )

    stalled_dead_pid = (state == "RUNNING" and not alive
                        and str(worker.get("access") or "read-only") != "edit"
                        and any(sig.startswith("live_stall_") for sig in signals))
    if is_live and not stalled_dead_pid:
        if severe:
            return _attach_hazard({
                "worker": wid, "run_id": run_id, "state": state,
                "action": "RECOMMEND_COMPACT_REPLACE",
                "signals": signals, "retrySafe": False, "readyToRespawn": False,
                "pidAlive": alive, "reason": ",".join(signals),
            })
        return _attach_hazard({
            "worker": wid, "run_id": run_id, "state": state, "action": "WAIT_IN_FLIGHT",
            "signals": signals, "retrySafe": False, "readyToRespawn": False,
            "pidAlive": alive, "reason": reason or state,
        })

    if stalled_dead_pid or state in ("FAILED", "EXITED_UNVERIFIED", "BLOCKED", "STOPPED") or (state == "DONE" and not accepted):
        signals_out = signals or [f"terminal_{state.lower()}"]
        if int(worker.get("replaceCount", 0) or 0) >= 1:
            return _attach_hazard({
                "worker": wid, "run_id": run_id, "state": state, "action": "ESCALATE_SOL",
                "signals": [*signals_out, "max_worker_replacements_reached"],
                "retrySafe": False, "readyToRespawn": False,
                "pidAlive": alive, "reason": "max_worker_replacements_reached",
            })
        if reset_verdict["action"] == "FRESH_SPEC":
            signals_out.append("context_pollution_reset")
        return _attach_hazard({
            "worker": wid, "run_id": run_id, "state": state, "action": "COMPACT_AND_RESPAWN",
            "signals": signals_out, "retrySafe": not alive, "readyToRespawn": not alive,
            "pidAlive": alive, "reason": reason or acc_status or state,
        })

    return _attach_hazard({
        "worker": wid, "run_id": run_id, "state": state, "action": "ESCALATE_SOL",
        "signals": signals, "retrySafe": False, "readyToRespawn": False,
        "pidAlive": alive, "reason": reason or state,
    })


def _snapshot_allowed_paths(paths: list[str], repo_root: Path) -> dict[str, str]:
    """Hash existing scoped files, without following paths outside the workspace."""
    hashes = {}
    root = repo_root.resolve()
    for rel in paths[:6]:
        try:
            path = (root / rel).resolve()
            scope = path.relative_to(root)
            if any(part.lower() in {".git", ".secrets", ".aws", "auth.json"}
                   or part.lower().startswith(".env") for part in scope.parts):
                continue
            if path.is_file():
                hashes[rel] = pkt.sha256_file(path)
        except (OSError, RuntimeError, ValueError):
            continue
    return hashes


def _current_head(repo_root: Path) -> str:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"], cwd=repo_root,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            encoding="utf-8", errors="replace", timeout=5, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    head = result.stdout.strip()
    return head if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head) else ""


def _with_manifest_isolation(plan_worker: dict[str, Any] | None, worker: str, isolation: dict[str, Any] | None) -> dict[str, Any]:
    """Carry the orchestrator-attested isolation line into replacement specs."""
    try:
        from devin_fleet_progress import isolation_line_from_attestation
        line = isolation_line_from_attestation(isolation)
    except ImportError:
        line = None
    base = dict(plan_worker or {})
    base.setdefault("worker", worker)
    if not line:
        return base
    context = str(base.get("context") or "")
    kept = [ln for ln in context.splitlines() if not ln.startswith("Worktree isolation:")]
    base["context"] = "\n".join([*kept, line]).strip()
    return base


def _loop_alternative(signals):
    if any(signal.startswith("identical_error_loop_") for signal in signals):
        return "Test a different cause with one focused check before retrying."
    if any(signal.startswith("tool_repeat_streak_") for signal in signals):
        return "Reuse the last valid receipt or switch to a bounded batch read."
    return ""


def _recovery_context(worker, pw, status, health, packet, telemetry, allowed, acceptance, goal, repo_root):
    hashes = _snapshot_allowed_paths(allowed, repo_root)
    evidence = [f"file: {path} (sha256:{digest[:12]})" for path, digest in list(hashes.items())[:4]]
    changed = (packet or {}).get("changedFiles")
    artifacts = []
    if isinstance(changed, list):
        names = [f.get("path") if isinstance(f, dict) else str(f) for f in changed[:4]]
        if any(names):
            evidence.insert(0, "done: prior_changed=" + ",".join(str(n) for n in names if n))
        for item in changed[:4]:
            if isinstance(item, dict) and item.get("path") and item.get("sha256"):
                path, digest = str(item["path"]), str(item["sha256"])
                if item.get("verified") is False:
                    continue
                hashes.setdefault(path, digest)
                artifacts.append(item)
                if len(evidence) == 1:
                    evidence.append(f"file: {path} (sha256:{digest[:12]})")
    signals = health.get("signals") or []
    if signals:
        evidence.append("done: trigger=" + ",".join(signals[:4]))
    last_tools = (telemetry or {}).get("recent_tools_tail")
    if last_tools:
        evidence.append("done: last_tools=" + "|".join(last_tools[-3:]))
    sources = (status, packet or {}, health, pw, worker)

    def field(key):
        return next((source[key] for source in sources if source.get(key)), None)

    return {
        "previousRunId": health.get("run_id") or worker.get("run_id"),
        "goal": goal, "baseCommit": _current_head(repo_root),
        "target": field("target") or allowed or [worker.get("worker") or pw.get("worker")],
        "cause": field("cause") or health.get("reason"), "evidence": evidence,
        "hashes": hashes, "verifiedArtifacts": artifacts,
        "preservedPatches": field("preservedPatches"),
        "failedApproaches": reset_plan.collect_failed_approaches(*sources),
        "remaining": field("remaining") or field("remainingAcceptance") or acceptance[:5],
        "nextCheck": field("nextCheck"), "acceptance": acceptance[:5],
        "alternative": _loop_alternative(signals),
    }


def build_replacement_spec(
    worker: dict[str, Any],
    status_row: dict[str, Any] | None,
    health: dict[str, Any],
    telemetry: dict[str, Any] | None = None,
    packet: dict[str, Any] | None = None,
    *,
    repo_root: Path = ROOT,
    plan_worker: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Synthesize a bounded (<1200 char context) continuation spec for a fresh Devin session."""
    pw = plan_worker or {}
    wid = str(worker.get("worker") or pw.get("worker") or "")
    old_run_id = str(health.get("run_id") or worker.get("run_id") or "")
    allowed = list(pw.get("allowed_paths") or worker.get("allowed_paths") or [])
    acceptance = list(pw.get("acceptance") or worker.get("acceptance") or ["verify changed targets -> exit 0"])
    access = str(pw.get("access") or worker.get("access") or ("edit" if allowed else "read-only"))
    priority = int(pw.get("priority") if pw.get("priority") is not None else worker.get("priority", 1))
    difficulty = str(pw.get("difficulty") or worker.get("difficulty") or "medium")
    target_model = managed_model_id()

    if packet is None and status_row:
        raw_rdir = str(status_row.get("devin_run_dir") or status_row.get("runDir") or "").strip()
        if raw_rdir and Path(raw_rdir).is_dir():
            try:
                packet = pkt.build_packet(raw_rdir, repo_root, radius=2, cap=2400)
            except Exception:
                packet = None

    base_goal = str(pw.get("goal") or worker.get("goal") or f"Complete remaining acceptance items for {wid} cleanly.")
    goal = f"[replaces={old_run_id}] Continue {wid} cleanly with fresh context: {base_goal}"[:650]
    handoff = _recovery_context(
        worker, pw, status_row or {}, health, packet, telemetry, allowed, acceptance, base_goal, repo_root,
    )
    try:
        from devin_fleet_progress import isolated_worktree_attestation
        attestation = isolated_worktree_attestation(pw) or isolated_worktree_attestation(worker)
    except ImportError:
        attestation = None
    suffix = "\n" + attestation if attestation and len(attestation) < reset_plan.COMPRESSED_CONTEXT_LIMIT else ""
    failure_class = health.get("springFailureClass")
    if failure_class in SPRING_RECOVERY_HINTS and health.get("action") != "STOP_NO_RETRY":
        hint = f"\nrecoveryHint={failure_class}: {SPRING_RECOVERY_HINTS[failure_class]}"
        if len(hint) + len(suffix) + 170 < reset_plan.COMPRESSED_CONTEXT_LIMIT:
            suffix = hint + suffix
    context = reset_plan.build_compressed_context(
        handoff, limit=reset_plan.COMPRESSED_CONTEXT_LIMIT - len(suffix),
    ) + suffix

    return {
        "worker": wid,
        "replaces": old_run_id,
        "title": f"{wid}-r{int(worker.get('replaceCount', 0)) + 1}"[:60],
        "goal": goal,
        "acceptance": acceptance[:5],
        "allowed_paths": allowed,
        "access": access,
        "model": target_model,
        "priority": priority,
        "difficulty": difficulty,
        "baseCommit": handoff["baseCommit"],
        "context": context,
    }


def _manifest_entries(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    if isinstance(manifest.get("workers"), list):
        return manifest["workers"]
    if isinstance(manifest.get("runs"), list):
        return manifest["runs"]
    if isinstance(manifest.get("jobs"), dict):
        rows = []
        for k, v in manifest["jobs"].items():
            if not isinstance(v, dict):
                continue
            item = {"worker": v.get("worker") or k, "jobId": k, **v}
            if v.get("priorAttempt") and not item.get("replaceCount"):
                item["replaceCount"] = 1
            rows.append(item)
        return rows
    return []


def _quota_reallocation(worker, plan_worker, health):
    task = {**worker, **(plan_worker or {})}
    paths = task.get("allowed_paths") or []
    access = str(task.get("access") or ("edit" if paths else "read-only"))
    task["access"] = access
    recommendation = reset_plan.reallocation_recommendation(task, health["stopReason"])
    item = {
        "worker": health["worker"], "run_id": health["run_id"], **recommendation,
        "handoff": {
            "goal": task.get("goal") or f"Continue the remaining work for {health['worker']}.",
            "acceptance": task.get("acceptance") or [],
            "allowed_paths": paths,
            "access": access,
        },
    }
    if item["target"] == "SOL62_FALLBACK":
        edit = access.lower() in ("edit", "write")
        sandbox = "workspace-write" if edit else "read-only"
        role = "sol-architect" if edit else "sol-verifier"
        item.update(entrypoint="scripts/agy_codex_sol.py", model="gpt-6.2-sol", sandbox=sandbox,
                    args=["exec", "--role", role, "--sandbox", sandbox],
                    nextAction="Pass the handoff as the execution prompt after checking the worker scope and lease.")
    elif item["target"] == "ANTIGRAVITY_READONLY":
        item.update(entrypoint="Antigravity Desktop", sandbox="read-only",
                    nextAction="Submit the handoff as a read-only research task.")
    else:
        item["nextAction"] = "Defer until an alternate execution scope is confirmed."
    return item


def inspect_fleet(
    manifest_path: Path,
    *,
    plan_path: Path | None = None,
    stall_sec: float = 300.0,
    step_limit: int = 95,
    token_limit: int = 2_500_000,
    cache_min_pct: float = 45.0,
    batch_status_fn: Callable[[list[str]], dict[str, Any]] | None = None,
    runs_dir: Path | None = None,
    pid_alive_fn: Callable[[Any], bool] = _safe_pid_alive,
) -> dict[str, Any]:
    """Inspect a fleet manifest via batch_status + ATIF telemetry and return compact triage."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    runs = _manifest_entries(manifest)
    run_ids = list(dict.fromkeys(str(r["run_id"]) for r in runs if r.get("run_id")))

    status_map: dict[str, dict[str, Any]] = {}
    st = {"ok": not run_ids}
    if run_ids:
        if batch_status_fn is not None:
            st = batch_status_fn(run_ids)
        elif ds is not None:
            st = ds.batch_status(run_ids)
        else:
            st = {"ok": False}
        for row in st.get("results") or st.get("runs") or []:
            if router.has_observed_status(row) and row.get("run_id"):
                status_map[str(row["run_id"])] = row

    plan_by_worker: dict[str, dict[str, Any]] = {}
    p_path = Path(plan_path) if plan_path else (Path(manifest["plan"]) if manifest.get("plan") else None)
    if p_path and not p_path.is_absolute():
        p_path = ROOT / p_path
    if p_path and p_path.is_file():
        plan_obj = json.loads(p_path.read_text(encoding="utf-8"))
        for task in plan_obj.get("tasks") or []:
            if isinstance(task, dict) and task.get("worker"):
                plan_by_worker[str(task["worker"])] = task

    action_counts: dict[str, int] = {}
    recovery_buckets: dict[str, list[str]] = {
        "accepted": [], "unconfirmedVerify": [], "queuedSingleFlight": [],
        "deferred": [], "reconcileDelivery": [], "noRetryBlocked": [],
        "respawnReady": [], "conflicts": [], "snapshotDrift": [],
    }
    _bucket_for_action = {
        "KEEP_ACCEPTED": "accepted",
        "VERIFY_UNCONFIRMED_DONE": "unconfirmedVerify",
        "WAIT_IN_FLIGHT": "queuedSingleFlight",
        "WAIT_DEFERRED_RECHECK": "deferred",
        "RECONCILE_DELIVERY": "reconcileDelivery",
        "STOP_NO_RETRY": "noRetryBlocked",
        "COMPACT_AND_RESPAWN": "respawnReady",
        "RECONCILE_CONFLICT": "conflicts",
    }
    items: list[dict[str, Any]] = []
    reallocations: list[dict[str, Any]] = []
    for w in runs:
        rid = str(w.get("run_id") or "")
        s_row = status_map.get(rid, {})
        rec_row = _read_archived_receipt(rid, runs_dir=runs_dir) if rid else {}
        tel = read_atif_telemetry(s_row, runs_dir=runs_dir, stall_sec=stall_sec, pid_alive_fn=pid_alive_fn) if s_row else None
        h = evaluate_worker_health(
            w, s_row, tel, receipt_row=rec_row, stall_sec=stall_sec, step_limit=step_limit,
            token_limit=token_limit, cache_min_pct=cache_min_pct, pid_alive_fn=pid_alive_fn,
        )
        act = h["action"]
        action_counts[act] = action_counts.get(act, 0) + 1
        if act == "STOP_NO_RETRY":
            reallocations.append(_quota_reallocation(w, plan_by_worker.get(h["worker"]), h))
        if act in _bucket_for_action:
            recovery_buckets[_bucket_for_action[act]].append(rid or h["worker"])
        if h.get("snapshotDrift"):
            recovery_buckets["snapshotDrift"].append(rid or h["worker"])
        item = {
            "worker": h["worker"],
            "run_id": rid,
            "state": h["state"],
            "action": act,
            "readyToRespawn": h["readyToRespawn"],
            "signals": h["signals"],
            "reason": h["reason"][:140],
        }
        if act == "STOP_NO_RETRY":
            item["stopReason"] = h["stopReason"]
        if h.get("snapshotDrift"):
            item["snapshotDrift"] = True
        if h.get("receiptConflict"):
            item["receiptConflict"] = True
        if h.get("targetModel"):
            item["targetModel"] = h["targetModel"]
        if tel:
            item["atif"] = {
                "steps": tel.get("total_steps"),
                "cachePct": tel.get("normalized_cache_pct"),
                "idleSec": tel.get("idle_seconds"),
                "hotLoop": tel.get("hot_loop_detected"),
            }
        items.append(item)

    status_ok = st.get("ok") is not False and all(rid in status_map for rid in run_ids)
    return {
        "ok": status_ok,
        "reason": None if status_ok else "status_unavailable",
        "counts": st.get("counts") or {},
        "allTerminal": bool(runs) and status_ok and all(
            status_map.get(str(w.get("run_id")), {}).get("terminal") is True for w in runs
        ),
        "fleetId": manifest.get("fleetId") or manifest_path.stem,
        "manifest": str(manifest_path),
        "total": len(runs),
        "actionCounts": action_counts,
        "recoveryView": {k: len(v) for k, v in recovery_buckets.items() if v},
        "reallocationPlan": reallocations,
        "items": items,
        "_statusMap": status_map,
        "_planByWorker": plan_by_worker,
        "_manifest": manifest,
    }


def _handoff_claim(
    worker: str,
    claim_worker: str,
    store_dir: Path,
    allowed_paths: list[str],
    run_id: str | None = None,
) -> dict[str, Any] | None:
    if not allowed_paths:
        return None
    store = coord.Store(store_dir)
    owner = claim_worker or worker
    # Claim-first: union the new paths under the owner's claim so a foreign
    # overlap conflict never wipes the owner's prior claim. Only after a
    # successful claim do we drop stale prior paths outside allowed_paths.
    payload, rc = coord.cmd_claim_edit(
        store,
        argparse.Namespace(worker=owner, path=allowed_paths, pid=None, ttl_sec=2700, run_id=run_id),
    )
    if rc != 0 or not isinstance(payload, dict) or not payload.get("claim"):
        return None
    claim = payload["claim"]
    allowed_canon = {coord.canon(p) for p in allowed_paths}
    stale = [p for p in claim.get("paths") or [] if p not in allowed_canon]
    if stale:
        rel_ns = argparse.Namespace(
            worker=owner,
            path=stale,
            pid=None,
            run_id=claim.get("runId"),
            claim_gen=claim.get("generation"),
        )
        coord.cmd_release_edit(store, rel_ns)
        claim["paths"] = sorted(set(claim.get("paths") or []) - set(stale))
    return claim


def _bind_claim_with_run(
    handoff_fn: Callable[..., dict[str, Any] | None],
    worker: str,
    claim_worker: str,
    store_dir: Path,
    paths: list[str],
    run_id: str | None,
) -> dict[str, Any] | None:
    try:
        return handoff_fn(worker, claim_worker, store_dir, paths, run_id=run_id)
    except TypeError:
        return handoff_fn(worker, claim_worker, store_dir, paths)


def _apply_respawn_to_worker(
    w: dict[str, Any],
    spec: dict[str, Any],
    dres: dict[str, Any],
    claim_obj: dict[str, Any] | None,
    reason: str,
) -> None:
    attempt_num = int(w.get("replaceCount", 0)) + 1
    new_rid = str(dres["run_id"])
    attempt_id = f"att-{attempt_num}-{new_rid[-6:]}"
    w.setdefault("replacementHistory", []).append({
        "replacedRunId": spec["replaces"],
        "newRunId": new_rid,
        "attemptId": attempt_id,
        "reason": reason,
        "replacedAt": _utc_now(),
    })
    w["run_id"] = new_rid
    w["attemptId"] = attempt_id
    w["model"] = spec["model"]
    w["state"] = dres.get("state") or "PENDING"
    w["accepted"] = False
    w["terminal"] = False
    w["released"] = False
    w["acceptanceStatus"] = "NONE"
    w["replaceCount"] = attempt_num
    if claim_obj:
        w["claim"] = claim_obj
        w["claimStatus"] = "claimed"
        if claim_obj.get("generation") is not None:
            w["claimGen"] = claim_obj.get("generation")


def _release_terminal_write_lease(w: dict[str, Any], spec: dict[str, Any], store_dir: Path) -> bool:
    """Release the terminal writer lease before any isolated-worktree successor claim."""
    if w.get("released") is True:
        return True
    claim = w.get("claim") if isinstance(w.get("claim"), dict) else {}
    worker = str(claim.get("worker") or spec.get("worker") or w.get("worker") or "")
    if not worker:
        return False
    args = argparse.Namespace(
        worker=worker,
        path=None,
        pid=None,
        run_id=str(w.get("run_id") or "") or None,
        claim_gen=claim.get("generation") if claim.get("generation") is not None else w.get("claimGen"),
    )
    try:
        payload, rc = coord.cmd_release_edit(coord.Store(store_dir), args)
    except (OSError, ValueError, coord.CoordError):
        return False
    return rc == 0 and isinstance(payload, dict) and payload.get("status") == "released"


def _respawn_entry(
    w: dict[str, Any],
    spec: dict[str, Any],
    h_full: dict[str, Any],
    *,
    apply: bool,
    store_dir: Path,
    delegate_fn: Callable[..., dict[str, Any]] | None,
    handoff_claim_fn: Callable[..., dict[str, Any] | None],
    s_row: dict[str, Any] | None = None,
    repo_root: Path = ROOT,
    manifest_isolation: Any = None,
    pid_alive_fn: Callable[[Any], bool] | None = None,
    max_replacements: int = 1,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    orig_rid = w.get("run_id")
    entry: dict[str, Any] = {
        "worker": spec["worker"],
        "replaces": spec["replaces"],
        "model": spec["model"],
        "contextLen": len(spec["context"]),
        "dryRun": not apply,
    }
    if int(w.get("replaceCount", 0) or 0) >= max(1, int(max_replacements or 1)):
        entry["ok"] = False
        entry["reason"] = "max_worker_replacements_reached"
        return (entry, None)
    if not apply:
        entry["specPreview"] = {"title": spec["title"], "allowed_paths": spec["allowed_paths"], "contextHead": spec["context"][:180]}
        return (entry, None)
    dfn = delegate_fn or (ds.delegate if ds is not None else None)
    if not dfn:
        entry["ok"] = False
        entry["reason"] = "devin_sub_unavailable"
        return (entry, None)
    if spec["access"] == "edit" and spec["allowed_paths"]:
        try:
            from devin_fleet_progress import isolated_worktree_attestation
            attested = isolated_worktree_attestation({"context": spec.get("context") or ""})
        except ImportError:
            attested = None
        isolation_requested = (manifest_isolation is not None) or ("worktreePath=" in str(spec.get("context") or ""))
        if isolation_requested and not attested:
            entry["ok"] = False
            entry["reason"] = "isolated_worktree_attestation_missing"
            return (entry, None)
        raw_run_dir = str((s_row or {}).get("devin_run_dir") or (s_row or {}).get("runDir") or (s_row or {}).get("run_dir") or "").strip()
        if not s_row:
            entry["ok"] = False
            entry["reason"] = "terminal_recorder_unconfirmed"
            return (entry, None)
        state_up = str(s_row.get("state") or w.get("state") or "").upper()
        if state_up and state_up not in ("FAILED", "EXITED_UNVERIFIED", "BLOCKED", "STOPPED", "DONE", "NEEDS_CONFIRM"):
            entry["ok"] = False
            entry["reason"] = "non_terminal_edit_lease_release"
            return (entry, None)
        pid = s_row.get("pid", w.get("pid"))
        alive = bool(pid_alive_fn(pid)) if (pid_alive_fn and pid is not None) else False
        if alive:
            entry["ok"] = False
            entry["reason"] = "old_pid_still_alive"
            return (entry, None)
        norm_row = dict(s_row)
        if raw_run_dir and not norm_row.get("devin_run_dir"):
            norm_row["devin_run_dir"] = raw_run_dir
        try:
            import fleet_context_policy as _cp
            if _cp.terminal_record(norm_row, repo_root) is None:
                entry["ok"] = False
                entry["reason"] = "terminal_recorder_unconfirmed"
                return (entry, None)
        except ImportError:
            entry["ok"] = False
            entry["reason"] = "terminal_recorder_unconfirmed"
            return (entry, None)
        if not _release_terminal_write_lease(w, spec, store_dir):
            entry["ok"] = False
            entry["reason"] = "write_lease_release_failed"
            return (entry, None)
    claim_worker = str((w.get("claim") or {}).get("worker") or spec["worker"])
    claim_obj = _bind_claim_with_run(handoff_claim_fn, spec["worker"], claim_worker, store_dir, spec["allowed_paths"], None)
    if spec["allowed_paths"] and not claim_obj and spec["access"] == "edit":
        entry["ok"] = False
        entry["reason"] = "claim_handoff_conflict"
        return (entry, None)
    dres = dfn(
        spec["goal"], spec["acceptance"], spec["allowed_paths"],
        context=spec["context"], access=spec["access"], title=spec["title"],
        dry_run=False, force=False, model=spec["model"],
        priority=spec["priority"], difficulty=spec["difficulty"],
    )
    entry["ok"] = bool(dres.get("ok"))
    entry["new_run_id"] = dres.get("run_id")
    entry["state"] = dres.get("state")
    if dres.get("ok") and dres.get("run_id"):
        if spec["access"] == "edit" and spec["allowed_paths"]:
            rebound = _bind_claim_with_run(handoff_claim_fn, spec["worker"], claim_worker, store_dir, spec["allowed_paths"], str(dres["run_id"]))
            if rebound:
                claim_obj = rebound
        if claim_obj:
            entry["claimId"] = claim_obj.get("id")
            if claim_obj.get("generation") is not None:
                entry["claimGen"] = claim_obj.get("generation")
        _apply_respawn_to_worker(w, spec, dres, claim_obj, h_full["reason"])
        return (entry, {"origRunId": orig_rid, "worker": dict(w)})
    if claim_obj:
        entry["claimId"] = claim_obj.get("id")
    if not entry["ok"]:
        stop_reason = _provider_stop_reason(dres)
        blocked_text = " ".join(str(dres.get(key) or "") for key in ("state", "status", "reason", "error"))
        if not stop_reason and (dres.get("blocked") is True or re.search(r"(?<![a-z0-9])blocked(?![a-z0-9])", blocked_text, re.I)):
            stop_reason = "blocked"
        if stop_reason:
            entry.update(state="BLOCKED", reason=stop_reason, stopReason=stop_reason)
            blocked_worker = {**w, "state": "BLOCKED", "terminal": True, "accepted": False,
                              "reason": stop_reason, "replacementStopReason": stop_reason}
            return (entry, {"origRunId": orig_rid, "worker": blocked_worker})
    return (entry, None)


def _merge_respawns_to_manifest(manifest_path: Path, fallback_manifest: dict[str, Any], updates: dict[str, dict[str, Any]]) -> None:
    try:
        disk = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        disk = fallback_manifest
    if isinstance(disk.get("jobs"), dict):
        for jid, jrow in disk["jobs"].items():
            if not isinstance(jrow, dict):
                continue
            wid = str(jrow.get("worker") or jid or "")
            upd = updates.get(wid) or updates.get(str(jid))
            if not upd:
                continue
            if jrow.get("run_id") in (None, "", upd.get("origRunId")):
                merged = {k: v for k, v in upd["worker"].items() if k != "jobId"}
                jrow.update(merged)
    else:
        for dw in _manifest_entries(disk):
            wid = str(dw.get("worker") or "")
            upd = updates.get(wid)
            if not upd:
                continue
            if dw.get("run_id") in (None, "", upd.get("origRunId")):
                dw.update(upd["worker"])
    disk["updatedAt"] = _utc_now()
    manifest_path.write_text(json.dumps(disk, indent=2, ensure_ascii=False), encoding="utf-8")


def _apply_sol_fallback_to_worker(w: dict[str, Any], fb_res: dict[str, Any], failure_class: str) -> dict[str, Any]:
    """Persist SOL 6.2 fallback execution and independent SOL 6.2 #2 verification into a worker entry."""
    updated = dict(w)
    ver = fb_res.get("verification") or {}
    w_res = fb_res.get("workerResult") or {}
    updated["executor"] = "sol62_fallback"
    if fb_res.get("stage"):
        updated["stage"] = str(fb_res["stage"])
    delivery_hold = updated.get("stage") == "SOL_DELIVERY_HOLD"
    updated["accepted"] = not delivery_hold and bool(fb_res.get("accepted"))
    updated["state"] = fb_res.get("state") or (
        "DELIVERY_UNKNOWN" if delivery_hold else "DONE" if updated["accepted"] else "FAILED"
    )
    updated["terminal"] = not delivery_hold
    updated["released"] = not delivery_hold
    updated["acceptanceStatus"] = "UNKNOWN" if delivery_hold else "PASS" if updated["accepted"] else "FAIL"
    updated["reason"] = fb_res.get("reason") or failure_class
    updated["solFallback"] = {
        "failureClass": failure_class,
        "reason": updated["reason"],
        "model": w_res.get("model") or "gpt-6.2-sol",
        "effort": w_res.get("effort") or "",
        "sessionDir": w_res.get("sessionDir") or "",
        "threadId": w_res.get("threadId") or "",
        "failoverLatencySec": fb_res.get("failoverLatencySec"),
        "totalDurationSec": fb_res.get("totalDurationSec"),
        "artifactDir": fb_res.get("artifactDir"),
        "verifyOnly": bool(fb_res.get("verifyOnly")),
    }
    if ver:
        updated["sol2Verification"] = {
            "ok": bool(ver.get("ok")),
            "verdict": ver.get("verdict"),
            "independentSession": bool(ver.get("independentSession")),
            "sessionDir": ver.get("sessionDir") or "",
            "threadId": ver.get("threadId") or "",
        }
    return updated


def _serialize_manifest_apply(func):
    @wraps(func)
    def guarded(manifest_path, **kwargs):
        if not kwargs.get("apply"):
            return func(manifest_path, **kwargs)
        path = Path(manifest_path).resolve()
        # The progress tick uses the same manifest lock. Do not launch while it owns the manifest.
        store = coord.Store(path.with_name(path.name + ".lock"))
        with ExitStack() as stack:
            try:
                stack.enter_context(store.mutex(blocking=False))
            except coord.CoordError as exc:
                if str(exc) != "state-lock-busy":
                    raise
                return {"ok": False, "reason": "manifest-apply-busy", "apply": True}
            return func(manifest_path, **kwargs)
    return guarded


@_serialize_manifest_apply
def rebalance_fleet(
    manifest_path: Path,
    *,
    apply: bool = False,
    max_respawn: int = 5,
    max_verify: int = 8,
    stall_sec: float = 300.0,
    step_limit: int = 95,
    token_limit: int = 2_500_000,
    cache_min_pct: float = 45.0,
    repo_root: Path = ROOT,
    batch_status_fn: Callable[[list[str]], dict[str, Any]] | None = None,
    batch_verify_fn: Callable[[list[str]], dict[str, Any]] | None = None,
    delegate_fn: Callable[..., dict[str, Any]] | None = None,
    handoff_claim_fn: Callable[[str, str, Path, list[str]], dict[str, Any] | None] = _handoff_claim,
    runs_dir: Path | None = None,
    pid_alive_fn: Callable[[Any], bool] = _safe_pid_alive,
    sol_fallback: bool = False,
    max_sol_fallback: int = 2,
    reserve_verifier_slots: int = 1,
    sol_exec_fn: Callable[..., dict[str, Any]] | None = None,
    sol_verify_fn: Callable[..., dict[str, Any]] | None = None,
    devin_capacity_fn: Callable[[], dict[str, Any]] | None = None,
    enable_bundling: bool = False,
) -> dict[str, Any]:
    """Verify unconfirmed completions and compact+respawn degraded/polluted workers safely."""
    report = inspect_fleet(
        manifest_path, stall_sec=stall_sec, step_limit=step_limit, token_limit=token_limit,
        cache_min_pct=cache_min_pct, batch_status_fn=batch_status_fn, runs_dir=runs_dir,
        pid_alive_fn=pid_alive_fn,
    )
    status_map = report.pop("_statusMap")
    plan_by_worker = report.pop("_planByWorker")
    manifest = report.pop("_manifest")
    store_dir = Path(manifest.get("store") or (repo_root / "var" / "central-coord"))

    respawns: list[dict[str, Any]] = []
    skipped_blocked: list[dict[str, Any]] = []
    updated_workers: dict[str, dict[str, Any]] = {}
    sol_fallbacks: list[dict[str, Any]] = []
    sol_deferred: list[dict[str, Any]] = []
    sol_verify_ids: set[str] = set()
    devin_cap: dict[str, Any] | None = None
    runs = _manifest_entries(manifest)
    by_wid = {str(w.get("worker") or ""): w for w in runs if isinstance(w, dict)}

    if sol_fallback:
        import devin_fleet_supervisor_helper as sup_helper
        import sol62_fallback_executor as s62
        devin_cap = devin_capacity_fn() if devin_capacity_fn else sup_helper.read_live_dispatcher_capacity()
        devin_healthy = int((devin_cap or {}).get("effectiveModelCap") or 0) > 0
        fb_candidates: list[dict[str, Any]] = []
        max_rep = max(1, min(5, int(manifest.get("maxReplacements", 1) or 1)))
        for it in report["items"]:
            wid = it["worker"]
            w = by_wid.get(wid, {"worker": wid, "run_id": it.get("run_id")})
            s_row = status_map.get(it.get("run_id") or "", {})
            pw = plan_by_worker.get(wid) or {}
            if (
                devin_healthy
                and not (w.get("executor") == "sol62_fallback" and w.get("terminal"))
                and it["action"] == "COMPACT_AND_RESPAWN"
                and it.get("readyToRespawn")
                and int(w.get("replaceCount", 0) or 0) < max_rep
                and len(respawns) < max_respawn
            ):
                access = str((pw or {}).get("access") or w.get("access") or "")
                iso_pw = _with_manifest_isolation(pw, wid, manifest.get("worktreeIsolation")) if access == "edit" else pw
                tel = read_atif_telemetry(s_row, runs_dir=runs_dir, stall_sec=stall_sec, pid_alive_fn=pid_alive_fn) if it["run_id"] else None
                h_full = evaluate_worker_health(
                    w, s_row, tel, stall_sec=stall_sec, step_limit=step_limit,
                    token_limit=token_limit, cache_min_pct=cache_min_pct, pid_alive_fn=pid_alive_fn,
                )
                if h_full["action"] == "COMPACT_AND_RESPAWN":
                    spec = build_replacement_spec(w, s_row, h_full, tel, repo_root=repo_root, plan_worker=iso_pw)
                    entry, upd = _respawn_entry(
                        w, spec, h_full, apply=apply, store_dir=store_dir,
                        delegate_fn=delegate_fn, handoff_claim_fn=handoff_claim_fn,
                        s_row=s_row, repo_root=repo_root,
                        manifest_isolation=manifest.get("worktreeIsolation"),
                        pid_alive_fn=pid_alive_fn, max_replacements=max_rep,
                    )
                    respawns.append(entry)
                    if upd:
                        updated_workers[wid] = upd
                    continue
            elig = s62.classify_fallback_eligibility(w, s_row, it, devin_cap)
            if elig["eligible"]:
                if elig["decision"] == "VERIFY_ONLY_SOL2" and it.get("run_id"):
                    sol_verify_ids.add(it["run_id"])
                fb_candidates.append({
                    "worker": wid,
                    "priority": int(pw.get("priority") if pw.get("priority") is not None else w.get("priority", 2)),
                    "eligibility": elig,
                    "w": w,
                    "pw": pw,
                    "s_row": s_row,
                    "item": it,
                })
        if fb_candidates and apply:
            try:
                from scripts.orch.dyn import continuity_handoff as _ch
                from scripts.orch.dyn import resilience_governor as _gov
                _cb, _ledger = _gov.DevinCircuitBreaker(store_dir), _ch.ContinuityLedger(store_dir)
                for c in fb_candidates:
                    _cb.record_failure({**c["item"], "failureClass": c["eligibility"].get("detailedFailureClass") or c["item"].get("failureClass") or "NONE"}, worker=c["worker"])
            except Exception:
                _ledger = None
            eff_sol_max = min(4, max(1, int(max_sol_fallback or 2)))
            sched = s62.plan_sol62_fallback_schedule(
                fb_candidates,
                jobs=manifest.get("jobs") if isinstance(manifest.get("jobs"), dict) else by_wid,
                max_sol_fallback=eff_sol_max,
                reserve_verifier_slots=reserve_verifier_slots,
                dynamic_pool=(int(max_sol_fallback or 0) >= 4),
                devin_capacity=devin_cap,
                sol_pool_path=(Path(store_dir) / "sol62-active-pool.json") if store_dir else None,
            )
            sol_deferred = [{"worker": d["worker"], "waitReason": d["waitReason"]} for d in sched["deferred"]]
            fleet_id = str(report.get("fleetId") or manifest_path.stem)
            exec_units = [{"kind": "single", **c} for c in sched["admitted"]]
            if enable_bundling and len(sched["admitted"]) >= 2:
                from scripts.orch.dyn import hybrid_router as _hr
                exec_units = _hr.consolidate_sol62_tasks(sched["admitted"])
            for cand in exec_units:
                if cand.get("kind") == "bundle":
                    bres = s62.run_sol62_bundled_fallback(
                        cand, active_jobs=by_wid, fleet_id=fleet_id, store_dir=store_dir,
                        repo_root=repo_root, exec_fn=sol_exec_fn, verify_fn=sol_verify_fn,
                        pid_alive_fn=pid_alive_fn, max_sol_workers=eff_sol_max,
                        sol_pool_path=(Path(store_dir) / "sol62-active-pool.json") if store_dir else None,
                    )
                    for m in cand["members"]:
                        mwid = m["worker"]
                        mres = (bres.get("memberResults") or {}).get(m.get("jobId") or mwid)
                        if mres is None:
                            mres = {**bres, "accepted": False}
                            if mres.get("stage") == "PASS":
                                mres.update(stage="FAIL", state="FAILED", reason="bundle_member_result_missing")
                        sol_fallbacks.append({"worker": mwid, "decision": m["eligibility"]["decision"], "failureClass": m["eligibility"]["failureClass"], "bundleId": bres.get("bundleId"), **{k: v for k, v in mres.items() if k not in ("handoff", "workerResult")}})
                        if mres.get("stage") in ("PASS", "FAIL", "SOL_DELIVERY_HOLD"):
                            updated_workers[mwid] = {"origRunId": m["w"].get("run_id"), "worker": _apply_sol_fallback_to_worker(m["w"], mres, m["eligibility"]["failureClass"])}
                    continue
                wid = cand["worker"]
                elig = cand["eligibility"]
                if _ledger is not None:
                    try:
                        from scripts.orch.dyn import continuity_handoff as _ch
                        _ledger.record_handoff(_ch.build_handoff_packet(direction="devin_to_sol62", fleet_id=fleet_id, job_id=wid, worker_entry=cand["w"], status_row=cand["s_row"], diagnosis=elig, plan_worker=cand["pw"], repo_root=repo_root))
                    except Exception:
                        pass
                if elig["decision"] == "VERIFY_ONLY_SOL2":
                    fb_res = s62.verify_existing_sol_fallback(
                        cand["w"], cand["s_row"], plan_worker=cand["pw"],
                        fleet_id=fleet_id, repo_root=repo_root, verify_fn=sol_verify_fn,
                    )
                else:
                    fb_res = s62.run_sol62_fallback_job(
                        cand["w"], cand["s_row"], {**cand["item"], "failureClass": elig["failureClass"]},
                        plan_worker=cand["pw"], active_jobs=by_wid, fleet_id=fleet_id,
                        store_dir=store_dir, repo_root=repo_root, exec_fn=sol_exec_fn,
                        verify_fn=sol_verify_fn, pid_alive_fn=pid_alive_fn,
                        downstream_unblock=int(cand.get("downstreamUnblockCount") or 0),
                        max_sol_workers=eff_sol_max,
                        sol_pool_path=(Path(store_dir) / "sol62-active-pool.json") if store_dir else None,
                    )
                if fb_res.get("reason") == "sol62_pool_cap_reached":
                    sol_deferred.append({"worker": wid, "waitReason": "sol62_pool_cap_reached"})
                    continue
                sol_fallbacks.append({"worker": wid, "decision": elig["decision"], "failureClass": elig["failureClass"], **{k: v for k, v in fb_res.items() if k not in ("handoff", "workerResult")}})
                if fb_res.get("stage") in ("PASS", "FAIL", "SOL_DELIVERY_HOLD"):
                    updated_workers[wid] = {"origRunId": cand["w"].get("run_id"), "worker": _apply_sol_fallback_to_worker(cand["w"], fb_res, elig["failureClass"])}
        elif fb_candidates:
            sol_fallbacks = [{"worker": c["worker"], "dryRun": True, "decision": c["eligibility"]["decision"], "failureClass": c["eligibility"]["failureClass"]} for c in fb_candidates]
    else:
        for it in report["items"]:
            act = it["action"]
            if act == "STOP_NO_RETRY":
                skipped_blocked.append({"worker": it["worker"], "run_id": it["run_id"],
                                        "reason": "STOP_NO_RETRY_401_403_429", "stopReason": it["stopReason"]})
                continue
            if act not in ("COMPACT_AND_RESPAWN", "FALLBACK_MODEL_PRELAUNCH"):
                continue
            if not it["readyToRespawn"]:
                skipped_blocked.append({"worker": it["worker"], "run_id": it["run_id"], "reason": "old_pid_still_alive"})
                continue
            if len(respawns) >= max_respawn:
                continue

            w = by_wid.get(it["worker"], {"worker": it["worker"], "run_id": it["run_id"]})
            raw_pw = plan_by_worker.get(it["worker"])
            access = str((raw_pw or {}).get("access") or w.get("access") or "")
            pw = (_with_manifest_isolation(raw_pw, it["worker"], manifest.get("worktreeIsolation"))
                  if access == "edit" else raw_pw)
            s_row = status_map.get(it["run_id"], {})
            tel = read_atif_telemetry(s_row, runs_dir=runs_dir, stall_sec=stall_sec, pid_alive_fn=pid_alive_fn) if it["run_id"] else None
            h_full = evaluate_worker_health(
                w, s_row, tel, stall_sec=stall_sec, step_limit=step_limit,
                token_limit=token_limit, cache_min_pct=cache_min_pct, pid_alive_fn=pid_alive_fn,
            )
            if h_full["action"] == "STOP_NO_RETRY":
                blocked = {"worker": it["worker"], "run_id": it["run_id"], "stopReason": h_full["stopReason"]}
                skipped_blocked.append({**blocked, "reason": "STOP_NO_RETRY_401_403_429"})
                report["reallocationPlan"].append(_quota_reallocation(w, pw, blocked))
                counts = report["actionCounts"]
                counts[act] -= 1
                if not counts[act]:
                    del counts[act]
                counts["STOP_NO_RETRY"] = counts.get("STOP_NO_RETRY", 0) + 1
                view = report["recoveryView"]
                if act == "COMPACT_AND_RESPAWN":
                    view["respawnReady"] -= 1
                    if not view["respawnReady"]:
                        del view["respawnReady"]
                view["noRetryBlocked"] = view.get("noRetryBlocked", 0) + 1
                it.update(action="STOP_NO_RETRY", stopReason=h_full["stopReason"], readyToRespawn=False,
                          signals=h_full["signals"], reason=h_full["stopReason"])
                continue
            spec = build_replacement_spec(w, s_row, h_full, tel, repo_root=repo_root, plan_worker=pw)
            max_rep = max(1, min(5, int(manifest.get("maxReplacements", 1) or 1)))
            entry, upd = _respawn_entry(
                w, spec, h_full, apply=apply, store_dir=store_dir,
                delegate_fn=delegate_fn, handoff_claim_fn=handoff_claim_fn,
                s_row=s_row, repo_root=repo_root,
                manifest_isolation=manifest.get("worktreeIsolation"),
                pid_alive_fn=pid_alive_fn,
                max_replacements=max_rep,
            )
            respawns.append(entry)
            if upd:
                updated_workers[it["worker"]] = upd
            if entry.get("stopReason"):
                blocked = {"worker": it["worker"], "run_id": it["run_id"], "stopReason": entry["stopReason"]}
                skipped_blocked.append({**blocked, "reason": "STOP_NO_RETRY_401_403_429"})
                report["reallocationPlan"].append(_quota_reallocation(w, pw, blocked))

    if apply and updated_workers:
        _merge_respawns_to_manifest(manifest_path, manifest, updated_workers)

    verify_ids = [it["run_id"] for it in report["items"] if it["action"] == "VERIFY_UNCONFIRMED_DONE"
                  and it["run_id"] and it["run_id"] not in sol_verify_ids][:max_verify]
    verify_res: dict[str, Any] = {"ok": True, "skipped": True, "run_ids": verify_ids}
    if apply and verify_ids:
        vfn = batch_verify_fn or (ds.batch_verify if ds is not None else None)
        verify_res = vfn(verify_ids) if vfn else {"ok": False, "reason": "devin_sub_unavailable", "run_ids": verify_ids}

    out = {
        "ok": report["ok"],
        "reason": report["reason"],
        "fleetId": report["fleetId"],
        "apply": apply,
        "actionCounts": report["actionCounts"],
        "verify": verify_res,
        "respawns": respawns,
        "skippedBlocked": skipped_blocked,
        "reallocationPlan": report["reallocationPlan"],
    }
    if sol_fallback:
        out["solFallbacks"] = sol_fallbacks
        out["solFallbackDeferred"] = sol_deferred
        out["devinCapacity"] = devin_cap
    return out


def _compact_cli_output(data: dict[str, Any], compact: bool) -> dict[str, Any]:
    if not compact:
        return data
    out = dict(data)
    if "items" in out:
        out["items"] = [it for it in out["items"] if it["action"] != "KEEP_ACCEPTED"]
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ATIF-aware Devin fleet health & context-compaction rebalancer")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("inspect", "rebalance"):
        p = sub.add_parser(name)
        p.add_argument("--manifest", required=True, help="Fleet manifest JSON path")
        p.add_argument("--stall-sec", type=float, default=300.0)
        p.add_argument("--step-limit", type=int, default=95)
        p.add_argument("--token-limit", type=int, default=2_500_000)
        p.add_argument("--cache-min-pct", type=float, default=45.0)
        p.add_argument("--compact", action="store_true", help="Omit already accepted KEEP_ACCEPTED rows")
        if name == "rebalance":
            p.add_argument("--apply", action="store_true", help="Actually verify/handoff-claim/respawn replacements")
            p.add_argument("--max-respawn", type=int, default=5)
            p.add_argument("--max-verify", type=int, default=8)
            p.add_argument("--sol-fallback", action="store_true", help="Execute SOL 6.2 fallback + independent SOL #2 verify for blocked/failed Devin work")
            p.add_argument("--max-sol-fallback", type=int, default=2)
    args = ap.parse_args(argv)
    m_path = Path(args.manifest)
    if not m_path.is_file():
        print(json.dumps({"ok": False, "error": f"manifest_not_found: {m_path}"}))
        return 1
    if args.cmd == "inspect":
        res = inspect_fleet(
            m_path, stall_sec=args.stall_sec, step_limit=args.step_limit,
            token_limit=args.token_limit, cache_min_pct=args.cache_min_pct,
        )
        res.pop("_statusMap", None)
        res.pop("_planByWorker", None)
        res.pop("_manifest", None)
        print(json.dumps(_compact_cli_output(res, args.compact), indent=2, ensure_ascii=False))
        return 0 if res["ok"] else 1
    res = rebalance_fleet(
        m_path, apply=args.apply, max_respawn=args.max_respawn, max_verify=args.max_verify,
        stall_sec=args.stall_sec, step_limit=args.step_limit,
        token_limit=args.token_limit, cache_min_pct=args.cache_min_pct,
        sol_fallback=args.sol_fallback, max_sol_fallback=args.max_sol_fallback,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
