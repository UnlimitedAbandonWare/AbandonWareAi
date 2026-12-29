"""Unified post-boot recovery orchestrator for demo-1.

The orchestrator owns ordering, condition gates, and receipts while integrating
the sibling boot-aware bounded restart guard when it is available.  Service
mutation is delegated to the existing canonical launchers
(``desktop_vibe_recovery.py``, ``check_and_autostart_services.ps1``,
``post_boot_oauth_keepalive.ps1``, and the Grok Telegram recovery script); this
module never edits those tools and never reads credential material.
"""

import argparse
import copy
import importlib.util
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import sys
import tempfile
from time import monotonic, sleep
from urllib.parse import urlsplit


SCHEMA = "awx.post-boot-recovery.v1"
STATE_SCHEMA = "awx.post-boot-recovery-state.v1"
DAG = ("boot_id", "env", "network_auth", "locks_ports", "services", "bridges", "health", "resume")
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATE_DIR = ROOT / "var" / "post-boot-recovery"
CORE_SWEEP = ROOT / "scripts" / "check_and_autostart_services.ps1"
DESKTOP_RECOVERY = ROOT / "scripts" / "desktop_vibe_recovery.py"
OAUTH_KEEPALIVE = ROOT / "scripts" / "chatgpt_oauth_keepalive.py"
TELEGRAM_LAUNCH_DIR = Path(r"C:\Users\nninn\grokbot-tools\grok-telegram\launch")
TELEGRAM_RECOVERY = TELEGRAM_LAUNCH_DIR / "Invoke-GrokTelegramRecovery.ps1"
TELEGRAM_HEARTBEAT = TELEGRAM_LAUNCH_DIR / "Test-GrokTelegramHeartbeat.ps1"
RETRY_WINDOW_SECONDS = 30 * 60
DEFAULT_MAX_ATTEMPTS = 3
BACKOFF_BASE_SECONDS = 15
DEFAULT_MAX_WAIT_SEC = 45
MAX_WAIT_SEC = 60
UNIX_EPOCH_TICKS = 621355968000000000
SUCCESS_STATUSES = {"ATTACHED", "RECOVERED"}
OBSERVATION_STATUSES = {"OBSERVED", "INACTIVE_ON_DEMAND"}
FATAL_HTTP_CODES = {401, 403, 429}
FATAL_REASON_PARTS = (
    "401", "403", "429", "unauthorized", "forbidden", "rate_limited",
    "reauth_required", "access_blocked", "credential_missing", "invalid_grant",
    "poll_conflict", "webhook_present", "configuration_refused",
    "worker_auth_required", "worker_policy_denied", "worker_cleanup_unverified",
    "recovery_hold", "http_401", "http_403", "http_429",
)
TELEGRAM_FATAL_HOLD_REASONS = frozenset({
    "http_401", "http_402", "http_403", "http_429", "poll_conflict",
    "webhook_present", "configuration_refused", "worker_auth_required",
    "worker_policy_denied", "worker_cleanup_unverified", "recovery_hold",
})
ON_DEMAND_TIERS = frozenset({"tier3_on_demand", "tier4_on_task"})
CHECKPOINT_CACHE_SECONDS = 45.0
_CHECKPOINT_CACHE = {}


class LockUnavailable(RuntimeError):
    """Raised when another post-boot recovery instance owns the file lock."""


@dataclass(frozen=True)
class ServiceSpec:
    """One recoverable unit.  stage must be either services or bridges."""

    name: str
    stage: str
    kind: str
    recovery: str
    ports: tuple = ()
    requires_network: bool = False
    requires_auth: bool = False
    critical: bool = False
    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    command: tuple = ()
    working_dir: str = ""
    tier: str = ""
    start_policy: str = ""
    observe_only: bool = False
    http_path: str = ""
    http_port: int | None = None


_BUILTIN_DROPIN_ALIASES = frozenset({
    "caddy-gateway",
    "caddy-https-443",
    "spring-main",
    "rag-backend-18180",
    "ollama-embed-11435",
    "ollama-main-11434",
    "ollama-llm-11434",
    "ollama-gpu-11438",
    "oauth-keepalive",
    "chatgpt-oauth-keepalive",
    "grok-telegram-bridge",
    "memsync",
    "livestate",
    "devin-dispatcher",
    "devin-dispatch-watch",
    "devin-sub-tick",
    "devin-sub-ticker",
})


def _extract_dropin_services(path):
    doc = read_json_object(path)
    if not isinstance(doc, dict):
        return []
    if doc.get("schema") == "post-boot-hubs-owner/v1" and isinstance(doc.get("hubs"), list):
        # The scheduled hub controller owns startup, dependency checks and retries.
        return [dict(hub, enabled=True, ownerManaged=True) for hub in doc["hubs"] if isinstance(hub, dict)]
    if doc.get("tier") == "mixed" and isinstance(doc.get("endpoints"), list):
        # The shared command targets the embedding port; it cannot launch the other endpoints.
        return [dict(endpoint, ports=[endpoint.get("port")], launcher=doc.get("launcher"), ownerManaged=True)
                for endpoint in doc["endpoints"] if isinstance(endpoint, dict) and doc.get("enabled") is True]
    if isinstance(doc.get("services"), list):
        if doc.get("schema") != "post-boot-startup-dropin/v1":
            return []
        return [item for item in doc["services"] if isinstance(item, dict)]
    if isinstance(doc.get("id"), str) or isinstance(doc.get("name"), str):
        return [doc]
    if path.stem == "rule-breaker" and doc.get("launcher"):
        return [{"name": path.stem, "enabled": True, **doc}]
    return []


def _expand_project_vars(value, root):
    text = str(value)
    text = text.replace("${projectRoot}", str(root))
    return os.path.expandvars(text)


def _normalize_ports_tuple(raw_ports):
    ports = []
    if not isinstance(raw_ports, list):
        return ()
    for item in raw_ports:
        port_val = item.get("port") if isinstance(item, dict) else item
        if isinstance(port_val, int) and not isinstance(port_val, bool) and 1 <= port_val <= 65535:
            ports.append(port_val)
    return tuple(ports)


def _dropin_argv(value):
    if isinstance(value, str):
        try:
            # Keep Windows path separators and quoted arguments from owner manifests.
            value = [part.strip('"\'') for part in shlex.split(value, posix=False)]
        except ValueError:
            return ()
    if isinstance(value, list) and value and all(isinstance(part, str) and part.strip() for part in value):
        return tuple(value)
    return ()


def _dropin_launcher(raw):
    launcher = raw.get("launcher")
    if not isinstance(launcher, dict):
        return _dropin_argv(raw.get("command")) or _dropin_argv(launcher), raw.get("workingDirectory")
    work_dir = raw.get("workingDirectory") or launcher.get("workingDirectory")
    command = _dropin_argv(raw.get("command")) or _dropin_argv(launcher.get("command"))
    if command:
        return command, work_dir
    args = _dropin_argv(launcher.get("arguments", launcher.get("args")))
    executable = launcher.get("execute") or launcher.get("executable")
    script = launcher.get("script")
    if isinstance(executable, str) and executable:
        return (executable, *args), work_dir
    if isinstance(script, str) and script:
        if any(arg.lower() == "-file" for arg in args):
            return (windows_shell(), *args), work_dir
        return (script, *args), work_dir
    return (), work_dir


def _dropin_http(raw):
    health = raw.get("health")
    url = health.get("url") if isinstance(health, dict) else None
    if url is None:
        url = raw.get("healthUrl")
    if not isinstance(url, str):
        return (), ""
    try:
        endpoint = urlsplit(url)
        if endpoint.scheme == "http" and endpoint.hostname == "127.0.0.1" and endpoint.port:
            return (endpoint.port,), endpoint.path or "/"
    except ValueError:
        pass
    return (), ""


def _dropin_spec(raw, root, name, active_ports, builtin_names, targeted, post_boot, include_on_demand):
    tier = raw.get("tier") or ""
    start_policy = raw.get("startPolicy") or ""
    on_demand = tier in ON_DEMAND_TIERS or str(start_policy).lower() in {"on-demand", "on-task"}
    if not post_boot and on_demand and not (include_on_demand or targeted):
        return None
    if tier not in {"tier1_critical", "tier2_high"} and not targeted and not (
        post_boot and (on_demand or raw.get("ownerManaged"))
    ):
        return None
    http_ports, http_path = _dropin_http(raw)
    ports = _normalize_ports_tuple(raw.get("ports")) or http_ports
    http_port = http_ports[0] if http_ports and http_ports[0] in ports else None
    raw_command, work_dir = _dropin_launcher(raw)
    conditions = raw.get("conditions") if isinstance(raw.get("conditions"), dict) else {}
    if not raw_command or conditions.get("windowless") is False:
        return None
    command = tuple(_expand_project_vars(part, root) for part in raw_command)
    if "antigravity" in name.lower() or any("antigravity" in arg.lower() for arg in command):
        return None
    reserved = name in builtin_names or bool(active_ports.intersection(ports))
    if reserved and not (post_boot and (name in builtin_names or on_demand or raw.get("ownerManaged"))):
        return None
    observe_only = reserved or raw.get("ownerManaged") or not ports or (on_demand and not targeted)
    if observe_only and not post_boot and not include_on_demand:
        return None
    retry = raw.get("retry") if isinstance(raw.get("retry"), dict) else {}
    try:
        max_attempts = max(1, min(10, int(retry.get("maxAttempts", DEFAULT_MAX_ATTEMPTS))))
    except (TypeError, ValueError):
        max_attempts = DEFAULT_MAX_ATTEMPTS
    return ServiceSpec(
        name=name, stage="bridges" if raw.get("phase") == "bridges" else "services",
        kind="http" if http_port else "tcp" if ports else "observed", recovery="dropin-command",
        ports=ports, critical=(tier == "tier1_critical" and not observe_only), max_attempts=max_attempts,
        requires_network=bool(conditions.get("requiresNetwork")), requires_auth=bool(conditions.get("requiresAuth")),
        command=command, working_dir=_expand_project_vars(work_dir or root, root), tier=tier,
        start_policy=start_policy, observe_only=bool(observe_only),
        http_path=http_path if http_port else "", http_port=http_port,
    )


def normalize_service_names(service_names):
    if not service_names:
        return frozenset()
    if isinstance(service_names, str):
        raw_items = [service_names]
    else:
        raw_items = list(service_names)
    names = set()
    for item in raw_items:
        for part in str(item or "").split(","):
            part = part.strip()
            if part:
                names.add(part)
    return frozenset(names)


