#!/usr/bin/env python3
"""Provider-agnostic common CLI subagent interface, error taxonomy, and registry.

Supports Devin, SOL 6.2 (Codex), Grok CLI, Junie Lite, and future CLI subagents
without coupling the conditional router or commander bridges to one vendor CLI.
Stdlib only; Windows cp949-safe.
"""
from __future__ import annotations

import abc
from dataclasses import asdict, dataclass, field
from enum import Enum
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Callable


class ErrorClass(str, Enum):
    """Canonical failure classes separating non-retryable auth/rate-limit vs local/remote state."""

    NONE = "NONE"
    AUTH_ERROR = "AUTH_ERROR"
    RATE_LIMIT = "RATE_LIMIT"
    LOCAL_WAIT_TIMEOUT = "LOCAL_WAIT_TIMEOUT"
    REMOTE_STATE_UNKNOWN = "REMOTE_STATE_UNKNOWN"
    SCOPE_CONFLICT = "SCOPE_CONFLICT"
    DUPLICATE_IN_FLIGHT = "DUPLICATE_IN_FLIGHT"
    BILLING_BLOCKED = "BILLING_BLOCKED"
    GROQ_API_FORBIDDEN = "GROQ_API_FORBIDDEN"
    EXECUTION_ERROR = "EXECUTION_ERROR"


NON_RETRYABLE_ERRORS = frozenset({
    ErrorClass.AUTH_ERROR,
    ErrorClass.RATE_LIMIT,
    ErrorClass.BILLING_BLOCKED,
    ErrorClass.GROQ_API_FORBIDDEN,
    ErrorClass.SCOPE_CONFLICT,
    ErrorClass.DUPLICATE_IN_FLIGHT,
})

TERMINAL_RUN_STATES = frozenset({
    "DONE",
    "NEEDS_CONFIRM",
    "FAILED",
    "BLOCKED",
    "STOPPED",
    "CANCELLED",
    "EXITED_UNVERIFIED",
})

_GROQ_FORBIDDEN_RE = re.compile(
    r"(?:groq|api\.groq\.com|GROQ_API_KEY|llama-3\.\d+-versatile|mixtral-8x7b)",
    re.I,
)


def detect_groq_api_attempt(text: str = "", model: str = "", env: dict[str, str] | None = None) -> str | None:
    """Return a refusal reason if any Groq API key, URL, or model identifier appears."""
    if model and "groq" in model.strip().lower():
        return "groq_api_forbidden_model"
    if text and _GROQ_FORBIDDEN_RE.search(text):
        return "groq_api_forbidden_reference"
    if env:
        for key, value in env.items():
            if key.upper().startswith("GROQ_") and str(value or "").strip():
                return "groq_api_forbidden_env"
    return None


@dataclass
class SubagentTaskSpec:
    """Common normalized task specification across Devin, SOL, Grok CLI, Junie, and future CLIs."""

    goal: str
    access: str = "read-only"
    allowed_paths: list[str] = field(default_factory=list)
    acceptance: list[str] = field(default_factory=lambda: ["verify"])
    context: str = ""
    title: str = ""
    model: str = ""
    priority: int = 2
    difficulty: str = "medium"
    task_class: str = ""
    commander: str = "antigravity"
    session_id: str = ""
    resume: bool = False
    fork_session: bool = False
    replaces_run_id: str = ""
    max_turns: int = 20
    timeout_sec: int = 300
    effort: str = ""
    dry_run: bool = False
    allow_model_switch: bool | None = None
    allowed_providers: list[str] = field(default_factory=list)
    idempotency_key: str = ""
    commander_slot: str = ""
    parent_task_id: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.access = "edit" if str(self.access).strip().lower() == "edit" else "read-only"
        self.allowed_paths = sorted({
            str(p).strip().replace("\\", "/")
            for p in (self.allowed_paths or [])
            if str(p).strip()
        })
        if self.access == "read-only":
            self.allowed_paths = []
        self.acceptance = [str(a).strip() for a in (self.acceptance or []) if str(a).strip()] or ["verify"]
        if not self.title:
            self.title = str(self.goal or "")[:64].strip()
        if self.allow_model_switch is None:
            self.allow_model_switch = not bool(str(self.model or "").strip())
        self.allowed_providers = [
            str(p).strip().lower()
            for p in (self.allowed_providers or [])
            if str(p).strip()
        ]

    def work_identity(self) -> str:
        """Deterministic identity hash for duplicate-execution fencing across commanders."""
        payload = {
            "goal": self.goal.strip(),
            "access": self.access,
            "allowed_paths": self.allowed_paths,
            "acceptance": self.acceptance,
        }
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ProviderHealthSnapshot:
    """Uniform provider health and capacity snapshot consumed by subagent_router.py."""

    provider: str
    available: bool
    healthy: bool
    supports_edit: bool
    supports_read_only: bool = True
    cost_tier: str = "free"
    occupied: int = 0
    limit: int = 1
    in_cooldown: bool = False
    cooldown_until_utc: str = ""
    auth_blocked: bool = False
    error_class: ErrorClass = ErrorClass.NONE
    reason: str = ""
    models: list[str] = field(default_factory=list)
    cooldown_scope: str = "none"
    probe_pending: bool = False
    manual_only: bool = False
    readiness_checked_at_utc: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def headroom(self) -> int:
        if self.manual_only or not (self.available and self.healthy) or self.in_cooldown or self.auth_blocked:
            return 0
        return max(0, int(self.limit) - int(self.occupied))

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["error_class"] = self.error_class.value
        data["headroom"] = self.headroom
        return data


