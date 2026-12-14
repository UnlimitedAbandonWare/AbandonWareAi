#!/usr/bin/env python3
"""Codex Desktop active-model detection, differential strategy, dynamic stamina,
3-Pack context hygiene, provider-independence verification, and SOL 6.2 x20 + Devin x5 planner.

Stdlib-only, Python 3.11 `-B` safe, Windows UTF-8 safe.
Never reads .env/.secrets/auth.json, never runs git writes, never guesses an active model
when runtime/session signals are absent, and never counts delegation count alone as savings.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tomllib
from typing import Any

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError, ValueError):
        pass

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

SCHEMA = "awx.codex-model-stamina-policy.v1"
ASTRA_MODELS = frozenset({"gpt-6.3-astra", "gpt-6.2-astra", "gpt-6-astra"})
SOL62_MODELS = frozenset({"gpt-6.2-sol", "gpt-6.1-sol"})
NON_MODEL_TOKENS = frozenset({"", "auto", "default", "none", "unknown", "null"})
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_SECRET_SEG_RE = re.compile(
    r"(?:^|[/\\])(?:\.git|\.?(?:secrets?|credentials?|tokens?|auth)(?:\.[^/\\]+)?|"
    r"(?:shared)?\.env[^/\\]*|[^/\\]*\.(?:pem|key|pfx|p12|jks|keystore))(?:$|[/\\])",
    re.I,
)
_FILE_LINE_RE = re.compile(r"[A-Za-z0-9_./\\-]+\.[A-Za-z0-9]{1,8}:\d+")
_ARCH_OR_HARD_RE = re.compile(
    r"\b(?:architect(?:ure)?|root\s*cause|counterexample|adversarial|cross[-_ ]?module|"
    r"race|deadlock|concurrency|integrat(?:e|ion)|refactor)\b|아키텍처|설계|반례|교차\s*검증|복합\s*원인",
    re.I,
)
_VERIFY_RE = re.compile(r"\b(?:verif(?:y|ier|ication)|accept(?:ance)?|audit|review|counterexample)\b|검증|감사", re.I)

DEFAULT_ASTRA_WINDOW = 272_000
DEFAULT_SOL62_WINDOW = 500_000
DEFAULT_SOL_RESERVE = 128_000
ASTRA_COMPACT_NORMAL = 160_000
ASTRA_COMPACT_CONSERVE = 144_000
SOL62_COMPACT_FULL_LOAD = 372_000
ROLE_LIMITS = {"astra": (5, 20), "sol62": (20, 5)}  # SOL, Devin. Admission may be lower.
PACKET_CHAR_LIMIT = 2000
RETURN_3PACK_CHAR_LIMIT = 1200


def _codex_home_dir(codex_home: Path | None = None) -> Path:
    if codex_home is not None:
        return Path(codex_home)
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def _is_safe_regular_file(path: Path, max_bytes: int = 16 * 1024 * 1024) -> bool:
    try:
        if path.is_symlink():
            return False
        st = path.lstat()
        if getattr(st, "st_file_attributes", 0) & 0x400:
            return False
        return path.is_file() and st.st_size <= max_bytes
    except OSError:
        return False


def _normalize_model_slug(raw: Any) -> str | None:
    text = str(raw or "").strip()
    if text.lower() in NON_MODEL_TOKENS:
        return None
    return text


def _model_family(model: str | None) -> str:
    if not model:
        return "unidentified"
    low = model.lower()
    if low in ASTRA_MODELS:
        return "astra"
    if low in SOL62_MODELS:
        return "sol62"
    return "other"


def _read_allowlisted_config_hint(codex_home: Path) -> dict[str, Any]:
    """Read ONLY allowlisted non-secret settings from config.toml as a hint (never active proof)."""
    cfg_path = codex_home / "config.toml"
    out: dict[str, Any] = {
        "configModelHint": None,
        "configEffortHint": None,
        "configCompactLimit": None,
        "defaultSubagentModel": None,
        "defaultSubagentEffort": None,
    }
    if not _is_safe_regular_file(cfg_path, max_bytes=1024 * 1024):
        return out
    try:
        doc = tomllib.loads(cfg_path.read_text(encoding="utf-8-sig", errors="replace"))
    except (OSError, ValueError):
        return out
    if not isinstance(doc, dict):
        return out
    out["configModelHint"] = _normalize_model_slug(doc.get("model"))
    out["configEffortHint"] = _normalize_model_slug(doc.get("model_reasoning_effort"))
    lim = doc.get("model_auto_compact_token_limit")
    if type(lim) is int and lim > 0:
        out["configCompactLimit"] = lim
    agents = doc.get("agents")
    if isinstance(agents, dict):
        out["defaultSubagentModel"] = _normalize_model_slug(agents.get("default_subagent_model"))
        out["defaultSubagentEffort"] = _normalize_model_slug(agents.get("default_subagent_reasoning_effort"))
    return out


def read_model_catalog_entry(model: str | None, codex_home: Path | None = None) -> dict[str, Any]:
    """Read window/efforts for a single model from models_cache.json (fail-soft)."""
    fam = _model_family(model)
    default_win = DEFAULT_SOL62_WINDOW if fam == "sol62" else DEFAULT_ASTRA_WINDOW
    fallback = {
        "catalogVerified": False,
        "contextWindow": default_win,
        "effectiveContextPercent": 95,
        "maxOutputTokens": DEFAULT_SOL_RESERVE,
        "supportedEfforts": ["low", "medium", "high", "xhigh", "max", "ultra"],
    }
    if not model:
        return fallback
    cache_path = _codex_home_dir(codex_home) / "models_cache.json"
    if not _is_safe_regular_file(cache_path, max_bytes=8 * 1024 * 1024):
        return fallback
    try:
        doc = json.loads(cache_path.read_text(encoding="utf-8-sig", errors="replace"))
    except (OSError, ValueError):
        return fallback
    rows = doc.get("models") if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        return fallback
    for row in rows:
        if not isinstance(row, dict) or row.get("slug") != model:
            continue
        effs = []
        for item in row.get("supported_reasoning_levels") or []:
            eff = str(item.get("effort") if isinstance(item, dict) else item or "").strip().lower()
            if eff and eff not in effs:
                effs.append(eff)
        cw = row.get("context_window")
        ecw = row.get("effective_context_window_percent")
        mot = row.get("max_output_tokens")
        return {
            "catalogVerified": True,
            "contextWindow": cw if type(cw) is int and cw > 0 else default_win,
            "effectiveContextPercent": ecw if type(ecw) is int and 1 <= ecw <= 100 else 95,
            "maxOutputTokens": mot if type(mot) is int and mot > 0 else DEFAULT_SOL_RESERVE,
            "supportedEfforts": effs or fallback["supportedEfforts"],
        }
    return fallback


def _extract_rollout_tail_signals(rollout_path: Path, *, max_tail_bytes: int = 65536) -> dict[str, Any]:
    """Read newline-complete records from a rollout JSONL tail without reading message text."""
    out: dict[str, Any] = {
        "model": None,
        "effort": None,
        "rateLimitUsedPct": None,
        "rateLimitId": None,
        "rateLimitResetsAt": None,
        "planType": None,
        "totalInputTokens": None,
        "cachedInputTokens": None,
        "outputTokens": None,
        "reasoningOutputTokens": None,
        "turnCount": 0,
    }
    if not _is_safe_regular_file(rollout_path, max_bytes=512 * 1024 * 1024):
        return out
    try:
        size = rollout_path.stat().st_size
        offset = max(0, size - max(4096, int(max_tail_bytes)))
        with rollout_path.open("rb") as fh:
            if offset > 0:
                fh.seek(offset)
            chunk = fh.read(max_tail_bytes + 4096)
    except OSError:
        return out
    if not chunk.endswith((b"\n", b"\r")):
        chunk = chunk.rsplit(b"\n", 1)[0] if b"\n" in chunk else b""
    lines = chunk.splitlines()
    if offset > 0 and lines:
        lines = lines[1:]
    for raw_line in lines:
        if not raw_line.strip().startswith(b"{"):
            continue
        if b"turn_context" not in raw_line and b"token_count" not in raw_line and b"session_meta" not in raw_line:
            continue
        try:
            rec = json.loads(raw_line.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        typ = rec.get("type")
        pay = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
        if typ == "turn_context":
            m = _normalize_model_slug(pay.get("model"))
            if m:
                out["model"] = m
            eff = pay.get("effort") or pay.get("reasoning_effort")
            if not eff and isinstance(pay.get("collaboration_mode"), dict):
                eff = (pay["collaboration_mode"].get("settings") or {}).get("reasoning_effort")
            if isinstance(eff, str) and eff.strip():
                out["effort"] = eff.strip().lower()
            out["turnCount"] += 1
        elif typ == "event_msg" and pay.get("type") == "token_count":
            rl = pay.get("rate_limits")
            if isinstance(rl, dict):
                if rl.get("limit_id"):
                    out["rateLimitId"] = str(rl["limit_id"])
                if rl.get("plan_type"):
                    out["planType"] = str(rl["plan_type"])
                pri = rl.get("primary")
                if isinstance(pri, dict):
                    pct = pri.get("used_percent")
                    if type(pct) in (int, float) and 0.0 <= float(pct) <= 100.0:
                        out["rateLimitUsedPct"] = float(pct)
                    if pri.get("resets_at") is not None:
                        out["rateLimitResetsAt"] = pri.get("resets_at")
            tot = ((pay.get("info") or {}).get("total_token_usage"))
            if isinstance(tot, dict):
                for src_k, dst_k in (
                    ("input_tokens", "totalInputTokens"),
                    ("cached_input_tokens", "cachedInputTokens"),
                    ("output_tokens", "outputTokens"),
                    ("reasoning_output_tokens", "reasoningOutputTokens"),
                ):
                    val = tot.get(src_k)
                    if type(val) is int and val >= 0:
                        out[dst_k] = val
    return out


def _find_rollout_by_session_id(codex_home: Path, session_id: str) -> Path | None:
    if not SAFE_ID_RE.fullmatch(session_id):
        return None
    sess_root = codex_home / "sessions"
    if not sess_root.is_dir() or sess_root.is_symlink():
        return None
    pattern = f"rollout-*-{session_id}.jsonl"
    try:
        matches = [p for p in sess_root.rglob(pattern) if _is_safe_regular_file(p, max_bytes=512 * 1024 * 1024)]
    except OSError:
        return None
    # Only an explicit transcript can disambiguate duplicate session parts.
    return matches[0] if len(matches) == 1 else None


def identify_active_codex_model(
    *,
    explicit_model: str | None = None,
    model_source: str = "unverified",
    hook_event: dict[str, Any] | None = None,
    transcript_path: str | Path | None = None,
    session_id: str | None = None,
    codex_home: Path | None = None,
) -> dict[str, Any]:
    """Identify the active Codex model strictly from runtime/session signals. Never guess."""
    home = _codex_home_dir(codex_home)
    cfg_hint = _read_allowlisted_config_hint(home)
    ev = hook_event if isinstance(hook_event, dict) else {}

    eff_sid = str(session_id or ev.get("session_id") or "").strip()
    eff_tpath_raw = transcript_path or ev.get("transcript_path")
    rollout_sig: dict[str, Any] = {}
    rollout_used: Path | None = None

    if eff_tpath_raw:
        cand = Path(str(eff_tpath_raw))
        if _is_safe_regular_file(cand, max_bytes=512 * 1024 * 1024):
            rollout_used = cand
            rollout_sig = _extract_rollout_tail_signals(cand)
    elif eff_sid:
        cand = _find_rollout_by_session_id(home, eff_sid)
        if cand is not None:
            rollout_used = cand
            rollout_sig = _extract_rollout_tail_signals(cand)

    active_model: str | None = None
    active_source = "unidentified"
    exp_norm = _normalize_model_slug(explicit_model)
    ev_model = _normalize_model_slug(ev.get("model"))

    if exp_norm and model_source == "runtime-verified":
        active_model = exp_norm
        active_source = "runtime-verified-explicit"
    elif ev_model:
        active_model = ev_model
        active_source = "hook-stdin-model"
    elif rollout_sig.get("model"):
        active_model = str(rollout_sig["model"])
        active_source = "rollout-turn-context"

    identified = active_model is not None
    family = _model_family(active_model)
    return {
        "schema": SCHEMA,
        "identified": identified,
        "activeModel": active_model,
        "modelFamily": family,
        "detectionSource": active_source,
        "sessionId": eff_sid or None,
        "transcriptBound": rollout_used is not None,
        "observedEffort": rollout_sig.get("effort"),
        "rateLimitId": rollout_sig.get("rateLimitId"),
        "rateLimitUsedPct": rollout_sig.get("rateLimitUsedPct"),
        "rateLimitResetsAt": rollout_sig.get("rateLimitResetsAt"),
        "planType": rollout_sig.get("planType"),
        "totalInputTokens": rollout_sig.get("totalInputTokens"),
        "cachedInputTokens": rollout_sig.get("cachedInputTokens"),
        "outputTokens": rollout_sig.get("outputTokens"),
        "configHint": cfg_hint,
        "assumedFromConfig": False,
    }


def resolve_stamina_profile(
    detection: dict[str, Any],
    *,
    quota_used_pct_override: float | None = None,
    codex_home: Path | None = None,
) -> dict[str, Any]:
    """Compute model-differential operating strategy, dynamic stamina tier, and context caps."""
    home = _codex_home_dir(codex_home)
    identified = bool(detection.get("identified"))
    model = detection.get("activeModel") if identified else None
    family = _model_family(model)
    catalog = read_model_catalog_entry(model, codex_home=home)

    used_pct = quota_used_pct_override if quota_used_pct_override is not None else detection.get("rateLimitUsedPct")
    if used_pct is not None:
        used_pct = max(0.0, min(100.0, float(used_pct)))
    input_tokens = detection.get("totalInputTokens")

    if not identified or not model:
        return {
            "schema": SCHEMA,
            "identified": False,
            "activeModel": None,
            "modelFamily": "unidentified",
            "strategyId": "UNIDENTIFIED_CONSERVATIVE",
            "operatingDirection": "conservative_unidentified",
            "staminaTier": "UNIDENTIFIED",
            "astraConservationIsolated": False,
            "allowModelAssumption": False,
            "quotaUsedPct": used_pct,
            "recommendedEffort": {"default": "medium", "critical": "high", "ultraAllowed": False},
            "contextPolicy": {
                "contextWindow": None,
                "autoCompactTokenLimit": None,
                "packetCharLimit": PACKET_CHAR_LIMIT,
                "return3PackCharLimit": RETURN_3PACK_CHAR_LIMIT,
                "threadRotateRecommended": False,
            },
            "delegationPolicy": {
                "mode": "bounded_until_identified",
                "fanOutAllowed": False,
                "subagentDefaultModel": "gpt-6.2-sol",
                "subagentDefaultEffort": "medium",
                "skipParentReanalysisOnVerifiedPostimage": True,
            },
            "catalog": catalog,
        }

    if family == "astra":
        if used_pct is not None and used_pct >= 80.0:
            tier = "CRITICAL_STAMINA"
            eff = {"default": "low", "critical": "high", "ultraAllowed": False}
            compact_limit = ASTRA_COMPACT_CONSERVE
            rotate_threshold = 140_000
            offload_order = ["trace_reuse", "devin_free", "sol62_low_medium"]
        elif used_pct is not None and used_pct >= 60.0:
            tier = "CONSERVE"
            eff = {"default": "medium", "critical": "high", "ultraAllowed": True}
            compact_limit = ASTRA_COMPACT_CONSERVE
            rotate_threshold = 180_000
            offload_order = ["trace_reuse", "devin_free", "sol62_bounded"]
        else:
            tier = "NORMAL"
            eff = {"default": "medium", "critical": "high", "ultraAllowed": True}
            compact_limit = ASTRA_COMPACT_NORMAL
            rotate_threshold = 200_000
            offload_order = ["trace_reuse", "devin_free", "sol62_bounded"]

        cw = min(DEFAULT_ASTRA_WINDOW, int(catalog.get("contextWindow") or DEFAULT_ASTRA_WINDOW))
        # Astra reserves 96k for this advisory. Catalog max output is not a per-turn reservation.
        compact_limit = min(compact_limit, max(0, cw - 96_000))
        rotate_rec = isinstance(input_tokens, int) and input_tokens >= rotate_threshold
        return {
            "schema": SCHEMA,
            "identified": True,
            "activeModel": model,
            "modelFamily": "astra",
            "strategyId": "ASTRA_COMMAND_DELEGATION",
            "operatingDirection": "command_and_delegation",
            "staminaTier": tier,
            "astraConservationIsolated": False,
            "allowModelAssumption": False,
            "quotaUsedPct": used_pct,
            "recommendedEffort": eff,
            "contextPolicy": {
                "contextWindow": cw,
                "autoCompactTokenLimit": compact_limit,
                "packetCharLimit": PACKET_CHAR_LIMIT,
                "return3PackCharLimit": RETURN_3PACK_CHAR_LIMIT,
                "threadRotateThresholdTokens": rotate_threshold,
                "threadRotateRecommended": rotate_rec,
                "wpBoundaryCompact": True,
            },
            "delegationPolicy": {
                "mode": "active_delegation",
                "fanOutAllowed": True,
                "delegateExplorationAndBulkChecks": True,
                "preferIndependentProvider": "devin_free",
                "offloadOrder": offload_order,
                "subagentDefaultModel": "gpt-6.2-sol",
                "subagentDefaultEffort": "medium",
                "skipParentReanalysisOnVerifiedPostimage": True,
                "maxSolPool": ROLE_LIMITS[family][0],
                "maxDevinPool": ROLE_LIMITS[family][1],
            },
            "catalog": catalog,
        }

    if family == "sol62":
        cw = int(catalog.get("contextWindow") or DEFAULT_SOL62_WINDOW)
        eff_pct = int(catalog.get("effectiveContextPercent") or 100)
        reserve = int(catalog.get("maxOutputTokens") or DEFAULT_SOL_RESERVE)
        usable = cw - reserve
        compact_limit = max(0, min(SOL62_COMPACT_FULL_LOAD, usable))
        effective_advisory = max(0, min(compact_limit, (cw * eff_pct // 100) - reserve))
        return {
            "schema": SCHEMA,
            "identified": True,
            "activeModel": model,
            "modelFamily": "sol62",
            "strategyId": "SOL62_FULL_LOAD",
            "operatingDirection": "performance_full_load",
            "staminaTier": "FULL_LOAD",
            "astraConservationIsolated": True,
            "allowModelAssumption": False,
            "quotaUsedPct": used_pct,
            "recommendedEffort": {
                "default": "high",
                "critical": "ultra",
                "trivial": "medium",
                "ultraAllowed": True,
            },
            "contextPolicy": {
                "contextWindow": cw,
                "autoCompactTokenLimit": compact_limit,
                "effectiveWindowCompactAdvisory": effective_advisory,
                "directMultiFileDeepRead": True,
                "largeLogRedirectLines": 60,
                "packetCharLimit": 4000,
                "return3PackCharLimit": RETURN_3PACK_CHAR_LIMIT,
                "threadRotateRecommended": False,
                "wpBoundaryCompact": True,
            },
            "delegationPolicy": {
                "mode": "parallel_amplification_and_cross_verify",
                "fanOutAllowed": True,
                "suppressSubagents": False,
                "allowCrossVerification": True,
                "allowAdversarialCounterexamples": True,
                "roiFilterEnabled": True,
                "maxSolPool": ROLE_LIMITS[family][0],
                "maxDevinPool": ROLE_LIMITS[family][1],
                "subagentDefaultModel": "gpt-6.2-sol",
                "subagentDefaultEffort": "high",
                "skipParentReanalysisOnVerifiedPostimage": True,
            },
            "catalog": catalog,
        }

    # Other recognized model (e.g. terra/luna): balanced without assuming Astra or SOL62 extremes
    cw = int(catalog.get("contextWindow") or DEFAULT_ASTRA_WINDOW)
    return {
        "schema": SCHEMA,
        "identified": True,
        "activeModel": model,
        "modelFamily": family,
        "strategyId": "STANDARD_BALANCED",
        "operatingDirection": "balanced",
        "staminaTier": "NORMAL",
        "astraConservationIsolated": True,
        "allowModelAssumption": False,
        "quotaUsedPct": used_pct,
        "recommendedEffort": {"default": "medium", "critical": "high", "ultraAllowed": False},
        "contextPolicy": {
            "contextWindow": cw,
            "autoCompactTokenLimit": min(180_000, max(96_000, cw - 96_000)),
            "packetCharLimit": PACKET_CHAR_LIMIT,
            "return3PackCharLimit": RETURN_3PACK_CHAR_LIMIT,
            "threadRotateRecommended": False,
        },
        "delegationPolicy": {
            "mode": "demand_driven",
            "fanOutAllowed": True,
            "subagentDefaultModel": "gpt-6.2-sol",
            "subagentDefaultEffort": "medium",
            "skipParentReanalysisOnVerifiedPostimage": True,
        },
        "catalog": catalog,
    }


def render_stamina_hook_line(detection: dict[str, Any], profile: dict[str, Any]) -> str:
    """Render <=110-byte one-line stamina directive for codex_turn_start_cli hook payload."""
    if not profile.get("identified"):
        return "stamina: UNIDENTIFIED/NO_ASSUMPTION conservative sub=gpt-6.2-sol"
    model = str(profile.get("activeModel") or "?")
    sid = str(profile.get("strategyId") or "")
    pct = profile.get("quotaUsedPct")
    pct_s = f"{pct:.0f}%" if pct is not None else "unk"
    cmp_lim = (profile.get("contextPolicy") or {}).get("autoCompactTokenLimit")
    cmp_s = f"{cmp_lim // 1000}k" if isinstance(cmp_lim, int) else "-"
    if sid == "ASTRA_COMMAND_DELEGATION":
        tier = profile.get("staminaTier", "NORMAL")
        rot = " ROTATE" if (profile.get("contextPolicy") or {}).get("threadRotateRecommended") else ""
        return f"stamina: {model} ASTRA_DEL({tier}) q={pct_s} target={cmp_s} reuse>freeDevin/SOL+3pack{rot}"
    if sid == "SOL62_FULL_LOAD":
        return f"stamina: {model} SOL62_FULL(ISOLATED) q={pct_s} target={cmp_s} eff=high/ultra"
    return f"stamina: {model} {sid} q={pct_s} target={cmp_s}"


def check_delegation_packet(
    packet_text: str,
    *,
    return_text: str | None = None,
    max_packet_chars: int = PACKET_CHAR_LIMIT,
    max_return_chars: int = RETURN_3PACK_CHAR_LIMIT,
) -> dict[str, Any]:
    """Validate bounded delegation packet and optional 3-Pack return shape."""
    p_len = len(packet_text or "")
    issues = []
    if p_len == 0:
        issues.append("EMPTY_PACKET")
    elif p_len > max_packet_chars:
        issues.append(f"PACKET_OVER_BUDGET:{p_len}>{max_packet_chars}")
    ret_info: dict[str, Any] = {}
    if return_text is not None:
        r_len = len(return_text)
        has_file_line = bool(_FILE_LINE_RE.search(return_text))
        if r_len > max_return_chars:
            issues.append(f"RETURN_OVER_3PACK_BUDGET:{r_len}>{max_return_chars}")
        if not has_file_line:
            issues.append("RETURN_MISSING_FILE_LINE_EVIDENCE")
        ret_info = {"returnChars": r_len, "hasFileLine": has_file_line}
    return {
        "ok": not issues,
        "packetChars": p_len,
        "maxPacketChars": max_packet_chars,
        **ret_info,
        "issues": issues,
    }


def _scope_path(rel_path: str) -> str | None:
    if not isinstance(rel_path, str) or not rel_path.strip():
        return None
    norm = rel_path.replace("\\", "/").removeprefix("./")
    if (re.search(r'[:<>"|?*\x00-\x1f]', norm) or _SECRET_SEG_RE.search(norm)
            or any(not part or part.endswith((" ", ".")) for part in norm.split("/"))):
        return None
    return norm


def _safe_repo_rel(repo_root: Path, rel_path: str) -> Path | None:
    norm = _scope_path(rel_path)
    if norm is None:
        return None
    p = Path(norm)
    # Inspect lexical components first. Resolving an internal junction erases its identity.
    try:
        cand = Path(repo_root).resolve(strict=True)
        for part in p.parts:
            cand /= part
            if cand.is_symlink() or getattr(cand.lstat(), "st_file_attributes", 0) & 0x400:
                return None
    except (OSError, ValueError, RuntimeError):
        return None
    if not _is_safe_regular_file(cand, max_bytes=32 * 1024 * 1024):
        return None
    return cand


def should_skip_parent_reanalysis(repo_root: Path, return_packet: dict[str, Any], *,
                                  verified_receipt: dict[str, Any] | None = None) -> dict[str, Any]:
    """Caller supplies the current independent review separately from the worker packet."""
    pkt = return_packet if isinstance(return_packet, dict) else {}
    conclusion_lines = [ln for ln in str(pkt.get("conclusion") or "").splitlines() if ln.strip()]
    if not conclusion_lines or len(conclusion_lines) > 3:
        return {"skipParentReanalysis": False, "reason": "invalid_3pack_conclusion_lines"}
    refs = pkt.get("evidence")
    if not isinstance(refs, list) or not refs or not all(isinstance(r, str) and r.strip() for r in refs):
        return {"skipParentReanalysis": False, "reason": "missing_evidence_refs"}
    review = verified_receipt if isinstance(verified_receipt, dict) else {}
    reviewer = review.get("reviewerId")
    if (review.get("accepted") is not True or review.get("acceptanceStatus") != "PASS"
            or not isinstance(reviewer, str) or not reviewer.strip()
            or any(not isinstance(pkt.get(k), str) or not pkt[k].strip() or pkt[k] != review.get(k)
                   for k in ("taskId", "runId", "instructionRef", "workerId"))
            or reviewer.strip().casefold() == pkt["workerId"].strip().casefold()
            or refs != review.get("evidence") or pkt.get("postimageSha256") != review.get("postimageSha256")):
        return {"skipParentReanalysis": False, "reason": "not_independently_verified"}
    postimages = pkt.get("postimageSha256")
    if not isinstance(postimages, dict) or not postimages:
        return {"skipParentReanalysis": False, "reason": "missing_postimage_sha256"}

    verified_paths: list[str] = []
    for rel, expected_sha in postimages.items():
        sha_s = str(expected_sha or "").strip().lower()
        if not SHA256_HEX_RE.fullmatch(sha_s):
            return {"skipParentReanalysis": False, "reason": f"invalid_sha256:{rel}"}
        target = _safe_repo_rel(repo_root, str(rel))
        if target is None:
            return {"skipParentReanalysis": False, "reason": f"unsafe_or_missing_path:{rel}"}
        try:
            actual_sha = hashlib.sha256(target.read_bytes()).hexdigest()
        except OSError:
            return {"skipParentReanalysis": False, "reason": f"postimage_unreadable:{rel}"}
        if actual_sha != sha_s:
            return {"skipParentReanalysis": False, "reason": f"postimage_mismatch:{rel}"}
        verified_paths.append(str(rel))

    return {
        "skipParentReanalysis": True,
        "reason": "verified_3pack_postimage_matches_disk",
        "verifiedPaths": verified_paths,
    }


def _read_devin_provider_state() -> dict[str, Any]:
    disp_dir = Path.home() / "grokbot-tools" / "devin-dispatch"
    out: dict[str, Any] = {"independent": True, "provider": "cognition_devin_free", "codexLimitShared": False}
    cd_path = disp_dir / "ratelimit-cooldown.json"
    if _is_safe_regular_file(cd_path, max_bytes=512 * 1024):
        try:
            doc = json.loads(cd_path.read_text(encoding="utf-8-sig", errors="replace"))
            acc = doc.get("account") if isinstance(doc, dict) else {}
            out["cooldownActive"] = bool((acc or {}).get("active"))
            out["cooldownUntilUtc"] = (acc or {}).get("cooldownUntilUtc")
        except (OSError, ValueError):
            pass
    try:
        if str(disp_dir) not in sys.path:
            sys.path.insert(0, str(disp_dir))
        import swe21_policy  # type: ignore

        win = swe21_policy.check_free_window(write_alert=False)
        out["model"] = win.get("model")
        out["isFree"] = bool(win.get("isFree", not win.get("expired", False)))
        out["billingStatus"] = win.get("billingStatus")
    except Exception:
        pass
    return out


def verify_provider_quota_and_delegation_roi(
    *,
    codex_home: Path | None = None,
    days: int = 7,
    max_files: int = 60,
) -> dict[str, Any]:
    """Verify provider limit independence from rollout metadata and prevent delegation=savings fallacy."""
    home = _codex_home_dir(codex_home)
    sess_root = home / "sessions"
    cutoff = datetime.now(timezone.utc).timestamp() - max(1, int(days)) * 86400.0
    files: list[Path] = []
    if sess_root.is_dir() and not sess_root.is_symlink():
        try:
            cands = [
                p for p in sess_root.rglob("rollout-*.jsonl")
                if _is_safe_regular_file(p, max_bytes=256 * 1024 * 1024) and p.stat().st_mtime >= cutoff
            ]
            cands.sort(key=lambda p: p.stat().st_mtime_ns, reverse=True)
            files = cands[:max(1, int(max_files))]
        except OSError:
            files = []

    by_arm: dict[str, dict[str, Any]] = {}
    codex_limit_ids: set[str] = set()
    family_limit_ids: dict[str, set[str]] = defaultdict(set)
    weekly_ids: dict[str, set[str]] = defaultdict(set)

    for fp in files:
        cur_model = "unknown"
        cur_eff = "unknown"
        turns = 0
        first_pct: float | None = None
        last_pct: float | None = None
        last_tot: dict[str, int] = {}
        delegations = 0
        commands = 0
        with fp.open("r", encoding="utf-8", errors="replace") as fh:
            for ln in fh:
                if ("turn_context" not in ln and "token_count" not in ln
                        and "item_completed" not in ln and "function_call" not in ln and "custom_tool_call" not in ln):
                    continue
                try:
                    rec = json.loads(ln)
                except ValueError:
                    continue
                if not isinstance(rec, dict):
                    continue
                typ = rec.get("type")
                pay = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
                if typ == "turn_context":
                    m = _normalize_model_slug(pay.get("model"))
                    if m:
                        cur_model = m
                    ef = pay.get("effort") or pay.get("reasoning_effort")
                    if isinstance(ef, str) and ef.strip():
                        cur_eff = ef.strip().lower()
                    turns += 1
                elif typ == "response_item" and pay.get("type") in ("function_call", "custom_tool_call"):
                    tname = str(pay.get("name") or "").lower()
                    if any(k in tname for k in ("exec_command", "shell", "bash")):
                        commands += 1
                    elif any(k in tname for k in ("spawn_agent", "devin_sub", "delegate_to_devin", "collab")):
                        delegations += 1
                elif typ == "event_msg" and pay.get("type") == "token_count":
                    rl = pay.get("rate_limits")
                    if isinstance(rl, dict):
                        lid = str(rl.get("limit_id") or "")
                        if lid:
                            codex_limit_ids.add(lid)
                            family_limit_ids[_model_family(cur_model)].add(lid)
                            if any(isinstance(w, dict) and w.get("window_minutes") == 10080
                                   for w in (rl.get("primary"), rl.get("secondary"))):
                                weekly_ids[_model_family(cur_model)].add(lid)
                        pri = rl.get("primary") or {}
                        pct = pri.get("used_percent")
                        if type(pct) in (int, float):
                            f_pct = float(pct)
                            if first_pct is None:
                                first_pct = f_pct
                            last_pct = f_pct
                    tot = (pay.get("info") or {}).get("total_token_usage")
                    if isinstance(tot, dict):
                        last_tot = {k: int(tot.get(k) or 0) for k in ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")}
                elif typ == "event_msg" and pay.get("type") == "item_completed":
                    item = pay.get("item") if isinstance(pay.get("item"), dict) else {}
                    itype = str(item.get("type") or "")
                    if itype == "command_execution":
                        commands += 1
                    elif itype == "mcp_tool_call" and "devin" in str(item.get("server") or "").lower():
                        delegations += 1
                    elif itype == "collab_tool_call":
                        delegations += 1
        arm = f"{cur_model}:{cur_eff}"
        row = by_arm.setdefault(
            arm,
            {
                "sessions": 0,
                "turns": 0,
                "inputTokens": 0,
                "cachedInputTokens": 0,
                "outputTokens": 0,
                "reasoningOutputTokens": 0,
                "quotaPctDeltaSum": 0.0,
                "commands": 0,
                "delegations": 0,
            },
        )
        row["sessions"] += 1
        row["turns"] += turns
        row["inputTokens"] += last_tot.get("input_tokens", 0)
        row["cachedInputTokens"] += last_tot.get("cached_input_tokens", 0)
        row["outputTokens"] += last_tot.get("output_tokens", 0)
        row["reasoningOutputTokens"] += last_tot.get("reasoning_output_tokens", 0)
        row["commands"] += commands
        row["delegations"] += delegations
        if first_pct is not None and last_pct is not None and last_pct >= first_pct:
            row["quotaPctDeltaSum"] = round(row["quotaPctDeltaSum"] + (last_pct - first_pct), 2)

    astra_limits = sorted(family_limit_ids.get("astra", set()))
    sol_limits = sorted(family_limit_ids.get("sol62", set()))
    shared_codex_pool = True if weekly_ids["astra"] & weekly_ids["sol62"] else None

    return {
        "schema": SCHEMA,
        "sampleWindow": {"days": days, "filesScanned": len(files)},
        "delegationAloneIsSavingsProof": False,
        "providerPools": {
            "openaiCodex": {
                "limitIdsObserved": sorted(codex_limit_ids),
                "astraLimitIds": astra_limits,
                "sol62LimitIds": sol_limits,
                "astraAndSolShareWeeklyQuota": shared_codex_pool,
                "meaning": (
                    "Matching weekly limit IDs observed for both models. Savings remain unmeasured."
                    if shared_codex_pool else "No matching weekly limit observed across both models."
                ),
            },
            "devinFree": _read_devin_provider_state(),
        },
        "observedArms": by_arm,
        "netSavingsEvaluation": {
            "liveCounterfactualSavings": "NOT_OBSERVED",
            "rule": "Require matched baseline-vs-candidate receipts before claiming net quota/token reduction.",
        },
    }


def _canon_paths(paths: list[str] | tuple[str, ...] | None) -> list[str]:
    if paths is not None and not isinstance(paths, (list, tuple)):
        raise ValueError("invalid_allowed_paths")
    out = []
    for raw in paths or []:
        path = _scope_path(raw)
        if path is None:
            raise ValueError("invalid_scope_path")
        out.append(path)
    return list(dict.fromkeys(out))


def _paths_overlap(a: list[str], b: list[str]) -> bool:
    for pa in map(str.casefold, a):
        for pb in map(str.casefold, b):
            if pa == pb or pa.startswith(pb + "/") or pb.startswith(pa + "/"):
                return True
    return False


def plan_dynamic_fleet(
    tasks: list[dict[str, Any]],
    *,
    active_model: str | None = None,
    sol_budget: int | None = None,
    devin_budget: int | None = None,
    reserve_verifiers: int = 2,
    free_ram_gb: float = 20.0,
    cpu_percent: float = 20.0,
    devin_in_cooldown: bool = False,
    repo_root: Path = REPO_ROOT,
    check_trace_reuse: bool = True,
) -> dict[str, Any]:
    """Plan roles only. Live admission, provider eligibility and source leases remain separate."""
    fam = _model_family(_normalize_model_slug(active_model))
    sol_max, devin_max = ROLE_LIMITS.get(fam, (0, 0))
    sol_cap = sol_max if sol_budget is None else max(0, min(sol_max, int(sol_budget)))
    devin_cap = devin_max if devin_budget is None else max(0, min(devin_max, int(devin_budget)))
    if devin_in_cooldown:
        devin_cap = 0
    reserve_v = min(max(1, int(reserve_verifiers)), max(1, sol_cap - 1)) if sol_cap >= 2 else 0
    sol_worker_cap = sol_cap - reserve_v

    # Check trace reuse if enabled
    reuse_lookup = None
    if check_trace_reuse:
        try:
            from scripts.orch.trace_reuse_index import lookup_reusable_trace
            reuse_lookup = lookup_reusable_trace
        except Exception:
            reuse_lookup = None

    reuse_candidates: dict[str, tuple[str, list[str]]] = {}
    skipped_low_roi: list[dict[str, Any]] = []
    eligible: list[dict[str, Any]] = []
    seen: set[str] = set()
    retained: dict[str, str] = {}
    retained_edit_paths: list[str] = []

    for idx, raw in enumerate(tasks or []):
        if not isinstance(raw, dict):
            continue
        wid = str(raw.get("id", raw.get("worker", f"task-{idx+1:02d}")) or "").strip()
        if not wid or wid in seen:
            raise ValueError("missing_or_duplicate_task_id")
        seen.add(wid)
        prior_ids = {str(raw[k]).strip() for k in ("runId", "run_id", "priorRunId") if raw.get(k)}
        if len(prior_ids) > 1 or "" in prior_ids:
            raise ValueError("ambiguous_run_id")
        prior = next(iter(prior_ids), None)
        access = str(raw.get("access") or ("edit" if raw.get("allowed_paths") else "read-only")).lower()
        paths = _canon_paths(raw.get("allowed_paths"))
        if prior:
            states = [str(raw[k]).strip().upper() for k in ("state", "status", "stage", "queueStatus") if k in raw]
            incomplete = (raw.get("accepted", True) is not True
                          or str(raw.get("acceptanceStatus", "PASS")).upper() != "PASS"
                          or any(s not in {"PASS", "DONE", "COMPLETED"} for s in states))
            if access == "edit" or incomplete:
                retained[wid] = prior
                # A retained writer may still be active across every new wave.
                if access == "edit" and (incomplete or not states or raw.get("accepted") is not True
                                         or str(raw.get("acceptanceStatus", "")).upper() != "PASS"):
                    retained_edit_paths.extend(paths)
                continue
        goal = str(raw.get("goal") or raw.get("title") or "").strip()
        diff = str(raw.get("difficulty") or "medium").lower()
        pri = int(raw.get("priority") if raw.get("priority") is not None else 2)
        deps = raw.get("depends_on") or raw.get("after") or []
        deps = [str(d).strip() for d in ([deps] if isinstance(deps, str) else deps)]
        tclass = str(raw.get("task_class") or ("analysis_readonly" if access == "read-only" else "python_script_edit")).lower()
        est_gain = float(raw.get("estimated_gain") if raw.get("estimated_gain") is not None else 1.0)

        if reuse_lookup is not None and access.startswith("read"):
            try:
                res = reuse_lookup({**raw, "goal": goal, "access": access}, repo_root)
                matched = res.get("runId")
                if (res.get("classification") == "DIRECT_REUSE" and isinstance(matched, str)
                        and matched.strip() and (not prior or prior == matched)):
                    reuse_candidates[wid] = (matched, deps)
                    continue
            except Exception:
                pass
        if prior:
            # A missing receipt never authorizes replacing an existing run, even after a restart.
            retained[wid] = prior
            continue

        # ROI gate: avoid meaningless micro-spawns when a task explicitly signals negligible gain
        if est_gain <= 0.15 and diff == "low" and len(paths) <= 1 and pri >= 2:
            skipped_low_roi.append({"id": wid, "reason": "low_roi_keep_local"})
            continue

        is_verify = bool(_VERIFY_RE.search(f"{wid} {goal}")) and access.startswith("read")
        is_arch = bool(_ARCH_OR_HARD_RE.search(goal)) or diff == "high" or tclass in ("java_core_edit", "orch_core_edit")
        eligible.append({
            "id": wid,
            "goal": goal,
            "access": access,
            "allowed_paths": paths,
            "difficulty": diff,
            "priority": pri,
            "depends_on": deps,
            "task_class": tclass,
            "is_verify": is_verify,
            "is_arch": is_arch,
        })

    # A historical match cannot satisfy a new, unresolved or cyclic prerequisite.
    skipped_reuse: list[dict[str, Any]] = []
    satisfied: set[str] = set()
    while reuse_candidates:
        ready_ids = [wid for wid, (_, deps) in reuse_candidates.items() if satisfied.issuperset(deps)]
        if not ready_ids:
            retained.update({wid: rid for wid, (rid, _) in reuse_candidates.items()})
            break
        for wid in ready_ids:
            rid, _ = reuse_candidates.pop(wid)
            skipped_reuse.append({"id": wid, "classification": "DIRECT_REUSE", "priorRunId": rid})
            satisfied.add(wid)

    # Topological wave scheduling + strict file-disjoint enforcement for edits
    remaining = list(eligible)
    wave_num = 1
    waves: list[dict[str, Any]] = []
    sol_used = 0
    devin_used = 0
    verifier_used = 0
    while remaining:
        ready = [t for t in remaining if satisfied.issuperset(t["depends_on"])]
        if not ready:
            break

        wave_edit_paths = retained_edit_paths.copy()
        wave_assignments: list[dict[str, Any]] = []
        next_remaining: list[dict[str, Any]] = []

        # Order critical & dependency-blocking work first
        ready.sort(key=lambda t: (t["priority"], 0 if t["is_arch"] else 1, 0 if t["access"] == "edit" else 1, t["id"]))
        for t in ready:
            if t["access"] == "edit" and t["allowed_paths"] and _paths_overlap(t["allowed_paths"], wave_edit_paths):
                next_remaining.append(t)
                continue

            # Choose executor: Devin (up to devin_cap) vs SOL 6.2 (up to sol_cap)
            assign_devin = False
            if devin_used < devin_cap and not t["is_arch"] and not (t["is_verify"] and verifier_used < reserve_v):
                if t["task_class"] in ("research_web", "python_script_edit", "doc_config_edit", "general_edit") or (t["is_verify"] and verifier_used >= reserve_v):
                    assign_devin = True
                elif fam == "astra" and t["difficulty"] != "high":
                    assign_devin = True

            if assign_devin:
                devin_used += 1
                executor = "devin"
                model = "swe-2-1-max"
                role = "devin-worker"
                effort = "max"
                reason = "independent_provider_disjoint_execution"
            elif t["is_verify"] and verifier_used < reserve_v:
                verifier_used += 1
                executor = "sol-6.2"
                model = "gpt-6.2-sol"
                role = "sol-verifier"
                effort = "high" if (fam == "sol62" or t["difficulty"] == "high") else "medium"
                reason = "reserved_independent_verifier"
            elif sol_used < sol_worker_cap:
                sol_used += 1
                executor = "sol-6.2"
                model = "gpt-6.2-sol"
                role = "sol-architect" if t["access"] == "edit" or t["is_arch"] else "general"
                if fam == "sol62":
                    effort = "ultra" if (t["is_arch"] and t["difficulty"] == "high") else ("high" if t["difficulty"] != "low" else "medium")
                else:
                    effort = "high" if t["is_arch"] else ("low" if t["difficulty"] == "low" else "medium")
                reason = "sol62_deep_analysis_or_coupled_execution"
            elif devin_used < devin_cap:
                devin_used += 1
                executor = "devin"
                model = "swe-2-1-max"
                role = "devin-worker"
                effort = "max"
                reason = "spillover_to_independent_devin_pool"
            else:
                # Re-queue into next wave if wave budgets fill (or capacity exhausted)
                if verifier_used < reserve_v and sol_used + verifier_used < sol_cap and t["access"].startswith("read"):
                    verifier_used += 1
                    executor = "sol-6.2"
                    model = "gpt-6.2-sol"
                    role = "sol-verifier"
                    effort = "high"
                    reason = "reserved_verifier_pool"
                else:
                    next_remaining.append(t)
                    continue

            if t["access"] == "edit" and t["allowed_paths"]:
                wave_edit_paths.extend(t["allowed_paths"])
            satisfied.add(t["id"])
            wave_assignments.append({
                "id": t["id"],
                "executor": executor,
                "model": model,
                "role": role,
                "effort": effort,
                "access": t["access"],
                "allowed_paths": t["allowed_paths"],
                "reason": reason,
            })

        assigned_ids = {a["id"] for a in wave_assignments}
        for t in remaining:
            if t["id"] not in assigned_ids and t not in next_remaining:
                next_remaining.append(t)
        if not wave_assignments:
            break
        waves.append({"wave": wave_num, "count": len(wave_assignments), "assignments": wave_assignments})
        remaining = next_remaining
        wave_num += 1

    ram_slots = max(1, int(float(free_ram_gb) // 4.0))
    cpu_slots = 2 if float(cpu_percent) >= 85.0 else (4 if float(cpu_percent) >= 70.0 else 6)
    host_concurrency = max(1, min(ram_slots, cpu_slots))
    return {
        "schema": SCHEMA,
        "activeModelFamily": fam,
        "budgets": {
            "solTotalCap": sol_cap,
            "solWorkerCap": sol_worker_cap,
            "reservedVerifierCap": reserve_v,
            "devinCap": devin_cap,
            "hostSafeConcurrency": host_concurrency,
        },
        "totals": {
            "inputTasks": len(tasks or []),
            "scheduled": sol_used + verifier_used + devin_used,
            "solWorkers": sol_used,
            "solVerifiers": verifier_used,
            "devinWorkers": devin_used,
            "skippedReuse": len(skipped_reuse),
            "skippedLowRoi": len(skipped_low_roi),
            "unscheduledOverflow": len(retained) + len(remaining),
        },
        "waves": waves,
        "skippedReuse": skipped_reuse,
        "skippedLowRoi": skipped_low_roi,
        "retainedRunIds": retained,
        "overflowTaskIds": [*retained, *(t["id"] for t in remaining)],
    }


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Codex model-differential stamina & dynamic fleet policy")
    sub = ap.add_subparsers(dest="cmd", required=True)

    for name in ("detect", "profile"):
        p = sub.add_parser(name)
        p.add_argument("--active-model", default=None)
        p.add_argument("--model-source", default="unverified", choices=("unverified", "runtime-verified"))
        p.add_argument("--session-id", default=None)
        p.add_argument("--transcript-path", default=None)
        p.add_argument("--codex-home", default=None)
        p.add_argument("--no-session", action="store_true")
        p.add_argument("--quota-used-pct", type=float, default=None)
        p.add_argument("--json", action="store_true")

    p_ind = sub.add_parser("verify-independence")
    p_ind.add_argument("--codex-home", default=None)
    p_ind.add_argument("--days", type=int, default=7)
    p_ind.add_argument("--max-files", type=int, default=60)
    p_ind.add_argument("--json", action="store_true")

    p_alloc = sub.add_parser("allocate")
    p_alloc.add_argument("--plan", required=True)
    p_alloc.add_argument("--active-model", default=None)
    p_alloc.add_argument("--sol-budget", type=int)
    p_alloc.add_argument("--devin-budget", type=int)
    p_alloc.add_argument("--free-ram-gb", type=float, default=20.0)
    p_alloc.add_argument("--cpu-percent", type=float, default=20.0)
    p_alloc.add_argument("--devin-cooldown", action="store_true")
    p_alloc.add_argument("--no-trace-reuse", action="store_true")
    p_alloc.add_argument("--json", action="store_true")

    p_pkt = sub.add_parser("check-packet")
    p_pkt.add_argument("--packet", required=True)
    p_pkt.add_argument("--return-file", default=None)
    p_pkt.add_argument("--json", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.cmd in ("detect", "profile"):
        ch = Path(args.codex_home) if args.codex_home else None
        det = identify_active_codex_model(
            explicit_model=args.active_model,
            model_source=args.model_source,
            transcript_path=None if args.no_session else args.transcript_path,
            session_id=None if args.no_session else args.session_id,
            codex_home=ch,
        )
        out = det if args.cmd == "detect" else resolve_stamina_profile(
            det, quota_used_pct_override=args.quota_used_pct, codex_home=ch
        )
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "verify-independence":
        ch = Path(args.codex_home) if args.codex_home else None
        out = verify_provider_quota_and_delegation_roi(codex_home=ch, days=args.days, max_files=args.max_files)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "allocate":
        doc = json.loads(Path(args.plan).read_text(encoding="utf-8-sig"))
        tasks = doc.get("tasks") if isinstance(doc, dict) else doc
        out = plan_dynamic_fleet(
            list(tasks or []),
            active_model=args.active_model,
            sol_budget=args.sol_budget,
            devin_budget=args.devin_budget,
            free_ram_gb=args.free_ram_gb,
            cpu_percent=args.cpu_percent,
            devin_in_cooldown=args.devin_cooldown,
            check_trace_reuse=not args.no_trace_reuse,
        )
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "check-packet":
        pkt_text = Path(args.packet).read_text(encoding="utf-8-sig")
        ret_text = Path(args.return_file).read_text(encoding="utf-8-sig") if args.return_file else None
        out = check_delegation_packet(pkt_text, return_text=ret_text)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out["ok"] else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