def load_manifest_dropins(root, existing_specs=(), selected_services=None, include_on_demand=False):
    """Load enabled service drop-ins from post-boot.d then startup.d."""
    root = Path(root)
    dropin_dirs = (root / "configs" / "post-boot.d", root / "configs" / "startup.d")
    selected = normalize_service_names(selected_services)

    builtin_names = {spec.name for spec in existing_specs} | _BUILTIN_DROPIN_ALIASES
    covered_names = set()
    covered_ports = {port for spec in existing_specs for port in spec.ports}
    extra = []
    for dropin_dir in dropin_dirs:
        if not dropin_dir.is_dir():
            continue
        for path in sorted(dropin_dir.glob("*.json"), key=lambda item: item.name.lower()):
            for raw in _extract_dropin_services(path):
                service_id = raw.get("id") if isinstance(raw.get("id"), str) else raw.get("name")
                if not isinstance(service_id, str) or not service_id or service_id in covered_names:
                    continue
                post_boot = dropin_dir.name == "post-boot.d"
                if selected and service_id not in selected:
                    continue
                if raw.get("enabled") is not True:
                    continue
                spec = _dropin_spec(raw, root, service_id, covered_ports, builtin_names,
                                    service_id in selected, post_boot, include_on_demand)
                if spec is None:
                    continue
                covered_names.add(service_id)
                if not spec.observe_only:
                    covered_ports.update(spec.ports)
                extra.append(spec)
    return tuple(extra)


def default_specs():
    return (
        ServiceSpec("caddy-https-443", "services", "tcp", "desktop-proxy", (443,), critical=True),
        ServiceSpec("rag-backend-18180", "services", "http", "desktop-main", (18180,), critical=True, http_path="/chat"),
        ServiceSpec("ollama-embed-11435", "services", "tcp", "ollama-11435", (11435,), critical=True),
        ServiceSpec("spring-dev", "services", "http", "desktop-dev", (18190,), max_attempts=2, http_path="/chat"),
        ServiceSpec("memsync", "services", "core-memsync", "core-sweep"),
        ServiceSpec("livestate", "services", "core-livestate", "livestate-refresh"),
        ServiceSpec("devin-dispatcher", "services", "core-devin", "core-sweep"),
        ServiceSpec("chatgpt-oauth-keepalive", "services", "oauth", "oauth-run", requires_network=True),
        ServiceSpec("devin-sub-ticker", "bridges", "devin-sub-ticker", "devin-sub-ticker", requires_network=True, requires_auth=True),
        ServiceSpec("grok-telegram-bridge", "bridges", "telegram", "telegram-recovery", requires_network=True),
    )


def utc_now():
    return datetime.now(timezone.utc)


def iso_time(value):
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def hidden_creationflags():
    if os.name == "nt":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return 0


