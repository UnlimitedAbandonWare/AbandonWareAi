"""Native development preferences for the official Antigravity and Codex Desktop clients.

The caller supplies an observed usage receipt. The policy neither queries nor starts a client.
A recommendation never changes campaign ownership.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
from typing import Any

COMMANDER_THRESHOLD_PCT = 30
NEON = "gemini-4-neon"
CARBON = "gemini-4-carbon"
HYDROGEN = "gemini-4-hydrogen"
CODEX_SOL = "gpt-6.2-sol"
NEON_EXCLUDED_TAG = "excluded:neon"  # Legacy export only; Neon is no longer excluded as of 2026-12-24.
HYDROGEN_SOFT_BUDGET_RATIO = 0.25
STANDING_DEFAULT_SOL = 2
STANDING_RESERVED_VERIFIER = 1
CAMPAIGN_MAX_SOL = 5
STANDING_MAX_DEVIN = 20
OBSERVATION_SOURCES = ("official-usage", "official-picker", "local-receipt")
EXEC_PROFILE_NEON = "NEON_ACTIVE_DEV"
EXEC_PROFILE_CARBON = "CARBON_ACTIVE_DEV"
EXEC_PROFILE_HYDROGEN = "HYDROGEN_ORCHESTRATOR"
EXEC_PROFILE_UNIDENTIFIED = "UNIDENTIFIED_EXPLICIT_REQUIRED"
EXEC_PROFILE_NEON_BLOCKED = "NEON_EXCLUDED"  # Legacy export only.
DEFAULT_MODEL_POLICY_CONFIG = Path("configs/agy-model-policy.json")
_VALID_EXPLICIT_FALLBACKS = frozenset({"auto", "neon", "carbon", "hydrogen"})
_NEON_NON_MODEL_SUFFIX = r"postgres|postgresql|db|database|sql|serverless|pool|branch|tech|driver|storage"
_NEON_MODEL_RE = re.compile(
    rf"(?:^|[:/\s])gemini[-_ ]4[-_ ]neon(?![-_ .:/](?:{_NEON_NON_MODEL_SUFFIX})(?:$|[-_ ./)\s]))(?:$|[-_ .(\s])"
    rf"|(?:^|[:/\s])(?:(?:agy|antigravity|google|gemini):)*neon"
    rf"(?![-_ .:/](?:{_NEON_NON_MODEL_SUFFIX})(?:$|[-_ ./)\s]))"
    r"(?:$|[-_ .(\s])",
    re.IGNORECASE,
)
_CARBON_MODEL_RE = re.compile(r"(?:^|[:/\s])(?:gemini[-_ ]4[-_ ])?carbon(?:$|[-_ .(\s])", re.IGNORECASE)
_HYDROGEN_MODEL_RE = re.compile(r"(?:^|[:/\s])(?:gemini[-_ ]4[-_ ])?hydrogen(?:$|[-_ .(\s])", re.IGNORECASE)
_SETTINGS_BLOCK_RE = re.compile(r"<USER_SETTINGS_CHANGE>(.*?)</USER_SETTINGS_CHANGE>", re.DOTALL | re.IGNORECASE)
_MODEL_SELECTION_RE = re.compile(
    r"changed\s+setting\s+`?Model\s+Selection`?\s+from\s+.*?\s+to\s+([^.\r\n<]+)",
    re.IGNORECASE,
)


def native_model_excluded(*identifiers: str) -> bool:
    """Neon exclusion was revoked on 2026-12-24 KST; no native Gemini model is policy-excluded."""
    return False


def is_neon_model_identifier(*identifiers: str) -> bool:
    """Match native Gemini Neon model IDs/labels without matching neon-postgres."""
    return any(_NEON_MODEL_RE.search(str(value or "").strip()) for value in identifiers)


def normalize_native_model_selection(raw: Any) -> str | None:
    """Normalize an observed native model selection to NEON, CARBON, HYDROGEN, or None."""
    text = str(raw or "").strip()
    if not text or text.lower() in {"none", "auto", "default", "unknown", NEON_EXCLUDED_TAG}:
        return None
    if _NEON_MODEL_RE.search(text):
        return NEON
    if _CARBON_MODEL_RE.search(text):
        return CARBON
    if _HYDROGEN_MODEL_RE.search(text):
        return HYDROGEN
    return None


def _extract_envelope_model_event(raw_prompt: Any) -> tuple[bool, str | None]:
    """Extract SDK <USER_SETTINGS_CHANGE> strictly AFTER the final </USER_REQUEST>, returning (has_event, model)."""
    text = str(raw_prompt or "")
    close_tag = "</USER_REQUEST>"
    open_idx = text.find("<USER_REQUEST>")
    close_idx = text.rfind(close_tag)
    if open_idx == -1 or close_idx == -1 or close_idx < open_idx:
        return False, None
    trailer = text[close_idx + len(close_tag):]
    has_event = False
    selected: str | None = None
    for block in _SETTINGS_BLOCK_RE.findall(trailer):
        for match in _MODEL_SELECTION_RE.finditer(block):
            has_event = True
            selected = normalize_native_model_selection(match.group(1).strip())
    return has_event, selected


def extract_envelope_model_selection(raw_prompt: Any) -> str | None:
    """Extract SDK <USER_SETTINGS_CHANGE> strictly AFTER the final </USER_REQUEST> to block prompt spoofing."""
    _, selected = _extract_envelope_model_event(raw_prompt)
    return selected


def _is_safe_regular_file(path: Path) -> bool:
    try:
        st = path.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400):
        return False
    return stat.S_ISREG(st.st_mode) and st.st_nlink == 1


def extract_transcript_model_signals(transcript_path: Path, *, max_tail_bytes: int = 65536) -> dict[str, str | None]:
    """Read newline-complete records from a canonical Desktop transcript for selected vs runtime model."""
    out: dict[str, str | None] = {"selectedModel": None, "observedModel": None, "rawObservedModel": None}
    if not _is_safe_regular_file(transcript_path):
        return out
    try:
        size = transcript_path.stat().st_size
        offset = max(0, size - max(4096, int(max_tail_bytes)))
        with open(os.fspath(transcript_path), "rb") as fh:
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
    explicit_selected: str | None = None
    if offset > 0:
        try:
            with open(os.fspath(transcript_path), "rb") as fh:
                remaining = offset
                for raw_line in fh:
                    if remaining <= 0:
                        break
                    remaining -= len(raw_line)
                    if not raw_line.endswith((b"\n", b"\r")):
                        continue
                    if b"USER_SETTINGS_CHANGE" not in raw_line or not raw_line.strip().startswith(b"{"):
                        continue
                    try:
                        rec = json.loads(raw_line.decode("utf-8", errors="replace"))
                    except ValueError:
                        continue
                    if (isinstance(rec, dict) and rec.get("source") == "USER_EXPLICIT"
                            and rec.get("type") == "USER_INPUT" and isinstance(rec.get("content"), str)):
                        has_ev, env_sel = _extract_envelope_model_event(rec["content"])
                        if has_ev:
                            explicit_selected = env_sel
                            out["selectedModel"] = env_sel
        except OSError:
            pass
    for raw_line in lines:
        if not raw_line.strip().startswith(b"{"):
            continue
        try:
            rec = json.loads(raw_line.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        src, rtype = rec.get("source"), rec.get("type")
        if src == "MODEL" and rtype == "PLANNER_RESPONSE" and isinstance(rec.get("model"), str):
            raw_m = rec["model"].strip()
            norm_m = normalize_native_model_selection(raw_m)
            out["rawObservedModel"] = raw_m
            out["observedModel"] = norm_m
            if norm_m is not None and explicit_selected is None:
                out["selectedModel"] = norm_m
        elif src == "USER_EXPLICIT" and rtype == "USER_INPUT" and isinstance(rec.get("content"), str):
            has_ev, env_sel = _extract_envelope_model_event(rec["content"])
            if has_ev:
                explicit_selected = env_sel
                out["selectedModel"] = env_sel if env_sel is not None else out["observedModel"]
    return out


def default_orchestrator_pair() -> dict[str, str]:
    return {"requestedModel": CARBON, "requestedPlannerEffort": "high", "requestedExecutorModel": HYDROGEN}


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def capture_current_observation(value: Any, *, now: datetime) -> dict:
    """Timestamp an operator's direct one-shot observation in the current command."""
    if (not isinstance(value, dict) or value.get("source") not in OBSERVATION_SOURCES
            or "observedAtUtc" in value or "validUntilUtc" in value):
        raise ValueError("invalid-current-native-observation")
    return {**value, "observedAtUtc": now.isoformat()}


