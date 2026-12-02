#!/usr/bin/env python3
"""Validated loader for the post-boot startup manifest.

The loader reads configs/startup.json and every JSON drop-in under
configs/startup.d in lexical order.  It deliberately uses only the Python
standard library so the recovery orchestrator can import it before any
third-party environment is available.
"""

from __future__ import annotations

import argparse
import heapq
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

MANIFEST_SCHEMA = "post-boot-startup-manifest/v1"
DROPIN_SCHEMA = "post-boot-startup-dropin/v1"
TIERS = (
    "tier1_critical",
    "tier2_high",
    "tier3_on_demand",
    "tier4_on_task",
    "excluded",
)
PHASES = (
    "boot_id",
    "env",
    "network_auth",
    "locks_ports",
    "services",
    "bridges",
    "health",
    "resume",
)
SERVICE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
CONDITION_KEYS = ("requiresNetwork", "requiresAuth", "windowless")
RETRY_KEYS = ("maxAttempts", "initialDelaySeconds", "maxDelaySeconds", "backoffMultiplier", "jitter")


class StartupManifestError(ValueError):
    """Raised when the manifest or one of its drop-ins is invalid."""

    def __init__(self, errors: Iterable[str]):
        self.errors = tuple(str(error) for error in errors)
        message = "startup manifest validation failed"
        if self.errors:
            message += ":\n" + "\n".join("- " + error for error in self.errors)
        super().__init__(message)


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    initial_delay_seconds: float = 1.0
    max_delay_seconds: float = 30.0
    backoff_multiplier: float = 2.0
    jitter: bool = False

    def as_dict(self) -> Dict[str, Any]:
        return {
            "maxAttempts": self.max_attempts,
            "initialDelaySeconds": self.initial_delay_seconds,
            "maxDelaySeconds": self.max_delay_seconds,
            "backoffMultiplier": self.backoff_multiplier,
            "jitter": self.jitter,
        }


@dataclass(frozen=True)
class ConditionFlags:
    requires_network: bool = False
    requires_auth: bool = False
    windowless: bool = True

    def as_dict(self) -> Dict[str, bool]:
        return {
            "requiresNetwork": self.requires_network,
            "requiresAuth": self.requires_auth,
            "windowless": self.windowless,
        }


@dataclass(frozen=True)
class PortSpec:
    port: int
    protocol: str = "tcp"
    required: bool = True
    role: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "port": self.port,
            "protocol": self.protocol,
            "required": self.required,
            "role": self.role,
        }


@dataclass(frozen=True)
class StartupService:
    id: str
    tier: str
    phase: Optional[str]
    depends_on: Tuple[str, ...]
    ports: Tuple[PortSpec, ...]
    retry: RetryPolicy
    conditions: ConditionFlags
    enabled: bool
    source: str
    description: str = ""
    command: Any = None
    raw: Mapping[str, Any] = field(default_factory=dict)

    @property
    def active(self) -> bool:
        return self.enabled and self.tier != "excluded"

    def as_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "tier": self.tier,
            "phase": self.phase,
            "active": self.active,
            "dependsOn": list(self.depends_on),
            "ports": [port.as_dict() for port in self.ports],
            "retry": self.retry.as_dict(),
            "conditions": self.conditions.as_dict(),
            "enabled": self.enabled,
            "source": self.source,
            "description": self.description,
            "command": self.command,
        }


@dataclass(frozen=True)
class StartupManifest:
    services: Tuple[StartupService, ...]
    execution_order: Tuple[str, ...]
    phases: Tuple[str, ...]
    sources: Tuple[str, ...]
    version: str = ""

    @property
    def service_map(self) -> Dict[str, StartupService]:
        return {service.id: service for service in self.services}

    @property
    def active_services(self) -> Tuple[StartupService, ...]:
        return tuple(service for service in self.services if service.active)

    def ordered_services(self) -> Tuple[StartupService, ...]:
        service_map = self.service_map
        return tuple(service_map[service_id] for service_id in self.execution_order)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "ok": True,
            "schema": MANIFEST_SCHEMA,
            "version": self.version,
            "phases": list(self.phases),
            "sources": list(self.sources),
            "executionOrder": list(self.execution_order),
            "services": [service.as_dict() for service in self.services],
        }


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _resolve_config_dir(config_dir: Optional[Any]) -> Path:
    if config_dir is None:
        return Path(__file__).resolve().parents[1] / "configs"
    path = Path(config_dir)
    nested = path / "configs"
    if nested.is_dir() and not (path / "startup.json").exists():
        return nested
    return path