def windows_shell():
    system_root = os.environ.get("SystemRoot")
    if system_root:
        return str(Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")
    return "powershell.exe"


def run_child(argv, timeout, cwd):
    """Run one time-bounded hidden child process and capture its output."""
    return subprocess.run(
        [str(part) for part in argv],
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=hidden_creationflags(),
    )


def atomic_write_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=str(path.parent), prefix=".%s." % path.name, delete=False
    ) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(payload, stream, ensure_ascii=True, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def read_json_object(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


@contextmanager
def single_instance_lock(state_dir):
    """Serialize all recovery mutation through one stable byte-range file lock."""
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    lock_path = state_dir / "recover.lock"
    with lock_path.open("a+b") as stream:
        locked = False
        if os.name == "nt":
            import msvcrt

            stream.seek(0)
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                locked = True
            except OSError as exc:
                raise LockUnavailable("post-boot-recovery-already-running") from exc
        else:
            import fcntl

            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
            except OSError as exc:
                raise LockUnavailable("post-boot-recovery-already-running") from exc
        try:
            yield lock_path
        finally:
            if locked:
                try:
                    stream.seek(0)
                    if os.name == "nt":
                        import msvcrt

                        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass


def boot_id_from_windows(runner=run_child, cwd=ROOT):
    argv = [
        windows_shell(), "-NoProfile", "-NonInteractive", "-Command",
        "(Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime().Ticks",
    ]
    result = runner(argv, 10, cwd)
    marker = (result.stdout or "").strip()
    if result.returncode or not marker.isascii() or not marker.isdecimal():
        raise ValueError("boot-marker-unavailable")
    return int(marker)


def dry_run_boot_id():
    # The runtime-state audit uses this OS uptime fallback when CIM is restricted.
    from post_boot_runtime_state import system_boot_time

    boot = system_boot_time()
    if boot is None:
        raise ValueError("boot-marker-unavailable")
    return UNIX_EPOCH_TICKS + round(boot * 10_000_000)


def _prune_attempts(entry, now, window_seconds=RETRY_WINDOW_SECONDS):
    attempts = []
    for raw in entry.get("attempts", []):
        when = parse_time(raw)
        if when is not None and (now - when).total_seconds() < window_seconds:
            attempts.append(iso_time(when))
    entry["attempts"] = attempts
    return attempts


class RecoveryStore:
    """Persistent boot-aware retry and hold store.

    Non-fatal holds and attempt windows reset at a new OS boot.  Fatal
    auth/quota holds are deliberately preserved across reboots because retrying
    them is forbidden; a healthy probe still clears them when the user fixes
    the underlying condition externally.
    """

    def __init__(self, state_dir, boot_id, now=None, read_only=False):
        self.path = Path(state_dir) / "boot-state.json"
        self.boot_id = boot_id
        self.now = now or utc_now
        self.read_only = read_only
        self.data = read_json_object(self.path) or {}
        self._migrate()

    def _migrate(self):
        services = self.data.get("services") if isinstance(self.data.get("services"), dict) else {}
        last_network = self.data.get("lastNetworkStatus")
        last_network_at = self.data.get("lastNetworkStatusAtUtc")
        if self.data.get("bootId") == self.boot_id:
            migrated = dict(services)
        else:
            migrated = {}
            for name, old in services.items():
                if not isinstance(old, dict):
                    continue
                hold = old.get("hold")
                manual = old.get("manualStop") if isinstance(old.get("manualStop"), dict) else None
                manual_hold = isinstance(hold, dict) and hold.get("state") == "HOLD_MANUAL_STOP"
                if manual is not None or manual_hold:
                    hold_copy = dict(hold) if isinstance(hold, dict) else {}
                    hold_copy.setdefault("reason", "manual-stop")
                    hold_copy.setdefault("fatal", False)
                    hold_copy.setdefault("state", "HOLD_MANUAL_STOP")
                    hold_copy.setdefault("atUtc", iso_time(self.now()))
                    hold_copy["bootId"] = self.boot_id
                    migrated[name] = {
                        "attempts": [],
                        "hold": hold_copy,
                        "manualStop": dict(manual or {"reason": hold_copy.get("reason", "manual-stop")}),
                        "lastStatus": "MANUAL_STOPPED",
                        "updatedAtUtc": iso_time(self.now()),
                    }
                    continue
                if isinstance(hold, dict) and hold.get("fatal") is True:
                    migrated[name] = {
                        "attempts": [],
                        "hold": dict(hold),
                        "lastStatus": old.get("lastStatus", "HELD"),
                        "updatedAtUtc": iso_time(self.now()),
                    }
        self.data = {
            "schemaVersion": STATE_SCHEMA,
            "bootId": self.boot_id,
            "updatedAtUtc": iso_time(self.now()),
            "lastNetworkStatus": last_network if isinstance(last_network, str) else None,
            "lastNetworkStatusAtUtc": last_network_at if isinstance(last_network_at, str) else None,
            "services": migrated,
        }

    def entry(self, name):
        services = self.data.setdefault("services", {})
        entry = services.get(name)
        if not isinstance(entry, dict):
            entry = {"attempts": [], "hold": None, "lastStatus": "NEW", "updatedAtUtc": iso_time(self.now())}
            services[name] = entry
        if not isinstance(entry.get("attempts"), list):
            entry["attempts"] = []
        return entry

    def save(self):
        if self.read_only:
            return
        self.data["updatedAtUtc"] = iso_time(self.now())
        atomic_write_json(self.path, self.data)

    def attempts(self, name):
        return _prune_attempts(self.entry(name), self.now())

    def can_attempt(self, name, max_attempts=DEFAULT_MAX_ATTEMPTS):
        return len(self.attempts(name)) < max_attempts

    def is_held(self, name):
        hold = self.entry(name).get("hold")
        return hold if isinstance(hold, dict) else None

    def record_attempt(self, name):
        entry = self.entry(name)
        attempts = _prune_attempts(entry, self.now())
        attempts.append(iso_time(self.now()))
        entry["attempts"] = attempts
        entry["updatedAtUtc"] = iso_time(self.now())
        self.save()

    def record_success(self, name):
        entry = self.entry(name)
        entry["hold"] = None
        entry["lastStatus"] = "HEALTHY"
        entry["updatedAtUtc"] = iso_time(self.now())

    def record_failure(self, name, status, reason):
        entry = self.entry(name)
        entry["lastStatus"] = status
        entry["lastReason"] = reason
        entry["updatedAtUtc"] = iso_time(self.now())

    def network_status(self):
        value = self.data.get("lastNetworkStatus")
        return value if isinstance(value, str) else None

    def record_network_status(self, status):
        self.data["lastNetworkStatus"] = status if isinstance(status, str) else "unknown"
        self.data["lastNetworkStatusAtUtc"] = iso_time(self.now())

    def manual_stop_info(self, name):
        entry = self.entry(name)
        manual = entry.get("manualStop")
        if isinstance(manual, dict):
            return manual
        hold = entry.get("hold")
        if isinstance(hold, dict) and hold.get("state") == "HOLD_MANUAL_STOP":
            return hold
        return None

    def mark_manual_stop(self, name, reason="manual-stop"):
        entry = self.entry(name)
        at = iso_time(self.now())
        manual = {
            "reason": reason or "manual-stop",
            "state": "HOLD_MANUAL_STOP",
            "manual": True,
            "fatal": False,
            "atUtc": at,
            "bootId": self.boot_id,
        }
        entry["manualStop"] = dict(manual)
        entry["hold"] = dict(manual)
        entry["lastStatus"] = "MANUAL_STOPPED"
        entry["updatedAtUtc"] = at
        self.save()
        return dict(manual)

    def clear_manual_stop(self, name):
        entry = self.entry(name)
        had_manual = self.manual_stop_info(name) is not None
        entry["manualStop"] = None
        if isinstance(entry.get("hold"), dict) and entry["hold"].get("state") == "HOLD_MANUAL_STOP":
            entry["hold"] = None
        if entry.get("lastStatus") == "MANUAL_STOPPED":
            entry["lastStatus"] = "NEW"
        entry["updatedAtUtc"] = iso_time(self.now())
        self.save()
        return had_manual

    def hold(self, name, reason, fatal=False):
        entry = self.entry(name)
        entry["hold"] = {
            "reason": reason,
            "fatal": bool(fatal),
            "atUtc": iso_time(self.now()),
            "bootId": self.boot_id,
        }
        entry["lastStatus"] = "HELD"
        entry["updatedAtUtc"] = iso_time(self.now())
        self.save()


def load_restart_guard_module(root):
    """Import the sibling restart guard without requiring scripts to be a package."""
    path = Path(root) / "scripts" / "post_boot_restart_guard.py"
    if not path.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location("post_boot_restart_guard_runtime", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception:
        return None


def fatal_http_status(reason):
    lowered = str(reason or "").lower()
    if "403" in lowered or "forbidden" in lowered or "access_blocked" in lowered:
        return 403
    if "429" in lowered or "rate_limited" in lowered or "rate-limit" in lowered:
        return 429
    return 401


class RestartGuardAdapter:
    """Thin adapter over post_boot_restart_guard.RestartGuard."""

    def __init__(self, module, state_path, boot_id, backoff_base_seconds=BACKOFF_BASE_SECONDS, clock=None):
        self.module = module
        self.state_path = Path(state_path)
        self.boot_id = str(boot_id)
        self.backoff_base_seconds = backoff_base_seconds
        self.clock = clock or utc_now
        kwargs = {
            "state_path": self.state_path,
            "max_retries": DEFAULT_MAX_ATTEMPTS,
            "window_seconds": RETRY_WINDOW_SECONDS,
            "boot_id": self.boot_id,
        }
        def make_guard(backoff_seconds):
            try:
                return module.RestartGuard(
                    backoff_base_seconds=backoff_seconds,
                    **kwargs,
                )
            except TypeError:
                return module.RestartGuard(**kwargs)

        self.guard = make_guard(0)
        self.backoff_guard = make_guard(backoff_base_seconds)
        self.native_backoff = float(getattr(self.backoff_guard, "backoff_base_seconds", 0) or 0) == float(backoff_base_seconds)

    def _now_epoch(self, now=None):
        value = self.clock() if now is None else now
        if isinstance(value, datetime):
            return value.timestamp()
        try:
            return float(value)
        except (TypeError, ValueError):
            return utc_now().timestamp()

    def _read_only_row(self, name):
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        row = state.get("services", {}).get(name) if isinstance(state, dict) else None
        return row if isinstance(row, dict) else None

    def hold_info(self, name, read_only=False):
        row = self._read_only_row(name) if read_only else self.status(name)
        if not isinstance(row, dict):
            return None
        hold = row.get("hold")
        if not isinstance(hold, dict):
            return None
        if hold.get("fatal") is True or row.get("bootId") == self.boot_id:
            return hold
        return None

    def status(self, name):
        return self.guard.status(name, now=self._now_epoch(), boot_id=self.boot_id)

    def attempt_count(self, name, read_only=False):
        row = self._read_only_row(name) if read_only else self.status(name)
        if not isinstance(row, dict):
            return 0
        budget = row.get("budget")
        if isinstance(budget, dict) and type(budget.get("restartCount")) is int:
            return budget["restartCount"]
        events = row.get("restartEvents")
        return len(events) if isinstance(events, list) else 0

    @staticmethod
    def _manual_hold_from_row(row):
        if not isinstance(row, dict):
            return None
        hold = row.get("manualStop") if isinstance(row.get("manualStop"), dict) else row.get("hold")
        manual_hold = isinstance(hold, dict) and (
            hold.get("state") == "HOLD_MANUAL_STOP" or hold.get("manual") is True or hold.get("cause") == "manual_stop"
        )
        if not manual_hold and row.get("status") not in {"HOLD_MANUAL_STOP", "MANUAL_STOPPED"}:
            return None
        if isinstance(hold, dict):
            result = dict(hold)
        else:
            result = {"reason": "manual-stop", "fatal": False}
        result.setdefault("state", "HOLD_MANUAL_STOP")
        result["manual"] = True
        return result

    def manual_stop_info(self, name, read_only=False):
        row = self._read_only_row(name) if read_only else self.status(name)
        return self._manual_hold_from_row(row)

    @staticmethod
    def _event_epoch(value):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        parsed = parse_time(value)
        return parsed.timestamp() if parsed is not None else None

    def _last_activity_epoch(self, row):
        candidates = []
        if isinstance(row, dict):
            for key in ("lastFailureAt", "lastRestartAuthorizedAt"):
                epoch = self._event_epoch(row.get(key))
                if epoch is not None:
                    candidates.append(epoch)
            for key in ("failureEvents", "restartEvents"):
                events = row.get(key)
                if not isinstance(events, list):
                    continue
                for event in events:
                    if not isinstance(event, dict):
                        continue
                    epoch = self._event_epoch(event.get("at") or event.get("timeUtc"))
                    if epoch is not None:
                        candidates.append(epoch)
        return max(candidates) if candidates else None

    def backoff_wait(self, name, now=None):
        row = self.status(name)
        used = self.attempt_count(name)
        if used <= 0:
            return None
        last = self._last_activity_epoch(row)
        if last is None:
            return None
        current = self._now_epoch(now)
        delay = float(self.backoff_base_seconds) * (2 ** max(0, used - 1))
        remaining = delay - (current - last)
        if remaining <= 0:
            return None
        return {
            "allowed": False,
            "status": "BACKOFF_WAIT",
            "reason": "backoff-wait",
            "backoffBaseSeconds": self.backoff_base_seconds,
            "backoffDelaySeconds": delay,
            "retryAfterSeconds": max(1, int(remaining + 0.999999)),
            "retry": {"used": used, "remaining": max(0, DEFAULT_MAX_ATTEMPTS - used)},
        }

    def mark_manual_stop(self, name, reason="manual-stop"):
        if hasattr(self.guard, "mark_manual_stop"):
            return self.guard.mark_manual_stop(name, reason=reason, now=self._now_epoch(), boot_id=self.boot_id)
        return None

    def clear_manual_stop(self, name):
        if hasattr(self.guard, "clear_manual_stop"):
            return self.guard.clear_manual_stop(name, now=self._now_epoch(), boot_id=self.boot_id)
        return None

    def authorize(self, name, reason, use_backoff=False):
        guard = self.backoff_guard if use_backoff and self.native_backoff else self.guard
        return guard.authorize_restart(
            name,
            reason=reason,
            now=self._now_epoch(),
            boot_id=self.boot_id,
        )

    def record_success(self, name):
        return self.guard.record_healthy(name, now=self._now_epoch(), boot_id=self.boot_id)

    def record_failure(self, name, outcome, reason):
        return self.guard.record_failure(
            name,
            exit_code=outcome.get("exitCode"),
            stderr=outcome.get("stderr", ""),
            stdout=outcome.get("stdout", ""),
            reason=reason,
            now=self._now_epoch(),
            boot_id=self.boot_id,
        )

    def latch_fatal(self, name, reason):
        return self.guard.record_failure(
            name,
            exit_code=None,
            stderr="",
            stdout="",
            reason=reason,
            http_status=fatal_http_status(reason),
            now=self._now_epoch(),
            boot_id=self.boot_id,
        )


class RetryController:
    """Uniform retry/hold facade with restart-guard integration and local fallback."""

    def __init__(self, store, guard=None, read_only=False):
        self.store = store
        self.guard = guard
        self.read_only = read_only
        self.backoff_base_seconds = getattr(guard, "backoff_base_seconds", BACKOFF_BASE_SECONDS)
        self.integration = "post_boot_restart_guard.py" if guard is not None else "internal-boot-state-fallback"

    def manual_stop_info(self, name):
        if self.guard is not None:
            try:
                manual = self.guard.manual_stop_info(name, read_only=self.read_only)
                if isinstance(manual, dict):
                    return manual
            except Exception:
                pass
        return self.store.manual_stop_info(name)

    def mark_manual_stop(self, name, reason="manual-stop"):
        if self.read_only:
            return None
        if self.guard is not None:
            try:
                self.guard.mark_manual_stop(name, reason=reason)
            except Exception:
                pass
        return self.store.mark_manual_stop(name, reason=reason)

    def clear_manual_stop(self, name):
        if self.read_only:
            return False
        guard_cleared = False
        if self.guard is not None:
            try:
                cleared = self.guard.clear_manual_stop(name)
                guard_cleared = isinstance(cleared, dict) and cleared.get("cleared") is True
            except Exception:
                pass
        return self.store.clear_manual_stop(name) or guard_cleared

    def hold_info(self, name):
        manual = self.manual_stop_info(name)
        if isinstance(manual, dict):
            return manual
        if self.guard is not None:
            try:
                hold = self.guard.hold_info(name, read_only=self.read_only)
                if isinstance(hold, dict):
                    return hold
            except Exception:
                pass
        return self.store.is_held(name)

    def attempt_count(self, name):
        if self.guard is not None:
            try:
                return self.guard.attempt_count(name, read_only=self.read_only)
            except Exception:
                return 0
        return len(self.store.attempts(name))

    @staticmethod
    def _denied(reason, hold=None, used=0, status="HELD"):
        return {
            "allowed": False,
            "status": status,
            "reason": reason,
            "hold": hold,
            "retry": {"used": used, "remaining": 0},
        }

    def backoff_wait(self, spec):
        if self.guard is not None:
            try:
                return self.guard.backoff_wait(spec.name)
            except Exception:
                pass
        entry = self.store.entry(spec.name)
        attempts = entry.get("attempts") if isinstance(entry.get("attempts"), list) else []
        if not attempts:
            return None
        candidates = []
        for value in attempts[-1:]:
            parsed = parse_time(value)
            if parsed is not None:
                candidates.append(parsed.timestamp())
        parsed_updated = parse_time(entry.get("updatedAtUtc"))
        if parsed_updated is not None:
            candidates.append(parsed_updated.timestamp())
        if not candidates:
            return None
        used = len(attempts)
        delay = float(self.backoff_base_seconds) * (2 ** max(0, used - 1))
        remaining = delay - (self.store.now().timestamp() - max(candidates))
        if remaining <= 0:
            return None
        return {
            "allowed": False,
            "status": "BACKOFF_WAIT",
            "reason": "backoff-wait",
            "backoffBaseSeconds": self.backoff_base_seconds,
            "backoffDelaySeconds": delay,
            "retryAfterSeconds": max(1, int(remaining + 0.999999)),
            "retry": {"used": used, "remaining": max(0, spec.max_attempts - used)},
        }

    def authorize(self, spec, watchdog_tick=False):
        if self.read_only:
            return self._denied("read-only-dry-run")
        used = self.attempt_count(spec.name)
        manual = self.manual_stop_info(spec.name)
        if isinstance(manual, dict):
            return self._denied(
                manual.get("reason", "manual-stop"),
                hold=manual,
                used=used,
                status="HOLD_MANUAL_STOP",
            )
        if watchdog_tick and not getattr(self.guard, "native_backoff", False):
            waiting = self.backoff_wait(spec)
            if isinstance(waiting, dict):
                waiting.setdefault("retry", {})
                waiting["retry"]["remaining"] = max(0, spec.max_attempts - int(waiting["retry"].get("used", used) or 0))
                return waiting
        if used >= spec.max_attempts:
            if self.guard is not None and used >= DEFAULT_MAX_ATTEMPTS:
                try:
                    return self.guard.authorize(spec.name, "post-boot-recovery-budget-check")
                except Exception as exc:
                    return self._denied("restart-guard-%s" % exc.__class__.__name__, used=used)
            if self.guard is None:
                self.store.hold(spec.name, "retry-exhausted", fatal=False)
            return self._denied("retry-exhausted", used=used)
        if self.guard is not None:
            try:
                decision = self.guard.authorize(spec.name, "post-boot-recovery", use_backoff=watchdog_tick)
            except Exception as exc:
                return self._denied("restart-guard-%s" % exc.__class__.__name__, used=used)
            return decision
        hold = self.store.is_held(spec.name)
        if hold:
            return self._denied(hold.get("reason", "held"), hold=hold, used=used)
        if not self.store.can_attempt(spec.name, spec.max_attempts):
            self.store.hold(spec.name, "retry-exhausted", fatal=False)
            return self._denied("retry-exhausted", used=used)
        self.store.record_attempt(spec.name)
        return {
            "allowed": True,
            "status": "ALLOW_RESTART",
            "reason": "restart_budget_available",
            "retry": {"used": used + 1, "remaining": max(0, spec.max_attempts - used - 1)},
        }

    def record_success(self, name):
        if self.read_only:
            return None
        if self.guard is not None:
            try:
                return self.guard.record_success(name)
            except Exception:
                pass
        self.store.record_success(name)
        return None

    def record_failure(self, name, status, reason, outcome=None):
        if self.read_only:
            return None
        if self.guard is not None and outcome is not None:
            try:
                return self.guard.record_failure(name, outcome, reason)
            except Exception:
                pass
        self.store.record_failure(name, status, reason)
        lowered = str(reason or "").lower()
        if any(part in lowered for part in FATAL_REASON_PARTS):
            self.store.hold(name, reason, fatal=True)
        return None

    def latch_fatal(self, name, reason):
        if self.read_only:
            return None
        if self.guard is not None:
            try:
                return self.guard.latch_fatal(name, reason)
            except Exception:
                pass
        self.store.hold(name, reason, fatal=True)
        return None

    def latch_retry_exhausted(self, name):
        if self.read_only:
            return None
        if self.guard is None:
            self.store.hold(name, "retry-exhausted", fatal=False)
        return None

    def save(self):
        if not self.read_only:
            self.store.save()


def create_retry_controller(root, state_dir, boot_id, store, read_only=False):
    guard = None
    module = load_restart_guard_module(root)
    if module is not None:
        try:
            guard = RestartGuardAdapter(
                module,
                Path(state_dir) / "restart-guard-state.json",
                boot_id,
                backoff_base_seconds=BACKOFF_BASE_SECONDS,
                clock=store.now,
            )
        except Exception:
            guard = None
    return RetryController(store, guard=guard, read_only=read_only)


def tcp_open(port, host="127.0.0.1", timeout=0.75):
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def loopback_http_status(port, path, timeout=0.75):
    connection = HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        connection.request("GET", path)
        return connection.getresponse().status
    except (OSError, HTTPException):
        return None
    finally:
        connection.close()


def probe_network():
    override = os.environ.get("POST_BOOT_RECOVER_NETWORK", "").strip().lower()
    if override in {"up", "down", "unknown"}:
        return {"status": override, "reason": "environment-override"}
    try:
        with socket.create_connection(("1.1.1.1", 443), timeout=1.5):
            return {"status": "up", "reason": "tcp-443-probe"}
    except OSError as exc:
        return {"status": "down", "reason": exc.__class__.__name__}


def json_from_stdout(text):
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line[0] not in "[{":
            continue
        try:
            return json.loads(line)
        except ValueError:
            continue
    try:
        return json.loads((text or "").strip())
    except ValueError:
        return None


def probe_auth(root=ROOT, runner=run_child):
    script = Path(root) / "scripts" / "chatgpt_oauth_keepalive.py"
    if not script.is_file():
        return {"status": "unknown", "reason": "oauth-probe-missing"}
    try:
        result = runner([sys.executable, "-B", str(script), "--status"], 20, root)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "unknown", "reason": exc.__class__.__name__}
    payload = json_from_stdout(result.stdout)
    if not isinstance(payload, dict):
        return {"status": "unknown", "reason": "oauth-probe-unreadable", "exitCode": result.returncode}
    status = payload.get("status")
    reason = payload.get("reason", "none")
    if not isinstance(status, str):
        return {"status": "unknown", "reason": "oauth-probe-invalid", "exitCode": result.returncode}
    return {"status": status, "reason": reason, "exitCode": result.returncode}


def tools_root():
    return Path(os.environ.get("AWX_TOOLS_ROOT", r"C:\Users\nninn\grokbot-tools"))


def _powershell_json(runner, command, timeout, cwd):
    result = runner([windows_shell(), "-NoProfile", "-NonInteractive", "-Command", command], timeout, cwd)
    return result, json_from_stdout(result.stdout)


def probe_livestate(boot_time, clock):
    live = tools_root() / "live-state" / "LIVE_STATE.md"
    try:
        modified = live.stat().st_mtime
    except OSError:
        return {"status": "down", "detail": "live-state-missing"}
    if boot_time is None:
        return {"status": "unknown", "detail": "boot-time-unavailable"}
    age = clock().timestamp() - modified
    if modified < boot_time:
        return {"status": "down", "detail": "live-state-pre-boot"}
    return {"status": "healthy" if 0 <= age <= 1800 else "down", "detail": "ageSeconds=%d" % age}


def probe_memsync(root, runner):
    script = Path(root) / "scripts" / "memsync.py"
    if not script.is_file():
        return {"status": "down", "detail": "memsync-script-missing"}
    command = (
        "$t=Get-ScheduledTask -TaskName 'GrokDotMemSync' -ErrorAction SilentlyContinue; "
        "$i=if($t){$t | Get-ScheduledTaskInfo -ErrorAction SilentlyContinue}; "
        "[pscustomobject]@{exists=($null -ne $t);state=[string]$t.State;"
        "lastTaskResult=$i.LastTaskResult} | ConvertTo-Json -Compress"
    )
    result = runner([sys.executable, "-B", str(script), "status"], 15, root)
    heartbeat = json_from_stdout(result.stdout)
    age = heartbeat.get("age_sec") if isinstance(heartbeat, dict) else None
    task_result, task = _powershell_json(runner, command, 15, root)
    task = task if isinstance(task, dict) else {}
    last_result = task.get("lastTaskResult")
    fresh = result.returncode == 0 and type(age) is int and 0 <= age <= 900
    task_ok = (task_result.returncode == 0 and task.get("exists") is True
               and task.get("state") in {"Ready", "Running"} and type(last_result) is int and last_result == 0)
    return {
        "status": "healthy" if fresh and task_ok else "down",
        "detail": "heartbeatAgeSeconds=%s;statusExitCode=%d;lastTaskResult=%s" % (
            age if type(age) is int else None, result.returncode,
            last_result if type(last_result) is int else None,
        ),
    }


def probe_core(spec, root, runner, boot_time=None, clock=utc_now):
    if spec.name == "livestate":
        return probe_livestate(boot_time, clock)
    try:
        if spec.name == "memsync":
            return probe_memsync(root, runner)
        if spec.name != "devin-dispatcher":
            return {"status": "unknown", "detail": "core-probe-undefined"}
        command = (
            "$t=Get-ScheduledTask -TaskName 'DevinDispatchWatch' -ErrorAction SilentlyContinue; "
            "$state=if($null -eq $t){'MISSING'}else{[string]$t.State}; "
            "$p=@(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object "
            "{ $_.CommandLine -and $_.CommandLine.IndexOf('devin_dispatch.ps1',[StringComparison]::OrdinalIgnoreCase) -ge 0 "
            "-and $_.CommandLine.IndexOf('-Watch',[StringComparison]::OrdinalIgnoreCase) -ge 0 }); "
            "[pscustomobject]@{state=$state;watchProcesses=$p.Count} | ConvertTo-Json -Compress"
        )
        result, payload = _powershell_json(runner, command, 15, root)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "unknown", "detail": exc.__class__.__name__}
    if result.returncode or not isinstance(payload, dict):
        return {"status": "unknown", "detail": "core-probe-unreadable", "exitCode": result.returncode}
    healthy = payload.get("state") in {"Ready", "Running"} or int(payload.get("watchProcesses") or 0) > 0
    return {"status": "healthy" if healthy else "down", "detail": json.dumps(payload, sort_keys=True)}


def probe_oauth(root, runner):
    raw = probe_auth(root, runner)
    raw_status = raw.get("status", "unknown")
    reason = raw.get("reason", "none")
    detail = "oauthStatus=%s;reason=%s" % (raw_status, reason)
    if raw_status != "healthy" and (fatal_reason_from_text(detail) or raw_status in {"reauth_required", "access_blocked"}):
        return {"status": "down", "detail": detail, "fatalReason": "oauth-user-or-policy-hold"}
    if raw_status == "healthy":
        status = "healthy"
    elif raw_status in {"not_run", "reauth_required", "access_blocked", "transient"}:
        status = "down"
    else:
        status = "unknown"
    return {"status": status, "detail": detail, "raw": raw}


def telegram_run_dir():
    store = os.environ.get("GROK_TELEGRAM_STORE_DIR", "").strip()
    if not store:
        local = os.environ.get("LOCALAPPDATA", "").strip()
        store = str(Path(local) / "GrokTelegramBridge") if local else ""
    if not store:
        return None
    return Path(store) / "run"


def _telegram_hold_record(path, now):
    reason = "hold_unreadable"
    kind = "transient"
    action = "wait"
    expires = None
    doc = read_json_object(path)
    if isinstance(doc, dict) and isinstance(doc.get("reason"), str):
        candidate = doc["reason"].strip().lower()
        reason = candidate if re.fullmatch(r"[a-z0-9_]{1,80}", candidate) else "terminal_hold"
        declared = doc.get("kind") if isinstance(doc.get("kind"), str) else ""
        if declared == "fatal" or reason in TELEGRAM_FATAL_HOLD_REASONS:
            kind = "fatal"
            action = "fatal"
        else:
            if declared == "transient":
                expires = parse_time(doc.get("expires_utc"))
            if expires is None:
                started = parse_time(doc.get("utc"))
                if started is not None:
                    expires = datetime.fromtimestamp(started.timestamp() + 15 * 60, timezone.utc)
            if expires is not None and now >= expires:
                action = "restart"
    return {
        "path": str(path),
        "action": action,
        "reason": reason,
        "kind": kind,
        "expiresAtUtc": iso_time(expires) if expires is not None else None,
    }


def telegram_hold_decision(now=None):
    now = now or utc_now()
    if not isinstance(now, datetime):
        now = utc_now()
    run_dir = telegram_run_dir()
    records = []
    try:
        if run_dir is not None and run_dir.is_dir():
            for name in ("bridge-hold.json", "bridge-hold.json.pending"):
                path = run_dir / name
                if path.is_file():
                    records.append(_telegram_hold_record(path, now))
    except OSError:
        if not any(row["action"] == "fatal" for row in records):
            return {"action": "wait", "reason": "hold_unreadable", "kind": "transient", "records": records}
    if not records:
        return {"action": "none", "reason": None, "kind": None, "expiresAtUtc": None, "records": []}
    selected = None
    for wanted in ("fatal", "wait"):
        selected = next((row for row in records if row["action"] == wanted), None)
        if selected is not None:
            break
    if selected is None:
        selected = records[0]
    return {
        "action": selected["action"],
        "reason": selected["reason"],
        "kind": selected["kind"],
        "expiresAtUtc": selected["expiresAtUtc"],
        "records": records,
    }


def devin_sub_root():
    override = os.environ.get("DEVIN_SUB_ROOT", "").strip()
    if override:
        return Path(override)
    return tools_root() / "devin-sub"


def pid_alive(pid, runner=run_child, cwd=ROOT):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, pid)
            if handle:
                try:
                    exit_code = ctypes.c_ulong()
                    if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                        return exit_code.value == 259
                    return True
                finally:
                    kernel32.CloseHandle(handle)
        except Exception:
            pass
        command = "if(Get-Process -Id %d -ErrorAction SilentlyContinue){'1'}else{'0'}" % pid
        try:
            result = runner([windows_shell(), "-NoProfile", "-NonInteractive", "-Command", command], 10, cwd)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return (result.stdout or "").strip().splitlines()[:1] == ["1"]
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def probe_devin_sub_ticker(root, runner, pid_probe=None):
    ticker_root = devin_sub_root()
    runtime_path = ticker_root / "tick-runtime.json"
    doc = read_json_object(runtime_path)
    if not isinstance(doc, dict):
        return probe_devin_sub_idle(ticker_root, runner, root)
    try:
        pid = int(doc.get("pid"))
    except (TypeError, ValueError):
        return {"status": "down", "detail": "tick-runtime-pid-invalid"}
    probe = pid_probe or pid_alive
    try:
        alive = bool(probe(pid, runner, root))
    except TypeError:
        alive = bool(probe(pid))
    except (OSError, subprocess.TimeoutExpired):
        alive = False
    return {
        "status": "healthy" if alive else "down",
        "detail": "tickRuntimePid=%d;alive=%s" % (pid, str(alive).lower()),
    }