def _current_observation(value: Any, now: datetime, observed_now: bool) -> dict:
    if not isinstance(value, dict) or value.get("source") not in OBSERVATION_SOURCES:
        return {}
    observed = _parse_time(value.get("observedAtUtc"))
    expires = _parse_time(value.get("validUntilUtc"))
    if observed_now and observed == now and "validUntilUtc" not in value:
        return value
    return value if observed is not None and expires is not None and observed <= now < expires else {}


def _remaining_pct(observation: dict) -> int | float | None:
    values = [observation.get(key) for key in ("fiveHourRemainingPct", "weeklyRemainingPct")]
    valid = [value for value in values if type(value) in (int, float) and 0 <= value <= 100]
    return min(valid, default=None)


def _build_standing_allocation(owner: str, operating_profile: str, hydrogen_allowed: bool) -> dict[str, Any]:
    return {
        "codexRole": "main-commander" if owner == "codex" else "sub-dealer",
        "agyRole": (
            "main-commander" if owner == "agy"
            else ("sub-dealer-selective" if operating_profile == "HYDROGEN_SUBDEALER" and hydrogen_allowed else "paused")
        ),
        "sol62Default": STANDING_DEFAULT_SOL,
        "sol62VerifierReserved": STANDING_RESERVED_VERIFIER,
        "sol62CampaignMax": CAMPAIGN_MAX_SOL,
        "devinMax": STANDING_MAX_DEVIN,
        "offloadBias": "aggressive_devin_sol" if owner == "codex" else "balanced",
    }