def _read_json_object(path: Path, errors: List[str]) -> Optional[Dict[str, Any]]:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        errors.append(f"{path}: required manifest file is missing")
        return None
    except json.JSONDecodeError as exc:
        errors.append(f"{path}: invalid JSON at line {exc.lineno} column {exc.colno}: {exc.msg}")
        return None
    except OSError as exc:
        errors.append(f"{path}: cannot read JSON: {exc}")
        return None
    if not isinstance(data, dict):
        errors.append(f"{path}: top-level JSON value must be an object")
        return None
    return data


def _valid_service_id(value: Any) -> bool:
    return isinstance(value, str) and bool(SERVICE_ID_RE.fullmatch(value))


def _parse_bool(mapping: Mapping[str, Any], key: str, default: bool, context: str, errors: List[str]) -> bool:
    value = mapping.get(key, default)
    if not isinstance(value, bool):
        errors.append(f"{context}: {key} must be a boolean")
        return default
    return value


def _parse_retry(raw: Any, context: str, errors: List[str]) -> RetryPolicy:
    if raw is None:
        return RetryPolicy()
    if not isinstance(raw, dict):
        errors.append(f"{context}: retry must be an object")
        return RetryPolicy()
    unknown = sorted(set(raw) - set(RETRY_KEYS))
    if unknown:
        errors.append(f"{context}: retry has unknown keys {unknown}")

    max_attempts = raw.get("maxAttempts", 3)
    if not _is_int(max_attempts) or not 1 <= max_attempts <= 10:
        errors.append(f"{context}: retry.maxAttempts must be an integer from 1 through 10")
        max_attempts = 3

    initial_delay = raw.get("initialDelaySeconds", 1.0)
    if not _is_number(initial_delay) or not 0 <= float(initial_delay) <= 60:
        errors.append(f"{context}: retry.initialDelaySeconds must be a number from 0 through 60")
        initial_delay = 1.0

    max_delay = raw.get("maxDelaySeconds", 30.0)
    if not _is_number(max_delay) or not 0 <= float(max_delay) <= 300:
        errors.append(f"{context}: retry.maxDelaySeconds must be a number from 0 through 300")
        max_delay = 30.0

    backoff = raw.get("backoffMultiplier", 2.0)
    if not _is_number(backoff) or not 1 <= float(backoff) <= 5:
        errors.append(f"{context}: retry.backoffMultiplier must be a number from 1 through 5")
        backoff = 2.0

    jitter = raw.get("jitter", False)
    if not isinstance(jitter, bool):
        errors.append(f"{context}: retry.jitter must be a boolean")
        jitter = False

    if float(max_delay) < float(initial_delay):
        errors.append(f"{context}: retry.maxDelaySeconds must be greater than or equal to retry.initialDelaySeconds")

    return RetryPolicy(
        max_attempts=int(max_attempts),
        initial_delay_seconds=float(initial_delay),
        max_delay_seconds=float(max_delay),
        backoff_multiplier=float(backoff),
        jitter=jitter,
    )


def _parse_conditions(raw: Any, context: str, errors: List[str]) -> ConditionFlags:
    if raw is None:
        return ConditionFlags()
    if not isinstance(raw, dict):
        errors.append(f"{context}: conditions must be an object")
        return ConditionFlags()
    unknown = sorted(set(raw) - set(CONDITION_KEYS))
    if unknown:
        errors.append(f"{context}: conditions has unknown keys {unknown}")
    return ConditionFlags(
        requires_network=_parse_bool(raw, "requiresNetwork", False, context, errors),
        requires_auth=_parse_bool(raw, "requiresAuth", False, context, errors),
        windowless=_parse_bool(raw, "windowless", True, context, errors),
    )