def scheduled_reconciliation_due(ticker_root, runner):
    """Rely on the regular five-minute tick only with recent and future evidence."""
    command = (
        "$ErrorActionPreference='Stop'; $s=New-Object -ComObject Schedule.Service; $s.Connect(); "
        "$t=$s.GetFolder('\\').GetTask('DevinSubTick'); $a=$t.Definition.Actions; $now=Get-Date; "
        "$ok=$t.Enabled -and $t.State -eq 3 -and $a.Count -eq 1 -and "
        "$a.Item(1).WorkingDirectory -eq (Get-Location).Path -and "
        "([IO.Path]::GetFileName($a.Item(1).Path) -in @('pythonw.exe','python.exe')) -and "
        "$a.Item(1).Arguments -match 'import devin_sub as d; d\\.ticker_alive\\(\\) or d\\.ensure_ticker\\(\\)'; "
        "[pscustomobject]@{registered=$ok;result=$t.LastTaskResult;"
        "age=[int]($now-$t.LastRunTime).TotalSeconds;due=[int]($t.NextRunTime-$now).TotalSeconds}"
        " | ConvertTo-Json -Compress"
    )
    try:
        result, task = _powershell_json(runner, command, 5, ticker_root)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return (result.returncode == 0 and isinstance(task, dict) and task.get("registered") is True
            and all(type(task.get(k)) is int for k in ("result", "age", "due"))
            and task["result"] == 0 and 0 <= task["age"] <= 360 and 0 < task["due"] <= 300)