def load_explicit_model_policy_config(
    repo_root: Path | None = None,
    *,
    explicit_policy: str | None = None,
) -> dict[str, Any]:
    """Load explicit non-guessing fallback policy from arg, env AWX_AGY_MODEL_POLICY, or configs/agy-model-policy.json."""
    if explicit_policy is not None:
        val = str(explicit_policy).strip().lower()
        if val in _VALID_EXPLICIT_FALLBACKS:
            return {"fallbackPolicy": val, "source": "explicit_arg"}
        return {"fallbackPolicy": "auto", "source": "invalid_explicit_arg", "invalidValue": val[:40]}

    env_val = str(os.environ.get("AWX_AGY_MODEL_POLICY") or "").strip().lower()
    if env_val:
        if env_val in _VALID_EXPLICIT_FALLBACKS:
            return {"fallbackPolicy": env_val, "source": "env:AWX_AGY_MODEL_POLICY"}
        return {"fallbackPolicy": "auto", "source": "invalid_env:AWX_AGY_MODEL_POLICY", "invalidValue": env_val[:40]}

    base = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[1]
    cfg_path = base / DEFAULT_MODEL_POLICY_CONFIG
    if cfg_path.is_file() and _is_safe_regular_file(cfg_path):
        try:
            doc = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
            if isinstance(doc, dict):
                raw_fb = str(doc.get("fallbackPolicy") or "auto").strip().lower()
                if raw_fb in _VALID_EXPLICIT_FALLBACKS:
                    return {"fallbackPolicy": raw_fb, "source": str(DEFAULT_MODEL_POLICY_CONFIG).replace("\\", "/")}
                return {"fallbackPolicy": "auto", "source": "invalid_config_file", "invalidValue": raw_fb[:40]}
        except (OSError, ValueError, TypeError):
            return {"fallbackPolicy": "auto", "source": "unreadable_config_file"}
    return {"fallbackPolicy": "auto", "source": "default_auto"}


