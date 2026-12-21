"""Antigravity-centered low-token Devin fleet orchestration MCP server (stdio)."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import importlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import partial, wraps
from typing import Any, Optional, Union

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
COCKPIT_MAX_BYTES = 1400
TOOLS_SUB = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "grokbot-tools" / "devin-sub"

for _p in (str(ROOT), str(SCRIPTS_DIR), str(TOOLS_SUB)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import central_exec_coordinator as coord  # noqa: E402
import devin_fleet_progress as progress  # noqa: E402
import devin_fleet_rebalancer as rebalancer  # noqa: E402
import devin_fleet_supervisor_helper as sup_helper  # noqa: E402
import devin_sol_evidence_packet as pkt  # noqa: E402
import agy_fleet_mcp_core as mcp_core  # noqa: E402
if __package__:
    from .codex_turn_start_cli import render_for_codemode
else:
    from codex_turn_start_cli import render_for_codemode

_mcp_sdk_path = os.environ.get("AWX_MCP_SDK_V2_PATH")
_using_sdk_v2 = False
if _mcp_sdk_path:
    # Prefer v2 when readable; sandboxed tokens fall back to base venv MCP on ACL/import failure.
    sys.path.insert(0, _mcp_sdk_path)
    try:
        from mcp.server.mcpserver import MCPServer as FastMCP
        _using_sdk_v2 = True
    except (ImportError, PermissionError, OSError):
        while _mcp_sdk_path in sys.path:
            sys.path.remove(_mcp_sdk_path)
        for mod_name in list(sys.modules):
            if mod_name == "mcp" or mod_name.startswith("mcp.") or mod_name == "typing_extensions":
                sys.modules.pop(mod_name, None)
        from mcp.server.fastmcp import FastMCP
else:
    from mcp.server.fastmcp import FastMCP

try:
    import devin_sub as ds  # noqa: E402
except ImportError:
    ds = None  # type: ignore[assignment]

mcp = FastMCP("agy_fleet")
_MODULE_MTIMES: dict[str, int] = {}
_CORE_SHA256: str = ""
_CORE_RELOAD_ERROR: str = ""
_tool_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="agy-mcp") if _using_sdk_v2 else None


def _register_tool(handler):
    if _tool_worker is None:
        return mcp.tool()(handler)

    @wraps(handler)
    async def invoke(*args, **kwargs):
        # One worker protects shared stdout and reload state without blocking MCP requests.
        return await asyncio.get_running_loop().run_in_executor(_tool_worker, partial(handler, *args, **kwargs))

    mcp.tool()(invoke)
    return handler


def _record_initial_mtimes() -> None:
    """Capture import-time mtimes and core SHA-256 so edits during long sessions hot-reload safely."""
    global _CORE_SHA256
    for mod in (coord, progress, rebalancer, sup_helper, pkt):
        path_str = getattr(mod, "__file__", None)
        if not path_str:
            continue
        try:
            _MODULE_MTIMES[path_str] = Path(path_str).stat().st_mtime_ns
        except OSError:
            continue
    core_file = getattr(mcp_core, "__file__", None)
    if core_file:
        try:
            _CORE_SHA256 = hashlib.sha256(Path(core_file).read_bytes()).hexdigest()
        except OSError:
            _CORE_SHA256 = ""


_record_initial_mtimes()


def _refresh_modules() -> None:
    """Reload worker modules and atomically swap `mcp_core` after interface validation."""
    global mcp_core, _CORE_SHA256, _CORE_RELOAD_ERROR
    for mod in (coord, progress, rebalancer, sup_helper, pkt):
        path_str = getattr(mod, "__file__", None)
        if not path_str:
            continue
        try:
            mtime = Path(path_str).stat().st_mtime_ns
        except OSError:
            continue
        prev = _MODULE_MTIMES.get(path_str)
        _MODULE_MTIMES[path_str] = mtime
        if prev is not None and mtime != prev:
            importlib.reload(mod)

    core_file = getattr(mcp_core, "__file__", None)
    if core_file:
        try:
            cur_sha = hashlib.sha256(Path(core_file).read_bytes()).hexdigest()
        except OSError as exc:
            _CORE_RELOAD_ERROR = f"core_unreadable:{type(exc).__name__}"
            return
        if cur_sha != _CORE_SHA256 or _CORE_RELOAD_ERROR:
            spec = importlib.util.spec_from_file_location("agy_fleet_mcp_core", core_file)
            if spec is None or spec.loader is None:
                _CORE_RELOAD_ERROR = "core_spec_unavailable"
                return
            cand = importlib.util.module_from_spec(spec)
            try:
                spec.loader.exec_module(cand)
                for req_fn in ("dispatch_continuity_selector", "commander_digest", "sentinel_delta_pulse"):
                    if not callable(getattr(cand, req_fn, None)):
                        raise AttributeError(f"missing_{req_fn}")
            except Exception as exc:
                # Preserve last known-good `mcp_core` for read queries; block mutations via `_CORE_RELOAD_ERROR`
                _CORE_RELOAD_ERROR = f"{type(exc).__name__}:{str(exc)[:120]}"
                return
            sys.modules["agy_fleet_mcp_core"] = cand
            mcp_core = cand
            _CORE_SHA256 = cur_sha
            _CORE_RELOAD_ERROR = ""


def _resolve_repo_path(raw: str) -> Path:
    p = Path(str(raw).strip())
    return p if p.is_absolute() else (ROOT / p)


def _run_script(
    script_name: str, args: list[str], *, timeout: int = 45, text_cap: int | None = None,
) -> dict[str, Any]:
    script_path = SCRIPTS_DIR / script_name
    cmd = [sys.executable, "-B", str(script_path), *args]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"timeout:{script_name}:{timeout}s"}
    except OSError as exc:
        return {"ok": False, "error": f"spawn_failed:{type(exc).__name__}"}

    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    if out:
        try:
            parsed = json.loads(out)
            if isinstance(parsed, dict):
                parsed.setdefault("ok", proc.returncode == 0)
                return parsed
        except json.JSONDecodeError:
            pass
    result = {
        "ok": proc.returncode == 0,
        "rc": proc.returncode,
        "text": out[:2200],
        "stderr": err[:400] if err else "",
    }
    if text_cap is not None:
        encoded = out.encode("utf-8")
        result["text"] = encoded[:text_cap].decode("utf-8", errors="ignore")
        result["outputTruncated"] = len(encoded) > text_cap
    return result


def _coord_summary() -> dict[str, Any]:
    try:
        store = coord.Store(ROOT / "var" / "central-coord")
        doc = coord.read_status(store, read_only=True)
        claims = doc.get("claims") or []
        vqueue = doc.get("verifyQueue") or []
        pending_vq = [t for t in vqueue if t.get("state") == "pending"]
        return {
            "activeClaims": len(claims),
            "claimWorkers": [c.get("worker") for c in claims[:8]],
            "verifyQueue": len(pending_vq),
            "verifyTotal": len(vqueue),
            "portAuth": doc.get("portAuth"),
        }
    except Exception as exc:
        return {
            "activeClaims": 0,
            "claimWorkers": [],
            "verifyQueue": 0,
            "verifyTotal": 0,
            "portAuth": None,
            "degraded": True,
            "degradedReason": type(exc).__name__,
        }


def _wire_bytes(packet: dict[str, Any]) -> int:
    # FastMCP also emits a formatted TextContent representation.
    return len(json.dumps(packet, ensure_ascii=False, indent=2).encode("utf-8"))


def _eye_dispatch_from_selector(selector: str, check_live: bool = False, cap_bytes: int = 2400) -> dict[str, Any] | None:
    """Route 'eye:<view>[:<arg>]' selectors directly to in-process scripts.orch.eye.query_eye."""
    raw = str(selector or "").strip()
    if not raw.lower().startswith("eye:"):
        return None
    parts = raw.split(":", 2)
    view = parts[1].strip().lower() if len(parts) > 1 and parts[1].strip() else "summary"
    arg = parts[2].strip() if len(parts) > 2 else ""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from scripts.orch.eye import query_eye
    if view in ("port", "server-guard"):
        if not (arg.isascii() and arg.isdigit() and 1 <= len(arg) <= 5) or not (1 <= int(arg) <= 65535):
            return {"ok": False, "error": f"invalid_eye_{view.replace('-', '_')}_port"}
        port_num = int(arg)
    else:
        port_num = 0
    if view == "delta" and arg and not (arg.isascii() and arg.isdigit() and len(arg) <= 12):
        return {"ok": False, "error": "invalid_eye_delta_seq"}
    seq_num = int(arg) if view == "delta" and arg.isdigit() else 0
    try:
        res = query_eye(
            view,
            target_id="" if (port_num or seq_num) else arg,
            port=port_num,
            since_seq=seq_num,
            force_refresh=bool(check_live),
            cap_bytes=max(800, min(8000, int(cap_bytes))),
            repo_root=ROOT,
        )
    except Exception as exc:
        return {"ok": False, "error": f"eye_unavailable:{type(exc).__name__}", "failureClass": "STATE_DRIFT"}
    while _wire_bytes(res) > cap_bytes and isinstance(res.get("logicalRuntimes"), list) and res["logicalRuntimes"]:
        res["logicalRuntimes"] = res["logicalRuntimes"][:-1]
    return res


def _campaign_dispatch_from_selector(selector: str) -> dict[str, Any] | None:
    raw = str(selector or "").strip()
    if not raw.lower().startswith("campaign:"):
        return None
    target = raw.split(":", 1)[1].strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", target):
        return {"ok": False, "error": "invalid_campaign_selector"}
    try:
        import agy_continuous_engine as c_eng
        return c_eng.campaign_pulse_digest(target)
    except Exception as exc:
        return {"ok": False, "error": f"campaign_unavailable:{type(exc).__name__}"}


def _campaign_cockpit(packet: dict[str, Any]) -> dict[str, Any]:
    """Keep ownership, stop and handoff decisions intact. The full pulse remains available."""
    if _wire_bytes(packet) < COCKPIT_MAX_BYTES:
        return packet
    compact = {**packet, "truncated": True}
    for section, optional in (
        ("compactionCard", ("remainingAcceptance", "protectedCodexPaths", "remainingTasks")),
        ("termination", ("nextReadyIds",)),
        ("compactionCard", ("stageCounts", "schema", "campaignId", "recommendedAction")),
    ):
        detail = compact.get(section)
        if isinstance(detail, dict):
            compact[section] = {k: v for k, v in detail.items() if k not in optional}
            if _wire_bytes(compact) < COCKPIT_MAX_BYTES:
                return compact
    # Never truncate a control field into a different, apparently valid instruction.
    return {"ok": False, "error": "campaign_cockpit_overflow",
            "campaignId": str(packet.get("campaignId", ""))[:80]}


def _mutual_vision_dispatch_from_selector(
    selector: str, target_paths: str = "", cap_bytes: int = 1360,
) -> dict[str, Any] | None:
    """Route 'vision:*' and 'alloc:*' selectors to scripts.orch.mutual_vision."""
    raw = str(selector or "").strip().lower()
    if not (raw == "vision" or raw.startswith("vision:") or raw == "alloc" or raw.startswith("alloc:")):
        return None
    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from scripts.orch.mutual_vision import dispatch_mutual_vision_selector

        return dispatch_mutual_vision_selector(
            selector, ROOT, target_paths=target_paths, cap_bytes=max(480, min(6000, int(cap_bytes))),
        )
    except Exception as exc:
        return {"ok": False, "error": f"mutual_vision_unavailable:{type(exc).__name__}"}


@_register_tool
def agy_turn_cockpit(focus: str = "", target_paths: str = "", check_live: bool = False) -> dict[str, Any]:
    """Return a <1.4KB cockpit packet including optional scoped Git experience (or 'eye:<view>' / 'campaign:<id>' / 'continuity:<binding>' / 'vision:<persp>' / 'alloc:recommend')."""
    _refresh_modules()
    cont_res = mcp_core.dispatch_continuity_selector(focus, ROOT, cap_bytes=COCKPIT_MAX_BYTES - 40,
                                                  target_paths=target_paths)
    if cont_res is not None:
        return cont_res
    vis_res = _mutual_vision_dispatch_from_selector(focus, target_paths=target_paths, cap_bytes=COCKPIT_MAX_BYTES - 40)
    if vis_res is not None:
        return vis_res
    camp_res = _campaign_dispatch_from_selector(focus)
    if camp_res is not None:
        return _campaign_cockpit(camp_res)
    eye_res = _eye_dispatch_from_selector(focus, check_live=check_live, cap_bytes=COCKPIT_MAX_BYTES - 40)
    if eye_res is not None:
        return eye_res
    args = ["--for", "agy", "--json", "--skip-memsync"]
    if focus.strip():
        args.extend(["--ask", focus.strip()[:300]])
    if target_paths.strip():
        args.extend(["--target", target_paths.strip()[:300]])
    if check_live:
        args.append("--check-live")
    cockpit = _run_script("codex_turn_start_cli.py", args, timeout=20)
    with contextlib.redirect_stdout(io.StringIO()):
        cs = _coord_summary()
    if cockpit.get("schemaVersion") == "demo1.turn-start.v1":
        digest = render_for_codemode(cockpit, include_experience=False)
    else:
        digest = cockpit.get("text") or json.dumps(cockpit, ensure_ascii=False)[:1100]
    result = {"ok": bool(cockpit.get("ok", True)), "digest": digest, "coordinator": cs}
    if _wire_bytes(result) >= COCKPIT_MAX_BYTES:
        result["coordinator"] = {k: v for k, v in cs.items() if k not in {"claimWorkers", "portAuth"}}
        while result["digest"] and _wire_bytes(result) >= COCKPIT_MAX_BYTES:
            result["digest"] = result["digest"].rpartition("\n")[0]

    experience = cockpit.get("gitExperience")
    if (focus.strip() or target_paths.strip()) and isinstance(experience, dict) and experience:
        result["gitExperience"] = dict(experience)
        entries = experience.get("entries")
        if isinstance(entries, list):
            while entries and _wire_bytes(result) >= COCKPIT_MAX_BYTES:
                entries = entries[:-1]
                result["gitExperience"].update(entries=entries, truncated=True)
        if _wire_bytes(result) >= COCKPIT_MAX_BYTES:
            result.pop("gitExperience")
    return result


@_register_tool
def agy_batch_slice(
    slices: Optional[Union[list[str], str]] = None,
    exists: Optional[Union[list[str], str]] = None,
    hashes: Optional[Union[list[str], str]] = None,
    max_bytes: int = 2400,
) -> dict[str, Any]:
    """Batch multi-file slice/exists/hash checks via codex_batch_exec.py in one bounded call."""
    def _to_list(val: Any) -> list[str]:
        if val is None:
            return []
        if isinstance(val, str):
            s = val.strip()
            if s.startswith("["):
                val = json.loads(s)
            else:
                return [s] if s else []
        if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
            raise ValueError("Expected a list of strings")
        return val

    try:
        budget = max(400, min(12000, int(max_bytes)))
        sls, ex, hs = _to_list(slices)[:8], _to_list(exists)[:12], _to_list(hashes)[:12]
    except (ValueError, TypeError):
        return {"ok": False, "error": "invalid_batch_inputs"}
    args = ["--max-bytes", str(budget), "--compact"]
    for sl in sls:
        args.extend(["--slice", sl])
    if ex:
        args.extend(["--exists", *ex])
    if hs:
        args.extend(["--hashes", *hs])
    if len(args) <= 3:
        return {"ok": False, "error": "provide_slices_exists_or_hashes"}
    return _run_script("codex_batch_exec.py", args, timeout=20, text_cap=budget)


@_register_tool
def agy_fleet_validate(plan_path: str, auto_route: bool = True, max_workers: int = 20, worktree_root: str = "") -> dict[str, Any]:
    """Validate a 20-worker Devin fleet plan for file disjointness, model routing, and coordinator claim collisions."""
    p = _resolve_repo_path(plan_path)
    args = ["validate", "--plan", str(p), "--max-workers", str(int(max_workers))]
    if auto_route:
        args.append("--auto-route")
    if worktree_root.strip():
        args.extend(["--worktree-path", str(Path(worktree_root.strip()))])
    res = _run_script("devin_fleet_orchestrate.py", args, timeout=25)
    with contextlib.redirect_stdout(io.StringIO()):
        res["coordinator"] = _coord_summary()
    return res


def _normalized_sol_fallback_policy(max_sol_fallback: int) -> dict[str, Any]:
    return {
        "enabled": True,
        "maxConcurrent": min(4, max(1, int(max_sol_fallback))),
        "reserveVerifierSlots": 1,
        "dynamicPool": True,
        "enableBundling": False,
    }


@_register_tool
def agy_fleet_launch(
    plan_path: str,
    fleet_id: str = "",
    manifest_path: str = "",
    auto_route: bool = True,
    dry_run: bool = False,
    sequential: bool = True,
    max_workers: int = 20,
    instruction_ref: str = "",
    sol_review_task: str = "",
    handoff_only: bool | None = None,
    auto_sol_fallback: bool = False,
    max_sol_fallback: int = 1,
    worktree_root: str = "",
    execution_owner: str = "",
) -> dict[str, Any]:
    """Bind or advance managed manifests under Antigravity ('agy') or Codex ('codex') ownership."""
    _refresh_modules()
    if _CORE_RELOAD_ERROR:
        return {"ok": False, "status": "HOLD", "reason": "mcp-core-reload-failed", "detail": _CORE_RELOAD_ERROR}
    p = _resolve_repo_path(plan_path)
    req_owner = str(execution_owner or "").strip().lower()
    if req_owner and req_owner not in {"agy", "codex"}:
        return {"ok": False, "reason": "invalid-execution-owner"}
    if progress.is_progress_path(manifest_path):
        if worktree_root.strip():
            return {"ok": False, "reason": "progress-worktree-must-be-in-plan"}
        if dry_run or fleet_id:
            return {"ok": False, "reason": "continuation-conflicting-options"}
        manifest = _resolve_repo_path(manifest_path)
        auto_handoff = progress.handoff_path(ROOT, manifest.resolve())
        if auto_sol_fallback and not auto_handoff:
            return {"ok": False, "reason": "sol-fallback-requires-managed-handoff"}
        if auto_handoff and (manifest != manifest.resolve() or p.parent != manifest.parent
                             or p != p.resolve() or not p.name.endswith(".plan.json")):
            return {"ok": False, "reason": "codex-handoff-plan-scope"}
        kind, saved = _sniff_manifest_kind(manifest)
        codex_owned = kind == "progress" and saved.get("executionOwner") == "codex" and req_owner != "agy"
        if handoff_only is None:
            if req_owner == "agy":
                handoff_only = False
            else:
                handoff_only = auto_handoff and (codex_owned or not manifest.exists())
        args = ["advance", "--plan", str(p), "--manifest", str(manifest), "--agy-intake"]
        if req_owner:
            args.extend(["--execution-owner", req_owner])
        if handoff_only:
            args.append("--handoff-only")
        requested_sol_policy = _normalized_sol_fallback_policy(max_sol_fallback) if auto_sol_fallback else None
        if auto_sol_fallback:
            args.extend(["--auto-sol-fallback", "--dynamic-sol-pool", "--max-sol-fallback", str(requested_sol_policy["maxConcurrent"])])
        if not manifest.is_file() or max_workers != 20:
            args.extend(["--slots", str(int(max_workers))])
        if instruction_ref:
            args.extend(["--instruction-ref", instruction_ref])
        if sol_review_task:
            args.extend(["--sol-review", sol_review_task])
        if auto_handoff and codex_owned:
            try:
                if (saved.get("plan") != str(p) or saved.get("planSha256") != hashlib.sha256(p.read_bytes()).hexdigest()
                        or (max_workers != 20 and saved.get("slots") != int(max_workers))
                        or (instruction_ref and saved.get("instructionRef") != instruction_ref)
                        or (sol_review_task and saved.get("solReviewTask") != sol_review_task)
                        or (requested_sol_policy is not None and saved.get("solFallbackPolicy") != requested_sol_policy)):
                    return {"ok": False, "reason": "manifest-plan-or-settings-changed"}
                result = _progress_digest(progress.report(manifest, saved))
            except (OSError, ValueError, KeyError, AttributeError, TypeError):
                return {"ok": False, "reason": "progress-manifest-unreadable"}
        else:
            result = _progress_digest(_run_script("devin_fleet_orchestrate.py", args, timeout=210))
        if (auto_handoff and result.get("ok") and result.get("status") == "CONTINUE"
                and not result.get("campaignCommand")):
            try:
                result["handoff"] = progress.start_handoff(ROOT, manifest)
            except (OSError, ValueError):
                result["handoff"] = "supervisor-start-unavailable"
                if handoff_only:
                    result["ok"] = False
                    result["status"] = "HOLD"
                    result["reason"] = "supervisor-start-unavailable"
        return result
    if instruction_ref or sol_review_task or handoff_only or auto_sol_fallback or req_owner:
        return {"ok": False, "reason": "context-recovery-requires-progress-manifest"}
    args = ["launch", "--plan", str(p), "--max-workers", str(int(max_workers))]
    if fleet_id.strip():
        args.extend(["--fleet-id", fleet_id.strip()])
    if manifest_path.strip():
        args.extend(["--manifest", str(_resolve_repo_path(manifest_path))])
    if auto_route:
        args.append("--auto-route")
    if sequential:
        args.append("--sequential")
    if dry_run:
        args.append("--dry-run")
    if worktree_root.strip():
        args.extend(["--worktree-path", str(Path(worktree_root.strip()))])
    res = _run_script("devin_fleet_orchestrate.py", args, timeout=60)
    if isinstance(res, dict) and isinstance(res.get("workers"), list) and len(res["workers"]) > 20:
        res["workers"] = res["workers"][:20]
    return res


def _progress_digest(response: dict[str, Any]) -> dict[str, Any]:
    jobs = response.get("jobs")
    if not isinstance(jobs, dict):
        return response
    keep = ("ok", "status", "manifest", "plan", "executionOwner", "slots",
            "workspaceRoot", "hostBudget", "circuitBreaker",
            "detailedCounts", "supervisor", "solReview", "reviewReceiptGaps",
            "devinRecoveryState", "solFallbackPolicy", "campaignCommand")
    return {key: response[key] for key in keep if key in response} | {
        "counts": dict(Counter(job["stage"] for job in jobs.values())),
        "registered": sum(bool(job.get("run_id")) for job in jobs.values()),
    }


def _commander_digest(path: Path, state: dict[str, Any]) -> dict[str, Any]:
    """Read a decision receipt from the existing manifest without advancing the fleet."""
    return mcp_core.commander_digest(ROOT, path, state, progress)


def _sniff_manifest_kind(m_path: Path) -> tuple[str, dict[str, Any] | None]:
    try:
        doc = json.loads(m_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError):
        return ("invalid", None) if (progress.is_progress_path(m_path) or m_path.suffix.lower() == ".json") else ("legacy", None)
    if not isinstance(doc, dict):
        return ("unsupported", None) if progress.is_progress_path(m_path) or m_path.suffix.lower() == ".json" else ("legacy", None)
    if doc.get("schema") == progress.SCHEMA:
        return "progress", doc
    if "jobs" in doc:
        return "unsupported", None
    if isinstance(doc.get("workers"), list) or isinstance(doc.get("runs"), list) or not doc:
        return "legacy", doc
    return "unsupported", None


@_register_tool
def agy_fleet_pulse(manifest_path: str, stall_sec: float = 300.0, compact: bool = True,
                    decision_since: str | None = None) -> dict[str, Any]:
    """Read fleet or eye status. For commander:<manifest>, start decision_since='' and reuse the returned cursor."""
    _refresh_modules()
    commander = manifest_path.startswith("commander:")
    if decision_since is not None and not commander:
        return {"ok": False, "reason": "decision-cursor-requires-commander"}
    camp_res = _campaign_dispatch_from_selector(manifest_path)
    if camp_res is not None:
        return camp_res
    vis_res = _mutual_vision_dispatch_from_selector(manifest_path, cap_bytes=2400 if compact else 6000)
    if vis_res is not None:
        return vis_res
    eye_res = _eye_dispatch_from_selector(manifest_path, check_live=not compact, cap_bytes=2400 if compact else 6000)
    if eye_res is not None:
        return eye_res
    m_path = _resolve_repo_path(manifest_path.removeprefix("commander:"))
    if commander and not progress.handoff_path(ROOT, m_path):
        return {"ok": False, "reason": "commander-requires-managed-manifest"}
    if not m_path.is_file():
        return {"ok": False, "error": f"manifest_not_found:{m_path}"}
    kind, doc = _sniff_manifest_kind(m_path)
    if commander and kind != "progress":
        return {"ok": False, "reason": "commander-requires-progress-manifest"}
    if kind == "invalid":
        return {"ok": False, "reason": "progress-manifest-unreadable" if progress.is_progress_path(m_path) else "manifest-unreadable"}
    if kind == "unsupported":
        return {"ok": False, "reason": "progress-manifest-unreadable" if progress.is_progress_path(m_path) else "unsupported-manifest-schema"}
    if kind == "progress" and isinstance(doc, dict):
        try:
            if doc.get("schema") != progress.SCHEMA:
                raise ValueError("manifest-schema-mismatch")
            if commander:
                if decision_since is not None:
                    if str(decision_since).startswith("sentinel:"):
                        return mcp_core.sentinel_delta_pulse(ROOT, m_path, doc, str(decision_since).split(":", 1)[1].strip())
                    return sup_helper.project_progress_manifest_digest(m_path, decision_since=decision_since, document=doc)
                return _commander_digest(m_path, doc)
            return _progress_digest(progress.report(m_path, doc))
        except (OSError, ValueError, KeyError, AttributeError, TypeError, RuntimeError):
            return {"ok": False, "reason": "progress-manifest-unreadable"}
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            tri = rebalancer.inspect_fleet(m_path, stall_sec=float(stall_sec))
    except Exception as exc:
        return {"ok": False, "reason": f"inspect_fleet_error:{type(exc).__name__}", "failureClass": "STATE_DRIFT"}
    if not isinstance(tri, dict):
        return {"ok": False, "reason": "inspect_fleet_invalid_result", "failureClass": "IMPL_DEFECT"}
    items = tri.get("items") or []
    if compact:
        items = [it for it in items if isinstance(it, dict) and it.get("action") not in {"KEEP_ACCEPTED", "WAIT_IN_FLIGHT"}]
    response = {
        "ok": bool(tri.get("ok", False)),
        "reason": tri.get("reason"),
        "fleetId": tri.get("fleetId"),
        "counts": tri.get("counts", {}),
        "allTerminal": bool(tri.get("allTerminal", False)),
        "actionCounts": tri.get("actionCounts", {}),
        "attentionItems": items[:15],
        "omittedAttentionItems": max(0, len(items) - 15),
    }
    if compact:
        while response["attentionItems"] and len(json.dumps(response, ensure_ascii=False).encode("utf-8")) > 2400:
            response["attentionItems"].pop()
            response["omittedAttentionItems"] += 1
    return response


@_register_tool
def agy_fleet_rebalance(
    manifest_path: str,
    apply: bool = False,
    max_respawn: int = 5,
    max_verify: int = 8,
    stall_sec: float = 300.0,
    sol_fallback: bool = False,
    max_sol_fallback: int = 1,
) -> dict[str, Any]:
    """Verify unconfirmed DONE runs, compact+respawn stalled Devin workers, and optionally execute SOL 6.2 fallback."""
    m_path = _resolve_repo_path(manifest_path)
    if not m_path.is_file():
        return {"ok": False, "error": f"manifest_not_found:{m_path}"}
    with contextlib.redirect_stdout(io.StringIO()):
        importlib.reload(rebalancer)
        return rebalancer.rebalance_fleet(
            m_path,
            apply=bool(apply),
            max_respawn=int(max_respawn),
            max_verify=int(max_verify),
            stall_sec=float(stall_sec),
            sol_fallback=bool(sol_fallback),
            max_sol_fallback=min(4, max(1, int(max_sol_fallback))),
        )


@_register_tool
def agy_fleet_evidence(run_id_or_dir: str, cap_bytes: int = 2400) -> dict[str, Any]:
    """Build a redacted <2.4KB SOL evidence packet (changedFiles, sha256 anchors, commands, bounded excerpt)."""
    return _fleet_evidence(str(run_id_or_dir).strip(), cap_bytes)


def _exact_fleet_rows(run_ids):
    with contextlib.redirect_stdout(io.StringIO()):
        response = ds.batch_status(run_ids)
    if not isinstance(response, dict):
        return {}
    rows = response.get("runs") or response.get("results")
    return progress.exact_rows(rows, set(run_ids)) if isinstance(rows, list) else {}


# Registration states emitted by devin_sub's exact status reader, including stored legacy records.
_EXACT_REGISTRATION_STATES = frozenset({
    "PENDING", "DISPATCHING", "RUNNING", "DELIVERY_UNKNOWN", "INTERRUPTED_REBOOT",
    "DEFERRED_PRE_REBOOT", "DONE", "NEEDS_CONFIRM", "FAILED", "BLOCKED", "STOPPED",
    "CANCELLED", "DRY_OK", "DRY_WAIT", "DRY_FAIL",
})


def _fleet_status_fields(row):
    state = row.get("state")
    if not isinstance(state, str) or state not in _EXACT_REGISTRATION_STATES:
        state = "UNKNOWN"
    finished = state == "DONE" and row.get("terminal", True) is True
    review = row.get("sol2Verification")
    return {
        "state": state,
        "accepted": finished and row.get("accepted") is True,
        "independentlyVerified": finished and isinstance(review, dict)
        and review.get("independentSession") is True and review.get("ok") is True
        and review.get("verdict") == "PASS",
    }


def _fleet_evidence(raw: str, cap_bytes: int, status_row=None, *, include_details=True) -> dict[str, Any]:
    cap = max(800, min(3072, int(cap_bytes)))
    cand = Path(raw)
    telemetry_dir = run_id = None
    row = {}
    observed = _fleet_status_fields(row)
    if status_row is not None or progress.RUN_ID.fullmatch(raw) or not cand.is_dir():
        if ds is None:
            return {"ok": False, "error": "devin_sub_unavailable_for_run_id_lookup"}
        if status_row is None:
            status_row = _exact_fleet_rows([raw]).get(raw, {})
        row = status_row
        observed = _fleet_status_fields(row)
        # Older status readers returned a result directory without a state.
        legacy_result = "state" not in row and isinstance(row.get("result_dir"), str)
        if observed["state"] == "UNKNOWN" and not legacy_result:
            return {"ok": False, "error": "exact_run_id_unobserved", **observed,
                    "evidenceAvailable": False}
        run_id = raw
        res_dir = row.get("result_dir")
        run_dir = row.get("devin_run_dir")
        res_dir = res_dir.strip() if isinstance(res_dir, str) else ""
        run_dir = run_dir.strip() if isinstance(run_dir, str) else ""
        rdir = res_dir if (res_dir and Path(res_dir).is_dir()) else (run_dir or res_dir)
        if not rdir or not Path(rdir).is_dir():
            return {"ok": False, "error": "run_dir_unavailable", **observed, "evidenceAvailable": False}
        cand = Path(rdir)
        if include_details:
            export = rebalancer._locate_via_devin_sub_ledger(raw) if progress.RUN_ID.fullmatch(raw) else None
            telemetry_dir = export.parent if export else run_dir or None
    with contextlib.redirect_stdout(io.StringIO()):
        packet = pkt.build_packet(cand, ROOT, radius=2, cap=cap, telemetry_dir=telemetry_dir, run_id=run_id,
                                  include_atif=include_details)
    trace_info = _fleet_native_trace(telemetry_dir or cand, row, run_id) if include_details else None
    result = {
        "ok": True,
        "packetVersion": packet.get("packetVersion"),
        "runId": packet.get("runId"),
        "status": packet.get("status"),
        "summary": packet.get("summary", "")[:600],
        "changedFiles": packet.get("changedFiles", [])[:6],
        "receipts": packet.get("receipts", [])[:6],
        "verification": packet.get("verification", {}),
    }
    if "atif" in packet:
        result["atif"] = packet["atif"]
    if trace_info:
        result["trace"] = trace_info
    result["resultAvailable"] = "note" not in result["verification"]
    if run_id is not None:
        result.update(observed, evidenceAvailable=observed["state"] != "UNKNOWN" and result["resultAvailable"])
    _fit_fleet_evidence(result, cap)
    if include_details:
        _retain_experience(result, packet, row, cand, cap)
    return result


def _fleet_native_trace(run_dir, row, run_id):
    disp_dir = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "grokbot-tools" / "devin-dispatch"
    if not (disp_dir / "swe21_policy.py").is_file():
        return None
    try:
        if str(disp_dir) not in sys.path:
            sys.path.insert(0, str(disp_dir))
        import swe21_policy as _s21
        trace = _s21.extract_atif_trace(run_dir, requested_model=row.get("requestedModel") or "",
                                       sub_run_id=run_id or "")
        if row.get("state"):
            trace["status"] = row["state"]
        if row.get("billing") and not trace["billing"]["evidenceSource"]:
            trace["billing"] = row["billing"]
        return trace
    except Exception:
        return None


def _fit_fleet_evidence(result, cap):
    for key in ("trace", "atif", "summary", "receipts"):
        if _wire_bytes(result) <= cap:
            return
        result.pop(key, None)
    while result["changedFiles"] and _wire_bytes(result) > cap:
        result["changedFiles"] = result["changedFiles"][:-1]
    if _wire_bytes(result) > cap:
        verification = result.get("verification", {})
        result["verification"] = {key: verification[key] for key in
                                  ("verificationStatus", "acceptanceBlocked") if key in verification}
        if _wire_bytes(result) > cap:
            result.pop("verification", None)


def _retain_experience(result, packet, status_row, run_dir, cap):
    keys = ("commitSha", "experienceLinks")
    experience = {key: packet.get(key, status_row.get(key)) for key in keys}
    if any(value is None for value in experience.values()):
        # The packet builder projects the run result onto its own schema.
        source = pkt.load_result(run_dir)
        if isinstance(source, dict):
            for key in keys:
                if experience[key] is None:
                    experience[key] = source.get(key)
    for key, value in experience.items():
        if value is None:
            continue
        try:
            if pkt.SECRET_RE.search(json.dumps(value, ensure_ascii=False)):
                continue
            candidate = {**result, key: value}
            if key == "commitSha":
                _fit_fleet_evidence(candidate, cap)
            if _wire_bytes(candidate) <= cap:
                result.clear()
                result.update(candidate)
        except (TypeError, ValueError):
            continue


@_register_tool
def agy_fleet_evidence_batch(run_ids: list[str], cap_bytes: int = 12000) -> dict[str, Any]:
    """Read compact evidence for up to 20 distinct exact registration IDs."""
    if (not isinstance(run_ids, list) or not 1 <= len(run_ids) <= 20 or any(
        not isinstance(run_id, str) or not progress.RUN_ID.fullmatch(run_id) for run_id in run_ids
    ) or len(set(run_ids)) != len(run_ids)):
        return {"ok": False, "error": "invalid_exact_run_ids"}
    if ds is None:
        return {"ok": False, "error": "devin_sub_unavailable_for_run_id_lookup"}
    budget = max(800, min(12000, cap_bytes))
    rows = _exact_fleet_rows(run_ids)
    resume_rows = [{"runId": rid, **_fleet_status_fields(rows.get(rid, {}))} for rid in run_ids]
    identity = sorted(resume_rows, key=lambda row: row["runId"])
    resume_hash = hashlib.sha256(json.dumps(identity, sort_keys=True).encode("utf-8")).hexdigest()
    missing = sum(row["state"] == "UNKNOWN" for row in resume_rows)
    result = {"ok": missing == 0, "resumeHash": resume_hash, "missing": missing,
              "requested": len(run_ids), "packets": [], "omitted": len(run_ids)}

    def over_budget():
        return _wire_bytes(result) > budget

    for row in resume_rows:
        evidence = _fleet_evidence(row["runId"], 2200, rows.get(row["runId"], {}), include_details=False)
        available = row["state"] != "UNKNOWN" and evidence["ok"] and evidence.get("resultAvailable") is True
        minimal = {**row, "evidenceAvailable": available}
        if available:
            minimal["verification"] = evidence.get("verification", {})
            minimal["summary"] = evidence.get("summary", "")
        result["packets"].append(minimal)
        if over_budget():
            minimal.pop("summary", None)
            minimal.pop("verification", None)
            if over_budget():
                result["packets"].pop()
                break
        result["omitted"] -= 1
    return result


@_register_tool
def agy_fleet_sol_packet(run_ids: list[str], cap_bytes: int = 12000) -> dict[str, Any]:
    """Return the exact-ID evidence packet for independent Sol review."""
    return agy_fleet_evidence_batch(run_ids, cap_bytes)


@_register_tool
def agy_fleet_finalize(
    manifest_path: str,
    verify_chat: bool = False,
    verify_target: str = "main",
    dry_run: bool = False,
    continuation_plan: str = "",
) -> dict[str, Any]:
    """Finalize a legacy or progress manifest or advance a pinned plan and collect its new receipts."""
    _refresh_modules()
    if _CORE_RELOAD_ERROR:
        return {"ok": False, "status": "HOLD", "reason": "mcp-core-reload-failed", "detail": _CORE_RELOAD_ERROR}
    m_path = _resolve_repo_path(manifest_path)
    if continuation_plan:
        if verify_chat or dry_run:
            return {"ok": False, "reason": "continuation-conflicting-options"}
        plan = _resolve_repo_path(continuation_plan)
        args = ["advance", "--plan", str(plan), "--manifest", str(m_path), "--agy-intake"]
        return _progress_digest(_run_script("devin_fleet_orchestrate.py", args, timeout=210))
    if not m_path.is_file():
        return {"ok": False, "error": f"manifest_not_found:{m_path}"}
    args = ["finalize", "--manifest", str(m_path), "--rollup"]
    if verify_chat:
        args.extend(["--verify-chat", "--verify-target", verify_target if verify_target in ("main", "dev") else "main"])
    if dry_run:
        args.append("--dry-run")
    res = _run_script("devin_fleet_orchestrate.py", args, timeout=90 if verify_chat else 35)
    with contextlib.redirect_stdout(io.StringIO()):
        res["coordinator"] = _coord_summary()
    return res


def main() -> int:
    try:
        mcp.run(transport="stdio")
    finally:
        if _tool_worker is not None:
            _tool_worker.shutdown(cancel_futures=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