def probe_devin_sub_idle(ticker_root, runner, root):
    script = ticker_root / "devin_sub.py"
    dispatch = tools_root() / "devin-dispatch"
    if not script.is_file() or read_json_object(dispatch / "dispatch.config.json") is None:
        return {"status": "down", "detail": "ticker-required-files-missing-or-invalid"}
    try:
        result = runner([sys.executable, "-B", str(script), "pool-status"], 10, ticker_root)
    except (OSError, subprocess.TimeoutExpired):
        result = None
    if result is not None:
        fatal = fatal_reason_from_text(result.stderr or "")
        if fatal:
            return {"status": "down", "detail": fatal, "fatalReason": fatal}
        payload = json_from_stdout(result.stdout)
        if result.returncode == 0 and isinstance(payload, dict) and payload.get("ok") is True:
            if payload.get("tickerAlive"):
                return {"status": "healthy", "detail": "pool-status-live"}
            account = payload.get("devin")
            if isinstance(account, dict) and account.get("accountPaused") is True:
                return {"status": "unknown", "detail": "pool-account-paused", "deferRecovery": True}
            states, busy = payload.get("states"), payload.get("busy")
            if isinstance(states, dict) and all(type(count) is int and count >= 0 for count in states.values()):
                # Old producers cannot distinguish a terminal parent with a running verifier.
                if (not busy and any(states.values()) and set(states) <= {"NEEDS_CONFIRM", "DELIVERY_UNKNOWN"}
                        and payload.get("schema") == "managed-agent-pool.v1"
                        and payload.get("tickerDemand") == "reconcile"
                        and scheduled_reconciliation_due(ticker_root, runner)):
                    return {"status": "healthy", "detail": "reconciliation-scheduled"}
                busy = bool(busy) or any(states.values())
            if isinstance(busy, (bool, list)):
                return {"status": "down" if busy else "healthy",
                        "detail": "busy-no-live-ticker" if busy else "idle-clean"}
    return probe_idle_orchestration(dispatch / "last-watch.json", root, runner)


def probe_idle_orchestration(watch, root, runner):
    try:
        fresh = 0 <= utc_now().timestamp() - watch.stat().st_mtime <= 900
    except OSError:
        fresh = False
    if fresh and isinstance(read_json_object(watch), dict):
        return {"status": "unknown", "detail": "pool-unreadable-dispatch-watch-fresh", "deferRecovery": True}
    command = (
        "$t=Get-ScheduledTask -TaskName 'DevinSubTick' -ErrorAction SilentlyContinue; "
        "[pscustomobject]@{state=[string]$t.State} | ConvertTo-Json -Compress"
    )
    try:
        result, task = _powershell_json(runner, command, 10, root)
    except (OSError, subprocess.TimeoutExpired):
        return {"status": "down", "detail": "ticker-orchestration-unavailable"}
    if result.returncode == 0 and isinstance(task, dict) and task.get("state") in {"Ready", "Running"}:
        return {"status": "unknown", "detail": "pool-unreadable-scheduler-available", "deferRecovery": True}
    return {"status": "down", "detail": "ticker-orchestration-unavailable"}


def probe_telegram(root, runner):
    if not TELEGRAM_HEARTBEAT.is_file():
        return {"status": "unknown", "detail": "telegram-heartbeat-probe-missing"}
    run_dir = telegram_run_dir()
    if run_dir is None:
        return {"status": "unknown", "detail": "telegram-store-unknown"}
    if not run_dir.is_dir():
        return {"status": "down", "detail": "telegram-run-dir-missing"}
    argv = [
        windows_shell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
        "-File", str(TELEGRAM_HEARTBEAT), "-RunDir", str(run_dir), "-StaleSec", "900",
    ]
    try:
        result = runner(argv, 20, root)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "unknown", "detail": exc.__class__.__name__}
    payload = json_from_stdout(result.stdout)
    if result.returncode or not isinstance(payload, dict):
        return {"status": "unknown", "detail": "telegram-heartbeat-unreadable", "exitCode": result.returncode}
    state = payload.get("state")
    return {"status": "healthy" if state == "fresh" else "down", "detail": "heartbeat=%s" % state}


def probe_spec(spec, context):
    timeout = context.get("probe_timeout", 0.75)
    if spec.kind == "http":
        deadline = monotonic() + timeout
        http_port = spec.http_port or spec.ports[0]
        code = loopback_http_status(http_port, spec.http_path, timeout=timeout)
        result = {"status": "healthy" if code == 200 else "down", "detail": "loopbackHttp=%s" % code}
        if code in FATAL_HTTP_CODES:
            result["fatalReason"] = "http_%d" % code
        if code == 200 and spec.http_port:
            missing = [port for port in spec.ports if port != http_port
                       and not tcp_open(port, timeout=max(0, deadline - monotonic()))]
            if missing:
                result.update(status="down", detail="loopbackHttp=200 closedPorts=%s" % missing)
        return result
    if spec.kind == "tcp":
        deadline = monotonic() + timeout
        missing = [port for port in spec.ports if not tcp_open(port, timeout=max(0, deadline - monotonic()))]
        return {"status": "healthy" if not missing else "down", "detail": "closedPorts=%s" % missing}
    if spec.kind == "observed":
        return {"status": "unknown", "detail": "no-port-readiness-probe"}
    if spec.kind.startswith("core-"):
        return probe_core(spec, context["root"], context["runner"], context.get("boot_time"), context.get("clock", utc_now))
    if spec.kind == "oauth":
        return probe_oauth(context["root"], context["runner"])
    if spec.kind == "telegram":
        return probe_telegram(context["root"], context["runner"])
    if spec.kind == "devin-sub-ticker":
        return probe_devin_sub_ticker(context["root"], context["runner"], pid_probe=context.get("pid_probe"))
    return {"status": "unknown", "detail": "probe-kind-%s-unimplemented" % spec.kind}


def normalize_probe(value):
    if isinstance(value, str):
        return {"status": value, "detail": "probe-hook"}
    if not isinstance(value, dict):
        return {"status": "unknown", "detail": "probe-invalid"}
    status = value.get("status")
    if status not in {"healthy", "down", "unknown"}:
        status = "unknown"
    detail = value.get("detail", value.get("reason", "probe"))
    result = {"status": status, "detail": detail}
    for key in ("fatalReason", "deferRecovery"):
        if key in value:
            result[key] = value[key]
    return result


def safe_probe(spec, context):
    hook = context.get("probe_hook")
    try:
        if hook is not None:
            hooked = hook(spec, context)
            if hooked is not None:
                return normalize_probe(hooked)
        return normalize_probe(probe_spec(spec, context))
    except Exception as exc:  # probes are read-only; one bad probe must not stop the DAG
        return {"status": "unknown", "detail": "probe-exception-%s" % exc.__class__.__name__}