def _policy_matrix_fields(exec_profile: str) -> dict[str, Any]:
    if exec_profile in (EXEC_PROFILE_NEON, EXEC_PROFILE_CARBON):
        return {
            "coreRole": "direct_analysis_dev_and_command",
            "selfCompute": "active",
            "sol62Strategy": "parallel_analysis_and_independent_verify",
            "devinStrategy": "parallel_dev_and_verify",
            "contextStrategy": "full_analytical_evidence",
            "optimizationGoal": "performance_capability_quality",
            "directWorkAllowed": True,
            "directEditAllowed": True,
            "summaryOnlyContext": False,
            "offloadThresholdFiles": 3,
            "promptBudgetBytes": 128 * 1024,
            "solDefaultSlots": STANDING_DEFAULT_SOL,
            "solCampaignMax": CAMPAIGN_MAX_SOL,
            "devinMax": STANDING_MAX_DEVIN,
            "avoidRedundantCalls": True,
        }
    if exec_profile == EXEC_PROFILE_HYDROGEN:
        return {
            "coreRole": "master_orchestrator_distributed_execution",
            "selfCompute": "minimized_to_orchestration",
            "sol62Strategy": "aggressive_hard_analysis_design_conflict_verify",
            "devinStrategy": "maximize_exploration_impl_test_docs_verify",
            "contextStrategy": "key_evidence_and_summary_packets_only",
            "optimizationGoal": "usage_efficiency_and_quality",
            "directWorkAllowed": False,
            "directEditAllowed": False,
            "summaryOnlyContext": True,
            "offloadThresholdFiles": 1,
            "promptBudgetBytes": 32 * 1024,
            "solDefaultSlots": STANDING_DEFAULT_SOL,
            "solCampaignMax": CAMPAIGN_MAX_SOL,
            "devinMax": STANDING_MAX_DEVIN,
            "avoidRedundantCalls": True,
        }
    if exec_profile == EXEC_PROFILE_NEON_BLOCKED:
        return {
            "coreRole": "blocked_neon_codex_takeover",
            "selfCompute": "blocked",
            "sol62Strategy": "codex_commander_and_sol_verify",
            "devinStrategy": "managed_disjoint_execution",
            "contextStrategy": "handoff_snapshot_only",
            "optimizationGoal": "policy_compliance",
            "directWorkAllowed": False,
            "directEditAllowed": False,
            "summaryOnlyContext": True,
            "offloadThresholdFiles": 0,
            "promptBudgetBytes": 12 * 1024,
            "solDefaultSlots": STANDING_DEFAULT_SOL,
            "solCampaignMax": CAMPAIGN_MAX_SOL,
            "devinMax": STANDING_MAX_DEVIN,
            "avoidRedundantCalls": True,
        }
    return {
        "coreRole": "unidentified_explicit_policy_required",
        "selfCompute": "bounded_until_configured",
        "sol62Strategy": "independent_verify_on_request",
        "devinStrategy": "bounded_disjoint_when_delegated",
        "contextStrategy": "compact_evidence_without_model_assumption",
        "optimizationGoal": "safe_explicit_selection",
        "directWorkAllowed": True,
        "directEditAllowed": False,
        "summaryOnlyContext": True,
        "offloadThresholdFiles": 2,
        "promptBudgetBytes": 12 * 1024,
        "solDefaultSlots": STANDING_DEFAULT_SOL,
        "solCampaignMax": CAMPAIGN_MAX_SOL,
        "devinMax": STANDING_MAX_DEVIN,
        "avoidRedundantCalls": True,
    }


