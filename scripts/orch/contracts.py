#!/usr/bin/env python3
"""Shared schemas, constants, and validation contracts for dynamic JEV party orchestration.

Stdlib-only, Python 3.11 `-B` safe, UTF-8 safe, ZDR-omitted by invariant.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

SCHEMA_VERSION = "awx.orch.dynamic-jev.v1"

STAT_NAMES: tuple[str, ...] = (
    "attack",
    "attack_speed",
    "burst",
    "support",
    "defense",
    "recovery",
    "synergy",
    "sustain",
)

PARTY_STAGES: tuple[str, ...] = (
    "pre_support",
    "burst_attack",
    "parallel_linkage",
    "defense_verify",
    "recovery_swap",
    "recirculate",
)

EXECUTION_MODES: tuple[str, ...] = (
    "SINGLE_AGENT",
    "PARALLEL_WAVE",
    "STAGGERED_BATCH",
    "SEQUENTIAL_CHAIN",
)

JEV_MODES: tuple[str, ...] = ("off", "local_calibrated", "loopback", "live")

JEV_QUESTION_IDS: tuple[str, ...] = (
    "route_strategy",
    "task_success_likelihood",
    "parallel_vs_sequential",
    "swap_or_keep",
    "loadout_selection",
    "priority_recalibration",
)

JEV_MODEL_ID = "typesafe-ai/jev"
JEV_ALLOWED_GATEWAY_PROVIDERS: tuple[str, ...] = ("typesafe-ai",)
CENSOR_KINDS: tuple[str, ...] = (
    "none",
    "rate_limit",
    "dedupe_unknown",
    "preboot",
    "infra_hold",
)


def now_utc_iso() -> str:
    """Return ISO-8601 UTC timestamp string."""
    return datetime.now(timezone.utc).isoformat()


def clamp(value: float, low: float, high: float) -> float:
    """Bound a float within [low, high]."""
    return max(low, min(high, float(value)))


def priority_to_int(raw: Any, default: int = 2) -> int:
    """Normalize priority label ('P0'..'P9', 'critical', int) into 0..9."""
    if isinstance(raw, int) and not isinstance(raw, bool):
        return max(0, min(9, raw))
    text = str(raw or "").strip().lower()
    if text in ("p0", "critical", "urgent", "blocker"):
        return 0
    if text in ("p1", "high"):
        return 1
    if text in ("p2", "medium", "normal"):
        return 2
    if text in ("p3", "low"):
        return 3
    if text.startswith("p") and text[1:].isdigit():
        return max(0, min(9, int(text[1:])))
    return default


def infer_task_class(access: str, allowed_paths: list[str] | tuple[str, ...], goal: str = "") -> str:
    """Map task access, target paths, and goal into canonical task class."""
    acc = str(access or "read-only").strip().lower()
    paths = [str(p or "").lower().replace("\\", "/") for p in (allowed_paths or [])]
    low_goal = str(goal or "").lower()
    if acc.startswith("read"):
        if "search" in low_goal or "web" in low_goal or "research" in low_goal:
            return "research_web"
        return "analysis_readonly"
    if any("main/java/" in p or p.endswith(".java") or "build.gradle" in p for p in paths):
        return "java_core_edit"
    if any("central_exec_coordinator" in p or "devin_fleet" in p or "devin_orch" in p for p in paths):
        return "orch_core_edit"
    if len(paths) >= 4:
        return "multi_file_edit"
    if paths and all(p.endswith((".md", ".txt", ".json", ".yaml", ".yml")) or p.startswith("docs/") for p in paths):
        return "doc_config_edit"
    if any(p.startswith("scripts/") and ("test_" in p or p.endswith(".py")) for p in paths):
        return "python_script_edit"
    return "general_edit"


@dataclass
class TelemetryObservation:
    """Redacted per-execution telemetry row across Devin, Codex, AGY, and subagents."""

    source_kind: str
    agent_id: str
    model: str
    task_class: str
    access: str = "read-only"
    n_allowed_paths: int = 0
    state: str = "UNKNOWN"
    accepted: bool | None = None
    censor_kind: str = "none"
    exec_sec: float | None = None
    queue_wait_sec: float | None = None
    steps: int | None = None
    total_tokens: int | None = None
    cache_hit_pct: float | None = None
    hot_loop: bool = False
    error_loop: bool = False
    duplicate_reads: int = 0
    scope_drift_count: int = 0
    unread_token_burn: int = 0
    prior_support_used: bool = False
    verifier_passed: bool | None = None
    loadout_id: str | None = None
    observed_at_utc: str = field(default_factory=now_utc_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> TelemetryObservation:
        return cls(**{k: v for k, v in raw.items() if k in cls.__dataclass_fields__})


@dataclass
class AgentCapabilityProfile:
    """8-stat Bayesian + EWMA capability profile for an (agent, model, task_class)."""

    agent_id: str
    agent_family: str
    model: str
    role_archetype: str
    task_class: str = "all"
    stats: dict[str, float] = field(default_factory=lambda: {k: 50.0 for k in STAT_NAMES})
    alpha: float = 1.0
    beta: float = 1.0
    cooldown_alpha: float = 1.0
    cooldown_beta: float = 1.0
    dur_p50_sec: float = 600.0
    dur_p90_sec: float = 1200.0
    tokens_mean: float = 1_500_000.0
    cache_hit_mean: float = 45.0
    rework_rate: float = 0.2
    effective_n: float = 0.0
    updated_at_utc: str = field(default_factory=now_utc_iso)
    revision: int = 1

    def posterior_accept_mean(self) -> float:
        denom = self.alpha + self.beta
        return self.alpha / denom if denom > 0.0 else 0.5

    def cooldown_survival_mean(self) -> float:
        denom = self.cooldown_alpha + self.cooldown_beta
        return self.cooldown_alpha / denom if denom > 0.0 else 0.5

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> AgentCapabilityProfile:
        data = dict(raw)
        stats = {k: float((data.get("stats") or {}).get(k, 50.0)) for k in STAT_NAMES}
        data["stats"] = stats
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class TaskDescriptor:
    """Normalized orchestration task descriptor."""

    worker: str
    title: str
    goal: str
    access: str = "read-only"
    priority: int = 2
    difficulty: str = "medium"
    task_class: str = "analysis_readonly"
    allowed_paths: tuple[str, ...] = ()
    acceptance: tuple[str, ...] = ()
    capability: str | None = None
    depends_on: tuple[str, ...] = ()
    repeated_failures: int = 0
    deadline_sec: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["allowed_paths"] = list(self.allowed_paths)
        d["acceptance"] = list(self.acceptance)
        d["depends_on"] = list(self.depends_on)
        return d

    @classmethod
    def normalize(cls, raw: dict[str, Any], index: int = 0) -> TaskDescriptor:
        title = str(raw.get("title") or f"task-{index}").strip()
        worker = str(raw.get("worker") or title.lower().replace(" ", "-"))[:48]
        goal = str(raw.get("goal") or "").strip()
        access = str(raw.get("access") or "read-only").strip().lower()
        paths = tuple(str(p).replace("\\", "/").strip() for p in (raw.get("allowed_paths") or []) if str(p).strip())
        acc = tuple(str(a).strip() for a in (raw.get("acceptance") or []) if str(a).strip())
        deps = tuple(str(d).strip() for d in (raw.get("after") or raw.get("depends_on") or []) if str(d).strip())
        prio = priority_to_int(raw.get("priority"), 1 if access == "edit" else 2)
        tclass = str(raw.get("task_class") or infer_task_class(access, paths, goal))
        default_diff = (
            "low"
            if access.startswith("read") or tclass == "doc_config_edit"
            else ("high" if len(paths) >= 2 or tclass in ("java_core_edit", "orch_core_edit") else "medium")
        )
        diff = str(raw.get("difficulty") or default_diff).lower()
        if diff not in ("low", "medium", "high"):
            diff = "medium"
        meta = dict(raw["metadata"]) if isinstance(raw.get("metadata"), dict) else {}
        pkt = raw.get("web_task_packet") or raw.get("webTaskPacket") or meta.get("web_task_packet")
        if isinstance(pkt, dict) and pkt:
            meta["web_task_packet"] = {
                k: pkt[k]
                for k in ("schema", "taskKind", "intent", "searchMode", "effort", "packetSha256", "route")
                if k in pkt
            } or {"schema": str(pkt.get("schema") or "custom")}
        return cls(
            worker=worker,
            title=title,
            goal=goal,
            access=access,
            priority=prio,
            difficulty=diff,
            task_class=tclass,
            allowed_paths=paths,
            acceptance=acc,
            capability=raw.get("capability"),
            depends_on=deps,
            repeated_failures=int(raw.get("repeatedFailures") or raw.get("repeated_failures") or 0),
            deadline_sec=float(raw["deadline_sec"]) if raw.get("deadline_sec") is not None else None,
            metadata=meta,
        )


@dataclass
class WeaponArtifactLoadout:
    """Minimal tailored skill/MCP/search/memory/verify configuration ('weapon & artifact')."""

    loadout_id: str
    agent_family: str
    stage: str
    task_class: str
    skills: tuple[str, ...] = ()
    mcp_tools: tuple[str, ...] = ()
    cli_tools: tuple[str, ...] = ()
    search_bridge: str | None = None
    memory_bridges: tuple[str, ...] = ()
    verify_cmd: str = ""
    est_prompt_overhead_tokens: int = 400
    observed_runs: float = 0.0
    observed_success_rate: float = 0.5
    roi_score: float = 0.5

    def __post_init__(self) -> None:
        self.skills = tuple(dict.fromkeys(str(s).strip() for s in (self.skills or ()) if str(s).strip()))[:3]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        for k in ("skills", "mcp_tools", "cli_tools", "memory_bridges"):
            d[k] = list(d[k])
        return d

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> WeaponArtifactLoadout:
        data = dict(raw)
        for k in ("skills", "mcp_tools", "cli_tools", "memory_bridges"):
            if k in data and isinstance(data[k], list):
                data[k] = tuple(data[k])
        if "skills" in data:
            data["skills"] = tuple(dict.fromkeys(str(s).strip() for s in (data["skills"] or ()) if str(s).strip()))[:3]
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class JevQuestionSpec:
    """Wire specification for a single /v1/evaluate question."""

    question_id: str
    q_type: str
    instructions: str
    criteria: dict[str, str] = field(default_factory=dict)

    def to_wire(self) -> dict[str, Any]:
        q: dict[str, Any] = {"type": self.q_type, "instructions": self.instructions}
        if self.criteria:
            q["criteria"] = dict(self.criteria)
        return q


@dataclass
class JevDecisionResult:
    """Result returned by JEV evaluation (remote/loopback or local calibrated fallback)."""

    question_id: str
    mode: str
    verdict: str
    choice: str | None = None
    probability: float | None = None
    probabilities: dict[str, float] = field(default_factory=dict)
    calibrated_probs: dict[str, float] = field(default_factory=dict)
    expected_utility: float = 0.0
    cost_usd: float | None = None
    usage: dict[str, int] = field(default_factory=dict)
    latency_ms: float = 0.0
    reason: str = "ok"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PartyStagePlan:
    """One execution stage inside a composed agent party cycle."""

    stage: str
    assigned_agent_id: str
    model: str
    loadout: WeaponArtifactLoadout
    execution_mode: str = "STAGGERED_BATCH"
    est_p_success: float = 0.5
    est_duration_sec: float = 600.0
    est_queue_wait_sec: float = 0.0
    est_tokens: int = 1_500_000
    expected_utility: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["loadout"] = self.loadout.to_dict()
        return d


@dataclass
class PartyComposition:
    """Complete dynamic party plan for a task or task batch."""

    worker: str
    decision_mode: str
    stages: list[PartyStagePlan] = field(default_factory=list)
    total_ev: float = 0.0
    party_synergy_lift: float = 0.0
    calibration_metrics: dict[str, float] = field(default_factory=dict)
    rationale: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "worker": self.worker,
            "decision_mode": self.decision_mode,
            "stages": [s.to_dict() for s in self.stages],
            "total_ev": self.total_ev,
            "party_synergy_lift": self.party_synergy_lift,
            "calibration_metrics": dict(self.calibration_metrics),
            "rationale": self.rationale,
        }


@dataclass
class SwapHazardDecision:
    """In-flight worker health & replacement EV judgment."""

    worker: str
    run_id: str | None
    survival_prob: float
    continue_ev: float
    reset_ev: float
    sol_escalate_ev: float
    action: str
    signals: list[str] = field(default_factory=list)
    reason: str = ""
    compressed_context_hint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate_jev_request_wire(payload: dict[str, Any]) -> tuple[bool, str]:
    """Fail-closed guard ensuring ZDR is omitted and gateway provider/model match policy."""
    if not isinstance(payload, dict):
        return False, "payload_not_dict"
    if payload.get("model") != JEV_MODEL_ID:
        return False, "invalid_model"
    po = payload.get("providerOptions")
    if isinstance(po, dict):
        gw = po.get("gateway")
        if isinstance(gw, dict):
            if any("zdr" in k.lower() or "zerodata" in k.lower() for k in gw.keys()):
                return False, "zdr_forbidden_on_hobby"
            only = gw.get("only")
            if only != list(JEV_ALLOWED_GATEWAY_PROVIDERS):
                return False, "gateway_only_mismatch"
    qs = payload.get("questions")
    if not isinstance(qs, dict) or not qs:
        return False, "questions_missing"
    return True, "ok"