def recovery_argv(spec, root):
    root = Path(root)
    if spec.recovery in {"desktop-proxy", "desktop-main"}:
        script = Path(root) / "scripts" / "desktop_vibe_recovery.py"
        if not script.is_file():
            return None, 0, "desktop-vibe-recovery-missing"
        mode = "proxy" if spec.recovery == "desktop-proxy" else "main"
        return [sys.executable, "-B", str(script), mode], 620 if mode == "main" else 130, None
    if spec.recovery == "ollama-11435":
        script = Path(root) / "scripts" / "post_boot_ollama_wrapper.ps1"
        if not script.is_file():
            return None, 0, "ollama-wrapper-missing"
        return [
            windows_shell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-WindowStyle", "Hidden", "-File", str(script), "-Run", "-Port", "11435",
        ], 150, None
    if spec.recovery == "desktop-dev":
        script = Path(root) / "run" / "g2-runtime" / "manage.py"
        if not script.is_file():
            return None, 0, "desktop-dev-launcher-missing"
        return [sys.executable, "-B", str(script), "ensure-dev"], 180, None
    if spec.recovery == "core-sweep":
        script = Path(root) / "scripts" / "check_and_autostart_services.ps1"
        if not script.is_file():
            return None, 0, "core-autostart-sweep-missing"
        return [
            windows_shell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-WindowStyle", "Hidden", "-File", str(script), "-Headless", "-Quiet", "-Only", spec.name,
        ], 180, None
    if spec.recovery == "livestate-refresh":
        script = tools_root() / "live-state" / "Get-LiveState.ps1"
        if not script.is_file():
            return None, 0, "live-state-launcher-missing"
        return [
            windows_shell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-WindowStyle", "Hidden", "-File", str(script),
        ], 90, None
    if spec.recovery == "oauth-run":
        script = root / "scripts" / "post_boot_oauth_keepalive.ps1"
        if not script.is_file():
            return None, 0, "oauth-keepalive-missing"
        return [
            windows_shell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-WindowStyle", "Hidden", "-File", str(script), "-Run",
        ], 150, None
    if spec.recovery == "telegram-recovery":
        if not TELEGRAM_RECOVERY.is_file():
            return None, 0, "telegram-recovery-launcher-missing"
        return [
            windows_shell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(TELEGRAM_RECOVERY), "-Run",
        ], 150, None
    if spec.recovery == "devin-sub-ticker":
        ticker_root = devin_sub_root()
        module_path = ticker_root / "devin_sub.py"
        if not module_path.is_file():
            return None, 0, "devin-sub-module-missing"
        code = (
            "import devin_sub as d; pid=d.ensure_ticker(); print(pid or 0); "
            "raise SystemExit(0 if pid else 2)"
        )
        return [sys.executable, "-B", "-c", code], 45, None
    if spec.recovery == "dropin-command":
        if not spec.command:
            return None, 0, "dropin-command-empty"
        argv = list(spec.command)
        first = argv[0]
        lower_first = first.lower()
        if lower_first.endswith((".bat", ".cmd")) or Path(lower_first).name in {"cmd", "cmd.exe"}:
            return None, 0, "dropin-visible-shell-forbidden"
        if lower_first.endswith(".ps1"):
            ps_script = Path(first)
            if not ps_script.is_absolute():
                ps_script = root / ps_script
            if not ps_script.is_file():
                return None, 0, "dropin-script-missing"
            argv = [
                windows_shell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-WindowStyle", "Hidden", "-File", str(ps_script),
            ] + argv[1:]
        elif not Path(first).is_absolute() and ("/" in first or "\\" in first):
            candidate = root / first
            if not candidate.exists():
                return None, 0, "dropin-executable-missing"
            argv[0] = str(candidate)
        return argv, 120, None
    return None, 0, "recovery-kind-%s-unimplemented" % spec.recovery


def execute_recovery(spec, context):
    argv, timeout, error = recovery_argv(spec, context["root"])
    if argv is None:
        return {"exitCode": 126, "stdout": "", "stderr": error, "argv": [], "launcherMissing": True}
    cwd = Path(spec.working_dir) if spec.working_dir else context["root"]
    if spec.recovery == "devin-sub-ticker":
        cwd = devin_sub_root()
    try:
        result = context["runner"](argv, timeout, cwd)
    except subprocess.TimeoutExpired:
        return {"exitCode": 124, "stdout": "", "stderr": "child-timeout", "argv": argv}
    except OSError as exc:
        return {"exitCode": 125, "stdout": "", "stderr": exc.__class__.__name__, "argv": argv}
    return {
        "exitCode": result.returncode,
        "stdout": result.stdout or "",
        "stderr": result.stderr or "",
        "argv": argv,
    }


def fatal_reason_from_text(text):
    lowered = text.lower()
    # Receipt timestamps and hashes can contain these digits incidentally.
    http_code = re.search(
        r'\b(?:http(?:/\d+(?:\.\d+)?|[_ -]?(?:status|access-boundary))?[\s"_:=-]*|status(?:[_ -]?code)?[\s"_:=]*)'
        r'(401|403|429)\b|^\s*(401|403|429)\s*$', lowered, re.MULTILINE,
    )
    if http_code:
        return http_code.group(1) or http_code.group(2)
    for part in FATAL_REASON_PARTS:
        if not part.isdecimal() and part in lowered:
            return part
    return None


def failure_reason(spec, outcome):
    text = "%s\n%s" % (outcome.get("stdout", ""), outcome.get("stderr", ""))
    fatal = fatal_reason_from_text(text)
    if fatal:
        return fatal, True
    if outcome.get("launcherMissing"):
        return outcome.get("stderr") or "launcher-missing", False
    if outcome.get("exitCode") == 124:
        return "child-timeout", False
    return "%s-exit-%s" % (spec.recovery, outcome.get("exitCode")), False


def gate_status(spec, network, auth):
    if spec.requires_network and network.get("status") != "up":
        return "GATED_NETWORK", "network-%s" % network.get("status", "unknown")
    if spec.requires_auth and auth.get("status") != "healthy":
        return "GATED_AUTH", "auth-%s" % auth.get("status", "unknown")
    return None, None


def _base_service_result(spec, before):
    return {
        "name": spec.name,
        "stage": spec.stage,
        "critical": spec.critical,
        "requiresNetwork": spec.requires_network,
        "requiresAuth": spec.requires_auth,
        "probeBefore": before,
        "status": "PENDING",
        "action": "none",
    }


def wait_for_readiness(spec, context, max_wait_sec):
    deadline = monotonic() + max_wait_sec
    probe_context = dict(context)
    while True:
        probe_context["probe_timeout"] = max(0, min(0.75, deadline - monotonic())) if max_wait_sec else 0.75
        observed = safe_probe(spec, probe_context)
        remaining = deadline - monotonic()
        if observed["status"] == "healthy" or observed.get("fatalReason") or remaining <= 0:
            return observed
        sleep(min(0.25, remaining))


def launcher_pending(spec, outcome):
    if spec.recovery not in {"desktop-main", "desktop-dev"} and not (
        spec.recovery == "dropin-command" and 18290 in spec.ports
    ):
        return False
    if outcome.get("exitCode") == 0:
        return True
    receipt = json_from_stdout(outcome.get("stdout"))
    return isinstance(receipt, dict) and receipt.get("status") in {"WAIT", "ALREADY_IN_PROGRESS", "START_PENDING"}


def record_fatal_hold(result, retry, name, reason):
    retry.latch_fatal(name, reason)
    result.update(status="HELD", reason=reason, action="fatal-hold", guardStatus="HOLD_FATAL")


def ensure_stage_specs(stage, specs, context, retry, network, auth, dry_run, watchdog_tick=False):
    results = OrderedDict()
    pending = []
    for spec in [item for item in specs if item.stage == stage]:
        hold = retry.hold_info(spec.name)
        if hold and (hold.get("state") == "HOLD_FATAL" or hold.get("fatal") is True):
            row = _base_service_result(spec, {"status": "unknown", "detail": "fatal-hold"})
            row.update(status="HELD", reason=hold.get("reason"), action="fatal-hold",
                       guardStatus="HOLD_FATAL", hold=dict(hold))
            results[spec.name] = row
            continue
        before = safe_probe(spec, context)
        result = _base_service_result(spec, before)
        results[spec.name] = result
        if spec.observe_only:
            on_demand = spec.tier in ON_DEMAND_TIERS or spec.start_policy in {"on-demand", "on-task"}
            result["status"] = ("ATTACHED" if before["status"] == "healthy" else
                                "INACTIVE_ON_DEMAND" if on_demand else "OBSERVED")
            result["action"] = "observe-only"
            continue
        probe_fatal = before.get("fatalReason")
        if spec.kind == "oauth" and before["status"] != "healthy" and fatal_reason_from_text(str(before["detail"])):
            probe_fatal = "oauth-user-or-policy-hold"
        if probe_fatal:
            record_fatal_hold(result, retry, spec.name, probe_fatal)
            continue

        if spec.kind == "telegram":
            clock = context.get("clock") or utc_now
            hold_decision = telegram_hold_decision(now=clock())
            if hold_decision.get("action") == "fatal":
                reason = hold_decision.get("reason") or "telegram-fatal-hold"
                retry.latch_fatal(spec.name, reason)
                result["status"] = "HELD"
                result["reason"] = reason
                result["action"] = "fatal-hold"
                result["guardStatus"] = "HOLD_FATAL"
                result["telegramHold"] = hold_decision
                continue
            if hold_decision.get("action") == "wait":
                result["status"] = "HELD"
                result["reason"] = "telegram-hold-wait:%s" % (hold_decision.get("reason") or "unknown")
                result["action"] = "bridge-hold-wait"
                result["telegramHold"] = hold_decision
                continue

        if before["status"] == "healthy":
            result["status"] = "ATTACHED"
            result["action"] = "attach-if-alive"
            retry.record_success(spec.name)
            continue
        if before.get("deferRecovery"):
            result.update(status="BACKOFF_WAIT", action="await-orchestration-evidence", reason=before["detail"])
            continue

        if hold:
            result["hold"] = dict(hold)
            if hold.get("state") == "HOLD_MANUAL_STOP" or hold.get("manual") is True:
                result["status"] = "MANUAL_STOPPED"
                result["reason"] = hold.get("reason", "manual-stop")
                result["action"] = "manual-stop"
            else:
                result["status"] = "HELD"
                result["action"] = "none"
            continue

        gated, gate_reason = gate_status(spec, network, auth)
        if gated:
            result["status"] = gated
            result["reason"] = gate_reason
            result["action"] = "condition-gate"
            continue

        if dry_run:
            result["status"] = "WOULD_RECOVER"
            result["action"] = "dry-run-no-mutation"
            continue

        pending.append((spec, before, result))

    groups = OrderedDict()
    for spec, before, result in pending:
        independent = spec.recovery in {"dropin-command", "core-sweep"}
        group_key = (spec.recovery, spec.name if independent else None)
        groups.setdefault(group_key, []).append((spec, before, result))

    for _group_key, group in groups.items():
        authorized = []
        for spec, _before, result in group:
            decision = retry.authorize(spec, watchdog_tick=watchdog_tick)
            result["retryDecision"] = decision
            if decision.get("allowed") is not True:
                decision_status = decision.get("status")
                if decision_status == "BACKOFF_WAIT":
                    result["status"] = "BACKOFF_WAIT"
                    result["action"] = "backoff-wait"
                    if decision.get("retryAfterSeconds") is not None:
                        result["retryAfterSeconds"] = decision.get("retryAfterSeconds")
                    if isinstance(decision.get("backoff"), dict):
                        result["backoff"] = decision["backoff"]
                elif decision_status == "HOLD_MANUAL_STOP":
                    result["status"] = "MANUAL_STOPPED"
                    result["action"] = "manual-stop"
                else:
                    result["status"] = "HELD"
                    result["action"] = "bounded-retry-stop"
                result["reason"] = decision.get("reason") or decision_status or "restart-not-authorized"
                if isinstance(decision.get("hold"), dict):
                    result["hold"] = decision["hold"]
                continue
            authorized.append((spec, _before, result))
        if not authorized:
            continue

        representative = authorized[0][0]
        outcome = execute_recovery(representative, context)
        reason, fatal = failure_reason(representative, outcome)
        for spec, before, result in authorized:
            wait = not fatal and launcher_pending(spec, outcome)
            if fatal:
                after = {"status": "unknown", "detail": "launcher-fatal-hold"}
            elif wait:
                after = wait_for_readiness(spec, context, context.get("max_wait_sec", DEFAULT_MAX_WAIT_SEC))
            else:
                after = safe_probe(spec, context)
            result["probeAfter"] = after
            result["recovery"] = {
                "kind": spec.recovery,
                "exitCode": outcome.get("exitCode"),
                "launcherMissing": bool(outcome.get("launcherMissing")),
            }
            result["attemptsInWindow"] = retry.attempt_count(spec.name)
            if fatal:
                failure_event = retry.record_failure(spec.name, "FAILED", reason, outcome=outcome)
                if not isinstance(failure_event, dict) or failure_event.get("fatal") is not True:
                    retry.latch_fatal(spec.name, reason)
                result["status"] = "HELD"
                result["reason"] = reason
                result["action"] = "fatal-hold"
                result["guardStatus"] = "HOLD_FATAL"
                continue
            if after.get("fatalReason"):
                record_fatal_hold(result, retry, spec.name, after["fatalReason"])
                continue
            if after["status"] == "healthy":
                result["status"] = "RECOVERED"
                result["action"] = "canonical-launcher"
                retry.record_success(spec.name)
                continue
            if wait or outcome.get("exitCode") == 0:
                result["status"] = "START_PENDING"
                result["action"] = "canonical-launcher"
                if wait:
                    result["reason"] = "readiness-deadline-exceeded"
                continue

            failure_event = retry.record_failure(spec.name, "FAILED", reason, outcome=outcome)
            event_fatal = fatal
            if isinstance(failure_event, dict) and failure_event.get("fatal") is True:
                event_fatal = True
                if not fatal:
                    reason = failure_event.get("cause") or reason
            if event_fatal:
                result["status"] = "HELD"
                result["reason"] = reason
                result["action"] = "fatal-hold"
                result["guardStatus"] = "HOLD_FATAL"
                continue
            if result["attemptsInWindow"] >= spec.max_attempts:
                retry.latch_retry_exhausted(spec.name)
                result["status"] = "HELD"
                result["reason"] = "retry-exhausted"
                result["action"] = "bounded-retry-stop"
                continue
            result["status"] = "FAILED"
            result["reason"] = reason
            result["action"] = "canonical-launcher"
    return results