def resolve_model_execution_policy(
    *,
    selected_model: Any = None,
    observed_model: Any = None,
    hook_model_name: Any = None,
    repo_root: Path | None = None,
    explicit_policy: str | None = None,
) -> dict[str, Any]:
    """Resolve model-specific execution policy (Neon/Carbon active-dev vs Hydrogen orchestrator) without mutating user model."""
    sel_norm = normalize_native_model_selection(selected_model)
    obs_norm = normalize_native_model_selection(observed_model)
    hook_norm = normalize_native_model_selection(hook_model_name)

    turn_obs = hook_norm or obs_norm
    is_orchestrator_pair = (sel_norm in (NEON, CARBON) and turn_obs == HYDROGEN)

    if turn_obs == HYDROGEN or (hook_norm is None and sel_norm == HYDROGEN):
        exec_profile = EXEC_PROFILE_HYDROGEN
        active_model = HYDROGEN
        model_identified = True
        policy_source = (
            "runtime_orchestrator_hydrogen_turn"
            if is_orchestrator_pair
            else ("runtime_hook_modelName" if hook_norm == HYDROGEN and sel_norm is None else "runtime_selected_or_observed")
        )
        requires_explicit = False
        explicit_used = False
    elif sel_norm in (NEON, CARBON):
        exec_profile = EXEC_PROFILE_NEON if sel_norm == NEON else EXEC_PROFILE_CARBON
        active_model = sel_norm
        model_identified = True
        policy_source = "runtime_hook_modelName" if hook_norm == sel_norm else "runtime_selected_or_observed"
        requires_explicit = False
        explicit_used = False
    elif turn_obs in (NEON, CARBON):
        exec_profile = EXEC_PROFILE_NEON if turn_obs == NEON else EXEC_PROFILE_CARBON
        active_model = turn_obs
        model_identified = True
        policy_source = "runtime_hook_modelName" if hook_norm == turn_obs else "runtime_selected_or_observed"
        requires_explicit = False
        explicit_used = False
    else:
        cfg = load_explicit_model_policy_config(repo_root, explicit_policy=explicit_policy)
        fb = cfg["fallbackPolicy"]
        model_identified = False
        if fb == "neon":
            exec_profile = EXEC_PROFILE_NEON
            active_model = NEON
            policy_source = f"explicit_config:{cfg['source']}"
            requires_explicit = False
            explicit_used = True
        elif fb == "carbon":
            exec_profile = EXEC_PROFILE_CARBON
            active_model = CARBON
            policy_source = f"explicit_config:{cfg['source']}"
            requires_explicit = False
            explicit_used = True
        elif fb == "hydrogen":
            exec_profile = EXEC_PROFILE_HYDROGEN
            active_model = HYDROGEN
            policy_source = f"explicit_config:{cfg['source']}"
            requires_explicit = False
            explicit_used = True
        else:
            exec_profile = EXEC_PROFILE_UNIDENTIFIED
            active_model = None
            policy_source = f"unidentified:{cfg['source']}"
            requires_explicit = True
            explicit_used = False

    return {
        "executionProfile": exec_profile,
        "activeModel": active_model,
        "plannerModel": sel_norm,
        "observedModel": obs_norm,
        "hookModel": hook_norm,
        "isOrchestratorPair": is_orchestrator_pair,
        "modelIdentified": model_identified,
        "policySource": policy_source,
        "requiresExplicitConfig": requires_explicit,
        "explicitFallbackUsed": explicit_used,
        "neverGuessed": not model_identified and requires_explicit,
        "neverMutateUserModel": True,
        **_policy_matrix_fields(exec_profile),
    }


