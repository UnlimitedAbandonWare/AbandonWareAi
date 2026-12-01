"""Unified post-boot recovery orchestrator for demo-1.

The orchestrator owns ordering, condition gates, and receipts while integrating
the sibling boot-aware bounded restart guard when it is available.  Service
mutation is delegated to the existing canonical launchers
(``desktop_vibe_recovery.py``, ``check_and_autostart_services.ps1``,
``chatgpt_oauth_keepalive.py``, and the Grok Telegram recovery script); this
module never edits those tools and never reads credential material.
"""

import argparse
import importlib.util
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile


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
SUCCESS_STATUSES = {"ATTACHED", "RECOVERED"}
FATAL_REASON_PARTS = (
    "401", "403", "429", "unauthorized", "forbidden", "rate_limited",
    "reauth_required", "access_blocked", "credential_missing", "invalid_grant",
    "poll_conflict",
)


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
})


def _extract_dropin_services(path):
    doc = read_json_object(path)
    if not isinstance(doc, dict):
        return []
    if isinstance(doc.get("services"), list):
        if doc.get("schema") != "post-boot-startup-dropin/v1":
            return []
        return [item for item in doc["services"] if isinstance(item, dict)]
    if isinstance(doc.get("id"), str):
        return [doc]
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


def load_manifest_dropins(root, existing_specs=()):
    """Load enabled Tier 1/2 service drop-ins from configs/startup.d/*.json."""
    root = Path(root)
    dropin_dir = root / "configs" / "startup.d"
    if not dropin_dir.is_dir():
        return ()

    covered_names = {spec.name for spec in existing_specs} | set(_BUILTIN_DROPIN_ALIASES)
    covered_ports = {port for spec in existing_specs for port in spec.ports}
    extra = []
    for path in sorted(dropin_dir.glob("*.json"), key=lambda item: item.name.lower()):
        for raw in _extract_dropin_services(path):
            service_id = raw.get("id")
            if not isinstance(service_id, str) or not service_id or service_id in covered_names:
                continue
            if raw.get("enabled") is not True:
                continue
            tier = raw.get("tier")
            if tier not in {"tier1_critical", "tier2_high"}:
                continue
            ports = _normalize_ports_tuple(raw.get("ports"))
            if not ports or any(port in covered_ports for port in ports):
                continue
            raw_cmd = raw.get("command")
            if not isinstance(raw_cmd, list) or not raw_cmd or not all(isinstance(part, str) and part for part in raw_cmd):
                continue
            conditions = raw.get("conditions") if isinstance(raw.get("conditions"), dict) else {}
            if conditions.get("windowless") is False:
                continue
            retry = raw.get("retry") if isinstance(raw.get("retry"), dict) else {}
            try:
                max_attempts = int(retry.get("maxAttempts", DEFAULT_MAX_ATTEMPTS))
            except (TypeError, ValueError):
                max_attempts = DEFAULT_MAX_ATTEMPTS
            max_attempts = max(1, min(10, max_attempts))
            stage = "bridges" if raw.get("phase") == "bridges" else "services"
            work_dir = raw.get("workingDirectory")
            resolved_dir = _expand_project_vars(work_dir, root) if isinstance(work_dir, str) and work_dir else str(root)
            command = tuple(_expand_project_vars(part, root) for part in raw_cmd)
            covered_names.add(service_id)
            covered_ports.update(ports)
            extra.append(ServiceSpec(
                name=service_id,
                stage=stage,
                kind="tcp",
                recovery="dropin-command",
                ports=ports,
                requires_network=bool(conditions.get("requiresNetwork", False)),
                requires_auth=bool(conditions.get("requiresAuth", False)),
                critical=(tier == "tier1_critical"),
                max_attempts=max_attempts,
                command=command,
                working_dir=resolved_dir,
            ))
    return tuple(extra)