def stage_status(results):
    if not results:
        return "DONE"
    if any(row.get("status") in {"FAILED", "HELD", "RETRY_LIMIT", "MANUAL_STOPPED"} for row in results.values()):
        return "PARTIAL"
    if any(row.get("status") in {"START_PENDING", "GATED_NETWORK", "GATED_AUTH", "BACKOFF_WAIT"} for row in results.values()):
        return "PARTIAL"
    return "DONE"


def ports_snapshot(specs):
    ports = sorted({int(port) for spec in specs for port in spec.ports})
    return {str(port): "listening" if tcp_open(port) else "vacant" for port in ports}


def stage_row(name, status, detail):
    return {"name": name, "status": status, "detail": detail}


def compute_overall(specs, service_results, dry_run):
    if dry_run:
        return "DRY_RUN"
    bad_critical = []
    bad_other = []
    for spec in specs:
        row = service_results.get(spec.name, {})
        status = row.get("status")
        if status in SUCCESS_STATUSES or status in OBSERVATION_STATUSES:
            continue
        if spec.critical:
            bad_critical.append(spec.name)
        else:
            bad_other.append(spec.name)
    if bad_critical:
        return "BLOCKED"
    if bad_other:
        return "PARTIAL"
    return "DONE"


def run_runtime_state(root, runner, boot_time, dry_run):
    mode = "dry-run" if dry_run else "apply"
    script = root / "scripts" / "post_boot_runtime_state.py"
    if boot_time is None or not script.is_file():
        return {"status": "SKIPPED", "mode": mode, "reason": "runtime-state-target-or-boot-time-unavailable"}
    argv = [sys.executable, "-B", str(script), "--" + mode, "--root", str(root),
            "--boot-time", str(boot_time)]
    try:
        result = runner(argv, 45, root)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "FAILED", "mode": mode, "reason": type(exc).__name__}
    payload = json_from_stdout(result.stdout)
    summary = payload.get("summary") if isinstance(payload, dict) else None
    if result.returncode != 0 or not isinstance(summary, dict) or payload.get("status") != "OK":
        return {"status": "FAILED", "mode": mode, "exitCode": result.returncode}
    counts = {key: summary[key] for key in ("targets", "existing", "stale", "corrupt", "planned", "mutated", "errors")
              if type(summary.get(key)) is int}
    return {"status": "PARTIAL" if counts.get("errors") else "DONE", "mode": mode,
            "exitCode": result.returncode, "summary": counts}


def load_checkpoint_resume_module(root):
    path = Path(root) / "scripts" / "post_boot_checkpoint_resume.py"
    if not path.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location("post_boot_checkpoint_resume_runtime", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception:
        return None


def _checkpoint_safe(value, depth=0):
    if depth > 6:
        return None
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:500]
    if isinstance(value, (list, tuple)):
        return [_checkpoint_safe(item, depth + 1) for item in list(value)[:50]]
    if isinstance(value, dict):
        result = {}
        for key, item in list(value.items())[:100]:
            key_text = str(key)
            if re.search(r"(?i)(secret|token|password|credential|api[_-]?key|authorization)", key_text):
                result[key_text] = "<redacted>"
            else:
                result[key_text] = _checkpoint_safe(item, depth + 1)
        return result
    return str(value)[:500]


def collect_resumable_checkpoints(root):
    cache_key = str(Path(root).resolve())
    now_epoch = datetime.now(timezone.utc).timestamp()
    cached = _CHECKPOINT_CACHE.get(cache_key)
    if isinstance(cached, tuple) and now_epoch - cached[0] < CHECKPOINT_CACHE_SECONDS:
        return copy.deepcopy(cached[1])
    module = load_checkpoint_resume_module(root)
    if module is None:
        return []
    value = None
    found = False
    for name in ("collect_resumable_checkpoints", "resumable_checkpoints", "load_resumable_checkpoints"):
        func = getattr(module, name, None)
        if not callable(func):
            continue
        try:
            try:
                value = func(root)
            except TypeError:
                value = func()
            found = True
            break
        except Exception:
            return []
    if not found:
        value = getattr(module, "RESUMABLE_CHECKPOINTS", [])
    report_rows = False
    if isinstance(value, dict):
        if isinstance(value.get("resumableCheckpoints"), list):
            value = value["resumableCheckpoints"]
            report_rows = True
        elif isinstance(value.get("checkpoints"), list):
            value = value["checkpoints"]
            report_rows = True
        else:
            value = list(value.values())
    if not isinstance(value, (list, tuple)):
        return []
    rows = list(value)
    if report_rows:
        rows = [row for row in rows if isinstance(row, dict) and row.get("resumable") is True]
    result = [_checkpoint_safe(item) for item in rows[:50]]
    if result:
        _CHECKPOINT_CACHE[cache_key] = (now_epoch, copy.deepcopy(result))
    return result


