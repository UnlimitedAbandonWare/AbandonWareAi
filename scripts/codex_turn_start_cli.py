"""codex_turn_start_cli - one-call session-startup cockpit (stdlib only).

Collapses the repeated session-start probes agents ran as 5+ separate
shell calls (vibe_preflight, vibe_cockpit, agent_scope_lease who,
dot_tool_pick, memsync/checkpoint probes) into one read-only report.
Every check runs in-process where the underlying tool exposes a pure
Python entry point, so a typical run finishes in about a second.

Checks (all fail-soft; degraded data lands in fields, never exit codes):
  preflight   vibe_preflight.collect: contextPack, memsync files, lease
              locks, journals, liveState, codexSession, plus in-process
              dot_tool_pick digest when --ask is given (same pick as the
              dot_tool_pick.py CLI, no subprocess)
  scopeLease  agent_scope_lease: fast_lease_summary counts + open
              claims/journals; --target adds a fast_conflict_decision
              overlap verdict (observation only - claim leases via
              agent_scope_lease.py, never through this tool)
  cockpit     vibe_cockpit.collect: /chat probe, devin queue states,
              dispatch caps (its queue index write is the tool's own
              runtime cache under grokbot-tools, never the repo), plus
              devinModels (devin-dispatch/ratelimit-cooldown.json dual-
              model headroom), ctxPack staleness and tokenDietHints
  memsync     memsync heartbeat digest, in-process read-only
              (--skip-memsync -> skipped)
  checkpoint  opt-in --checkpoint: bounded checkpoint_doctor --latest
              subprocess (read-only inspect of the newest cycle)
  env         env_session_ensure Tier 1/2 health digest, read-only by
              default; --ensure-env permits one guarded detached recovery tick
  gitExperience  optional read-only recall for --ask or --target
  gitCycle       bounded local Git health and latest daily receipt
  springCycle    optional Spring triage recommendation for --ask or --target

Exit 0 = report produced; argparse usage errors exit 2. Claiming a
lease, writing a journal, and `memsync.py tick` stay separate explicit
steps - this tool only observes.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

if __package__:
    from .codex_git_inspect import run_owned_capture
else:
    from codex_git_inspect import run_owned_capture

KST = timezone(timedelta(hours=9))
CAP = 140
LIVE_URL = "http://127.0.0.1:18180/chat"
HOOK_STDIN_MAX = 65536
HOOK_CONTEXT_MAX_BYTES = 1100
HOOK_STDOUT_MAX_BYTES = 1197  # Reserve the Windows stdout line ending.
CODEMODE_MAX_BYTES = 900
GIT_EXPERIENCE_MAX_BYTES = 900
JSON_MAX_BYTES = 8192
ENV_PROBE_TIMEOUT_SEC = 0.2
FIXED_CORE_LINES = (
    r"AWX fixed-core v1|root=C:\AbandonWare\demo-1\demo-1\src|surface=/chat:18180",
    "Rules: LIVE_STATE first; no secrets/git writes; lease+preimage before edit; 401/403/429 no-replay; verify claims.",
    "Route: dot_tool_pick first; model from managed policy only; CONTEXT_PACK only when FRESH.",
    "Pre-ask: self-investigate first; no request_user_input_async before local lookup/alternatives; hold only blocked external lanes, continue independent work.",
)

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))


def _import_module(name):
    for cand in (name, "scripts." + name):
        try:
            return importlib.import_module(cand)
        except ModuleNotFoundError:
            continue
    return None


def _mod(name):
    return _import_module(name)


def _clip(text, cap=CAP):
    s = " ".join(str(text or "").split())
    return s if len(s) <= cap else s[:cap - 1] + "…"


def _split_targets(values):
    out = []
    for raw in values or []:
        out += [t.strip() for t in str(raw).split(",") if t.strip()]
    return out


def check_git_experience(root, ask, targets):
    """Return the optional recall digest only when it fits the JSON budget."""
    try:
        mod = _mod("git_experience_recall")
        if mod is None:
            return None
        need_lookup = getattr(mod, "startup_recall_needed", None)
        if need_lookup is not None and not need_lookup(ask, targets):
            return None
        digest = mod.recall(root, ask=ask, targets=targets, limit=3,
                            max_bytes=GIT_EXPERIENCE_MAX_BYTES)
        if isinstance(digest, dict) and digest:
            encoded = json.dumps(digest, ensure_ascii=False).encode("utf-8")
            if len(encoded) <= GIT_EXPERIENCE_MAX_BYTES:
                return digest
    except Exception:
        pass  # Optional import, lookup, or serialization failure.
    return None


def check_git_cycle(root, ask, targets):
    """Read the local health fields without probing the scheduler or ownership."""
    try:
        request = " ".join([ask or "", *targets]).casefold()
        if not ((root / "var/git-autocommit/daily").is_dir()
                or re.search(r"\b(?:git|auto[-_ ]?commit)\b|git_(?:cycle|backlog)", request)):
            return None
        import git_cycle_health as health
        directory = health.gate.git_dir(root)
        if directory is None or not health.exact_root(root):
            return None
        head = health.git_text(root, "rev-parse", "--verify", "HEAD")
        daily = health.latest_daily(root)
        if daily:
            daily = {key: daily.get(key) for key in (
                "outcome", "dryRun", "finishedAtUtc", "committedCount", "deferredCount")}
        return {"head": head[:12] or None, "indexLocked": (directory / "index.lock").exists(),
                "userCommitWindowOpen": health.gate.user_commit_window_open(root) is not None,
                "latestDaily": daily}
    except Exception:
        return None  # Missing local Git evidence never blocks startup.


def git_cycle_line(cycle):
    daily = cycle.get("latestDaily") or {}
    return "git=%s index=%s window=%s daily=%s%s(%s/%s)" % (
        cycle.get("head") or "-", "locked" if cycle["indexLocked"] else "free",
        "open" if cycle["userCommitWindowOpen"] else "closed",
        _clip(daily.get("outcome") or "-", 25), "[dry]" if daily.get("dryRun") else "",
        daily.get("committedCount") if daily.get("committedCount") is not None else "-",
        daily.get("deferredCount") if daily.get("deferredCount") is not None else "-")


def check_spring_cycle(ask, targets):
    """Recommend a command without running Spring tools or probing a port."""
    if not ask and not targets:
        return None
    try:
        from dot_tool_pick import SPRING_HINT, spring_cycle_command
        command = spring_cycle_command(ask, targets)
        if command:
            return {"recommendedCmd": command, "hint": SPRING_HINT}
    except Exception:
        pass  # A recommendation must never block turn startup.
    return None


def check_preflight(root, codex_home, ask, for_agent, check_live, timeout,
                    uaw_cached_only=True):
    """vibe_preflight.collect digest; tool_pick comes back inside it."""
    mod = _mod("vibe_preflight")
    if mod is None:
        return {"status": "skip", "reason": "vibe-preflight-module-absent"}
    try:
        rep = mod.collect(root, codex_home,
                          live_url=LIVE_URL if check_live else None,
                          live_timeout=timeout, tool_pick=ask,
                          for_agent=for_agent,
                          # Scoped history is collected by check_git_experience.
                          historical_knowledge="", uaw_cached_only=uaw_cached_only)
    except Exception as exc:
        return {"status": "warn", "reason": type(exc).__name__}
    checks = rep.get("checks") or {}
    bad = [n for n, row in checks.items()
           if isinstance(row, dict)
           and row.get("status") not in (None, "ok", "skip")]
    tp = checks.get("toolPick") or {}
    row = {"status": "warn" if bad else "ok",
           "verdict": rep.get("verdict"), "warnChecks": bad,
           "toolPick": {k: tp.get(k) for k in (
               "status", "intent", "skill", "routeSource", "primaryCommand",
               "routeMode", "executionStatus")}}
    if check_live and isinstance(checks.get("live18180"), dict):
        row["live18180"] = checks["live18180"]
    return row


def _target_decision(mod, root, targets, row):
    try:
        dec = mod.fast_conflict_decision(root, list(targets))
    except Exception as exc:
        return {"status": "warn", "reason": type(exc).__name__}
    if not dec.get("allowed"):
        row["status"] = "warn"
        row["reason"] = dec.get("reason") or "target-blocked"
    return {"allowed": bool(dec.get("allowed")),
            "conflictingLeaseCount": dec.get("conflictingLeaseCount"),
            "unknownScopeCount": dec.get("unknownScopeCount"),
            "conflictingPaths": (dec.get("conflictingPaths") or [])[:6],
            "reason": dec.get("reason") or ""}


def check_scope_lease(root, targets):
    """agent_scope_lease `who` counts + optional target overlap verdict."""
    mod = _mod("agent_scope_lease")
    if mod is None:
        return {"status": "skip", "reason": "scope-lease-module-absent"}
    try:
        summary = mod.fast_lease_summary(root)
        open_claims = sum(1 for c in mod.iter_claims(root)
                          if not c.get("released"))
        journals = sum(1 for _ in mod.iter_journals(root))
    except Exception as exc:
        return {"status": "warn", "reason": type(exc).__name__}
    row = {"status": "ok",
           "active": summary.get("sourceLeaseActiveCount", 0),
           "expired": summary.get("sourceLeaseExpiredCount", 0),
           "corrupt": summary.get("sourceLeaseCorruptCount", 0),
           "blocking": summary.get("sourceLeaseBlockingCount", 0),
           "openClaims": open_claims, "activeJournals": journals}
    if row["corrupt"]:
        row["status"], row["reason"] = "warn", "corrupt-leases"
    if targets:
        row["targetDecision"] = _target_decision(mod, root, targets, row)
    return row


def env_compact_state(payload):
    """Map the detailed ensure result to the public ok/degraded/recovering tri-state."""
    if not isinstance(payload, dict):
        return "degraded"
    status = str(payload.get("status") or "").upper()
    recovery = payload.get("recovery") if isinstance(payload.get("recovery"), dict) else {}
    if status in {"RECOVERY_SPAWNED", "RECOVERY_LOCKED"} or recovery.get("spawned") is True:
        return "recovering"
    if status == "HEALTHY" or payload.get("healthy") is True:
        return "ok"
    lock = payload.get("lock") if isinstance(payload.get("lock"), dict) else {}
    counts = payload.get("counts") if isinstance(payload.get("counts"), dict) else {}
    if lock.get("held") is True and (payload.get("downServices") or counts.get("down")):
        return "recovering"
    return "degraded"


def check_env_session(root, ensure=False, timeout_sec=ENV_PROBE_TIMEOUT_SEC):
    """Bounded env_session_ensure digest; no recovery unless explicitly requested."""
    try:
        mod = _import_module("env_session_ensure")
    except Exception as exc:
        return {"status": "warn", "state": "degraded", "ensure": bool(ensure),
                "reason": type(exc).__name__}
    if mod is None:
        return {"status": "warn", "state": "degraded", "ensure": bool(ensure),
                "reason": "env-session-ensure-module-absent"}
    try:
        payload = mod.ensure_environment(
            root=root, ensure=bool(ensure), refresh_meta=False,
            timeout_sec=timeout_sec)
    except Exception as exc:
        return {"status": "warn", "state": "degraded", "ensure": bool(ensure),
                "reason": type(exc).__name__}
    if not isinstance(payload, dict):
        return {"status": "warn", "state": "degraded", "ensure": bool(ensure),
                "reason": "env-session-ensure-invalid-payload"}

    state = env_compact_state(payload)
    recovery = payload.get("recovery") if isinstance(payload.get("recovery"), dict) else {}
    lock = payload.get("lock") if isinstance(payload.get("lock"), dict) else {}
    counts = payload.get("counts") if isinstance(payload.get("counts"), dict) else {}
    row = {
        "status": "ok" if state == "ok" else "warn",
        "state": state,
        "reason": "" if state == "ok" else str(payload.get("status") or "unknown").lower(),
        "ensure": bool(ensure),
        "envStatus": payload.get("status"),
        "catalogMode": payload.get("catalogMode"),
        "counts": counts,
        "downServices": [str(x) for x in (payload.get("downServices") or [])][:8],
        "unknownServices": [str(x) for x in (payload.get("unknownServices") or [])][:8],
        "heldServices": [str(x) for x in (payload.get("heldServices") or [])][:8],
        "lock": {"held": bool(lock.get("held")), "state": lock.get("state")},
        "recovery": {
            "needed": bool(recovery.get("needed")),
            "spawned": bool(recovery.get("spawned")),
            "detached": bool(recovery.get("detached")),
            "pid": recovery.get("pid") if recovery.get("spawned") else None,
            "reason": recovery.get("reason"),
        },
        "elapsedMs": payload.get("elapsedMs"),
    }
    if payload.get("error"):
        row["error"] = payload.get("error")
    return row


def env_line(env):
    counts = env.get("counts") if isinstance(env.get("counts"), dict) else {}
    down = [str(x) for x in (env.get("downServices") or [])]
    held = [str(x) for x in (env.get("heldServices") or [])]
    if down:
        down_text = ",".join(down[:2])
        if len(down) > 2:
            down_text += "+%d" % (len(down) - 2)
    else:
        down_text = "-"
    held_suffix = ""
    if held:
        held_label = ",".join(held[:2]) + ("+%d" % (len(held) - 2) if len(held) > 2 else "")
        held_suffix = " held=%s(no-retry)" % _clip(held_label, 36)
    state = env.get("state") or "degraded"
    recovery = env.get("recovery") if isinstance(env.get("recovery"), dict) else {}
    lock = env.get("lock") if isinstance(env.get("lock"), dict) else {}
    if recovery.get("spawned"):
        recovery_text = "spawned"
    elif state == "recovering" and lock.get("held"):
        recovery_text = "lock-held"
    elif state == "ok":
        recovery_text = "-"
    else:
        recovery_text = _clip(recovery.get("reason") or env.get("reason") or "-", 36)
    return "env         env=%s up=%s/%s down=%s%s recovery=%s elapsed=%sms" % (
        state, counts.get("healthy", "-"), counts.get("total", "-"),
        _clip(down_text, 56), held_suffix, recovery_text, env.get("elapsedMs", "-"))


DEVIN_MODEL_NAMES = ("swe-2-1-max",)


def _devin_policy_window():
    """Read shared SWE-2.1 Max promo window status & 24h warning cleanly."""
    disp_dir = Path.home() / "grokbot-tools" / "devin-dispatch"
    try:
        if str(disp_dir) not in sys.path:
            sys.path.insert(0, str(disp_dir))
        import swe21_policy
        return swe21_policy.check_free_window(write_alert=False)
    except Exception:
        return None


def _clip_utf8_lines(lines, max_bytes, *, separator_bytes=1):
    """Join lines strictly on UTF-8 byte boundaries."""
    kept = []
    used = 0
    for raw in lines:
        line = str(raw).replace("\r", " ").replace("\n", " ")
        candidate = line.encode("utf-8")
        sep = separator_bytes if kept else 0
        if used + sep + len(candidate) <= max_bytes:
            kept.append(line)
            used += sep + len(candidate)
            continue
        rem = max_bytes - used - sep
        if not kept and rem > 3:
            trimmed = candidate[:rem - 1].decode("utf-8", errors="ignore") + "…"
            while len(trimmed.encode("utf-8")) > rem and trimmed:
                trimmed = trimmed[:-1]
            kept.append(trimmed)
        break
    return "\n".join(kept)


def _devin_models(cooldown_path, policy_window=None):
    """ratelimit-cooldown.json digest: policy selection decoupled from cooldown."""
    win = _devin_policy_window() if policy_window is None else policy_window
    expired = bool(isinstance(win, dict) and win.get("expired"))
    win_model = str(win.get("model") or "") if isinstance(win, dict) else ""
    selected_model = win_model if (win_model and not expired) else None
    selection_reason = (
        "managed-policy-free-window" if selected_model
        else ("managed-policy-expired" if expired else "managed-policy-unavailable")
    )
    policy_rev = (win.get("freeUntilKst") or win.get("policyVersion")) if isinstance(win, dict) else None
    entitlement = {
        "state": ("expired" if expired else ("verifiedFree" if selected_model else "unavailable")),
        "billingStatus": (win.get("billingStatus") if isinstance(win, dict) else "UNAVAILABLE") or "UNAVAILABLE",
        "freeUntilKst": win.get("freeUntilKst") if isinstance(win, dict) else None,
        "expiringWithin24h": bool(isinstance(win, dict) and win.get("expiringWithin24h")),
    }
    base = {
        "selectedModel": selected_model,
        "picked": selected_model,
        "selectionReason": selection_reason,
        "policyRevision": policy_rev,
        "entitlement": entitlement,
        "observedExecution": "unknown",
        "freeWindow": win,
    }
    try:
        raw = Path(cooldown_path).read_text(
            encoding="utf-8-sig", errors="replace")
    except OSError:
        return {"status": "skip" if selected_model else "warn",
                "reason": "cooldown-file-absent", **base,
                "cooldown": {"selected": False, "globalActive": False}}
    try:
        doc = json.loads(raw)
    except ValueError:
        return {"status": "warn", "reason": "cooldown-file-bad-json", **base,
                "cooldown": {"selected": False, "globalActive": False}}
    if not isinstance(doc, dict):
        return {"status": "warn", "reason": "cooldown-file-non-dict", **base,
                "cooldown": {"selected": False, "globalActive": False}}
    raw_models = doc.get("models")
    models = {}
    if isinstance(raw_models, dict):
        ordered_names = [name for name in DEVIN_MODEL_NAMES if name in raw_models]
        ordered_names += sorted(name for name in raw_models if name not in ordered_names)
        for name in ordered_names:
            m = raw_models.get(name)
            if isinstance(m, dict):
                hits = m.get("hitsInLookback")
                models[name] = {
                    "active": bool(m.get("active")),
                    "hitsInLookback": hits if type(hits) is int else None,
                    "cooldownUntilUtc": _clip(
                        m.get("cooldownUntilUtc") or "-", 40)}
    if not models and doc.get("model"):
        hits = doc.get("hitsInLookback")
        models[str(doc.get("model"))] = {
            "active": bool(doc.get("active")),
            "hitsInLookback": hits if type(hits) is int else None,
            "cooldownUntilUtc": _clip(doc.get("cooldownUntilUtc")
                                      or "-", 40)}
    active = [n for n, m in models.items() if m.get("active")]
    sel_cd = (models.get(selected_model) or {}) if selected_model else {}
    warn_window = bool(isinstance(win, dict) and (win.get("expiringWithin24h") or win.get("expired")))
    status = "warn" if (active or warn_window or not selected_model) else "ok"
    reason = ("cooldown-active:" + ",".join(active) if active
              else (str(win.get("billingStatus") or "") if warn_window
                    else (selection_reason if not selected_model else "")))
    return {"status": status,
            "reason": reason,
            **base,
            "scanTargetModel": doc.get("model"),
            "models": models,
            "cooldown": {
                "selected": bool(sel_cd.get("active")),
                "globalActive": bool(doc.get("globalActive")),
                "untilUtc": sel_cd.get("cooldownUntilUtc"),
            },
            "globalActive": bool(doc.get("globalActive")),
            "checkedAtUtc": _clip(doc.get("checkedAtUtc") or "-", 40)}


def _ctx_pack_stale(root, codex_home, ctx_row):
    """Canonical CONTEXT_PACK staleness (startup_digest) with normalized fallback."""
    mod = _mod("build_codex_context_pack")
    if mod is not None:
        try:
            pack = (Path(root) / "data/agent-handoff"
                    / "toolopt1101-context-pack" / "CONTEXT_PACK.md")
            fn = getattr(mod, "startup_digest", mod.pack_digest)
            digest = fn(Path(root), Path(codex_home) / "skills", pack)
            raw_check = str(digest.get("check") or "UNKNOWN").strip().upper()
            check = raw_check if raw_check in ("FRESH", "STALE", "MISSING", "UNKNOWN") else "UNKNOWN"
            return (check != "FRESH",
                    check, digest.get("staleTop") or [])
        except Exception:
            pass
    return True, "UNKNOWN", []


def _token_diet_hints(cp):
    """Concise diet hints (<=4) without inferring non-policy model switches."""
    hints = []
    dm = cp.get("devinModels") or {}
    models = dm.get("models") or {}
    cooled = sorted(n for n, m in models.items() if m.get("active"))
    selected = dm.get("selectedModel") or dm.get("picked") or "swe-2-1-max"
    if cooled:
        until = models[cooled[0]].get("cooldownUntilUtc") or "-"
        hints.append(
            "%s cooldown until %s; keep managed policy %s (no automatic alternate)"
            % ("/".join(cooled),
               _clip(until, 20) if len(cooled) == 1 else "staggered",
               selected))
    states = ((cp.get("queue") or {}).get("states") or {})
    live = sum(int(states.get(s) or 0)
               for s in ("RUNNING", "DISPATCHING", "PENDING"))
    if live or cooled:
        hints.append("devin_sub_wait(run_ids=[...], wait_mode=\"all\") "
                     "over serial waits")
    pack = cp.get("ctxPack") or {}
    check_state = str(pack.get("check") or ("STALE" if pack.get("stale") else "")).upper()
    if check_state == "UNKNOWN":
        hints.append("CONTEXT_PACK digest UNKNOWN -> python -B "
                     "scripts/build_codex_context_pack.py --digest")
    elif pack.get("stale") or check_state in ("STALE", "MISSING"):
        hints.append("CONTEXT_PACK stale -> python -B "
                     "scripts/build_codex_context_pack.py --refresh-if-stale")
    elif check_state == "FRESH":
        hints.append("reuse CONTEXT_PACK.md (FRESH)")
    hints.append("codex_batch_exec.py --slice/--max-bytes for "
                 "multi-file reads")
    return hints[:4]


def check_cockpit(root, codex_home, *, probe_chat=True):
    """vibe_cockpit.collect digest + devin model headroom + diet hints."""
    mod = _mod("vibe_cockpit")
    if mod is None:
        return {"status": "skip", "reason": "vibe-cockpit-module-absent"}
    try:
        paths = mod.paths_default(str(root))
        d = mod.collect(paths, queue_index=False) if probe_chat else mod.collect(
            paths, queue_index=False, probe_chat=False)
    except Exception as exc:
        return {"status": "warn", "reason": type(exc).__name__}
    chat = d.get("chat") or {}
    q, disp = d.get("queue") or {}, d.get("dispatch") or {}
    ctx = d.get("ctx_pack") or {}
    stale, ctx_check, stale_top = _ctx_pack_stale(root, codex_home, ctx)
    chat_ok = True if not probe_chat else bool(chat.get("ok"))
    chat_info = ({"status": "not-run"} if not probe_chat else {
        k: chat.get(k) for k in ("ok", "code", "ms", "error")
        if chat.get(k) is not None})
    row = {"status": "ok" if chat_ok else "warn",
           "reason": "" if chat_ok else "chat-probe-down",
           "chat": chat_info,
           "queue": {"total": q.get("total"), "recent": q.get("recent"),
                     "states": q.get("states") or {}},
           "dispatch": {"maxConcurrent": disp.get("maxConcurrent"),
                        "minFreeRamGB": disp.get("minFreeRamGB"),
                        "locks": disp.get("locks")},
           "devinModels": _devin_models(
               paths["dispatch"] / "ratelimit-cooldown.json"),
           "ctxPack": {"ok": ctx.get("ok"), "ageMin": ctx.get("age_min"),
                       "kb": ctx.get("kb"), "check": ctx_check,
                       "stale": stale}}
    if stale_top:
        row["ctxPack"]["staleTop"] = stale_top[:3]
    row["tokenDietHints"] = _token_diet_hints(row)
    if row["devinModels"].get("status") == "warn":
        row["status"] = "warn"
        row["reason"] = (row["reason"] + ";" if row["reason"] else "") + (
            row["devinModels"].get("reason") or "cooldown-active")
    return row


def check_memsync(skip):
    """In-process memsync heartbeat digest - same fields as `status`."""
    if skip:
        return {"status": "skip", "reason": "--skip-memsync"}
    mod = _mod("memsync")
    if mod is None:
        return {"status": "skip", "reason": "memsync-module-absent"}
    try:
        p = mod.P()
        hb = mod.jload(p.heartbeat, {}) or {}
        age = int(time.time() - hb.get("epoch", 0)) if hb else None
        flag = os.path.exists(p.flag)
        stale = age is None or age >= 900
        reason = ("grok-session-changed" if flag
                  else "heartbeat-stale" if stale else "")
        return {"status": "warn" if reason else "ok", "reason": reason,
                "entries": hb.get("entries"),
                "tickCount": hb.get("tick_count"), "ageSec": age,
                "grokFlag": flag, "hbTs": hb.get("ts")}
    except Exception as exc:
        return {"status": "warn", "reason": type(exc).__name__}


def check_checkpoint(root, enabled, timeout):
    """Opt-in bounded `checkpoint_doctor.py --latest` subprocess."""
    if not enabled:
        return {"status": "skip", "reason": "pass --checkpoint to run"}
    script = root / "scripts" / "checkpoint_doctor.py"
    if not script.is_file():
        return {"status": "skip", "reason": "checkpoint-doctor-absent"}
    try:
        proc = run_owned_capture(
            [sys.executable, "-B", str(script), "--latest", "--root",
             str(root)],
            timeout=timeout, cwd=str(root))
    except subprocess.TimeoutExpired:
        return {"status": "warn", "reason": "timeout-%ss" % timeout}
    except OSError as exc:
        return {"status": "warn", "reason": type(exc).__name__}
    row = {"status": "ok" if proc.returncode == 0 else "warn",
           "exit": proc.returncode}
    try:
        doc = json.loads(proc.stdout)
    except (ValueError, TypeError):
        return {**row, "status": "error", "reason": "non-json-output"}
    if not isinstance(doc, dict):
        return {**row, "status": "error", "reason": "invalid-checkpoint-shape"}
    row["verdict"] = doc.get("status")
    row["reason"] = doc.get("reason")
    row["run"] = doc.get("run") or doc.get("runDir")
    return row


def _sync_cockpit_chat_from_live(preflight_row, cockpit_row):
    live = (preflight_row or {}).get("live18180")
    if not isinstance(live, dict) or not isinstance(cockpit_row, dict):
        return
    chat_info = {"ok": bool(live.get("up"))}
    for key in ("code", "ms", "error"):
        if live.get(key) is not None:
            chat_info[key] = live[key]
    cockpit_row["chat"] = chat_info
    if not chat_info["ok"]:
        cockpit_row["status"] = "warn"
        reason = cockpit_row.get("reason") or ""
        if "chat-probe-down" not in reason:
            cockpit_row["reason"] = f"{reason};chat-probe-down" if reason else "chat-probe-down"


def check_mutual_vision(root, for_agent, ask, targets):
    """Build bounded 6-dimension cross-desktop Mutual Vision packet (fail-soft)."""
    try:
        root_str = str(Path(root).resolve())
        if root_str not in sys.path:
            sys.path.insert(0, root_str)
        from scripts.orch.mutual_vision import build_mutual_vision_packet

        persp = for_agent if for_agent in ("codex", "agy") else "codex"
        return build_mutual_vision_packet(
            Path(root),
            perspective=persp,
            focus=str(ask or ""),
            target_paths=list(targets or ()),
            max_bytes=1600,
        )
    except Exception:
        return None


def collect_report(args):
    root = Path(args.root).resolve() if args.root else _SCRIPT_DIR.parent
    codex_home = (Path(args.codex_home) if args.codex_home
                  else Path.home() / ".codex")
    targets = _split_targets(args.target)
    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=6) as pool:
        fut = {"preflight": pool.submit(
                   check_preflight, root, codex_home, args.ask,
                   args.for_agent, args.check_live, args.live_timeout,
                   not args.uaw_refresh),
               "scopeLease": pool.submit(check_scope_lease, root, targets),
               "cockpit": pool.submit(check_cockpit, root, codex_home, probe_chat=False),
               "env": pool.submit(check_env_session, root,
                                  getattr(args, "ensure_env", False)),
               "memsync": pool.submit(check_memsync, args.skip_memsync),
               "checkpoint": pool.submit(check_checkpoint, root,
                                         args.checkpoint, args.timeout)}
        recall = (pool.submit(check_git_experience, root, args.ask, targets)
                  if args.ask or targets else None)
        cycle = pool.submit(check_git_cycle, root, args.ask, targets)
        mv_fut = (
            pool.submit(check_mutual_vision, root, args.for_agent, args.ask, targets)
            if getattr(args, "mutual_vision", False)
            else None
        )
        checks = {name: f.result() for name, f in fut.items()}
        if args.check_live:
            _sync_cockpit_chat_from_live(checks.get("preflight"), checks.get("cockpit"))
        experience = recall.result() if recall else None
        git_cycle = cycle.result()
        mutual_vision = mv_fut.result() if mv_fut else None
    warns = [n for n, c in checks.items()
             if n != "env" and c.get("status") == "warn"]
    spring_cycle = check_spring_cycle(args.ask, targets)
    prior = None
    if args.for_agent == "codex" and os.environ.get("CODEX_THREAD_ID"):
        try:
            from awx_local_work_memory import lookup
            prior = lookup(root, targets)
        except Exception:
            prior = "HOLD: local-memory-lookup"
    model_stamina = check_model_stamina(
        codex_home,
        active_model=getattr(args, "active_model", None),
    )
    return {"schemaVersion": "demo1.turn-start.v1",
            "generatedAt": datetime.now(KST).strftime(
                "%Y-%m-%d %H:%M:%S KST"),
            "root": str(root), "ask": _clip(args.ask, CAP) if args.ask else args.ask, "targets": targets,
            "checks": checks, "warnChecks": warns,
            **({"localMemoryContext": prior} if prior else {}),
            **({"modelStamina": model_stamina} if model_stamina else {}),
            **({"gitExperience": experience} if experience else {}),
            **({"gitCycle": git_cycle} if git_cycle else {}),
            **({"springCycle": spring_cycle} if spring_cycle else {}),
            **({"mutualVision": mutual_vision} if mutual_vision else {}),
            "elapsedMs": round((time.monotonic() - t0) * 1000, 1)}


def render_compact(rep):
    """<=25-line session-start summary (the --compact contract)."""
    c = rep["checks"]
    pre, sl, cp, m, ck = (c[k] for k in
                          ("preflight", "scopeLease", "cockpit",
                           "memsync", "checkpoint"))
    lines = ["turn-start %s | root=%s" % (rep["generatedAt"], rep["root"]),
             "preflight   verdict=%s status=%s warns=%s" % (
                 pre.get("verdict") or "?", pre.get("status"),
                 ",".join(pre.get("warnChecks") or []) or "-")]
    if rep.get("localMemoryContext"):
        lines[0] += " | " + rep["localMemoryContext"]
    tp = pre.get("toolPick") or {}
    lines.append("tool-pick   intent=%s skill=%s src=%s exec=%s | run: %s" % (
        _clip(tp.get("intent") or "-", 24),
        _clip(tp.get("skill") or "none", 40),
        tp.get("routeSource") or "none",
        tp.get("executionStatus") or "-",
        _clip(tp.get("primaryCommand") or "-", 120)))
    lines.append("scope-lease status=%s active=%s expired=%s blocking=%s "
                 "corrupt=%s | claims-open=%s journals=%s" % (
                     sl.get("status"), sl.get("active", "-"),
                     sl.get("expired", "-"), sl.get("blocking", "-"),
                     sl.get("corrupt", "-"), sl.get("openClaims", "-"),
                     sl.get("activeJournals", "-")))
    td = sl.get("targetDecision")
    if td:
        lines.append("  target    allowed=%s conflicts=%s reason=%s "
                     "paths=%s" % (
                         td.get("allowed"),
                         td.get("conflictingLeaseCount"),
                         td.get("reason") or "-",
                         _clip(",".join(td.get("conflictingPaths") or [])
                               or "-", 80)))
    env = c.get("env")
    if isinstance(env, dict):
        lines.append(env_line(env))
    chat = cp.get("chat") or {}
    chatline = ("not-run"
                if chat.get("status") == "not-run"
                else ("HTTP %s (%sms)" % (chat.get("code"), chat.get("ms"))
                      if chat.get("ok")
                      else "down %s" % _clip(chat.get("error") or "?", 60)))
    q = cp.get("queue") or {}
    states = " ".join("%s=%s" % kv
                      for kv in sorted((q.get("states") or {}).items())
                      ) or "-"
    d = cp.get("dispatch") or {}
    lines.append("cockpit     status=%s chat=%s | queue total=%s "
                 "recent=%s %s | dispatch max=%s minRAM=%sGB" % (
                     cp.get("status"), chatline, q.get("total", "-"),
                     q.get("recent", "-"), states,
                     d.get("maxConcurrent", "-"),
                     d.get("minFreeRamGB", "-")))
    dm = cp.get("devinModels") or {}
    if dm.get("status") == "skip":
        lines.append("devin-model skipped (%s)" % dm.get("reason"))
    else:
        mstat = " ".join(
            "%s=%s" % (n.replace("swe-2-", ""), "CD" if mm.get("active")
                       else "ok")
            for n, mm in sorted((dm.get("models") or {}).items())) or "-"
        fw = dm.get("freeWindow") or {}
        fw_tag = ""
        if fw.get("expired"):
            fw_tag = " window=EXPIRED(RECHECK)"
        elif fw.get("expiringWithin24h"):
            fw_tag = " window=EXPIRING_24H(%sh)" % fw.get("hoursRemaining", "?")
        lines.append("devin-model %s picked=%s globalCD=%s%s" % (
            mstat, dm.get("picked") or "-", dm.get("globalActive", "-"), fw_tag))
    diet = cp.get("tokenDietHints") or []
    if diet:
        lines.append("token-diet  %s" % _clip("; ".join(diet), CAP))
    if m.get("status") == "skip":
        lines.append("memsync     skipped (%s)" % m.get("reason"))
    else:
        lines.append("memsync     status=%s entries=%s ticks=%s age=%ss "
                     "flag=%s" % (m.get("status"), m.get("entries", "-"),
                                  m.get("tickCount", "-"),
                                  m.get("ageSec", "-"),
                                  m.get("grokFlag", "-")))
    lines.append("checkpoint  status=%s %s" % (
        ck.get("status"), _clip(ck.get("verdict") or ck.get("reason")
                                or "", 80)))
    if rep.get("gitCycle"):
        lines.append(git_cycle_line(rep["gitCycle"]))
    ms_info = rep.get("modelStamina")
    if isinstance(ms_info, dict) and ms_info.get("line"):
        lines.append(_clip(ms_info["line"], CAP))
    mv = rep.get("mutualVision")
    if isinstance(mv, dict):
        rec = ((mv.get("capabilitiesAndAutomation") or {}).get("recommendedAllocation") or {})
        tr = ((mv.get("sourceAndVerification") or {}).get("traceIndex") or {})
        lines.append(
            "vision      center=%s desktop=%s:%s sol=%s devin=%s traces=%s"
            % (
                rec.get("centerOfGravity", "-"),
                rec.get("agySessions", "-"),
                rec.get("codexSessions", "-"),
                rec.get("sol62", "-"),
                rec.get("devin", "-"),
                tr.get("indexedVerifiedTraces", "-"),
            )
        )
    if rep["warnChecks"]:
        lines.append("next        warn in %s -> inspect with --json"
                     % ",".join(rep["warnChecks"]))
    env_ensure = isinstance(env, dict) and env.get("ensure")
    footer_mode = ("env-recovery-enabled" if env_ensure else "read-only")
    lines.append("elapsedMs=%s | exit=0 | %s (leases/journals/"
                 "memsync tick stay explicit steps)"
                 % (rep["elapsedMs"], footer_mode))
    return "\n".join(lines)


def render_for_codemode(rep, *, include_experience=True):
    """<=900-byte ultra-dense startup digest for Code-Mode / Sol orchestration."""
    # Budget for Windows stdout translating every LF, including the CLI terminator.
    max_bytes = CODEMODE_MAX_BYTES - 2
    c = rep["checks"]
    pre, sl, cp, m, ck = (c[k] for k in ("preflight", "scopeLease", "cockpit", "memsync", "checkpoint"))
    chat = cp.get("chat") or {}
    chat_tag = ("not-run"
                if chat.get("status") == "not-run"
                else (f"http{chat.get('code', '?')}" if chat.get("ok") else "down"))
    q = cp.get("queue") or {}
    st = q.get("states") or {}
    tp = pre.get("toolPick") or {}
    td = sl.get("targetDecision")
    t_str = f" | tgt={'ALLOW' if td.get('allowed') else 'BLOCK'}({td.get('conflictingLeaseCount', 0)})" if td else ""
    dm = cp.get("devinModels") or {}
    dm_tag = "/".join(
        "%s:%s" % (n.replace("swe-2-", ""), "CD" if mm.get("active")
                   else "ok")
        for n, mm in sorted((dm.get("models") or {}).items())) or "-"
    fw = dm.get("freeWindow") or {}
    fw_cm = " EXP24H" if fw.get("expiringWithin24h") else (" EXP_RECHECK" if fw.get("expired") else "")
    diet = cp.get("tokenDietHints") or []
    env = c.get("env") or {}
    env_tag = f" env={env.get('state')}" if env.get("state") else ""
    out = [
        f"cm-start verdict={pre.get('verdict') or '?'}{env_tag} chat={chat_tag} q={q.get('total', '-')}(run={st.get('RUNNING', 0)},pend={st.get('PENDING', 0)}) leases={sl.get('blocking', '-')}/{sl.get('expired', '-')}{t_str} ms={rep['elapsedMs']}",
        f"pick skill={_clip(tp.get('skill') or 'none', 32)} src={tp.get('routeSource') or 'none'} | cmd={_clip(tp.get('primaryCommand') or '-', 110)}",
        f"sync age={m.get('ageSec', '-')}s flag={m.get('grokFlag', '-')} | ckpt={ck.get('status')}:{_clip(ck.get('verdict') or ck.get('reason') or '-', 40)}",
        f"dvm={dm_tag} pick={dm.get('picked') or '-'}{fw_cm} diet={_clip('; '.join(diet), 150)}",
    ]
    if rep.get("gitCycle"):
        out.append(git_cycle_line(rep["gitCycle"]))
    if rep["warnChecks"]:
        out.append("warns=" + ",".join(rep["warnChecks"]))
    spring_cmd = (rep.get("springCycle") or {}).get("recommendedCmd")
    if spring_cmd:
        spring_line = "spring=" + spring_cmd
        if len(spring_line.encode("utf-8")) < 120:
            out.append(spring_line)
    experience = rep.get("gitExperience") if include_experience else None
    if isinstance(experience, dict):
        entries = experience.get("entries")
        if not isinstance(entries, list) or not entries:
            entries = experience.get("matches")
    else:
        entries = None
    if isinstance(entries, list) and entries:
        line = f"exp={len(entries)}"
        if experience.get("truncated"):
            line += "+"
        hit = entries[0]
        if isinstance(hit, dict):
            ref = str(hit["ref"])[:12] if hit.get("ref") else str(hit.get("commitSha") or "")
            line += " [%s:%s] %s %s" % (
                hit.get("source", "?"), hit.get("sourceFreshness", "?"),
                ref, _clip(hit.get("summary") or hit.get("lesson"), 100),
            )
        elif isinstance(hit, str):
            line += " " + _clip(hit, 100)
        out.append(_clip_utf8_lines([line], 180))
    return _clip_utf8_lines(out, max_bytes, separator_bytes=2)


def _stdin_has_data_windows():
    if os.name != "nt":
        return True
    try:
        if sys.stdin.fileno() != 0:
            return True
    except Exception:
        return True
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
        if not handle or handle == wintypes.HANDLE(-1).value:
            return False
        ftype = kernel32.GetFileType(handle)
        if ftype == 1:  # FILE_TYPE_DISK
            return True
        if ftype == 2:  # FILE_TYPE_CHAR (interactive console handle)
            return False
        if ftype == 3:  # FILE_TYPE_PIPE
            avail = wintypes.DWORD(0)
            for _ in range(3):
                ok = kernel32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(avail), None)
                if not ok:
                    err = kernel32.GetLastError()
                    # ERROR_BROKEN_PIPE (109) means writer closed -> EOF, safe empty return
                    return err != 109
                if avail.value > 0:
                    return True
                time.sleep(0.015)
            return False
    except Exception:
        return True
    return True


def _read_hook_stdin():
    if not _stdin_has_data_windows():
        return {}
    try:
        buf_stream = getattr(sys.stdin, "buffer", None)
        if buf_stream is not None:
            buf = buf_stream.read(HOOK_STDIN_MAX + 1)
            if not buf or len(buf) > HOOK_STDIN_MAX:
                return {}
            text = buf.decode("utf-8-sig", errors="replace")
        else:
            text = sys.stdin.read(HOOK_STDIN_MAX + 1)
            if not text or len(text.encode("utf-8")) > HOOK_STDIN_MAX:
                return {}
    except Exception:
        return {}
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else {}
    except ValueError:
        return {}


def check_model_stamina(codex_home, *, active_model=None, hook_event=None):
    """Identify active Codex model strictly from runtime/session signals and resolve stamina."""
    try:
        mod = _mod("codex_model_stamina_policy")
        if mod is None:
            return None
        det = mod.identify_active_codex_model(
            explicit_model=active_model,
            model_source="runtime-verified" if active_model else "unverified",
            hook_event=hook_event,
            codex_home=codex_home,
        )
        prof = mod.resolve_stamina_profile(det, codex_home=codex_home)
        return {
            "identified": bool(prof.get("identified")),
            "activeModel": prof.get("activeModel"),
            "strategyId": prof.get("strategyId"),
            "operatingDirection": prof.get("operatingDirection"),
            "staminaTier": prof.get("staminaTier"),
            "astraConservationIsolated": bool(prof.get("astraConservationIsolated")),
            "autoCompactTokenLimit": (prof.get("contextPolicy") or {}).get("autoCompactTokenLimit"),
            "quotaUsedPct": prof.get("quotaUsedPct"),
            "line": mod.render_stamina_hook_line(det, prof),
        }
    except Exception:
        return None


def collect_hook_snapshot(root, codex_home, targets, hook_mode, ask=None, for_agent="codex", ensure_env=False, event=None, active_model=None):
    """Local-only startup/prompt snapshot (zero external network or pack write)."""
    cd_path = Path.home() / "grokbot-tools" / "devin-dispatch" / "ratelimit-cooldown.json"
    dm = _devin_models(cd_path)
    pack_path = Path(root) / "data/agent-handoff" / "toolopt1101-context-pack" / "CONTEXT_PACK.md"
    pack_info = {"check": "UNKNOWN", "generation": "-", "ageMin": "-", "staleTop": [], "payloadSha256": "-"}
    mod_pack = _mod("build_codex_context_pack")
    if mod_pack is not None:
        try:
            fn = getattr(mod_pack, "startup_digest", mod_pack.pack_digest)
            d = fn(Path(root), Path(codex_home) / "skills", pack_path)
            pack_info = {
                "check": d.get("check") or "UNKNOWN",
                "generation": (d.get("generationSha256") or d.get("generation") or "-")[:12],
                "ageMin": d.get("ageMin") if d.get("ageMin") is not None else "-",
                "staleTop": (d.get("staleTop") or [])[:2],
                "payloadSha256": (d.get("payloadSha256") or "-")[:12],
            }
        except Exception:
            pass
    sl = check_scope_lease(root, targets)
    ms = check_memsync(False)
    env = check_env_session(root, ensure_env) if hook_mode == "session-start" else None
    route = None
    if hook_mode == "user-prompt" and ask:
        mod_pick = _mod("dot_tool_pick")
        if mod_pick is not None:
            try:
                pick = mod_pick.pick(Path(root), str(ask), for_agent=for_agent, uaw_cached_only=True)
                vp_mod = _mod("vibe_preflight")
                if vp_mod is not None:
                    digest = vp_mod.tool_pick_route(pick)
                    route = {
                        "intent": digest.get("intent") or "-",
                        "skill": digest.get("skill") or "none",
                        "routeSource": digest.get("routeSource") or "none",
                        "scopeStatus": (pick.get("preflight") or {}).get("status"),
                        "checks": [item["intent"] for item in pick.get("checks", [])],
                    }
            except Exception:
                route = None
    snap = {"policy": dm, "pack": pack_info, "scopeLease": sl, "memsync": ms, "route": route}
    if for_agent == "codex" and isinstance(event, dict) and event.get("cwd") and not event.get("agent_id"):
        try:
            snap["progress"] = _mod("memsync").project_hint(
                root, event["cwd"], (ask or "") if hook_mode == "user-prompt" else None)
        except Exception:
            snap["progress"] = "HOLD: verify local progress journal before resume"
    stamina = check_model_stamina(codex_home, active_model=active_model, hook_event=event)
    if stamina:
        snap["stamina"] = stamina
    if hook_mode == "session-start":
        peer = {}
        try:
            c_root = Path(root) / "data" / "agent-handoff" / "agy-campaigns"
            if c_root.is_dir():
                c_files = sorted(c_root.glob("*/campaign.json"), key=lambda p: p.stat().st_mtime, reverse=True)
                for cf in c_files[:2]:
                    cdoc = json.loads(cf.read_text(encoding="utf-8-sig"))
                    cid = str(cdoc.get("campaignId") or cf.parent.name)
                    stg = str(cdoc.get("cycleStage") or "")
                    if cid and stg and stg != "COMPLETED_VERIFIED":
                        peer["campaign"] = cid
                        peer["stage"] = stg
                        break
        except Exception:
            pass
        try:
            coord_mod = _mod("central_exec_coordinator")
            if coord_mod is not None:
                c_doc = coord_mod.read_status(coord_mod.Store(Path(root) / "var" / "central-coord"), read_only=True)
                peer["claims"] = len(c_doc.get("claims") or [])
        except Exception:
            pass
        if peer:
            snap["peer"] = peer
    if isinstance(env, dict):
        snap["env"] = env
    return snap


def render_hook_payload(hook_mode, snap):
    """Build Fixed-Core + Fluid-Digest JSON inside the 1197-byte stdout budget."""
    event_name = "UserPromptSubmit" if hook_mode == "user-prompt" else "SessionStart"
    dm = snap.get("policy") or {}
    ent = dm.get("entitlement") or {}
    cd = dm.get("cooldown") or {}
    pk = snap.get("pack") or {}
    sl = snap.get("scopeLease") or {}
    ms = snap.get("memsync") or {}
    env = snap.get("env") or {}
    env_tag = "env=%s " % env.get("state") if env.get("state") else ""
    stale_top = ",".join(pk.get("staleTop") or [])[:48] or "-"
    pack_check = pk.get("check") or "UNKNOWN"
    pack_hint = {"FRESH": "reuse CONTEXT_PACK.md", "STALE": "refresh-if-stale",
                 "MISSING": "refresh-if-stale"}.get(pack_check, "-")
    fluid = [
        "policy: model=%s effort=max rev=%s ent=%s cd=%s/%s" % (
            dm.get("selectedModel") or "NONE",
            _clip(dm.get("policyRevision") or "-", 24),
            ent.get("state") or "unknown",
            "Y" if cd.get("selected") else "N",
            "Y" if cd.get("globalActive") else "N",
        ),
    ]
    rt = snap.get("route")
    if isinstance(rt, dict) and hook_mode == "user-prompt":
        fluid.append("route: intent=%s skill=%s src=%s" % (_clip(rt.get("intent") or "-", 24), _clip(rt.get("skill") or "none", 36), rt.get("routeSource") or "none"))
        if rt.get("scopeStatus") == "held":
            fluid.append("scope=held")
        if rt.get("checks"):
            fluid.append("separate=" + ",".join(rt["checks"]))
    if snap.get("progress"):
        fluid.insert(0, snap["progress"])
    stamina = snap.get("stamina")
    if isinstance(stamina, dict) and stamina.get("line"):
        fluid.append(_clip(stamina["line"], 120))
    td = sl.get("targetDecision")
    if isinstance(td, dict):
        fluid.append("target: %s(%s)" % ("ALLOW" if td.get("allowed") else "BLOCK", td.get("conflictingLeaseCount", 0)))
    fluid.append("state: %slease_blk=%s exp=%s sync_age=%ss flag=%s" % (
        env_tag, sl.get("blocking", "-"), sl.get("expired", "-"),
        ms.get("ageSec", "-"), ms.get("grokFlag", "-"),
    ))
    peer = snap.get("peer")
    if isinstance(peer, dict) and (peer.get("campaign") or peer.get("claims")):
        if peer.get("campaign"):
            fluid.append("peer: agy_camp=%s:%s claims=%s" % (
                _clip(peer.get("campaign"), 28), _clip(peer.get("stage") or "-", 18), peer.get("claims", 0),
            ))
        else:
            fluid.append("peer: claims=%s" % peer.get("claims", 0))
    fluid.append(
        "pack: %s %s gen=%s age=%sm payload=%s top=%s" % (
            pack_check, pack_hint,
            pk.get("generation") or "-",
            pk.get("ageMin", "-"),
            pk.get("payloadSha256") or "-",
            stale_top,
        )
    )

    fixed_block = "\n".join(FIXED_CORE_LINES)
    fixed_bytes = len(fixed_block.encode("utf-8"))
    fluid_budget = max(0, HOOK_CONTEXT_MAX_BYTES - fixed_bytes - 2)
    fluid_block = _clip_utf8_lines(fluid, fluid_budget)
    ctx = _clip_utf8_lines([fixed_block, fluid_block] if fluid_block else [fixed_block], HOOK_CONTEXT_MAX_BYTES)
    envelope = {"hookSpecificOutput": {"hookEventName": event_name, "additionalContext": ctx}}
    raw = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    wire_max_bytes = HOOK_STDOUT_MAX_BYTES - 2
    while len(raw.encode("utf-8")) > wire_max_bytes and fluid:
        fluid.pop()
        fluid_block = _clip_utf8_lines(fluid, max(0, HOOK_CONTEXT_MAX_BYTES - fixed_bytes - 2))
        ctx = _clip_utf8_lines([fixed_block, fluid_block] if fluid_block else [fixed_block], HOOK_CONTEXT_MAX_BYTES)
        envelope["hookSpecificOutput"]["additionalContext"] = ctx
        raw = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    if len(raw.encode("utf-8")) > wire_max_bytes:
        fixed_cap = min(HOOK_CONTEXT_MAX_BYTES, max(0, wire_max_bytes - 96))
        while True:
            envelope["hookSpecificOutput"]["additionalContext"] = _clip_utf8_lines(FIXED_CORE_LINES, fixed_cap)
            raw = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
            if len(raw.encode("utf-8")) <= wire_max_bytes or fixed_cap <= 0:
                break
            fixed_cap -= 1
    return raw


def build_parser():
    ap = argparse.ArgumentParser(
        prog="codex_turn_start_cli.py",
        description=__doc__.splitlines()[0])
    ap.add_argument("--ask", metavar="ASK",
                    help="task text for the in-process dot_tool_pick digest")
    ap.add_argument("--target", action="append", metavar="PATH[,PATH..]",
                    help="planned edit path(s); adds a scope-lease "
                         "overlap verdict (observation only)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--compact", action="store_true",
                      help="<=25-line summary (this is the default output)")
    mode.add_argument("--for-codemode", action="store_true",
                      help="<=900B ultra-dense digest for Code-Mode / Sol")
    mode.add_argument("--hook", nargs="?", const="session-start",
                      choices=("session-start", "user-prompt"), default=None,
                      help="emit hookSpecificOutput JSON within the 1197B stdout cap "
                           "(bare --hook means session-start)")
    mode.add_argument("--json", action="store_true",
                      help="emit the full JSON report")
    ap.add_argument("--no-stdin", action="store_true",
                    help="skip reading hook JSON from stdin when invoked directly")
    ap.add_argument("--skip-memsync", action="store_true",
                    help="skip the memsync heartbeat digest")
    ap.add_argument("--ensure-env", action="store_true",
                    help="permit one guarded detached environment recovery tick "
                         "(default: read-only env health probe)")
    ap.add_argument("--checkpoint", action="store_true",
                    help="opt-in bounded checkpoint_doctor --latest probe")
    ap.add_argument("--mutual-vision", action="store_true", default=False,
                    help="include bounded 6-dimension cross-desktop mutual vision & adaptive allocation digest")
    ap.add_argument("--check-live", action="store_true",
                    help="probe the live /chat URL inside preflight")
    ap.add_argument("--live-timeout", type=float, default=1.5)
    ap.add_argument("--for", dest="for_agent", default="codex",
                    choices=["grok", "devin", "codex", "agy"],
                    help="agent variant passed to the tool pick")
    ap.add_argument("--uaw-refresh", dest="uaw_refresh", action="store_true",
                    default=False,
                    help="tool-pick UAW 가중치를 라이브 세션 스캔으로 갱신 "
                         "(기본: 신선 캐시만 읽는 cached-only fast path — "
                         "cold 스캔 ~10s 생략)")
    ap.add_argument("--no-uaw-refresh", dest="uaw_refresh",
                    action="store_false",
                    help="cached-only UAW 읽기 강제 (기본 동작과 동일)")
    ap.add_argument("--root", help="repo root (default: parent of scripts/)")
    ap.add_argument("--codex-home", help="default: ~/.codex")
    ap.add_argument("--active-model", default=None, help="explicit runtime-verified model slug")
    ap.add_argument("--timeout", type=float, default=4.0,
                    help="subprocess budget for --checkpoint (seconds)")
    return ap


def _shrink_json_value(value, str_cap):
    if isinstance(value, str):
        return _clip(value, str_cap)
    if isinstance(value, list):
        return [_shrink_json_value(v, str_cap) for v in value[:12]]
    if isinstance(value, dict):
        return {k: _shrink_json_value(v, str_cap) for k, v in value.items()}
    return value


def _json_wire_bytes(text):
    # Reserve CRLF expansion on Windows stdout plus trailing newline.
    return len(text.encode("utf-8")) + text.count("\n") + 2


def render_json(rep, max_bytes=JSON_MAX_BYTES):
    """Serialize full report cleanly while enforcing a strict wire UTF-8 byte cap."""
    out = json.dumps(rep, ensure_ascii=False, indent=1)
    if _json_wire_bytes(out) <= max_bytes:
        return out
    out = json.dumps(rep, ensure_ascii=False, separators=(",", ":"))
    if _json_wire_bytes(out) <= max_bytes:
        return out
    slim = dict(rep)
    slim["jsonTruncated"] = True
    if slim.get("ask"):
        slim["ask"] = _clip(slim["ask"], CAP)
    if isinstance(slim.get("targets"), list) and len(slim["targets"]) > 12:
        slim["targets"] = [_clip(t, 80) for t in slim["targets"][:12]]
    for opt in ("mutualVision", "springCycle", "gitCycle", "gitExperience"):
        out = json.dumps(slim, ensure_ascii=False, separators=(",", ":"))
        if _json_wire_bytes(out) <= max_bytes:
            return out
        slim.pop(opt, None)
    for str_cap in (120, 64, 32):
        bounded = _shrink_json_value(slim, str_cap)
        bounded["jsonTruncated"] = True
        out = json.dumps(bounded, ensure_ascii=False, separators=(",", ":"))
        if _json_wire_bytes(out) <= max_bytes:
            return out
    checks = rep.get("checks") if isinstance(rep.get("checks"), dict) else {}
    minimal = {
        "schemaVersion": rep.get("schemaVersion"),
        "generatedAt": rep.get("generatedAt"),
        "warnChecks": list(rep.get("warnChecks") or [])[:8],
        "checks": {k: {"status": v.get("status")} if isinstance(v, dict) else v for k, v in checks.items()},
        "jsonTruncated": True,
    }
    out = json.dumps(minimal, ensure_ascii=False, separators=(",", ":"))
    if _json_wire_bytes(out) <= max_bytes:
        return out
    return json.dumps({"schemaVersion": rep.get("schemaVersion"), "jsonTruncated": True},
                      ensure_ascii=False, separators=(",", ":"))


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.hook:
        root = Path(args.root).resolve() if args.root else _SCRIPT_DIR.parent
        codex_home = (Path(args.codex_home) if args.codex_home else Path.home() / ".codex")
        event = _read_hook_stdin() if (not args.ask and not args.no_stdin and not sys.stdin.isatty()) else {}
        ask = args.ask or event.get("prompt") or event.get("user_prompt") or ""
        snap = collect_hook_snapshot(root, codex_home, _split_targets(args.target), args.hook, ask=ask, for_agent=args.for_agent, ensure_env=args.ensure_env, event=event, active_model=getattr(args, "active_model", None))
        out = render_hook_payload(args.hook, snap)
    else:
        report = collect_report(args)
        if args.json:
            out = render_json(report)
        elif args.for_codemode:
            out = render_for_codemode(report)
        else:
            out = render_compact(report)
    reconf = getattr(sys.stdout, "reconfigure", None)
    if callable(reconf):
        try:
            reconf(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass
    try:
        sys.stdout.write(out + "\n")
    except UnicodeEncodeError:
        enc = getattr(sys.stdout, "encoding", None) or "ascii"
        sys.stdout.write(
            out.encode(enc, "replace").decode(enc, "replace") + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