def default_specs():
    return (
        ServiceSpec("caddy-https-443", "services", "tcp", "desktop-proxy", (443,), critical=True),
        ServiceSpec("rag-backend-18180", "services", "tcp", "desktop-main", (18180,), critical=True),
        ServiceSpec("ollama-embed-11435", "services", "tcp", "ollama-11435", (11435,), critical=True),
        ServiceSpec("spring-dev", "services", "tcp", "desktop-dev", (18190,), critical=False, max_attempts=2),
        ServiceSpec("memsync", "services", "core-memsync", "core-sweep"),
        ServiceSpec("livestate", "services", "core-livestate", "core-sweep"),
        ServiceSpec("devin-dispatcher", "services", "core-devin", "core-sweep"),
        ServiceSpec("chatgpt-oauth-keepalive", "services", "oauth", "oauth-run", requires_network=True),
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
        if self.data.get("bootId") == self.boot_id:
            migrated = dict(services)
        else:
            migrated = {}
            for name, old in services.items():
                if not isinstance(old, dict):
                    continue
                hold = old.get("hold")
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

    def __init__(self, module, state_path, boot_id):
        self.module = module
        self.state_path = Path(state_path)
        self.boot_id = str(boot_id)
        self.guard = module.RestartGuard(
            state_path=self.state_path,
            max_retries=DEFAULT_MAX_ATTEMPTS,
            window_seconds=RETRY_WINDOW_SECONDS,
            boot_id=self.boot_id,
        )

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
        return self.guard.status(name, boot_id=self.boot_id)

    def attempt_count(self, name, read_only=False):
        row = self._read_only_row(name) if read_only else self.status(name)
        if not isinstance(row, dict):
            return 0
        budget = row.get("budget")
        if isinstance(budget, dict) and type(budget.get("restartCount")) is int:
            return budget["restartCount"]
        events = row.get("restartEvents")
        return len(events) if isinstance(events, list) else 0

    def authorize(self, name, reason):
        return self.guard.authorize_restart(name, reason=reason, boot_id=self.boot_id)

    def record_success(self, name):
        return self.guard.record_healthy(name, boot_id=self.boot_id)

    def record_failure(self, name, outcome, reason):
        return self.guard.record_failure(
            name,
            exit_code=outcome.get("exitCode"),
            stderr=outcome.get("stderr", ""),
            stdout=outcome.get("stdout", ""),
            reason=reason,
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
            boot_id=self.boot_id,
        )


class RetryController:
    """Uniform retry/hold facade with restart-guard integration and local fallback."""

    def __init__(self, store, guard=None, read_only=False):
        self.store = store
        self.guard = guard
        self.read_only = read_only
        self.integration = "post_boot_restart_guard.py" if guard is not None else "internal-boot-state-fallback"

    def hold_info(self, name):
        if self.guard is not None:
            try:
                return self.guard.hold_info(name, read_only=self.read_only)
            except Exception:
                return None
        return self.store.is_held(name)

    def attempt_count(self, name):
        if self.guard is not None:
            try:
                return self.guard.attempt_count(name, read_only=self.read_only)
            except Exception:
                return 0
        return len(self.store.attempts(name))

    @staticmethod
    def _denied(reason, hold=None, used=0):
        return {
            "allowed": False,
            "status": "HELD",
            "reason": reason,
            "hold": hold,
            "retry": {"used": used, "remaining": 0},
        }

    def authorize(self, spec):
        if self.read_only:
            return self._denied("read-only-dry-run")
        used = self.attempt_count(spec.name)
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
                decision = self.guard.authorize(spec.name, "post-boot-recovery")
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


def probe_core(spec, root, runner):
    if spec.name == "livestate":
        live = tools_root() / "live-state" / "LIVE_STATE.md"
        try:
            age = (utc_now() - datetime.fromtimestamp(live.stat().st_mtime, timezone.utc)).total_seconds()
        except OSError:
            return {"status": "down", "detail": "live-state-missing"}
        return {"status": "healthy" if age < 24 * 3600 else "down", "detail": "ageSeconds=%d" % age}

    if spec.name == "memsync":
        if not (Path(root) / "scripts" / "memsync.py").is_file():
            return {"status": "down", "detail": "memsync-script-missing"}
        command = (
            "$t=Get-ScheduledTask -TaskName 'GrokDotMemSync' -ErrorAction SilentlyContinue; "
            "$state=if($null -eq $t){'MISSING'}else{[string]$t.State}; "
            "[pscustomobject]@{exists=($null -ne $t);state=$state} | ConvertTo-Json -Compress"
        )
    elif spec.name == "devin-dispatcher":
        command = (
            "$t=Get-ScheduledTask -TaskName 'DevinDispatchWatch' -ErrorAction SilentlyContinue; "
            "$state=if($null -eq $t){'MISSING'}else{[string]$t.State}; "
            "$p=@(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object "
            "{ $_.CommandLine -and $_.CommandLine.IndexOf('devin_dispatch.ps1',[StringComparison]::OrdinalIgnoreCase) -ge 0 "
            "-and $_.CommandLine.IndexOf('-Watch',[StringComparison]::OrdinalIgnoreCase) -ge 0 }); "
            "[pscustomobject]@{state=$state;watchProcesses=$p.Count} | ConvertTo-Json -Compress"
        )
    else:
        return {"status": "unknown", "detail": "core-probe-undefined"}

    try:
        result, payload = _powershell_json(runner, command, 15, root)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "unknown", "detail": exc.__class__.__name__}
    if result.returncode or not isinstance(payload, dict):
        return {"status": "unknown", "detail": "core-probe-unreadable", "exitCode": result.returncode}
    if spec.name == "memsync":
        healthy = payload.get("state") in {"Ready", "Running"}
    else:
        healthy = payload.get("state") in {"Ready", "Running"} or int(payload.get("watchProcesses") or 0) > 0
    return {"status": "healthy" if healthy else "down", "detail": json.dumps(payload, sort_keys=True)}