def _parse_ports(raw: Any, context: str, errors: List[str]) -> Tuple[PortSpec, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        errors.append(f"{context}: ports must be an array")
        return ()
    ports: List[PortSpec] = []
    for index, item in enumerate(raw):
        item_context = f"{context}: ports[{index}]"
        if _is_int(item):
            port_number = item
            protocol = "tcp"
            required = True
            role = ""
        elif isinstance(item, dict):
            port_number = item.get("port")
            protocol = item.get("protocol", "tcp")
            required = item.get("required", True)
            role = item.get("role", "")
            unknown = sorted(set(item) - {"port", "protocol", "required", "role"})
            if unknown:
                errors.append(f"{item_context}: unknown keys {unknown}")
        else:
            errors.append(f"{item_context}: port must be an integer or an object")
            continue
        if not _is_int(port_number) or not 1 <= port_number <= 65535:
            errors.append(f"{item_context}: port must be an integer from 1 through 65535")
            continue
        if protocol not in ("tcp", "udp"):
            errors.append(f"{item_context}: protocol must be tcp or udp")
            protocol = "tcp"
        if not isinstance(required, bool):
            errors.append(f"{item_context}: required must be a boolean")
            required = True
        if not isinstance(role, str):
            errors.append(f"{item_context}: role must be a string")
            role = ""
        ports.append(PortSpec(port=int(port_number), protocol=protocol, required=required, role=role))
    return tuple(ports)


def _parse_depends_on(raw: Any, context: str, errors: List[str]) -> Tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        errors.append(f"{context}: dependsOn must be an array")
        return ()
    result: List[str] = []
    seen = set()
    for index, item in enumerate(raw):
        if not _valid_service_id(item):
            errors.append(f"{context}: dependsOn[{index}] must be a valid service id string")
            continue
        if item in seen:
            errors.append(f"{context}: duplicate dependency {item!r}")
            continue
        seen.add(item)
        result.append(item)
    return tuple(result)


def _parse_service(raw: Any, ordinal: int, source: Path, errors: List[str]) -> Optional[StartupService]:
    context = f"{source}: service[{ordinal}]"
    if not isinstance(raw, dict):
        errors.append(f"{context}: service entry must be an object")
        return None
    service_id = raw.get("id")
    if not _valid_service_id(service_id):
        errors.append(f"{context}: id must match {SERVICE_ID_RE.pattern}")
        return None
    context = f"{source}: service {service_id}"

    tier = raw.get("tier")
    if tier not in TIERS:
        errors.append(f"{context}: tier must be one of {list(TIERS)}")
        tier = "excluded"

    phase = raw.get("phase")
    if phase is not None and phase not in PHASES:
        errors.append(f"{context}: phase must be one of {list(PHASES)}")
        phase = None
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        errors.append(f"{context}: enabled must be a boolean")
        enabled = True
    active = enabled and tier != "excluded"
    if active and phase is None:
        errors.append(f"{context}: active services require a valid phase")

    return StartupService(
        id=service_id,
        tier=tier,
        phase=phase,
        depends_on=_parse_depends_on(raw.get("dependsOn"), context, errors),
        ports=_parse_ports(raw.get("ports"), context, errors),
        retry=_parse_retry(raw.get("retry"), context, errors),
        conditions=_parse_conditions(raw.get("conditions"), context, errors),
        enabled=enabled,
        source=str(source),
        description=raw.get("description", "") if isinstance(raw.get("description", ""), str) else "",
        command=raw.get("command"),
        raw=dict(raw),
    )


def _extract_master(document: Mapping[str, Any], source: Path, errors: List[str]) -> Tuple[List[Any], Tuple[str, ...], str]:
    if document.get("schema") != MANIFEST_SCHEMA:
        errors.append(f"{source}: schema must be {MANIFEST_SCHEMA!r}")
    if "services" not in document:
        errors.append(f"{source}: services is required (use an empty array when all services come from drop-ins)")
        raw_services: Any = []
    else:
        raw_services = document.get("services")
    if not isinstance(raw_services, list):
        errors.append(f"{source}: services must be an array")
        raw_services = []
    raw_phases = document.get("phases", list(PHASES))
    if raw_phases != list(PHASES):
        expected = " -> ".join(PHASES)
        errors.append(f"{source}: phases must exactly match canonical phase order: {expected}")
    version = document.get("version", "")
    if not isinstance(version, str):
        errors.append(f"{source}: version must be a string")
        version = ""
    return list(raw_services), PHASES, version


def _extract_dropin(document: Mapping[str, Any], source: Path, errors: List[str]) -> List[Any]:
    if "services" in document:
        if document.get("schema") != DROPIN_SCHEMA:
            errors.append(f"{source}: schema must be {DROPIN_SCHEMA!r} for a services drop-in")
        raw_services = document.get("services")
        if not isinstance(raw_services, list) or not raw_services:
            errors.append(f"{source}: services must be a non-empty array")
            return []
        return list(raw_services)
    if "id" in document:
        return [dict(document)]
    errors.append(f"{source}: drop-in must contain a services array or be a single service object")
    return []


def _load_documents(config_dir: Path, errors: List[str]) -> Tuple[Optional[Mapping[str, Any]], List[Tuple[Path, Mapping[str, Any]]], List[Path]]:
    manifest_path = config_dir / "startup.json"
    master = _read_json_object(manifest_path, errors)
    sources: List[Path] = []
    if master is not None:
        sources.append(manifest_path)

    dropins: List[Tuple[Path, Mapping[str, Any]]] = []
    dropin_dir = config_dir / "startup.d"
    if dropin_dir.exists():
        if not dropin_dir.is_dir():
            errors.append(f"{dropin_dir}: drop-in path exists but is not a directory")
        else:
            for path in sorted(dropin_dir.glob("*.json"), key=lambda item: item.name.lower()):
                document = _read_json_object(path, errors)
                if document is not None:
                    dropins.append((path, document))
                    sources.append(path)
    return master, dropins, sources


def _deduplicate_services(services: Sequence[StartupService], errors: List[str]) -> List[StartupService]:
    result: List[StartupService] = []
    seen: Dict[str, StartupService] = {}
    for service in services:
        prior = seen.get(service.id)
        if prior is not None:
            errors.append(
                f"duplicate service id {service.id!r}: first defined in {prior.source}, again in {service.source}"
            )
            continue
        seen[service.id] = service
        result.append(service)
    return result


def _validate_dependency_graph(services: Sequence[StartupService], errors: List[str]) -> Tuple[str, ...]:
    service_map = {service.id: service for service in services}
    active = [service for service in services if service.active]
    active_ids = {service.id for service in active}
    phase_index = {phase: index for index, phase in enumerate(PHASES)}

    for service in services:
        for dependency_id in service.depends_on:
            if dependency_id not in service_map:
                errors.append(f"{service.source}: service {service.id} depends on unknown service {dependency_id!r}")

    edges: Dict[str, List[str]] = {service.id: [] for service in active}
    indegree: Dict[str, int] = {service.id: 0 for service in active}
    ordinal = {service.id: index for index, service in enumerate(services)}

    for service in active:
        if service.phase is None:
            continue
        for dependency_id in service.depends_on:
            dependency = service_map.get(dependency_id)
            if dependency is None:
                continue
            if dependency_id not in active_ids:
                errors.append(f"{service.source}: service {service.id} depends on inactive service {dependency_id!r}")
                continue
            if dependency.phase is None:
                errors.append(f"{service.source}: dependency {dependency_id!r} has no valid phase")
                continue
            if phase_index[dependency.phase] > phase_index[service.phase]:
                errors.append(
                    f"{service.source}: service {service.id} in phase {service.phase} depends on "
                    f"{dependency_id} in later phase {dependency.phase}"
                )
                continue
            edges[dependency_id].append(service.id)
            indegree[service.id] += 1

    heap: List[Tuple[int, int, str]] = []
    for service in active:
        if indegree[service.id] == 0 and service.phase is not None:
            heapq.heappush(heap, (phase_index[service.phase], ordinal[service.id], service.id))

    ordered: List[str] = []
    while heap:
        _phase, _ordinal, service_id = heapq.heappop(heap)
        ordered.append(service_id)
        for child_id in edges[service_id]:
            indegree[child_id] -= 1
            if indegree[child_id] == 0:
                child = service_map[child_id]
                if child.phase is not None:
                    heapq.heappush(heap, (phase_index[child.phase], ordinal[child_id], child_id))

    sortable_ids = {service.id for service in active if service.phase is not None}
    if len(ordered) != len(sortable_ids):
        remaining = sorted(service_id for service_id in sortable_ids if indegree.get(service_id, 0) > 0)
        if remaining:
            errors.append(f"dependency cycle detected involving active services: {', '.join(remaining)}")
        elif sortable_ids:
            errors.append("dependency cycle detected involving active services")
    return tuple(ordered)


def _validate_unique_ports(services: Sequence[StartupService], errors: List[str]) -> None:
    owners: Dict[int, StartupService] = {}
    for service in services:
        if not service.active:
            continue
        local = set()
        for port in service.ports:
            if port.port in local:
                errors.append(f"{service.source}: service {service.id} declares port {port.port} more than once")
                continue
            local.add(port.port)
            owner = owners.get(port.port)
            if owner is not None and owner.id != service.id:
                errors.append(
                    f"port {port.port} ownership conflict: {owner.id} ({owner.source}) and "
                    f"{service.id} ({service.source})"
                )
            else:
                owners[port.port] = service


def load_manifest(config_dir: Optional[Any] = None) -> StartupManifest:
    """Load, merge, validate, and return the startup manifest.

    `config_dir` may be the configs directory itself or a project root that
    contains one.  Validation errors are aggregated and raised together as
    StartupManifestError; no partial manifest is returned for invalid input.
    """

    resolved = _resolve_config_dir(config_dir)
    errors: List[str] = []
    master, dropins, source_paths = _load_documents(resolved, errors)
    raw_services: List[Tuple[Any, Path]] = []
    phases = PHASES
    version = ""

    if master is not None:
        master_services, phases, version = _extract_master(master, resolved / "startup.json", errors)
        raw_services.extend((raw, resolved / "startup.json") for raw in master_services)
    for path, document in dropins:
        raw_services.extend((raw, path) for raw in _extract_dropin(document, path, errors))

    parsed: List[StartupService] = []
    for ordinal, (raw, source) in enumerate(raw_services):
        service = _parse_service(raw, ordinal, source, errors)
        if service is not None:
            parsed.append(service)

    services = _deduplicate_services(parsed, errors)
    _validate_unique_ports(services, errors)
    execution_order = _validate_dependency_graph(services, errors)

    if errors:
        raise StartupManifestError(errors)
    return StartupManifest(
        services=tuple(services),
        execution_order=execution_order,
        phases=phases,
        sources=tuple(str(path) for path in source_paths),
        version=version,
    )


def validate_manifest(config_dir: Optional[Any] = None) -> List[str]:
    """Return all validation errors without raising them."""

    try:
        load_manifest(config_dir)
    except StartupManifestError as exc:
        return list(exc.errors)
    return []


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Validate configs/startup.json and configs/startup.d/*.json")
    parser.add_argument("--config-dir", default=None, help="configs directory or project root (default: repo configs)")
    parser.add_argument("--compact", action="store_true", help="print one-line JSON")
    args = parser.parse_args(argv)

    try:
        manifest = load_manifest(args.config_dir)
    except StartupManifestError as exc:
        payload = {"ok": False, "errors": list(exc.errors)}
        print(json.dumps(payload, ensure_ascii=False, indent=None if args.compact else 2))
        return 2

    indent = None if args.compact else 2
    print(json.dumps(manifest.as_dict(), ensure_ascii=False, indent=indent))
    return 0


if __name__ == "__main__":
    sys.exit(main())