def evaluate_native_policy(
    observation: dict | None = None, *, current_commander: str = "agy",
    safe_boundary: bool = False, bounded_work: bool = False,
    selected_model: str | None = None, observed_model: str | None = None,
    hook_model_name: str | None = None, repo_root: Path | None = None,
    explicit_policy: str | None = None,
    now: datetime | None = None, observed_now: bool = False,
) -> dict[str, Any]:
    """Resolve model selection, observed remaining quota, and hysteresis (Neon allowed since 2026-12-24)."""
    if current_commander not in ("agy", "codex"):
        raise ValueError("unknown-native-commander")
    obs = _current_observation(observation, now or datetime.now(timezone.utc), observed_now)
    raw_sel = selected_model if selected_model is not None else obs.get("selectedModel")
    raw_obs = observed_model if observed_model is not None else obs.get("observedModel")
    model_exec = resolve_model_execution_policy(
        selected_model=raw_sel,
        observed_model=raw_obs,
        hook_model_name=hook_model_name,
        repo_root=repo_root,
        explicit_policy=explicit_policy,
    )
    sel_norm = normalize_native_model_selection(raw_sel)
    obs_norm = normalize_native_model_selection(raw_obs)
    # Explicit user Neon/Carbon selection wins over a conflicting hook label.
    # A current Neon/Carbon turn supersedes a prior Hydrogen selection.
    if sel_norm in (NEON, CARBON):
        active_native = sel_norm
    elif model_exec["hookModel"] in (NEON, CARBON):
        active_native = model_exec["hookModel"]
    else:
        active_native = sel_norm or obs_norm

    remaining = _remaining_pct(obs)
    neon_avail = obs.get("neonAvailable")
    carbon = obs.get("carbonAvailable")
    hydrogen = obs.get("hydrogenAvailable")
    exhausted = obs.get("sharedGeminiExhausted") is True or remaining == 0
    hydrogen_allowed = hydrogen is not False and not exhausted

    owner = current_commander
    if exhausted:
        owner, reason = "codex", "shared_gemini_exhausted"
    elif active_native == NEON and neon_avail is False:
        owner, reason = "codex", "neon_unavailable"
    elif active_native != NEON and carbon is False:
        owner, reason = "codex", "carbon_unavailable"
    elif active_native == HYDROGEN:
        owner = "codex"
        reason = "hydrogen_selected_codex_commander" if hydrogen_allowed else "hydrogen_unavailable"
    elif remaining is None:
        reason = "quota_unknown"
    elif remaining < COMMANDER_THRESHOLD_PCT:
        owner, reason = "codex", "quota_below_threshold"
    elif owner == "codex":
        lead_available = (neon_avail is True) if active_native == NEON else (carbon is True)
        if safe_boundary and lead_available and active_native != HYDROGEN:
            owner, reason = "agy", "quota_recovered_safe_boundary"
        else:
            reason = "retain_codex_until_safe_recovery"
    else:
        reason = "quota_above_or_at_threshold"

    primary_native = NEON if active_native == NEON else CARBON
    model = primary_native if owner == "agy" else CODEX_SOL
    if (
        bounded_work
        and hydrogen_allowed
        and active_native not in (NEON, CARBON)
        and (owner == "agy" or hydrogen is True or active_native == HYDROGEN)
    ):
        model = HYDROGEN
    executor_model = (
        HYDROGEN if (bounded_work and hydrogen_allowed) else model
    )
    if owner == "agy":
        operating_profile = "NEON_LEAD" if active_native == NEON else "CARBON_LEAD"
        soft_budget_ratio = 1.0
    elif hydrogen_allowed and (
        active_native == HYDROGEN
        or (active_native == NEON and neon_avail is False)
        or (active_native != NEON and carbon is False)
        or (remaining is not None and 0 < remaining < COMMANDER_THRESHOLD_PCT)
        or bounded_work
    ):
        operating_profile = "HYDROGEN_SUBDEALER"
        soft_budget_ratio = HYDROGEN_SOFT_BUDGET_RATIO
    else:
        operating_profile = "CODEX_PRIMARY"
        soft_budget_ratio = 0.0 if not hydrogen_allowed else HYDROGEN_SOFT_BUDGET_RATIO
    return {
        "recommendedCommander": owner,
        "remainingPct": remaining,
        "requestedModel": model,
        "recommendedExecutorModel": executor_model,
        "hydrogenAllowed": hydrogen_allowed,
        "reason": reason,
        "operatingProfile": operating_profile,
        "selectedModel": sel_norm,
        "observedModel": obs_norm,
        "neonExcluded": False,
        "modelSelectionIdentified": bool(model_exec.get("modelIdentified")),
        "requestedModelIsFallbackDefault": bool(owner == "agy" and active_native is None and not model_exec.get("modelIdentified")),
        "agySoftBudgetRatio": soft_budget_ratio,
        "budgetAssumptionKind": "conservative_soft_estimate_observed_usage_first",
        "standingAllocation": _build_standing_allocation(owner, operating_profile, hydrogen_allowed),
        "modelExecutionPolicy": model_exec,
    }