def probe_oauth(root, runner):
    raw = probe_auth(root, runner)
    raw_status = raw.get("status", "unknown")
    reason = raw.get("reason", "none")
    detail = "oauthStatus=%s;reason=%s" % (raw_status, reason)
    if raw_status == "healthy":
        status = "healthy"
    elif raw_status in {"not_run", "reauth_required", "access_blocked", "transient"}:
        status = "down"
    else:
        status = "unknown"
    return {"status": status, "detail": detail, "raw": raw}


def probe_telegram(root, runner):
    if not TELEGRAM_HEARTBEAT.is_file():
        return {"status": "unknown", "detail": "telegram-heartbeat-probe-missing"}
    store = os.environ.get("GROK_TELEGRAM_STORE_DIR", "").strip()
    if not store:
        local = os.environ.get("LOCALAPPDATA", "").strip()
        store = str(Path(local) / "GrokTelegramBridge") if local else ""
    if not store:
        return {"status": "unknown", "detail": "telegram-store-unknown"}
    run_dir = Path(store) / "run"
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
    if spec.kind == "tcp":
        missing = [port for port in spec.ports if not tcp_open(port)]
        return {"status": "healthy" if not missing else "down", "detail": "closedPorts=%s" % missing}
    if spec.kind.startswith("core-"):
        return probe_core(spec, context["root"], context["runner"])
    if spec.kind == "oauth":
        return probe_oauth(context["root"], context["runner"])
    if spec.kind == "telegram":
        return probe_telegram(context["root"], context["runner"])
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
    return {"status": status, "detail": detail}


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
        script = Path(root) / "scripts" / "vibe_chat_autorefresh.py"
        if not script.is_file():
            return None, 0, "desktop-dev-launcher-missing"
        return [sys.executable, "-B", str(script), "initialize-dev"], 180, None
    if spec.recovery == "core-sweep":
        script = Path(root) / "scripts" / "check_and_autostart_services.ps1"
        if not script.is_file():
            return None, 0, "core-autostart-sweep-missing"
        return [
            windows_shell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(script), "-Headless", "-Quiet",
        ], 180, None
    if spec.recovery == "oauth-run":
        script = Path(root) / "scripts" / "chatgpt_oauth_keepalive.py"
        if not script.is_file():
            return None, 0, "oauth-keepalive-missing"
        return [sys.executable, "-B", str(script), "--run"], 120, None
    if spec.recovery == "telegram-recovery":
        if not TELEGRAM_RECOVERY.is_file():
            return None, 0, "telegram-recovery-launcher-missing"
        return [
            windows_shell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(TELEGRAM_RECOVERY), "-Run",
        ], 150, None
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
    try:
        result = context["runner"](argv, timeout, context["root"])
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