@dataclass
class SubagentRunReceipt:
    """Common execution receipt returned by every CLI subagent adapter."""

    ok: bool
    provider: str
    run_id: str
    commander: str = "antigravity"
    state: str = "FAILED"
    exit_code: int | None = None
    http_status: int | None = None
    error_class: ErrorClass = ErrorClass.NONE
    retry_safe: bool = False
    reason: str = ""
    model: str = ""
    session_id: str = ""
    summary: str = ""
    changed_files: list[dict[str, Any]] = field(default_factory=list)
    preimages: dict[str, str | None] = field(default_factory=dict)
    postimages: dict[str, str | None] = field(default_factory=dict)
    usage: dict[str, Any] | None = None
    billing: dict[str, Any] = field(default_factory=dict)
    evidence_path: str = ""
    read_only_verified: bool = False
    exit_confirmed: bool = False
    provider_attempts: int = 0
    replaces_run_id: str = ""
    handoff_packet_path: str = ""
    attempt: int = 1
    idempotency_key: str = ""
    retry_after_sec: int | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["error_class"] = self.error_class.value
        return data


class SubagentProviderAdapter(abc.ABC):
    """Abstract base class for CLI subagent providers (Devin, SOL, Grok, Junie, future CLIs)."""

    provider_id: str = ""
    supports_edit: bool = False
    supports_read_only: bool = True

    @abc.abstractmethod
    def probe_health(self, root: Path) -> ProviderHealthSnapshot:
        """Probe CLI installation, auth, billing guards, and slot capacity without launching."""

    @abc.abstractmethod
    def run_task(self, spec: SubagentTaskSpec, root: Path) -> SubagentRunReceipt:
        """Execute one scoped task and return a normalized SubagentRunReceipt."""

    def supports_task(self, spec: SubagentTaskSpec) -> tuple[bool, str]:
        if spec.access == "edit" and not self.supports_edit:
            return False, "provider_read_only"
        groq_err = detect_groq_api_attempt(
            f"{spec.goal}\n{spec.context}",
            model=spec.model,
        )
        if groq_err:
            return False, groq_err
        return True, ""


class GenericCliSubagentAdapter(SubagentProviderAdapter):
    """Extensible wrapper allowing new CLI providers to plug in via health/runner callables."""

    def __init__(
        self,
        provider_id: str,
        *,
        health_fn: Callable[[Path], ProviderHealthSnapshot],
        run_fn: Callable[[SubagentTaskSpec, Path], SubagentRunReceipt],
        supports_edit: bool = False,
        supports_read_only: bool = True,
    ) -> None:
        self.provider_id = provider_id
        self.supports_edit = supports_edit
        self.supports_read_only = supports_read_only
        self._health_fn = health_fn
        self._run_fn = run_fn

    def probe_health(self, root: Path) -> ProviderHealthSnapshot:
        return self._health_fn(root)

    def run_task(self, spec: SubagentTaskSpec, root: Path) -> SubagentRunReceipt:
        return self._run_fn(spec, root)


class ProviderRegistry:
    """Registry of CLI subagent adapters supporting dynamic runtime extension."""

    def __init__(self) -> None:
        self._adapters: dict[str, SubagentProviderAdapter] = {}

    def register(self, adapter: SubagentProviderAdapter) -> None:
        pid = str(adapter.provider_id or "").strip().lower()
        if not pid or "groq" in pid:
            raise ValueError(f"invalid_or_forbidden_provider_id:{pid}")
        self._adapters[pid] = adapter

    def unregister(self, provider_id: str) -> bool:
        return self._adapters.pop(str(provider_id).strip().lower(), None) is not None

    def get(self, provider_id: str) -> SubagentProviderAdapter | None:
        return self._adapters.get(str(provider_id).strip().lower())

    def list_providers(self) -> list[str]:
        return sorted(self._adapters)

    def probe_all(self, root: Path) -> dict[str, ProviderHealthSnapshot]:
        return {pid: adapter.probe_health(root) for pid, adapter in self._adapters.items()}


def build_default_registry(root: Path | None = None) -> ProviderRegistry:
    """Populate a registry with built-in Grok, SOL, Devin, and Junie adapters (fail-soft)."""
    del root
    registry = ProviderRegistry()
    try:
        import grok_provider_adapter as gpa  # type: ignore
        registry.register(gpa.GrokCliAdapter())
    except ImportError:
        try:
            from scripts import grok_provider_adapter as gpa  # type: ignore
            registry.register(gpa.GrokCliAdapter())
        except ImportError:
            pass
    return registry