def run_recovery(
    state_dir=DEFAULT_STATE_DIR,
    root=ROOT,
    dry_run=False,
    boot_probe=None,
    runner=None,
    network_probe=None,
    auth_probe=None,
    specs=None,
    probe_hook=None,
    clock=None,
    service_names=None,
    watchdog_tick=False,
    pid_probe=None,
    include_on_demand=False,
    max_wait_sec=DEFAULT_MAX_WAIT_SEC,
):
    """Execute the deterministic DAG and write var/post-boot-recovery/latest.json."""
    state_dir = Path(state_dir)
    root = Path(root)
    runner = runner or run_child
    clock = clock or utc_now
    if not 0 <= max_wait_sec <= MAX_WAIT_SEC:
        raise ValueError("max-wait-sec-out-of-range")
    selected_services = normalize_service_names(service_names)
    if specs is None:
        base_specs = tuple(default_specs())
        dropin_specs = load_manifest_dropins(
            root,
            base_specs,
            selected_services=selected_services,
            include_on_demand=include_on_demand,
        )
        base_names = {spec.name for spec in base_specs}
        specs = base_specs + tuple(spec for spec in dropin_specs if spec.name not in base_names)
    else:
        specs = tuple(specs)
        dropin_specs = ()
    if selected_services:
        specs = tuple(spec for spec in specs if spec.name in selected_services)
    receipt_path = state_dir / "latest.json"

    with single_instance_lock(state_dir):
        started = clock()
        stages = []
        service_results = OrderedDict()
        store = None
        retry = None
        boot_id = None
        runtime_state = {}
        fatal_stage_error = None

        try:
            boot_source = "LastBootUpTime.UTC.Ticks"
            try:
                boot_id = boot_probe() if boot_probe is not None else boot_id_from_windows(runner, root)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                if not dry_run or boot_probe is not None:
                    raise
                boot_id = dry_run_boot_id()
                boot_source = "OS-uptime-estimate"
            if type(boot_id) is not int or boot_id <= 0:
                raise ValueError("boot-marker-invalid")
            boot_time = (boot_id - UNIX_EPOCH_TICKS) / 10_000_000 if boot_id > UNIX_EPOCH_TICKS else None
            stages.append(stage_row("boot_id", "DONE", {"bootId": boot_id, "source": boot_source, "bootTime": boot_time}))
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            fatal_stage_error = "boot-id-unavailable:%s" % exc.__class__.__name__
            stages.append(stage_row("boot_id", "BLOCKED", {"error": fatal_stage_error}))

        finish_consoles = None
        if (fatal_stage_error is None and watchdog_tick and not dry_run and not selected_services
                and state_dir == DEFAULT_STATE_DIR and root == ROOT
                and (state_dir / "comparison-before.json").is_file()
                and not (state_dir / "comparison-after.json").exists()):
            try:
                from pid_resource_sampler import login_console_probe
                finish_consoles = login_console_probe(state_dir, boot_id)
            except Exception as exc:
                print("console-observation-unavailable:" + type(exc).__name__, file=sys.stderr)

        if fatal_stage_error is None:
            store = RecoveryStore(state_dir, boot_id, now=clock, read_only=dry_run)
            previous_network_status = store.network_status()
            retry = create_retry_controller(root, state_dir, boot_id, store, read_only=dry_run)

            canonical = {
                "desktop_vibe_recovery.py": (root / "scripts" / "desktop_vibe_recovery.py").is_file(),
                "check_and_autostart_services.ps1": (root / "scripts" / "check_and_autostart_services.ps1").is_file(),
                "chatgpt_oauth_keepalive.py": (root / "scripts" / "chatgpt_oauth_keepalive.py").is_file(),
                "post_boot_oauth_keepalive.ps1": (root / "scripts" / "post_boot_oauth_keepalive.ps1").is_file(),
            }
            env_status = "DONE" if root.is_dir() else "BLOCKED"
            stages.append(stage_row("env", env_status, {
                "root": str(root), "python": sys.version.split()[0], "canonicalLaunchers": canonical,
                "dropinServicesLoaded": [spec.name for spec in dropin_specs],
                "secretsRead": False,
            }))

            try:
                network = network_probe() if network_probe is not None else probe_network()
            except Exception as exc:
                network = {"status": "unknown", "reason": "probe-exception-%s" % exc.__class__.__name__}
            try:
                auth = auth_probe() if auth_probe is not None else probe_auth(root, runner)
            except Exception as exc:
                auth = {"status": "unknown", "reason": "probe-exception-%s" % exc.__class__.__name__}
            current_network_status = network.get("status") if isinstance(network, dict) else "unknown"
            network_reconnected = previous_network_status == "down" and current_network_status == "up"
            store.record_network_status(current_network_status)
            stages.append(stage_row("network_auth", "DONE", {
                "network": network,
                "auth": auth,
                "previousNetworkStatus": previous_network_status,
                "networkReconnected": network_reconnected,
            }))

            runtime_state = run_runtime_state(root, runner, boot_time, dry_run)
            ports = ports_snapshot(specs)
            locks_status = "PARTIAL" if runtime_state["status"] in {"FAILED", "PARTIAL"} else "DONE"
            stages.append(stage_row("locks_ports", locks_status, {
                "singleInstanceLock": "acquired",
                "bootState": str(state_dir / "boot-state.json"),
                "restartGuardState": str(state_dir / "restart-guard-state.json"),
                "retryIntegration": retry.integration,
                "runtimeState": runtime_state,
                "ports": ports,
            }))

            context = {"root": root, "runner": runner, "probe_hook": probe_hook, "clock": clock,
                       "pid_probe": pid_probe, "boot_time": boot_time, "max_wait_sec": max_wait_sec}
            for stage in ("services", "bridges"):
                rows = ensure_stage_specs(stage, specs, context, retry, network, auth, dry_run, watchdog_tick=watchdog_tick)
                service_results.update(rows)
                stages.append(stage_row(stage, stage_status(rows), {
                    "count": len(rows),
                    "statuses": {name: row.get("status") for name, row in rows.items()},
                }))

            health = OrderedDict()
            for spec in specs:
                row = service_results[spec.name]
                if row.get("guardStatus") == "HOLD_FATAL":
                    health[spec.name] = "held"
                elif spec.observe_only or row.get("status") == "BACKOFF_WAIT":
                    health[spec.name] = row["probeBefore"]["status"]
                else:
                    health[spec.name] = safe_probe(spec, context)["status"]
            actionable = [health[spec.name] for spec in specs if not spec.observe_only]
            healthy_count = actionable.count("healthy")
            stages.append(stage_row("health", "DONE" if healthy_count == len(actionable) else "PARTIAL", {
                "healthy": healthy_count, "total": len(actionable), "statuses": health,
            }))

            manual = [name for name, row in service_results.items() if row.get("status") in {"HELD", "GATED_AUTH", "MANUAL_STOPPED"}]
            waiting = [name for name, row in service_results.items() if row.get("status") in {"START_PENDING", "GATED_NETWORK", "BACKOFF_WAIT"}]
            failed = [name for name, row in service_results.items() if row.get("status") == "FAILED"]
            resumable_checkpoints = collect_resumable_checkpoints(root)
            if manual:
                next_action = "manual-intervention"
            elif waiting or failed:
                next_action = "retry-on-next-boot-tick-after-backoff"
            else:
                next_action = "none"
            stages.append(stage_row("resume", "DONE", {
                "nextAction": next_action,
                "manual": manual,
                "waiting": waiting,
                "failed": failed,
                "networkReconnected": network_reconnected,
                "resumableCheckpoints": resumable_checkpoints,
                "resumeModel": "next-tick-reevaluates-full-dag; no duplicate process launch because attach-if-alive probes run first",
            }))
        else:
            for name in DAG[1:]:
                stages.append(stage_row(name, "SKIPPED", {"reason": fatal_stage_error}))
            network = {"status": "unknown"}
            auth = {"status": "unknown"}

        finished = clock()
        overall = "BLOCKED" if fatal_stage_error else compute_overall(specs, service_results, dry_run)
        if overall == "DONE" and runtime_state.get("status") in {"FAILED", "PARTIAL"}:
            overall = "PARTIAL"
        service_rows = OrderedDict(
            (name, row) for name, row in service_results.items() if row.get("stage") == "services"
        )
        bridge_rows = OrderedDict(
            (name, row) for name, row in service_results.items() if row.get("stage") == "bridges"
        )
        receipt = {
            "schemaVersion": SCHEMA,
            "status": overall,
            "dryRun": bool(dry_run),
            "watchdogTick": bool(watchdog_tick),
            "selectedServices": sorted(selected_services),
            "bootId": boot_id,
            "startedAtUtc": iso_time(started),
            "finishedAtUtc": iso_time(finished),
            "dagOrder": list(DAG),
            "stages": stages,
            "services": service_rows,
            "bridges": bridge_rows,
            "retryPolicy": {
                "maxAttemptsPerService": DEFAULT_MAX_ATTEMPTS,
                "perServiceMaxAttempts": {spec.name: spec.max_attempts for spec in specs},
                "windowSeconds": RETRY_WINDOW_SECONDS,
                "backoffBaseSeconds": BACKOFF_BASE_SECONDS,
                "bootAware": True,
                "fatalHoldsPreservedAcrossBoot": True,
                "integration": retry.integration if retry is not None else "not-started",
            },
        }
        if finish_consoles is not None:
            try:
                receipt["visibleConsoles"] = finish_consoles()
            except Exception as exc:
                receipt["visibleConsoles"] = {"error": type(exc).__name__}
        if retry is not None and not dry_run:
            retry.save()
        atomic_write_json(receipt_path, receipt)
        return receipt


def set_manual_stop(state_dir, service, mark=True, root=ROOT, clock=None):
    state_dir = Path(state_dir)
    root = Path(root)
    clock = clock or utc_now
    with single_instance_lock(state_dir):
        boot_id = boot_id_from_windows(run_child, root)
        store = RecoveryStore(state_dir, boot_id, now=clock, read_only=False)
        retry = create_retry_controller(root, state_dir, boot_id, store, read_only=False)
        if mark:
            manual = retry.mark_manual_stop(service)
            status = "MANUAL_STOPPED"
            action = "mark-manual-stop"
        else:
            cleared = retry.clear_manual_stop(service)
            manual = None
            status = "MANUAL_STOP_CLEARED" if cleared else "MANUAL_STOP_NOT_PRESENT"
            action = "clear-manual-stop"
        retry.save()
        return {
            "schemaVersion": SCHEMA,
            "status": status,
            "service": service,
            "action": action,
            "hold": manual,
            "bootId": boot_id,
        }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="probe and write only latest.json; never launch or mutate services")
    parser.add_argument("--state-dir", default=str(DEFAULT_STATE_DIR), help="receipt/state directory (default: var/post-boot-recovery)")
    parser.add_argument("--compact", action="store_true", help="print one-line JSON instead of indented JSON")
    parser.add_argument("--watchdog-tick", action="store_true", help="run one backoff-aware watchdog recovery tick")
    parser.add_argument("--max-wait-sec", type=int, default=DEFAULT_MAX_WAIT_SEC,
                        help="maximum readiness wait per supported launcher (0–60 seconds)")
    parser.add_argument("--service", action="append", default=[], help="service id to target; repeat or comma-separate for more than one")
    parser.add_argument("--mark-manual-stop", action="store_true", help="record the targeted service as manually stopped")
    parser.add_argument("--clear-manual-stop", action="store_true", help="clear a manual-stop hold for the targeted service")
    args = parser.parse_args(argv)
    selected = normalize_service_names(args.service)
    indent = None if args.compact else 2
    if args.mark_manual_stop or args.clear_manual_stop:
        if args.mark_manual_stop and args.clear_manual_stop:
            payload = {"schemaVersion": SCHEMA, "status": "ERROR", "reason": "manual-stop-flags-conflict"}
            print(json.dumps(payload, ensure_ascii=True, indent=indent, sort_keys=True))
            return 3
        if len(selected) != 1:
            payload = {"schemaVersion": SCHEMA, "status": "ERROR", "reason": "manual-stop-requires-one-service"}
            print(json.dumps(payload, ensure_ascii=True, indent=indent, sort_keys=True))
            return 3
        try:
            payload = set_manual_stop(
                args.state_dir,
                sorted(selected)[0],
                mark=args.mark_manual_stop,
                root=ROOT,
            )
        except LockUnavailable:
            payload = {"schemaVersion": SCHEMA, "status": "ALREADY_RUNNING", "reason": "single-instance-lock-held"}
            print(json.dumps(payload, ensure_ascii=True, indent=indent, sort_keys=True))
            return 3
        except (OSError, ValueError) as exc:
            payload = {"schemaVersion": SCHEMA, "status": "ERROR", "reason": exc.__class__.__name__}
            print(json.dumps(payload, ensure_ascii=True, indent=indent, sort_keys=True))
            return 3
        print(json.dumps(payload, ensure_ascii=True, indent=indent, sort_keys=True))
        return 0 if payload.get("status") in {"MANUAL_STOPPED", "MANUAL_STOP_CLEARED"} else 2
    try:
        receipt = run_recovery(
            state_dir=args.state_dir,
            dry_run=args.dry_run,
            service_names=selected,
            watchdog_tick=args.watchdog_tick,
            max_wait_sec=args.max_wait_sec,
        )
    except LockUnavailable:
        payload = {"schemaVersion": SCHEMA, "status": "ALREADY_RUNNING", "reason": "single-instance-lock-held"}
        print(json.dumps(payload, sort_keys=True))
        return 3
    except (OSError, ValueError) as exc:
        payload = {"schemaVersion": SCHEMA, "status": "ERROR", "reason": exc.__class__.__name__}
        print(json.dumps(payload, sort_keys=True))
        return 3
    # Optional one-login measurement runs outside the service lock. Diagnostic
    # failures must never cause a restart or change the recovery verdict.
    if (args.watchdog_tick and not selected and not args.dry_run
            and Path(args.state_dir) == DEFAULT_STATE_DIR):
        try:
            if ((DEFAULT_STATE_DIR / "comparison-before.json").is_file()
                    and not (DEFAULT_STATE_DIR / "comparison-after.json").exists()):
                from pid_resource_sampler import record_next_login
                record_next_login(DEFAULT_STATE_DIR, receipt)
        except Exception as exc:
            print("measurement-unavailable:" + type(exc).__name__, file=sys.stderr)
    indent = None if args.compact else 2
    print(json.dumps(receipt, ensure_ascii=True, indent=indent, sort_keys=True))
    if receipt.get("status") in {"DONE", "DRY_RUN"}:
        return 0
    rows = [*receipt.get("services", {}).values(), *receipt.get("bridges", {}).values()]
    only_optional_holds = bool(rows) and all(
        row["status"] in SUCCESS_STATUSES | OBSERVATION_STATUSES
        or (row["stage"] == "bridges" and not row["critical"] and row.get("guardStatus") == "HOLD_FATAL")
        for row in rows
    )
    locks_partial = any(stage["name"] == "locks_ports" and stage["status"] == "PARTIAL" for stage in receipt["stages"])
    return 0 if receipt["status"] == "PARTIAL" and only_optional_holds and not locks_partial else 2


if __name__ == "__main__":
    raise SystemExit(main())