def failure_reason(spec, outcome):
    text = "%s\n%s" % (outcome.get("stdout", ""), outcome.get("stderr", ""))
    lowered = text.lower()
    for part in FATAL_REASON_PARTS:
        if part in lowered:
            return part, True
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


def ensure_stage_specs(stage, specs, context, retry, network, auth, dry_run):
    results = OrderedDict()
    pending = []
    for spec in [item for item in specs if item.stage == stage]:
        before = safe_probe(spec, context)
        result = _base_service_result(spec, before)
        results[spec.name] = result
        if before["status"] == "healthy":
            result["status"] = "ATTACHED"
            result["action"] = "attach-if-alive"
            retry.record_success(spec.name)
            continue

        if spec.kind == "oauth" and before.get("detail"):
            detail = str(before.get("detail")).lower()
            if any(part in detail for part in ("reauth_required", "access_blocked", "invalid_grant", "credential_missing")):
                retry.latch_fatal(spec.name, "oauth-user-or-policy-hold")
                result["status"] = "HELD"
                result["reason"] = "oauth-user-or-policy-hold"
                continue

        hold = retry.hold_info(spec.name)
        if hold:
            result["status"] = "HELD"
            result["hold"] = dict(hold)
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
        group_key = ("dropin-command:" + spec.name) if spec.recovery == "dropin-command" else spec.recovery
        groups.setdefault(group_key, []).append((spec, before, result))

    for _group_key, group in groups.items():
        authorized = []
        for spec, _before, result in group:
            decision = retry.authorize(spec)
            result["retryDecision"] = decision
            if decision.get("allowed") is not True:
                result["status"] = "HELD"
                result["reason"] = decision.get("reason") or decision.get("status") or "restart-not-authorized"
                result["action"] = "bounded-retry-stop"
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
                continue
            if after["status"] == "healthy":
                result["status"] = "RECOVERED"
                result["action"] = "canonical-launcher"
                retry.record_success(spec.name)
                continue
            if outcome.get("exitCode") == 0:
                result["status"] = "START_PENDING"
                result["action"] = "canonical-launcher"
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
    if any(row.get("status") in {"FAILED", "HELD", "RETRY_LIMIT"} for row in results.values()):
        return "PARTIAL"
    if any(row.get("status") in {"START_PENDING", "GATED_NETWORK", "GATED_AUTH"} for row in results.values()):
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
        if status in SUCCESS_STATUSES:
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
):
    """Execute the deterministic DAG and write var/post-boot-recovery/latest.json."""
    state_dir = Path(state_dir)
    root = Path(root)
    runner = runner or run_child
    clock = clock or utc_now
    if specs is None:
        base_specs = tuple(default_specs())
        dropin_specs = load_manifest_dropins(root, base_specs)
        specs = base_specs + dropin_specs
    else:
        specs = tuple(specs)
        dropin_specs = ()
    receipt_path = state_dir / "latest.json"

    with single_instance_lock(state_dir):
        started = clock()
        stages = []
        service_results = OrderedDict()
        store = None
        retry = None
        boot_id = None
        fatal_stage_error = None

        try:
            boot_id = boot_probe() if boot_probe is not None else boot_id_from_windows(runner, root)
            if type(boot_id) is not int or boot_id <= 0:
                raise ValueError("boot-marker-invalid")
            stages.append(stage_row("boot_id", "DONE", {"bootId": boot_id, "source": "LastBootUpTime.UTC.Ticks"}))
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            fatal_stage_error = "boot-id-unavailable:%s" % exc.__class__.__name__
            stages.append(stage_row("boot_id", "BLOCKED", {"error": fatal_stage_error}))

        if fatal_stage_error is None:
            store = RecoveryStore(state_dir, boot_id, now=clock, read_only=dry_run)
            retry = create_retry_controller(root, state_dir, boot_id, store, read_only=dry_run)

            canonical = {
                "desktop_vibe_recovery.py": (root / "scripts" / "desktop_vibe_recovery.py").is_file(),
                "check_and_autostart_services.ps1": (root / "scripts" / "check_and_autostart_services.ps1").is_file(),
                "chatgpt_oauth_keepalive.py": (root / "scripts" / "chatgpt_oauth_keepalive.py").is_file(),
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
            stages.append(stage_row("network_auth", "DONE", {"network": network, "auth": auth}))

            ports = ports_snapshot(specs)
            stages.append(stage_row("locks_ports", "DONE", {
                "singleInstanceLock": "acquired",
                "bootState": str(state_dir / "boot-state.json"),
                "restartGuardState": str(state_dir / "restart-guard-state.json"),
                "retryIntegration": retry.integration,
                "ports": ports,
            }))

            context = {"root": root, "runner": runner, "probe_hook": probe_hook, "clock": clock}
            for stage in ("services", "bridges"):
                rows = ensure_stage_specs(stage, specs, context, retry, network, auth, dry_run)
                service_results.update(rows)
                stages.append(stage_row(stage, stage_status(rows), {
                    "count": len(rows),
                    "statuses": {name: row.get("status") for name, row in rows.items()},
                }))

            health = OrderedDict()
            for spec in specs:
                health[spec.name] = safe_probe(spec, context)
            healthy_count = sum(1 for row in health.values() if row.get("status") == "healthy")
            stages.append(stage_row("health", "DONE" if healthy_count == len(specs) else "PARTIAL", {
                "healthy": healthy_count, "total": len(specs),
                "statuses": {name: row.get("status") for name, row in health.items()},
            }))

            manual = [name for name, row in service_results.items() if row.get("status") in {"HELD", "GATED_AUTH"}]
            waiting = [name for name, row in service_results.items() if row.get("status") in {"START_PENDING", "GATED_NETWORK"}]
            failed = [name for name, row in service_results.items() if row.get("status") == "FAILED"]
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
                "resumeModel": "next-tick-reevaluates-full-dag; no duplicate process launch because attach-if-alive probes run first",
            }))
        else:
            for name in DAG[1:]:
                stages.append(stage_row(name, "SKIPPED", {"reason": fatal_stage_error}))
            network = {"status": "unknown"}
            auth = {"status": "unknown"}

        finished = clock()
        overall = "BLOCKED" if fatal_stage_error else compute_overall(specs, service_results, dry_run)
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
                "bootAware": True,
                "fatalHoldsPreservedAcrossBoot": True,
                "integration": retry.integration if retry is not None else "not-started",
            },
        }
        if retry is not None and not dry_run:
            retry.save()
        atomic_write_json(receipt_path, receipt)
        return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="probe and write only latest.json; never launch or mutate services")
    parser.add_argument("--state-dir", default=str(DEFAULT_STATE_DIR), help="receipt/state directory (default: var/post-boot-recovery)")
    parser.add_argument("--compact", action="store_true", help="print one-line JSON instead of indented JSON")
    args = parser.parse_args(argv)
    try:
        receipt = run_recovery(state_dir=args.state_dir, dry_run=args.dry_run)
    except LockUnavailable:
        payload = {"schemaVersion": SCHEMA, "status": "ALREADY_RUNNING", "reason": "single-instance-lock-held"}
        print(json.dumps(payload, sort_keys=True))
        return 3
    except (OSError, ValueError) as exc:
        payload = {"schemaVersion": SCHEMA, "status": "ERROR", "reason": exc.__class__.__name__}
        print(json.dumps(payload, sort_keys=True))
        return 3
    indent = None if args.compact else 2
    print(json.dumps(receipt, ensure_ascii=True, indent=indent, sort_keys=True))
    return 0 if receipt.get("status") in {"DONE", "DRY_RUN"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
