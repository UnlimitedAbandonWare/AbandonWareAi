#!/usr/bin/env python3
"""Multi-agent sandbox allocator for ports, Gradle build host ids, and worktrees.

Allocates worker-scoped ephemeral test ports while never handing out the core
service ports or foreign/shared infrastructure ports, mints unique values for
``-Pawx.buildHostId``, assigns disjoint per-worker worktree directories, and
conservatively cross-checks active ``central_exec_coordinator`` edit claims.
State changes are serialized through a small byte-range lock and atomic JSON
replacement. Pure stdlib.

exit codes: 0 ok | 3 role/lock/not-holder | 6 io/args | 7 conflict
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import socket
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SCHEMA = "awx.multiagent-sandbox-allocator.v1"
SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_STORE = REPO_ROOT / "var" / "multiagent-sandbox"
DEFAULT_WORKTREE_ROOT = REPO_ROOT / "var" / "multiagent-worktrees"
DEFAULT_CENTRAL_STORE = REPO_ROOT / "var" / "central-coord"
DEFAULT_REGISTRY = SCRIPT_DIR / "port_reload" / "port_registry.json"
DEFAULT_TTL_SEC = 3600
LOCK_TIMEOUT_SEC = 8
EPHEMERAL_START = 49152
EPHEMERAL_END = 65535
WORKER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
_PROCESS_MUTEX = threading.Lock()

CORE_SERVICE_PORTS = {
    18180: "meta-display-spring server",
    18181: "meta-display-spring management",
    18182: "meta-display-spring netty",
    18190: "interview/dev server",
    18191: "interview/dev management",
    18192: "interview/dev netty",
    19950: "isolated candidate verification",
    19951: "isolated candidate management",
    19952: "isolated candidate netty",
    25080: "private preview server",
    25081: "private preview management",
    25082: "private preview candidate server",
    25083: "private preview candidate management",
}
FOREIGN_SHARED_PORTS = {
    80: "caddy http reverse proxy",
    443: "caddy https reverse proxy",
    3000: "foreign node/dev tooling",
    11434: "ollama llm",
    11435: "ollama embedding",
    18290: "node dist/main runtime",
    18310: "rationale hub",
    18790: "memhub / g2-preview conflict port",
}
STATIC_RESERVED_PORTS = {**CORE_SERVICE_PORTS, **FOREIGN_SHARED_PORTS}


def _load_central_module():
    try:
        import central_exec_coordinator as central  # type: ignore
        return central
    except ImportError:
        path = SCRIPT_DIR / "central_exec_coordinator.py"
        if not path.is_file():
            return None
        spec = importlib.util.spec_from_file_location("central_exec_coordinator", path)
        if spec is None or spec.loader is None:
            return None
        module = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        except (ImportError, OSError, ValueError):
            return None
        return module


CENTRAL = _load_central_module()


class AllocationError(Exception):
    def __init__(self, reason: str, code: int = 6):
        super().__init__(reason)
        self.code = code


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_iso(text: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def require_worker_id(value: Any) -> str:
    worker = str(value or "").strip()
    if not WORKER_ID_RE.match(worker):
        raise AllocationError("worker-id-invalid")
    return worker


def canon(path_text: str) -> str:
    if CENTRAL is not None:
        try:
            return str(CENTRAL.canon(path_text))
        except Exception as exc:
            raise AllocationError(str(exc) or "target-path-invalid") from None
    text = str(path_text or "").strip().replace("\\", "/")
    parts = [p for p in text.split("/") if p and p != "."]
    if not text or os.path.isabs(text) or not parts or any(p in ("..", ".git") for p in parts):
        raise AllocationError("target-path-invalid")
    return "/".join(parts).lower()


def overlap(a: str, b: str) -> bool:
    if CENTRAL is not None:
        return bool(CENTRAL.overlap(a, b))
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def pid_state(pid: Any) -> tuple[str, int | None]:
    if CENTRAL is not None:
        return CENTRAL.pid_state(pid)
    try:
        pid_int = int(pid)
    except (TypeError, ValueError):
        return "unknown", None
    if pid_int <= 0:
        return "unknown", None
    try:
        os.kill(pid_int, 0)
    except OSError:
        return "exited", None
    return "alive", None


def path_key(path: Any) -> str:
    return os.path.normcase(os.path.abspath(str(path))).replace("\\", "/").rstrip("/")


def _json_safe_port_map(entries: dict[int, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(port): entries[port] for port in sorted(entries)}


def registry_ports(registry_path: Path | str | None = None) -> dict[int, dict[str, Any]]:
    path = Path(registry_path or DEFAULT_REGISTRY)
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    found: dict[int, dict[str, Any]] = {}
    for service in doc.get("services") or []:
        if not isinstance(service, dict):
            continue
        sid = str(service.get("id") or "unknown")
        for label, raw in (service.get("ports") or {}).items():
            try:
                port = int(raw)
            except (TypeError, ValueError):
                continue
            if not 1 <= port <= 65535:
                continue
            entry = found.setdefault(port, {"serviceIds": [], "labels": [], "restartPolicies": []})
            if sid not in entry["serviceIds"]:
                entry["serviceIds"].append(sid)
            if str(label) not in entry["labels"]:
                entry["labels"].append(str(label))
            policy = str(service.get("restartPolicy") or "")
            if policy and policy not in entry["restartPolicies"]:
                entry["restartPolicies"].append(policy)
    return found


def default_reserved_ports(registry_path: Path | str | None = None) -> dict[int, dict[str, Any]]:
    reserved: dict[int, dict[str, Any]] = {}
    for port, description in STATIC_RESERVED_PORTS.items():
        kind = "core-service" if port in CORE_SERVICE_PORTS else "foreign-shared"
        reserved[port] = {
            "kind": kind,
            "description": description,
            "sources": ["brief explicit port list", "docs/agents-rules/DEMO1-CHAT-CORE-ORCHESTRATION.md"],
            "serviceIds": [],
        }
    for port, reg in registry_ports(registry_path).items():
        entry = reserved.setdefault(port, {
            "kind": "registry-service",
            "description": "port registry service",
            "sources": [],
            "serviceIds": [],
        })
        source = "scripts/port_reload/port_registry.json"
        if source not in entry["sources"]:
            entry["sources"].append(source)
        entry["serviceIds"] = sorted(set(entry.get("serviceIds") or []) | set(reg.get("serviceIds") or []))
        entry["registryLabels"] = sorted(reg.get("labels") or [])
        entry["restartPolicies"] = sorted(reg.get("restartPolicies") or [])
        if len(reg.get("serviceIds") or []) > 1:
            entry["registryConflict"] = True
    return reserved


def validate_port_number(value: Any) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError):
        raise AllocationError("port-invalid") from None
    if not 1 <= port <= 65535:
        raise AllocationError("port-invalid")
    return port


def tcp_port_free(port: int, host: str = "127.0.0.1") -> bool:
    if host != "127.0.0.1":
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name == "nt":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind((host, int(port)))
        except OSError:
            return False
        finally:
            sock.close()
        return True
    probes: list[socket.socket] = []
    try:
        for family, bind_host in ((socket.AF_INET, "0.0.0.0"), (socket.AF_INET, "127.0.0.1")):
            s = socket.socket(family, socket.SOCK_STREAM)
            if os.name == "nt":
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                s.bind((bind_host, int(port)))
                s.close()
            except OSError:
                s.close()
                return False
        if getattr(socket, "has_ipv6", False):
            s6 = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
            try:
                if os.name == "nt":
                    s6.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                if hasattr(socket, "IPV6_V6ONLY"):
                    s6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                s6.bind(("::", int(port)))
            except OSError as exc:
                if getattr(exc, "winerror", None) not in (10047, 97):
                    return False
            finally:
                s6.close()
        return True
    finally:
        for p in probes:
            p.close()


def worktree_name(worker: str) -> str:
    slug = re.sub(r"[^a-z0-9._-]+", "-", worker.lower()).strip("-.") or "worker"
    digest = hashlib.sha256(worker.encode("utf-8")).hexdigest()[:10]
    return "wt-%s-%s" % (slug[:40].strip("-.") or "worker", digest)


def active_claim(entry: dict[str, Any], now: datetime) -> bool:
    if CENTRAL is not None and hasattr(CENTRAL, "reap_stale"):
        probe = {"claims": [dict(entry)], "portAuth": None}
        try:
            CENTRAL.reap_stale(probe, now)
            return bool(probe["claims"])
        except (KeyError, TypeError, ValueError, OSError):
            pass
    expires = parse_iso(entry.get("expiresAt"))
    if expires is None or expires <= now:
        return False
    pid = entry.get("pid")
    if pid:
        state, ticks = pid_state(pid)
        recorded = entry.get("pidStart")
        if state == "exited":
            return False
        if state == "alive" and recorded and ticks and int(recorded) != int(ticks):
            return False
    return True


def load_central_claims(central_store: Path | str | None) -> tuple[list[dict[str, Any]], str]:
    if not central_store:
        return [], ""
    path = Path(central_store) / "state.json"
    if not path.is_file():
        return [], ""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], "central-state-unreadable"
    claims = doc.get("claims")
    if not isinstance(claims, list):
        return [], "central-state-claims-invalid"
    return [c for c in claims if isinstance(c, dict)], ""


def central_crosscheck(worker: str, run_id: str | None, edit_paths: list[str],
                       central_store: Path | str | None) -> list[dict[str, Any]]:
    claims, error = load_central_claims(central_store)
    if error:
        return [{"reason": error, "centralStore": str(central_store)}]
    now = utc_now()
    conflicts: list[dict[str, Any]] = []
    for claim in claims:
        if not active_claim(claim, now):
            continue
        owner = str(claim.get("worker") or "")
        if owner == worker:
            claim_run = str(claim.get("runId") or "")
            if run_id and claim_run and claim_run != run_id:
                conflicts.append({
                    "reason": "central-worker-run-id-mismatch",
                    "owner": owner,
                    "ownerRunId": claim_run,
                })
            continue
        for want in edit_paths:
            for have in claim.get("paths") or []:
                have_text = str(have)
                if overlap(want, have_text):
                    conflicts.append({
                        "reason": "central-edit-overlap",
                        "owner": owner,
                        "path": want,
                        "blockedBy": have_text,
                    })
    return conflicts


class AllocationStore:
    def __init__(self, path: Path | str):
        self.dir = Path(path)
        self.state_path = self.dir / "allocations.json"
        self.lock_path = self.dir / "allocations.lock"

    @contextmanager
    def mutex(self, blocking: bool = True):
        _PROCESS_MUTEX.acquire()
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            handle = open(self.lock_path, "a+b")
        except Exception:
            _PROCESS_MUTEX.release()
            raise
        locked = False
        try:
            handle.seek(0, os.SEEK_END)
            if handle.tell() < 1:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                deadline = time.monotonic() + LOCK_TIMEOUT_SEC
                while True:
                    try:
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                        locked = True
                        break
                    except OSError:
                        if not blocking or time.monotonic() >= deadline:
                            raise AllocationError("allocation-lock-busy", 3)
                        time.sleep(0.02)
            else:
                import fcntl
                flags = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
                try:
                    fcntl.flock(handle.fileno(), flags)
                except BlockingIOError:
                    raise AllocationError("allocation-lock-busy", 3) from None
                locked = True
            yield
        finally:
            if locked:
                try:
                    handle.seek(0)
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            handle.close()
            _PROCESS_MUTEX.release()

    def load(self) -> dict[str, Any]:
        if not self.state_path.is_file():
            return {"schemaVersion": SCHEMA, "allocations": [],
                    "counters": {"allocationSeq": 0, "buildHostSeq": 0}}
        try:
            doc = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise AllocationError("allocation-state-corrupt:%s" % type(exc).__name__)
        if not isinstance(doc.get("allocations"), list):
            doc["allocations"] = []
        if not isinstance(doc.get("counters"), dict):
            doc["counters"] = {"allocationSeq": 0, "buildHostSeq": 0}
        doc["counters"].setdefault("allocationSeq", 0)
        doc["counters"].setdefault("buildHostSeq", 0)
        return doc

    def save(self, doc: dict[str, Any]) -> None:
        doc["schemaVersion"] = SCHEMA
        doc["updatedAt"] = utc_now().isoformat()
        tmp = self.dir / ("allocations.json.tmp.%d" % os.getpid())
        tmp.write_text(json.dumps(doc, ensure_ascii=True, indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, self.state_path)


def allocation_live(entry: dict[str, Any], now: datetime) -> bool:
    return active_claim(entry, now)


def reap_allocations(doc: dict[str, Any], now: datetime | None = None) -> int:
    now = now or utc_now()
    before = len(doc.get("allocations") or [])
    doc["allocations"] = [a for a in doc.get("allocations") or [] if allocation_live(a, now)]
    return before - len(doc["allocations"])


def mint_ids(doc: dict[str, Any], worker: str, run_id: str | None) -> tuple[str, str]:
    counters = doc["counters"]
    allocation_seq = int(counters.get("allocationSeq") or 0) + 1
    host_seq = int(counters.get("buildHostSeq") or 0) + 1
    counters["allocationSeq"] = allocation_seq
    counters["buildHostSeq"] = host_seq
    material = "%s|%s|%d|%d" % (worker, run_id or "", allocation_seq, host_seq)
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
    allocation_id = "msa-%06d-%s" % (allocation_seq, digest[:12])
    worker_slug = re.sub(r"[^a-z0-9._-]+", "-", worker.lower()).strip("-.") or "worker"
    build_host = "awx-%s-%06d-%s" % (worker_slug[:32], host_seq, digest[:10])
    return allocation_id, build_host[:80]


class MultiAgentSandboxAllocator:
    def __init__(self, store: Path | str = DEFAULT_STORE,
                 worktree_root: Path | str = DEFAULT_WORKTREE_ROOT,
                 central_store: Path | str | None = DEFAULT_CENTRAL_STORE,
                 registry_path: Path | str | None = DEFAULT_REGISTRY,
                 ephemeral_start: int = EPHEMERAL_START,
                 ephemeral_end: int = EPHEMERAL_END,
                 probe_system: bool = True,
                 agent_lease_store: Path | str | None = None):
        self.store = AllocationStore(store)
        self.worktree_root = Path(worktree_root)
        self.central_store = Path(central_store) if central_store else None
        self.registry_path = Path(registry_path) if registry_path else None
        if agent_lease_store is not None:
            self.agent_lease_store: Path | None = Path(agent_lease_store)
        elif Path(store).resolve() == DEFAULT_STORE.resolve():
            self.agent_lease_store = REPO_ROOT / "var" / "agent-port-lease"
        else:
            self.agent_lease_store = Path(store).resolve().parent / "agent-port-lease"
        self.ephemeral_start = validate_port_number(ephemeral_start)
        self.ephemeral_end = validate_port_number(ephemeral_end)
        if self.ephemeral_start > self.ephemeral_end:
            raise AllocationError("ephemeral-range-invalid")
        self.probe_system = bool(probe_system)

    @contextmanager
    def _lease_alloc_lock(self):
        """Acquire agent-port-lease alloc.lock AFTER store.mutex() (strict lock order)."""
        if self.agent_lease_store is None:
            yield
            return
        self.agent_lease_store.mkdir(parents=True, exist_ok=True)
        lock_path = self.agent_lease_store / "alloc.lock"
        handle = open(lock_path, "a+b")
        locked = False
        try:
            handle.seek(0, os.SEEK_END)
            if handle.tell() < 1:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                deadline = time.monotonic() + LOCK_TIMEOUT_SEC
                while True:
                    try:
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                        locked = True
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise AllocationError("lease-lock-busy", 3)
                        time.sleep(0.02)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                locked = True
            yield
        finally:
            if locked:
                try:
                    if os.name == "nt":
                        import msvcrt
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            handle.close()

    def inspect_lease_store(self, now: datetime | None = None,
                            probe_ports: list[int] | tuple[int, ...] = ()) -> dict[str, Any]:
        """Classify agent-port-lease records and probed external listeners into all 7 canonical states."""
        by_state: dict[str, list[dict[str, Any]]] = {
            "active_in_use": [],
            "released_clean": [],
            "expired_pending_reap": [],
            "cleanup_pending": [],
            "corrupt_or_incomplete": [],
            "occupied_external": [],
            "ownership_unprovable": [],
        }
        held: dict[int, dict[str, Any]] = {}
        seen_external: set[int] = set()

        def _record_external_if_busy(port_num: int) -> bool:
            if not self.probe_system or port_num in held or port_num in seen_external:
                return False
            if not tcp_port_free(port_num):
                seen_external.add(port_num)
                by_state["occupied_external"].append({
                    "port": port_num,
                    "owner": None,
                    "leaseId": None,
                    "state": "external-listener",
                    "classification": "occupied_external",
                })
                return True
            return False

        if self.agent_lease_store is None:
            for p_cand in probe_ports:
                _record_external_if_busy(int(p_cand))
            return {"held": held, "byState": by_state}
        folder = self.agent_lease_store / "leases"
        idx_path = self.agent_lease_store / "port-index.json"
        idx_entries: dict[str, Any] = {}
        if idx_path.is_file():
            try:
                idx_doc = json.loads(idx_path.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                raise AllocationError("lease-store-unreadable", 3) from exc
            if not isinstance(idx_doc, dict) or not isinstance(idx_doc.get("entries", {}), dict):
                raise AllocationError("lease-store-unreadable", 3)
            idx_entries = idx_doc.get("entries") or {}
        if not folder.is_dir():
            for p_cand in probe_ports:
                _record_external_if_busy(int(p_cand))
            return {"held": held, "byState": by_state}
        now = now or utc_now()
        known_states = {
            "reserved", "starting", "running", "unhealthy",
            "stopped", "released", "expired", "failed", "cleanup_pending",
        }

        def _valid_port(raw: Any) -> int | None:
            if raw is None or isinstance(raw, bool):
                return None
            try:
                p_int = int(raw)
            except (TypeError, ValueError):
                return None
            return p_int if 1 <= p_int <= 65535 else None

        def _hold(port_num: int, owner_val: Any, lease_id_val: str, state_val: Any, category: str) -> None:
            row = {
                "port": port_num,
                "owner": owner_val,
                "leaseId": lease_id_val,
                "state": state_val,
                "classification": category,
            }
            by_state[category].append(row)
            held[port_num] = row

        for path in sorted(folder.glob("apl-*.json")):
            stem = path.stem
            idx_row = idx_entries.get(stem) if isinstance(idx_entries.get(stem), dict) else None
            idx_port = _valid_port(idx_row.get("port")) if idx_row else None
            idx_owner = idx_row.get("owner") if idx_row else None
            try:
                lease = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                if idx_port is not None:
                    _hold(idx_port, idx_owner, stem, "corrupt", "corrupt_or_incomplete")
                    continue
                raise AllocationError("lease-store-unreadable", 3) from exc
            if not isinstance(lease, dict):
                if idx_port is not None:
                    _hold(idx_port, idx_owner, stem, "corrupt", "corrupt_or_incomplete")
                    continue
                raise AllocationError("lease-store-unreadable", 3)

            doc_port = _valid_port(lease.get("port"))
            if idx_port is not None and doc_port is not None and idx_port != doc_port:
                raise AllocationError("lease-store-unreadable", 3)

            lease_id = lease.get("leaseId")
            owner = lease.get("owner")
            session = lease.get("session")
            service = lease.get("service")
            state = lease.get("state")

            if state == "cleanup_pending":
                eff_port = doc_port if doc_port is not None else idx_port
                if eff_port is None:
                    raise AllocationError("lease-store-unreadable", 3)
                _hold(eff_port, owner or idx_owner, stem, state, "cleanup_pending")
                continue

            has_required = (
                isinstance(lease_id, str) and lease_id == stem
                and isinstance(owner, str) and bool(owner.strip())
                and isinstance(session, str) and bool(session.strip())
                and isinstance(service, str) and bool(service.strip())
                and isinstance(state, str) and state in known_states
                and doc_port is not None
            )
            if not has_required:
                if idx_port is not None:
                    _hold(idx_port, owner or idx_owner, stem, state or "corrupt", "corrupt_or_incomplete")
                    continue
                raise AllocationError("lease-store-unreadable", 3)

            assert doc_port is not None
            pid_val = lease.get("pid")
            if state in {"stopped", "released", "expired"}:
                if pid_val is not None:
                    _hold(doc_port, owner, stem, state, "ownership_unprovable")
                elif _record_external_if_busy(doc_port):
                    pass
                else:
                    by_state["released_clean"].append({
                        "port": doc_port, "owner": owner, "leaseId": stem,
                        "state": state, "classification": "released_clean",
                    })
                continue

            if state == "failed":
                category = "ownership_unprovable" if pid_val is not None else "expired_pending_reap"
                _hold(doc_port, owner, stem, state, category)
                continue

            # state in {"reserved", "starting", "running", "unhealthy"}
            if state in {"running", "unhealthy"} and pid_val is None:
                _hold(doc_port, owner, stem, state, "ownership_unprovable")
                continue
            exp = parse_iso(lease.get("expiresAt"))
            if exp is not None and exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if exp is None:
                _hold(doc_port, owner, stem, state, "ownership_unprovable")
            elif exp <= now:
                _hold(doc_port, owner, stem, state, "expired_pending_reap")
            else:
                _hold(doc_port, owner, stem, state, "active_in_use")

        for p_cand in probe_ports:
            _record_external_if_busy(int(p_cand))
        return {"held": held, "byState": by_state}

    def _active_lease_ports(self, now: datetime | None = None,
                            probe_ports: list[int] | tuple[int, ...] = ()) -> dict[int, dict[str, Any]]:
        return self.inspect_lease_store(now, probe_ports=probe_ports)["held"]

    def reserved_ports(self) -> dict[int, dict[str, Any]]:
        return default_reserved_ports(self.registry_path)

    def _active_allocations(self, doc: dict[str, Any]) -> list[dict[str, Any]]:
        return list(doc.get("allocations") or [])

    def _validate_requested_ports(self, ports: list[int], reserved: dict[int, dict[str, Any]]) -> list[int]:
        if len(set(ports)) != len(ports):
            raise AllocationError("duplicate-request-port")
        for port in ports:
            if port in reserved:
                raise AllocationError("reserved-port", 7)
            if port < self.ephemeral_start or port > self.ephemeral_end:
                raise AllocationError("port-outside-ephemeral-range")
        return sorted(set(ports))

    def _port_conflicts(self, doc: dict[str, Any], worker: str, ports: list[int],
                        reserved: dict[int, dict[str, Any]],
                        lease_held: dict[int, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        lease_held = lease_held or {}
        active_ports: dict[int, str] = {}
        for alloc in self._active_allocations(doc):
            if str(alloc.get("worker") or "") == worker:
                continue
            for port in alloc.get("ports") or []:
                active_ports[int(port)] = str(alloc.get("worker") or "")
        conflicts = [{"reason": "port-allocated", "port": p, "owner": active_ports[p]}
                     for p in ports if p in active_ports]
        conflicts += [{"reason": "lease-allocated", "port": p, "owner": lease_held[p].get("owner")}
                      for p in ports if p in lease_held]
        conflicts += [{"reason": "reserved-port", "port": p,
                       "reserved": reserved[p]} for p in ports if p in reserved]
        if self.probe_system:
            conflicts += [{"reason": "port-system-busy", "port": p}
                          for p in ports if p not in active_ports and p not in lease_held
                          and p not in reserved and not tcp_port_free(p)]
        return conflicts

    def _select_ports(self, doc: dict[str, Any], worker: str, explicit: list[int],
                      port_count: int, owned: list[int], reserved: dict[int, dict[str, Any]],
                      lease_held: dict[int, dict[str, Any]] | None = None) -> tuple[list[int], list[dict[str, Any]]]:
        lease_held = lease_held or {}
        owned_set = [
            p for p in sorted(set(int(p) for p in owned))
            if p not in reserved and p not in lease_held
        ]
        requested_new = [p for p in explicit if p not in owned_set]
        conflicts = self._port_conflicts(doc, worker, requested_new, reserved, lease_held)
        if conflicts:
            return [], conflicts
        final = sorted(set(owned_set) | set(explicit))
        desired = max(int(port_count), len(final))
        if desired < len(final):
            desired = len(final)
        used = {int(p) for alloc in self._active_allocations(doc) for p in alloc.get("ports") or []}
        used.update(lease_held.keys())
        while len(final) < desired:
            found = None
            for port in range(self.ephemeral_start, self.ephemeral_end + 1):
                if port in reserved or port in used or port in final:
                    continue
                if self.probe_system and not tcp_port_free(port):
                    continue
                found = port
                break
            if found is None:
                return [], [{"reason": "ephemeral-port-exhausted",
                             "range": [self.ephemeral_start, self.ephemeral_end]}]
            final.append(found)
            used.add(found)
        return sorted(final), []

    def acquire(self, worker: str, run_id: str | None = None,
                edit_paths: list[str] | tuple[str, ...] | None = None,
                port_count: int = 1, ports: list[int] | tuple[int, ...] | None = None,
                ttl_sec: int = DEFAULT_TTL_SEC, pid: int | None = None,
                create_worktree: bool = True) -> tuple[dict[str, Any], int]:
        try:
            worker = require_worker_id(worker)
            run_id = str(run_id or "").strip()[:80] or None
            if int(port_count) < 0:
                raise AllocationError("port-count-invalid")
            explicit = [validate_port_number(p) for p in (ports or [])]
            paths = sorted({canon(p) for p in (edit_paths or [])})
            reserved = self.reserved_ports()
            explicit = self._validate_requested_ports(explicit, reserved)
        except AllocationError as err:
            return {"schemaVersion": SCHEMA, "status": "error" if err.code == 6 else "conflict",
                    "reason": str(err)}, err.code
        now = utc_now()
        try:
            with self.store.mutex(), self._lease_alloc_lock():
                doc = self.store.load()
                reaped = reap_allocations(doc, now)
                lease_diag = self.inspect_lease_store(now, probe_ports=explicit)
                lease_held = lease_diag["held"]
                existing = next((a for a in doc["allocations"] if a.get("worker") == worker), None)
                if existing is not None:
                    old_run = str(existing.get("runId") or "")
                    if run_id and old_run and old_run != run_id:
                        self.store.save(doc)
                        return {"schemaVersion": SCHEMA, "status": "conflict",
                                "reason": "worker-active-conflict", "ownerRunId": old_run,
                                "allocation": existing}, 7
                central_conflicts = central_crosscheck(worker, run_id, paths, self.central_store)
                if central_conflicts:
                    self.store.save(doc)
                    return {"schemaVersion": SCHEMA, "status": "conflict",
                            "reason": central_conflicts[0]["reason"],
                            "conflicts": central_conflicts}, 7
                owned = [int(p) for p in (existing or {}).get("ports") or []]
                final_ports, port_conflicts = self._select_ports(
                    doc, worker, explicit, int(port_count), owned, reserved, lease_held)
                if port_conflicts:
                    self.store.save(doc)
                    return {"schemaVersion": SCHEMA, "status": "conflict",
                            "reason": port_conflicts[0]["reason"],
                            "conflicts": port_conflicts}, 7
                wt_path = self.worktree_root / worktree_name(worker)
                wt_key = path_key(wt_path)
                for alloc in doc["allocations"]:
                    if alloc.get("worker") != worker and alloc.get("worktreeKey") == wt_key:
                        self.store.save(doc)
                        return {"schemaVersion": SCHEMA, "status": "conflict",
                                "reason": "worktree-collision", "owner": alloc.get("worker"),
                                "worktree": str(wt_path)}, 7
                changed = False
                if existing is None:
                    allocation_id, build_host = mint_ids(doc, worker, run_id)
                    _, ticks = pid_state(pid) if pid else ("unknown", None)
                    existing = {
                        "id": allocation_id,
                        "worker": worker,
                        "runId": run_id,
                        "pid": pid,
                        "pidStart": ticks,
                        "ports": [],
                        "buildHostId": build_host,
                        "gradleBuildHostArg": "-Pawx.buildHostId=" + build_host,
                        "worktree": str(wt_path),
                        "worktreeKey": wt_key,
                        "editPaths": [],
                        "acquiredAt": now.isoformat(),
                    }
                    doc["allocations"].append(existing)
                    changed = True
                if sorted(existing.get("ports") or []) != final_ports:
                    existing["ports"] = final_ports
                    changed = True
                merged_paths = sorted(set(existing.get("editPaths") or []) | set(paths))
                if merged_paths != sorted(existing.get("editPaths") or []):
                    existing["editPaths"] = merged_paths
                    changed = True
                if run_id and existing.get("runId") != run_id:
                    existing["runId"] = run_id
                    changed = True
                if pid is not None and existing.get("pid") != pid:
                    _, ticks = pid_state(pid)
                    existing["pid"] = pid
                    existing["pidStart"] = ticks
                    changed = True
                if create_worktree:
                    Path(existing["worktree"]).mkdir(parents=True, exist_ok=True)
                existing["expiresAt"] = (now + timedelta(seconds=int(ttl_sec))).isoformat()
                existing["lastHeartbeatAt"] = now.isoformat()
                self.store.save(doc)
                status = "acquired" if changed and existing.get("acquiredAt") == existing.get("lastHeartbeatAt") else \
                    ("extended" if changed else "already-allocated")
                return {"schemaVersion": SCHEMA, "status": status, "allocation": existing,
                        "reaped": reaped}, 0
        except AllocationError as err:
            return {"schemaVersion": SCHEMA, "status": "error", "reason": str(err)}, err.code
        except (OSError, ValueError, KeyError, TypeError) as err:
            return {"schemaVersion": SCHEMA, "status": "error",
                    "reason": "allocator-io-or-args:%s" % err}, 6

    def release(self, worker: str, run_id: str | None = None,
                allocation_id: str | None = None) -> tuple[dict[str, Any], int]:
        try:
            worker = require_worker_id(worker)
        except AllocationError as err:
            return {"schemaVersion": SCHEMA, "status": "error", "reason": str(err)}, err.code
        with self.store.mutex(), self._lease_alloc_lock():
            doc = self.store.load()
            reap_allocations(doc)
            alloc = next((a for a in doc["allocations"] if a.get("worker") == worker), None)
            if allocation_id and alloc and alloc.get("id") != allocation_id:
                self.store.save(doc)
                return {"schemaVersion": SCHEMA, "status": "denied",
                        "reason": "allocation-id-mismatch", "worker": worker}, 3
            if alloc and run_id and alloc.get("runId") and alloc.get("runId") != run_id:
                self.store.save(doc)
                return {"schemaVersion": SCHEMA, "status": "denied",
                        "reason": "allocation-run-id-mismatch", "worker": worker,
                        "currentRunId": alloc.get("runId")}, 3
            released = None
            if alloc is not None:
                released = dict(alloc)
                doc["allocations"].remove(alloc)
            self.store.save(doc)
            return {"schemaVersion": SCHEMA, "status": "released", "worker": worker,
                    "wasHeld": bool(alloc), "released": released}, 0

    def status(self, include_reserved: bool = True) -> dict[str, Any]:
        with self.store.mutex(), self._lease_alloc_lock():
            doc = self.store.load()
            reaped = reap_allocations(doc)
            if reaped:
                self.store.save(doc)
            try:
                lease_diag = self.inspect_lease_store()
                lease_summary: dict[str, Any] = {
                    "ok": True,
                    "heldPorts": len(lease_diag["held"]),
                    "countsByState": {k: len(v) for k, v in lease_diag["byState"].items()},
                }
            except AllocationError as exc:
                lease_summary = {"ok": False, "reason": str(exc)}
        out = dict(doc)
        out["store"] = str(self.store.dir)
        out["counts"] = {"allocations": len(doc.get("allocations") or []),
                         "portsAllocated": sum(len(a.get("ports") or []) for a in doc.get("allocations") or [])}
        out["leaseStore"] = lease_summary
        if include_reserved:
            out["reservedPorts"] = _json_safe_port_map(self.reserved_ports())
        return out

    def audit(self) -> dict[str, Any]:
        doc = self.status(include_reserved=False)
        reserved = self.reserved_ports()
        issues: list[dict[str, Any]] = []
        if not (doc.get("leaseStore") or {}).get("ok", True):
            issues.append({"reason": doc["leaseStore"].get("reason") or "lease-store-unreadable"})
        seen_ports: dict[int, str] = {}
        seen_hosts: dict[str, str] = {}
        seen_worktrees: dict[str, str] = {}
        for alloc in doc.get("allocations") or []:
            worker = str(alloc.get("worker") or "")
            for raw in alloc.get("ports") or []:
                port = int(raw)
                if port in reserved:
                    issues.append({"reason": "reserved-port-allocated", "port": port, "worker": worker})
                if port in seen_ports:
                    issues.append({"reason": "duplicate-port", "port": port,
                                   "workers": [seen_ports[port], worker]})
                seen_ports[port] = worker
            host = str(alloc.get("buildHostId") or "")
            if host in seen_hosts:
                issues.append({"reason": "duplicate-build-host-id", "buildHostId": host,
                               "workers": [seen_hosts[host], worker]})
            seen_hosts[host] = worker
            wt = str(alloc.get("worktreeKey") or path_key(alloc.get("worktree") or ""))
            if wt in seen_worktrees:
                issues.append({"reason": "duplicate-worktree", "worktree": alloc.get("worktree"),
                               "workers": [seen_worktrees[wt], worker]})
            seen_worktrees[wt] = worker
        return {"schemaVersion": SCHEMA, "ok": not issues, "issues": issues,
                "counts": doc.get("counts") or {}}


def _stdio_replace_errors() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _allocator_from_args(args) -> MultiAgentSandboxAllocator:
    return MultiAgentSandboxAllocator(
        store=args.store,
        worktree_root=getattr(args, "worktree_root", DEFAULT_WORKTREE_ROOT),
        central_store=getattr(args, "central_store", DEFAULT_CENTRAL_STORE),
        registry_path=getattr(args, "registry", DEFAULT_REGISTRY),
        ephemeral_start=getattr(args, "ephemeral_start", EPHEMERAL_START),
        ephemeral_end=getattr(args, "ephemeral_end", EPHEMERAL_END),
        probe_system=not getattr(args, "no_probe_system", False))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="multiagent_sandbox_allocator.py",
                                     description=__doc__.splitlines()[0])
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--store", default=str(DEFAULT_STORE), help="allocator state directory")
    shared.add_argument("--central-store", default=str(DEFAULT_CENTRAL_STORE),
                        help="central_exec_coordinator store directory; empty disables cross-check")
    shared.add_argument("--registry", default=str(DEFAULT_REGISTRY), help="port registry JSON")
    sub = parser.add_subparsers(dest="action", required=True)

    p = sub.add_parser("acquire", parents=[shared])
    p.add_argument("--worker", required=True)
    p.add_argument("--run-id", default=None)
    p.add_argument("--edit-path", action="append", default=[])
    p.add_argument("--port", action="append", type=int, default=[],
                   help="explicit ephemeral test port; repeatable")
    p.add_argument("--port-count", type=int, default=1)
    p.add_argument("--ttl-sec", type=int, default=DEFAULT_TTL_SEC)
    p.add_argument("--pid", type=int, default=None)
    p.add_argument("--worktree-root", default=str(DEFAULT_WORKTREE_ROOT))
    p.add_argument("--ephemeral-start", type=int, default=EPHEMERAL_START)
    p.add_argument("--ephemeral-end", type=int, default=EPHEMERAL_END)
    p.add_argument("--no-probe-system", action="store_true")
    p.add_argument("--no-create-worktree", action="store_true")

    p = sub.add_parser("release", parents=[shared])
    p.add_argument("--worker", required=True)
    p.add_argument("--run-id", default=None)
    p.add_argument("--allocation-id", default=None)

    p = sub.add_parser("status", parents=[shared])
    p.add_argument("--compact", action="store_true")
    p.add_argument("--no-reserved", action="store_true")

    sub.add_parser("audit", parents=[shared])
    sub.add_parser("reserved", parents=[shared])
    return parser


def main(argv: list[str] | None = None) -> int:
    _stdio_replace_errors()
    args = build_parser().parse_args(argv)
    try:
        allocator = _allocator_from_args(args)
        if args.action == "acquire":
            body, code = allocator.acquire(
                args.worker, run_id=args.run_id, edit_paths=args.edit_path,
                port_count=args.port_count, ports=args.port, ttl_sec=args.ttl_sec,
                pid=args.pid, create_worktree=not args.no_create_worktree)
        elif args.action == "release":
            body, code = allocator.release(args.worker, run_id=args.run_id,
                                           allocation_id=args.allocation_id)
        elif args.action == "status":
            body = allocator.status(include_reserved=not args.no_reserved)
            code = 0
        elif args.action == "audit":
            body = allocator.audit()
            code = 0 if body.get("ok") else 7
        elif args.action == "reserved":
            body = {"schemaVersion": SCHEMA,
                    "reservedPorts": _json_safe_port_map(allocator.reserved_ports())}
            code = 0
        else:
            body, code = {"schemaVersion": SCHEMA, "status": "error", "reason": "action-invalid"}, 6
        if args.action == "status" and getattr(args, "compact", False):
            print(json.dumps(body, ensure_ascii=True, separators=(",", ":")))
        else:
            print(json.dumps(body, ensure_ascii=True, indent=None if args.action == "acquire" else 1))
        return code
    except AllocationError as err:
        print(json.dumps({"schemaVersion": SCHEMA, "status": "error",
                          "reason": str(err)}, ensure_ascii=True))
        return err.code
    except (OSError, ValueError, KeyError, TypeError) as err:
        print(json.dumps({"schemaVersion": SCHEMA, "status": "error",
                          "reason": "allocator-io-or-args:%s" % err}, ensure_ascii=True))
        return 6


if __name__ == "__main__":
    raise SystemExit(main())
