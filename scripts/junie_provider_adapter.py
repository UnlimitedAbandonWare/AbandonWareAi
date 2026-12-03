#!/usr/bin/env python3
"""Junie Lite CLI provider adapter over demo-1's central_exec_coordinator."""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import junie_free_policy as policy  # noqa: E402

COORD_SCRIPT = SCRIPT_DIR / "central_exec_coordinator.py"
DEFAULT_STORE = REPO_ROOT / "var" / "central-coord"
DEFAULT_RUNS_DIR = REPO_ROOT / "var" / "junie-runs"
ROLES_PATH = REPO_ROOT / "configs" / "agent-roles.yaml"
DEFAULT_MAX_STEPS = 30
DEFAULT_TIMEOUT_SEC = 300
MIN_FREE_RAM_GB = 4.0
MAX_CPU_PCT = 87.0
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_INPROC_LOCK = threading.Lock()
_INPROC_ACTIVE: dict[str, int] = {}
_INPROC_GATE_LOCKS: dict[str, threading.Lock] = {}
_KERNEL32_MUTEX_API = None


def _win_kernel32():
    global _KERNEL32_MUTEX_API
    if _KERNEL32_MUTEX_API is None:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        k32.CreateMutexW.restype = wintypes.HANDLE
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.ReleaseMutex.argtypes = [wintypes.HANDLE]
        k32.ReleaseMutex.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        _KERNEL32_MUTEX_API = k32
    return _KERNEL32_MUTEX_API


def _unlink_with_retry(path: Path, attempts: int = 25, delay_sec: float = 0.005) -> bool:
    for _ in range(max(1, attempts)):
        try:
            path.unlink(missing_ok=True)
            return True
        except PermissionError:
            time.sleep(delay_sec)
        except OSError:
            return not path.exists()
    return not path.exists()


def _pid_is_alive(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            code = ctypes.c_uint(0)
            if k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return code.value == 259  # STILL_ACTIVE
            return True
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _resolve_slots_dir(roles_root: Path, inproc_key: str) -> Path:
    """Bind all direct-run processes for one repo root to a single deterministic slot directory."""
    del roles_root
    key_hash = hashlib.sha256(inproc_key.encode("utf-8")).hexdigest()[:16]
    slots_dir = Path(tempfile.gettempdir()) / "awx-junie-slots" / key_hash
    slots_dir.mkdir(parents=True, exist_ok=True)
    return slots_dir


def _probe_stale_meta(target_path: Path, now_epoch: float) -> tuple[str, bool]:
    try:
        meta = json.loads(target_path.read_text(encoding="utf-8", errors="replace"))
        tok = str(meta.get("token") or "")
        owner_pid = int(meta.get("pid") or 0)
        exp_ep = float(meta.get("expiresEpoch") or 0.0)
        stale = (exp_ep > 0 and now_epoch >= exp_ep) or (
            owner_pid > 0 and owner_pid != os.getpid() and not _pid_is_alive(owner_pid)
        )
        return tok, stale
    except (OSError, ValueError, TypeError):
        try:
            st = target_path.stat()
            if st.st_size == 0 and (now_epoch - st.st_mtime) > 1.0:
                return f"empty-{st.st_mtime}", True
        except OSError:
            pass
        return "", False


class _SlotGate:
    """Exclusive OS-kernel mutex + per-directory thread lock (no stale-gate file deletion)."""

    def __init__(self, slots_dir: Path, timeout_sec: float = 5.0) -> None:
        self.slots_dir = slots_dir
        self.timeout_sec = timeout_sec
        self.dir_hash = hashlib.sha256(str(slots_dir.resolve()).lower().encode("utf-8")).hexdigest()[:24]
        self.mutex_name = f"Local\\AWXJunieSlotGate_{self.dir_hash}"
        self._inproc_lock: threading.Lock | None = None
        self._handle: int | None = None
        self._posix_fh = None
        self.acquired = False

    def __enter__(self) -> bool:
        deadline = time.monotonic() + max(0.05, float(self.timeout_sec))
        with _INPROC_LOCK:
            gate_lock = _INPROC_GATE_LOCKS.setdefault(self.dir_hash, threading.Lock())
        if not gate_lock.acquire(timeout=max(0.05, deadline - time.monotonic())):
            return False
        self._inproc_lock = gate_lock
        try:
            if os.name == "nt":
                k32 = _win_kernel32()
                handle = k32.CreateMutexW(None, False, self.mutex_name)
                if not handle:
                    gate_lock.release()
                    self._inproc_lock = None
                    return False
                wait_ms = max(0, int((deadline - time.monotonic()) * 1000))
                rc = k32.WaitForSingleObject(handle, wait_ms)
                if rc in (0x00000000, 0x00000080):  # WAIT_OBJECT_0 / WAIT_ABANDONED
                    self._handle = int(handle)
                    self.acquired = True
                    return True
                k32.CloseHandle(handle)
                gate_lock.release()
                self._inproc_lock = None
                return False

            import fcntl

            mutex_path = self.slots_dir / ".gate.mutex"
            fh = mutex_path.open("a+", encoding="utf-8")
            while time.monotonic() < deadline:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self._posix_fh = fh
                    self.acquired = True
                    return True
                except BlockingIOError:
                    time.sleep(0.01)
            fh.close()
            gate_lock.release()
            self._inproc_lock = None
            return False
        except OSError:
            if self._posix_fh is not None:
                try:
                    self._posix_fh.close()
                except OSError:
                    pass
                self._posix_fh = None
            if self._inproc_lock is not None:
                self._inproc_lock.release()
                self._inproc_lock = None
            return False

    def __exit__(self, *args: object) -> None:
        if not self.acquired:
            return
        try:
            if os.name == "nt" and self._handle is not None:
                k32 = _win_kernel32()
                try:
                    k32.ReleaseMutex(self._handle)
                finally:
                    k32.CloseHandle(self._handle)
                self._handle = None
            elif self._posix_fh is not None:
                import fcntl

                try:
                    fcntl.flock(self._posix_fh.fileno(), fcntl.LOCK_UN)
                finally:
                    self._posix_fh.close()
                self._posix_fh = None
        finally:
            self.acquired = False
            if self._inproc_lock is not None:
                self._inproc_lock.release()
                self._inproc_lock = None


def _slot_is_stale(slot_path: Path, now_epoch: float) -> bool:
    _, stale = _probe_stale_meta(slot_path, now_epoch)
    return stale


def _acquire_concurrency_slot(
    store: Path,
    roles_root: Path,
    *,
    cap: int,
    worker: str,
    run_id: str,
    ttl_sec: int,
) -> dict[str, object] | None:
    del store  # Enforce a single canonical slot ceiling per roles_root across callers.
    inproc_key = str(roles_root.resolve()).lower()
    with _INPROC_LOCK:
        cur = _INPROC_ACTIVE.get(inproc_key, 0)
        if cur >= cap:
            return None
        _INPROC_ACTIVE[inproc_key] = cur + 1

    token = f"{os.getpid()}-{uuid.uuid4().hex[:10]}"
    now_epoch = time.time()
    expires_epoch = now_epoch + max(60, int(ttl_sec))
    payload = json.dumps({
        "token": token,
        "pid": os.getpid(),
        "worker": worker,
        "runId": run_id,
        "acquiredEpoch": now_epoch,
        "expiresEpoch": expires_epoch,
    })
    try:
        slots_dir = _resolve_slots_dir(roles_root, inproc_key)
        with _SlotGate(slots_dir) as entered:
            if entered:
                for idx in range(cap):
                    slot_path = slots_dir / f"slot-{idx}.lock"
                    if slot_path.exists():
                        if not _slot_is_stale(slot_path, now_epoch):
                            continue
                        if not _unlink_with_retry(slot_path):
                            continue
                    try:
                        with slot_path.open("x", encoding="utf-8") as fh:
                            fh.write(payload)
                            fh.flush()
                        return {"inprocKey": inproc_key, "slotPath": slot_path, "slotsDir": slots_dir, "token": token}
                    except FileExistsError:
                        continue
    except OSError:
        pass

    with _INPROC_LOCK:
        rem = max(0, _INPROC_ACTIVE.get(inproc_key, 1) - 1)
        if rem:
            _INPROC_ACTIVE[inproc_key] = rem
        else:
            _INPROC_ACTIVE.pop(inproc_key, None)
    return None


def _release_concurrency_slot(slot: dict[str, object] | None) -> None:
    if not slot:
        return
    slot_path = slot.get("slotPath")
    slots_dir = slot.get("slotsDir")
    token = slot.get("token")
    if isinstance(slot_path, Path) and isinstance(slots_dir, Path):
        try:
            with _SlotGate(slots_dir, timeout_sec=5.0) as entered:
                if entered and slot_path.is_file():
                    meta = json.loads(slot_path.read_text(encoding="utf-8", errors="replace"))
                    if meta.get("token") == token:
                        removed = _unlink_with_retry(slot_path)
                        if not removed and slot_path.is_file():
                            try:
                                meta["expiresEpoch"] = 1.0
                                meta["pid"] = 0
                                slot_path.write_text(json.dumps(meta), encoding="utf-8")
                            except OSError:
                                pass
        except (OSError, ValueError):
            pass
    inproc_key = str(slot.get("inprocKey") or "")
    if inproc_key:
        with _INPROC_LOCK:
            rem = max(0, _INPROC_ACTIVE.get(inproc_key, 1) - 1)
            if rem:
                _INPROC_ACTIVE[inproc_key] = rem
            else:
                _INPROC_ACTIVE.pop(inproc_key, None)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_id(raw: str, prefix: str = "junie") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._:-]+", "-", str(raw or "").strip()).strip("-.")
    if not cleaned or not re.match(r"^[A-Za-z0-9]", cleaned):
        cleaned = f"{prefix}-{uuid.uuid4().hex[:8]}"
    return cleaned[:64].rstrip("-.")


def _norm_rel_path(raw: str, root: Path) -> str:
    text = str(raw or "").strip().replace("\\", "/")
    if not text:
        raise ValueError("empty_path")
    p = Path(text)
    if p.is_absolute():
        rel = p.resolve().relative_to(root.resolve()).as_posix()
    else:
        parts = [part for part in text.split("/") if part not in ("", ".")]
        if not parts or any(part == ".." for part in parts):
            raise ValueError(f"invalid_rel_path:{raw}")
        rel = "/".join(parts)
    if re.search(r'(?i)(^|/)\.git(/|$)|(^|/)\.env|\.pem$|\.key$', rel):
        raise ValueError(f"forbidden_path:{rel}")
    return rel


def _sha256_file(path: Path) -> str | None:
    if not path.is_file() or path.is_symlink():
        return None
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _snapshot_hashes(root: Path, rel_paths: list[str]) -> dict[str, str | None]:
    return {rel: _sha256_file(root / rel) for rel in rel_paths}


def read_roles_config(root: Path = REPO_ROOT) -> dict[str, object]:
    """Read junie_lite_* settings from configs/agent-roles.yaml without requiring PyYAML."""
    cfg_path = root / "configs" / "agent-roles.yaml"
    result: dict[str, object] = {
        "exists": cfg_path.is_file(),
        "path": str(cfg_path),
        "enabled": False,
        "maxConcurrent": 1,
        "billingGuard": "free_jetbrains_account_only",
        "policyRecheckKst": policy.POLICY_RECHECK_UNTIL_KST,
        "fallbackOnDevinPressure": True,
        "executorPrimary": "devin",
    }
    if not cfg_path.is_file():
        return result
    raw = cfg_path.read_text(encoding="utf-8-sig", errors="replace")
    if m := re.search(r"(?m)^\s*executor_primary\s*:\s*([A-Za-z0-9._-]+)", raw):
        result["executorPrimary"] = m.group(1)
    if m := re.search(r"(?m)^\s*junie_lite_enabled\s*:\s*(true|false)\b", raw, re.I):
        result["enabled"] = m.group(1).lower() == "true"
    if m := re.search(r"(?m)^\s*junie_lite_max_concurrent\s*:\s*(\d+)\b", raw):
        result["maxConcurrent"] = max(1, min(5, int(m.group(1))))
    if m := re.search(r"(?m)^\s*junie_lite_billing_guard\s*:\s*([A-Za-z0-9._-]+)", raw):
        result["billingGuard"] = m.group(1)
    if m := re.search(r"(?m)^\s*junie_lite_policy_recheck_kst\s*:\s*[\"']?([^\"'\r\n#]+)", raw):
        result["policyRecheckKst"] = m.group(1).strip()
    if m := re.search(r"(?m)^\s*junie_lite_fallback_on_devin_pressure\s*:\s*(true|false)\b", raw, re.I):
        result["fallbackOnDevinPressure"] = m.group(1).lower() == "true"
    return result


def toggle_roles_config(
    *,
    enable: bool | None = None,
    max_concurrent: int | None = None,
    root: Path = REPO_ROOT,
) -> dict[str, object]:
    """Atomically update only junie_lite_enabled / junie_lite_max_concurrent in agent-roles.yaml."""
    cfg_path = root / "configs" / "agent-roles.yaml"
    if not cfg_path.is_file():
        return {"ok": False, "reason": "agent_roles_missing", "path": str(cfg_path)}
    text = cfg_path.read_text(encoding="utf-8")
    if enable is not None:
        val = "true" if enable else "false"
        if re.search(r"(?m)^\s*junie_lite_enabled\s*:", text):
            text = re.sub(r"(?m)^(\s*junie_lite_enabled\s*:\s*)(?:true|false)\b", rf"\g<1>{val}", text, count=1)
        else:
            if not text.endswith("\n"):
                text += "\n"
            text += f"junie_lite_enabled: {val}\n"
    if max_concurrent is not None:
        clamped = max(1, min(5, int(max_concurrent)))
        if re.search(r"(?m)^\s*junie_lite_max_concurrent\s*:", text):
            text = re.sub(r"(?m)^(\s*junie_lite_max_concurrent\s*:\s*)\d+\b", rf"\g<1>{clamped}", text, count=1)
        else:
            if not text.endswith("\n"):
                text += "\n"
            text += f"junie_lite_max_concurrent: {clamped}\n"
    fd, tmp_name = tempfile.mkstemp(dir=str(cfg_path.parent), prefix=".agent-roles.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp_name, cfg_path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
    updated = read_roles_config(root)
    return {"ok": True, **updated}


def resolve_junie_exe() -> Path | None:
    """Resolve native junie.exe (preferred over junie.bat) or PATH shim."""
    env_override = os.environ.get("JUNIE_EXE", "").strip()
    if env_override and Path(env_override).is_file():
        return Path(env_override).resolve()
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    data_dir = Path(os.environ.get("JUNIE_DATA") or (home / ".local/share/junie"))
    current_file = data_dir / "current"
    try:
        if current_file.is_file():
            ver = current_file.read_text(encoding="utf-8").strip()
            if ver:
                exe = data_dir / "versions" / ver / "junie/junie.exe"
                if exe.is_file():
                    return exe.resolve()
    except OSError:
        pass
    for cand in (home / ".local/bin/junie.exe", home / ".local/bin/junie.bat", home / ".local/bin/junie"):
        if cand.is_file():
            return cand.resolve()
    found = shutil.which("junie")
    return Path(found).resolve() if found else None


def get_free_ram_gb() -> float:
    if os.name == "nt":
        class _MemStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_uint32),
                ("dwMemoryLoad", ctypes.c_uint32),
                ("ullTotalPhys", ctypes.c_uint64),
                ("ullAvailPhys", ctypes.c_uint64),
                ("ullTotalPageFile", ctypes.c_uint64),
                ("ullAvailPageFile", ctypes.c_uint64),
                ("ullTotalVirtual", ctypes.c_uint64),
                ("ullAvailVirtual", ctypes.c_uint64),
                ("sullAvailExtendedVirtual", ctypes.c_uint64),
            ]
        st = _MemStatus()
        st.dwLength = ctypes.sizeof(_MemStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return round(st.ullAvailPhys / (1024 ** 3), 2)
    return 16.0


def get_cpu_pct() -> float:
    if os.name == "nt":
        samples: list[float] = []
        for idx in range(2):
            try:
                proc = subprocess.run(
                    ["powershell", "-NoProfile", "-Command",
                     "(Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average"],
                    capture_output=True, text=True, timeout=5, creationflags=_CREATE_NO_WINDOW,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    samples.append(float(proc.stdout.strip()))
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
            if idx == 0:
                time.sleep(0.4)
        if samples:
            return round(sum(samples) / len(samples), 1)
    return 0.0


def count_active_junie_processes() -> int:
    if os.name == "nt":
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "@(Get-CimInstance Win32_Process -Filter \"Name='junie.exe'\" -ErrorAction SilentlyContinue).Count"],
                capture_output=True, text=True, timeout=5, creationflags=_CREATE_NO_WINDOW,
            )
            if proc.returncode == 0 and proc.stdout.strip().isdigit():
                return int(proc.stdout.strip())
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return 0


def _coord_cmd(
    action: str,
    store: Path,
    *,
    worker: str,
    paths: list[str] | None = None,
    run_id: str | None = None,
    claim_gen: int | None = None,
    ttl_sec: int = 900,
) -> dict[str, object]:
    argv = [sys.executable, "-B", str(COORD_SCRIPT), action, "--store", str(store), "--worker", worker]
    for p in paths or []:
        argv.extend(["--path", p])
    if action == "claim-edit":
        argv.extend(["--ttl-sec", str(ttl_sec)])
    if run_id:
        argv.extend(["--run-id", run_id])
    if claim_gen is not None:
        argv.extend(["--claim-gen", str(claim_gen)])
    try:
        proc = subprocess.run(
            argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, creationflags=_CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "status": "error", "reason": f"coord_{type(exc).__name__}"}
    out = (proc.stdout or "").strip()
    try:
        doc = json.loads(out)
        if isinstance(doc, dict):
            doc.setdefault("exit", proc.returncode)
            return doc
    except ValueError:
        pass
    return {"ok": proc.returncode == 0, "status": "error" if proc.returncode else "ok", "exit": proc.returncode}


def probe_status(root: Path = REPO_ROOT) -> dict[str, object]:
    exe = resolve_junie_exe()
    version = None
    if exe is not None:
        try:
            proc = subprocess.run(
                [str(exe), "--version"], input="", capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=10, creationflags=_CREATE_NO_WINDOW,
            )
            if proc.returncode == 0:
                lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
                version = lines[-1] if lines else "unknown"
        except (OSError, subprocess.SubprocessError):
            version = None
    roles = read_roles_config(root)
    sanitized_env = policy.sanitized_junie_env(os.environ)
    pol = policy.check_free_tier_policy(
        requested_tier=policy.JUNIE_FREE_TIER,
        model_arg=policy.JUNIE_FREE_TIER,
        env=sanitized_env,
        policy_recheck_kst=str(roles["policyRecheckKst"]),
    )
    return {
        "ok": True,
        "installed": exe is not None and version is not None,
        "exePath": str(exe) if exe else None,
        "version": version,
        "rolesEnabled": bool(roles["enabled"]),
        "maxConcurrent": int(roles["maxConcurrent"]),
        "policyCheck": pol,
        "activeProcesses": count_active_junie_processes(),
        "ramFreeGb": get_free_ram_gb(),
        "cpuPct": get_cpu_pct(),
    }


def _load_junie_json_with_meta(json_out_path: Path, stdout_text: str) -> tuple[dict | None, bool]:
    if json_out_path.is_file():
        try:
            raw = json_out_path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            raw = ""
        if raw.strip():
            doc, dup_key = policy.parse_strict_junie_json(raw)
            if dup_key:
                return None, True
            return (dict(doc) if isinstance(doc, dict) else None), False
    last_doc: dict | None = None
    for doc, dup_key in policy.iter_strict_json_objects(stdout_text):
        if dup_key:
            return None, True
        if isinstance(doc, dict):
            last_doc = doc
    return last_doc, False


def _parse_junie_json(json_out_path: Path, stdout_text: str) -> dict | None:
    return _load_junie_json_with_meta(json_out_path, stdout_text)[0]


def _write_redacted_receipt(out_dir: Path, payload: dict[str, object]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    receipt_path = out_dir / "junie-receipt.json"
    trimmed = dict(payload)
    if isinstance(trimmed.get("resultExcerpt"), str):
        trimmed["resultExcerpt"] = policy.redact_junie_text(trimmed["resultExcerpt"])[:500]
    encoded = json.dumps(trimmed, ensure_ascii=False, indent=2)
    while len(encoded.encode("utf-8")) > 2350 and trimmed.get("resultExcerpt"):
        trimmed["resultExcerpt"] = str(trimmed["resultExcerpt"])[:-80]
        encoded = json.dumps(trimmed, ensure_ascii=False, indent=2)
    receipt_path.write_text(encoded + "\n", encoding="utf-8")
    return receipt_path


def recommend_route(
    task: dict[str, object],
    *,
    project: Path = REPO_ROOT,
    devin_state: dict[str, object] | None = None,
) -> dict[str, object]:
    """Evaluate provider routing via devin_orch_router using live roles/policy/status."""
    import devin_orch_router as router

    project = project.resolve()
    roles_root = project if (project / "configs" / "agent-roles.yaml").is_file() else REPO_ROOT
    roles = read_roles_config(roles_root)
    st = probe_status(project)
    cfg_ok = bool(policy.check_junie_config_files(project=project)["ok"])
    pol_ok = bool((st.get("policyCheck") or {}).get("ok"))
    junie_state = {
        "available": bool(st.get("installed") and roles["enabled"] and pol_ok and cfg_ok),
        "ok": bool(pol_ok and cfg_ok),
        "healthy": bool(cfg_ok and pol_ok),
    }
    roles_cfg = {
        "junie_lite_enabled": bool(roles["enabled"]),
        "junie_lite_fallback_on_devin_pressure": bool(roles["fallbackOnDevinPressure"]),
    }
    return router.recommend_provider_route(
        dict(task),
        roles_config=roles_cfg,
        devin_state=devin_state or {},
        junie_state=junie_state,
    )


def run_task(
    *,
    task: str,
    project: Path = REPO_ROOT,
    access: str = "read-only",
    allowed_paths: list[str] | None = None,
    worker: str = "",
    max_steps: int = DEFAULT_MAX_STEPS,
    timeout: int = DEFAULT_TIMEOUT_SEC,
    cache_dir: Path | None = None,
    session_id: str = "",
    resume: bool = False,
    fork_session: bool = False,
    allowed_tools: str = "",
    model_arg: str = policy.JUNIE_FREE_TIER,
    extra_args: list[str] | None = None,
    out_dir: Path | None = None,
    store: Path = DEFAULT_STORE,
    dry_run: bool = False,
    task_class: str = "",
    difficulty: str = "",
) -> dict[str, object]:
    project = project.resolve()
    access_norm = "read-only" if str(access).lower().startswith("read") else "edit"
    wid = _safe_id(worker or f"junie-{uuid.uuid4().hex[:8]}")
    run_id = f"junie-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    run_dir = (out_dir or (DEFAULT_RUNS_DIR / run_id)).resolve()
    roles_root = project if (project / "configs" / "agent-roles.yaml").is_file() else REPO_ROOT
    roles = read_roles_config(roles_root)

    # Check stripped env, explicit CLI/model guards, and BYOK config files first (billing protection).
    stripped_vars = sorted(k for k in os.environ if k not in policy.sanitized_junie_env(os.environ))
    clean_env = policy.sanitized_junie_env(os.environ)
    pol = policy.check_free_tier_policy(
        requested_tier=policy.JUNIE_FREE_TIER,
        model_arg=model_arg or policy.JUNIE_FREE_TIER,
        extra_args=tuple(extra_args or ()),
        env=clean_env,
        policy_recheck_kst=str(roles["policyRecheckKst"]),
    )
    if not pol["ok"]:
        billing_risk = str(pol["reason"]) not in ("policy_recheck_required", "invalid_policy_time")
        return {
            "ok": False, "runId": run_id, "worker": wid, "reason": str(pol["reason"]),
            "policyCheck": pol, "billingRisk": billing_risk, "providerAttempts": 0, "retrySafe": False,
        }

    cfg_check = policy.check_junie_config_files(project=project)
    if not cfg_check["ok"]:
        return {
            "ok": False, "runId": run_id, "worker": wid, "reason": str(cfg_check["reason"]),
            "configCheck": cfg_check, "billingRisk": True, "providerAttempts": 0, "retrySafe": False,
        }

    if not dry_run and not roles["enabled"]:
        return {
            "ok": False, "runId": run_id, "worker": wid, "reason": "junie_disabled",
            "rolesEnabled": False, "providerAttempts": 0, "retrySafe": False,
        }

    norm_paths: list[str] = []
    if access_norm == "edit":
        raw_paths = list(allowed_paths or [])
        if not raw_paths:
            return {"ok": False, "runId": run_id, "worker": wid, "reason": "allowed_paths_required_for_edit", "providerAttempts": 0}
        try:
            norm_paths = sorted({_norm_rel_path(p, project) for p in raw_paths})
        except ValueError as exc:
            return {"ok": False, "runId": run_id, "worker": wid, "reason": f"invalid_path:{exc}", "providerAttempts": 0}

    if (task_class or difficulty) and not dry_run:
        rec = recommend_route(
            {"task_class": task_class, "difficulty": difficulty, "goal": task, "allowed_paths": norm_paths},
            project=project,
        )
        if rec.get("provider") != "junie-lite":
            return {
                "ok": False, "runId": run_id, "worker": wid,
                "reason": f"router_declined:{rec.get('provider')}",
                "route": rec, "providerAttempts": 0, "retrySafe": False,
            }

    exe = resolve_junie_exe()
    if exe is None and not dry_run:
        return {"ok": False, "runId": run_id, "worker": wid, "reason": "junie_cli_missing", "providerAttempts": 0}

    json_out_file = run_dir / "junie-output.json"
    cmd = [
        str(exe or "junie.exe"),
        "--model", str(pol["modelArg"]),
        "--project", str(project),
        "--model-default-locations", "false",
        "--agent-default-location", "false",
        "--skip-update-check",
        "--output-format", "json",
        "--json-output-file", str(json_out_file),
        "--log-prompt-usage",
        "--max-steps", str(max(1, int(max_steps))),
    ]
    if cache_dir is not None:
        cmd.extend(["--cache-dir", str(cache_dir)])
    if session_id:
        cmd.extend(["--session-id", session_id])
    if resume:
        cmd.append("--resume")
    if fork_session:
        cmd.append("--fork-session")
    if allowed_tools.strip():
        cmd.extend(["--allowed-tools", allowed_tools.strip()])
    if extra_args:
        cmd.extend(extra_args)
    cmd.extend(["--task", task])

    if dry_run:
        return {
            "ok": True, "dryRun": True, "runId": run_id, "worker": wid,
            "access": access_norm, "allowedPaths": norm_paths, "requestedTier": policy.JUNIE_FREE_TIER,
            "observedModels": [], "strippedEnvVars": stripped_vars, "command": cmd[:-1] + ["--task", "<redacted>"],
        }

    cap = max(1, min(5, int(roles["maxConcurrent"])))
    slot = _acquire_concurrency_slot(
        store, roles_root, cap=cap, worker=wid, run_id=run_id, ttl_sec=max(120, int(timeout) + 60),
    )
    if slot is None:
        return {
            "ok": False, "runId": run_id, "worker": wid, "reason": "concurrency_cap_reached",
            "maxConcurrent": cap, "providerAttempts": 0, "retrySafe": False,
        }

    t0 = time.monotonic()
    exit_code: int | None = None
    stdout_text = ""
    stderr_text = ""
    pre_hashes: dict[str, str | None] = {}
    post_hashes: dict[str, str | None] = {}
    try:
        run_dir.mkdir(parents=True, exist_ok=True)
        claim_info = None
        if access_norm == "edit":
            claim_res = _coord_cmd("claim-edit", store, worker=wid, paths=norm_paths, ttl_sec=max(300, int(timeout) + 60))
            if claim_res.get("status") != "claimed":
                return {
                    "ok": False, "runId": run_id, "worker": wid, "reason": "claim_conflict",
                    "claim": claim_res, "allowedPaths": norm_paths, "providerAttempts": 0,
                }
            claim_info = claim_res.get("claim") if isinstance(claim_res.get("claim"), dict) else {}

        try:
            # Capture preimages while holding the central edit claim so no concurrent writer alters the baseline.
            if access_norm == "edit":
                pre_hashes = _snapshot_hashes(project, norm_paths)
            # IMPORTANT: pass input="" (empty EOF pipe), NEVER DEVNULL, to avoid Windows Java available0 IOException.
            proc = subprocess.run(
                cmd, cwd=str(project), input="", capture_output=True, text=True,
                encoding="utf-8", errors="replace", env=clean_env, timeout=max(5, int(timeout)),
                creationflags=_CREATE_NO_WINDOW,
            )
            exit_code = proc.returncode
            stdout_text = proc.stdout or ""
            stderr_text = proc.stderr or ""
        except subprocess.TimeoutExpired as exc:
            exit_code = None
            stdout_text = exc.stdout if isinstance(exc.stdout, str) else ""
            stderr_text = exc.stderr if isinstance(exc.stderr, str) else ""
        except OSError as exc:
            exit_code = 1
            stderr_text = f"spawn_error:{type(exc).__name__}"
        finally:
            # Capture postimages BEFORE releasing the central edit claim.
            if access_norm == "edit":
                post_hashes = _snapshot_hashes(project, norm_paths)
            if access_norm == "edit" and claim_info is not None:
                _coord_cmd(
                    "release-edit", store, worker=wid,
                    run_id=claim_info.get("runId"), claim_gen=claim_info.get("generation"),
                )
    finally:
        _release_concurrency_slot(slot)
    duration_ms = int((time.monotonic() - t0) * 1000)

    (run_dir / "stdout.txt").write_text(policy.redact_junie_text(stdout_text), encoding="utf-8")
    (run_dir / "stderr.txt").write_text(policy.redact_junie_text(stderr_text), encoding="utf-8")

    json_doc, json_dup_key = _load_junie_json_with_meta(json_out_file, stdout_text)
    classification = policy.classify_junie_outcome(exit_code, stdout_text, stderr_text, json_doc)
    telemetry = policy.extract_junie_telemetry(json_doc)
    if json_dup_key:
        classification["outcome"] = "EXECUTION_FAILED"
        classification["retrySafe"] = False
        classification["billingRisk"] = True
        classification["summaryReason"] = "billing_risk_detected"
    elif exit_code == 0 and classification["outcome"] == "OK":
        tel_check = policy.validate_junie_execution_telemetry(json_doc)
        if not tel_check["ok"]:
            classification["outcome"] = "EXECUTION_FAILED"
            classification["retrySafe"] = False
            classification["billingRisk"] = bool(classification["billingRisk"] or tel_check["billingRisk"])
            classification["summaryReason"] = str(tel_check["reason"])
    changed_files = [
        {"path": p, "preSha256": pre_hashes.get(p), "postSha256": post_hashes.get(p)}
        for p in norm_paths if pre_hashes.get(p) != post_hashes.get(p)
    ]

    result_text = ""
    if isinstance(json_doc, dict) and isinstance(json_doc.get("result"), str):
        result_text = json_doc["result"]

    ok = (
        classification["outcome"] == "OK"
        and not classification["billingRisk"]
        and exit_code == 0
    )
    receipt = {
        "schema": "awx.junie-receipt.v1",
        "ok": ok,
        "runId": run_id,
        "worker": wid,
        "timestampUtc": _utc_now(),
        "access": access_norm,
        "allowedPaths": norm_paths,
        "requestedTier": policy.JUNIE_FREE_TIER,
        "observedModels": telemetry["observedModels"],
        "sessionId": telemetry["sessionId"],
        "totalCost": telemetry["totalCost"],
        "calls": telemetry["calls"],
        "inputTokens": telemetry["inputTokens"],
        "outputTokens": telemetry["outputTokens"],
        "exitCode": exit_code,
        "durationMs": duration_ms,
        "outcome": classification["outcome"],
        "retrySafe": classification["retrySafe"],
        "billingRisk": classification["billingRisk"],
        "reason": classification["summaryReason"],
        "changedFiles": changed_files,
        "strippedEnvVars": stripped_vars,
        "resultExcerpt": result_text[:500],
    }
    receipt_path = _write_redacted_receipt(run_dir, receipt)
    receipt["receiptPath"] = str(receipt_path)
    receipt["runDir"] = str(run_dir)
    return receipt


def _paths_overlap(a: str, b: str) -> bool:
    al, bl = a.lower().rstrip("/"), b.lower().rstrip("/")
    return al == bl or al.startswith(bl + "/") or bl.startswith(al + "/")


def run_parallel_tasks(
    tasks: list[dict[str, object]],
    *,
    concurrency: int = 1,
    project: Path = REPO_ROOT,
    store: Path = DEFAULT_STORE,
    out_dir: Path | None = None,
    dry_run: bool = False,
    default_max_steps: int = DEFAULT_MAX_STEPS,
    default_timeout: int = DEFAULT_TIMEOUT_SEC,
) -> dict[str, object]:
    project = project.resolve()
    roles_root = project if (project / "configs" / "agent-roles.yaml").is_file() else REPO_ROOT
    roles = read_roles_config(roles_root)
    if not dry_run and not roles["enabled"]:
        return {
            "ok": False, "reason": "junie_disabled", "rolesEnabled": False,
            "concurrency": 0, "totalTasks": len(tasks), "executed": 0, "succeeded": 0,
            "haltedReason": "junie_disabled", "results": [],
        }
    batch_pol = policy.check_free_tier_policy(
        env=policy.sanitized_junie_env(os.environ),
        policy_recheck_kst=str(roles["policyRecheckKst"]),
    )
    if not dry_run and not batch_pol["ok"]:
        return {
            "ok": False, "reason": str(batch_pol["reason"]),
            "concurrency": 0, "totalTasks": len(tasks), "executed": 0, "succeeded": 0,
            "haltedReason": str(batch_pol["reason"]), "results": [],
        }
    cap = max(1, min(5, int(roles["maxConcurrent"])))
    req_conc = int(concurrency)
    if not dry_run and req_conc > cap:
        return {
            "ok": False, "reason": "concurrency_exceeds_cap",
            "requestedConcurrency": req_conc, "maxConcurrent": cap,
            "concurrency": cap, "totalTasks": len(tasks), "executed": 0, "succeeded": 0,
            "haltedReason": "concurrency_exceeds_cap", "results": [],
        }
    conc = max(1, req_conc)
    batch_id = f"junie-batch-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    batch_dir = (out_dir or (DEFAULT_RUNS_DIR / batch_id)).resolve()

    # Output and cache paths must stay distinct across waves and on Windows.
    worker_ids = [_safe_id(str(task.get("worker") or f"w{idx + 1}")) for idx, task in enumerate(tasks)]
    if len({worker.casefold() for worker in worker_ids}) != len(worker_ids):
        return {"ok": False, "reason": "duplicate_worker_id", "executed": 0, "results": []}

    # Validate disjointness across all edit tasks before starting anything.
    claimed_edits: list[tuple[str, str]] = []
    for idx, (t, wid) in enumerate(zip(tasks, worker_ids)):
        acc = "read-only" if str(t.get("access") or "read-only").lower().startswith("read") else "edit"
        if acc != "edit":
            continue
        paths = t.get("allowed_paths") or []
        if not isinstance(paths, list) or not paths:
            return {"ok": False, "reason": f"task[{idx}]_edit_requires_allowed_paths"}
        for raw_p in paths:
            rel = _norm_rel_path(str(raw_p), project)
            for prev_w, prev_p in claimed_edits:
                if _paths_overlap(rel, prev_p):
                    return {"ok": False, "reason": "scope_overlap", "workers": [prev_w, wid], "path": rel}
            claimed_edits.append((wid, rel))

    ram_gb = get_free_ram_gb()
    cpu_pct = get_cpu_pct()
    if not dry_run and (ram_gb < MIN_FREE_RAM_GB or cpu_pct >= MAX_CPU_PCT):
        return {
            "ok": False, "reason": "host_headroom_exceeded",
            "ramFreeGb": ram_gb, "cpuPct": cpu_pct, "results": [],
        }

    non_retryable = {
        "AUTH_REQUIRED", "AUTH_FAILED_401", "ACCESS_DENIED_403",
        "RATE_LIMITED_429", "CAPACITY_EXHAUSTED", "HEADLESS_FREE_AUTH_UNSUPPORTED",
    }
    halt_reasons = {
        "junie_disabled", "junie_cli_missing", "blocked_junie_config_byok",
        "blocked_junie_config_model", "blocked_junie_config_format",
        "unparseable_junie_config", "policy_recheck_required", "missing_usage_telemetry",
    }
    results: list[dict[str, object]] = []
    halted_reason = ""
    t0 = time.monotonic()

    # Execute in waves of size `conc` so any 429/capacity/auth failure halts remaining waves immediately.
    for start in range(0, len(tasks), conc):
        if halted_reason:
            break
        wave = tasks[start:start + conc]
        with ThreadPoolExecutor(max_workers=conc) as pool:
            futs = []
            for t, wid in zip(wave, worker_ids[start:start + conc]):
                w_dir = batch_dir / wid
                w_cache = w_dir / "cache"
                futs.append((wid, pool.submit(
                    run_task,
                    task=str(t.get("task") or ""),
                    project=project,
                    access=str(t.get("access") or "read-only"),
                    allowed_paths=list(t.get("allowed_paths") or []),
                    worker=wid,
                    max_steps=int(t.get("max_steps") or default_max_steps),
                    timeout=int(t.get("timeout") or default_timeout),
                    cache_dir=w_cache,
                    allowed_tools=str(t.get("allowed_tools") or ""),
                    out_dir=w_dir,
                    store=store,
                    dry_run=dry_run,
                    task_class=str(t.get("task_class") or ""),
                    difficulty=str(t.get("difficulty") or ""),
                )))
            for _, fut in futs:
                res = fut.result()
                results.append(res)
                if res.get("billingRisk") or res.get("outcome") in non_retryable or res.get("reason") in halt_reasons:
                    halted_reason = str(res.get("outcome") or res.get("reason") or "halted")

    return {
        "ok": (not halted_reason) and all(r.get("ok") for r in results) and len(results) == len(tasks),
        "batchId": batch_id,
        "concurrency": conc,
        "totalTasks": len(tasks),
        "executed": len(results),
        "succeeded": sum(1 for r in results if r.get("ok")),
        "haltedReason": halted_reason or None,
        "durationMs": int((time.monotonic() - t0) * 1000),
        "ramFreeGb": ram_gb,
        "cpuPct": cpu_pct,
        "batchDir": str(batch_dir),
        "results": results,
    }


def export_handoff(
    *,
    task_id: str,
    from_agent: str,
    to_agent: str,
    replaces_run_id: str,
    goal: str,
    acceptance: list[str],
    allowed_paths: list[str],
    project: Path = REPO_ROOT,
    context: str = "",
    out_file: Path | None = None,
) -> dict[str, object]:
    project = project.resolve()
    rel_paths = sorted({_norm_rel_path(p, project) for p in allowed_paths})
    preimages = _snapshot_hashes(project, rel_paths)
    packet = {
        "schema": "managed-agent-handoff.v1",
        "task": task_id,
        "fromAgent": from_agent,
        "owner": to_agent,
        "replaces": replaces_run_id,
        "createdAtUtc": _utc_now(),
        "worktree": str(project),
        "goal": goal,
        "context": policy.redact_junie_text(context)[:1200],
        "acceptance": [str(a) for a in acceptance if str(a).strip()],
        "allowedPaths": rel_paths,
        "preimageSha256": preimages,
    }
    if out_file is not None:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(json.dumps(packet, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        packet["packetPath"] = str(out_file)
    return {"ok": True, "packet": packet}


def import_handoff(packet_path: Path, project: Path = REPO_ROOT) -> dict[str, object]:
    project = project.resolve()
    try:
        packet = json.loads(packet_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return {"ok": False, "reason": f"packet_unreadable:{exc}"}
    if not isinstance(packet, dict) or packet.get("schema") != "managed-agent-handoff.v1":
        return {"ok": False, "reason": "invalid_handoff_schema"}
    if not packet.get("replaces"):
        return {"ok": False, "reason": "missing_replaces_run_id"}
    pre = packet.get("preimageSha256") or {}
    if not isinstance(pre, dict):
        return {"ok": False, "reason": "invalid_preimages"}
    drifted = []
    for raw_p, expected_sha in pre.items():
        try:
            rel = _norm_rel_path(str(raw_p), project)
        except ValueError as exc:
            return {"ok": False, "reason": f"invalid_path:{exc}"}
        actual = _sha256_file(project / rel)
        if actual != expected_sha:
            drifted.append({"path": rel, "expected": expected_sha, "actual": actual})
    if drifted:
        return {"ok": False, "reason": "handoff_preimage_changed", "drifted": drifted}
    return {"ok": True, "packet": packet}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Junie Lite CLI provider adapter")
    sp = ap.add_subparsers(dest="cmd")

    st = sp.add_parser("status")
    st.add_argument("--project", default=str(REPO_ROOT))
    st.add_argument("--json", action="store_true")

    rn = sp.add_parser("run")
    rn.add_argument("--task")
    rn.add_argument("--task-file")
    rn.add_argument("--project", default=str(REPO_ROOT))
    rn.add_argument("--access", choices=("read-only", "edit"), default="read-only")
    rn.add_argument("--allowed-path", action="append", default=[])
    rn.add_argument("--worker", default="")
    rn.add_argument("--max-steps", type=int, default=DEFAULT_MAX_STEPS)
    rn.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SEC)
    rn.add_argument("--cache-dir")
    rn.add_argument("--session-id", default="")
    rn.add_argument("--resume", action="store_true")
    rn.add_argument("--fork-session", action="store_true")
    rn.add_argument("--allowed-tools", default="")
    rn.add_argument("--model-arg", default=policy.JUNIE_FREE_TIER)
    rn.add_argument("--out-dir")
    rn.add_argument("--store", default=str(DEFAULT_STORE))
    rn.add_argument("--dry-run", action="store_true")
    rn.add_argument("--task-class", default="")
    rn.add_argument("--difficulty", default="")

    pr = sp.add_parser("parallel-run")
    pr.add_argument("--tasks-json", required=True)
    pr.add_argument("--concurrency", type=int, default=1)
    pr.add_argument("--project", default=str(REPO_ROOT))
    pr.add_argument("--store", default=str(DEFAULT_STORE))
    pr.add_argument("--out-dir")
    pr.add_argument("--max-steps", type=int, default=DEFAULT_MAX_STEPS)
    pr.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SEC)
    pr.add_argument("--dry-run", action="store_true")

    rt = sp.add_parser("route")
    rt.add_argument("--task-class", default="")
    rt.add_argument("--difficulty", default="low")
    rt.add_argument("--goal", default="")
    rt.add_argument("--devin-status", default="")
    rt.add_argument("--project", default=str(REPO_ROOT))

    he = sp.add_parser("handoff-export")
    he.add_argument("--task-id", required=True)
    he.add_argument("--from-agent", required=True)
    he.add_argument("--to-agent", required=True)
    he.add_argument("--replaces", required=True)
    he.add_argument("--goal", required=True)
    he.add_argument("--context", default="")
    he.add_argument("--accept", action="append", default=[])
    he.add_argument("--allowed-path", action="append", default=[])
    he.add_argument("--project", default=str(REPO_ROOT))
    he.add_argument("--out")

    hi = sp.add_parser("handoff-import")
    hi.add_argument("--packet", required=True)
    hi.add_argument("--project", default=str(REPO_ROOT))

    tg = sp.add_parser("toggle")
    grp = tg.add_mutually_exclusive_group()
    grp.add_argument("--enable", action="store_true")
    grp.add_argument("--disable", action="store_true")
    tg.add_argument("--max-concurrent", type=int)
    tg.add_argument("--project", default=str(REPO_ROOT))

    args = ap.parse_args(argv)
    if args.cmd == "status":
        res = probe_status(Path(args.project))
    elif args.cmd == "run":
        task_text = args.task or ""
        if args.task_file:
            task_text = Path(args.task_file).read_text(encoding="utf-8-sig")
        if not task_text.strip():
            print(json.dumps({"ok": False, "reason": "task_required"}))
            return 2
        res = run_task(
            task=task_text,
            project=Path(args.project),
            access=args.access,
            allowed_paths=args.allowed_path,
            worker=args.worker,
            max_steps=args.max_steps,
            timeout=args.timeout,
            cache_dir=Path(args.cache_dir) if args.cache_dir else None,
            session_id=args.session_id,
            resume=args.resume,
            fork_session=args.fork_session,
            allowed_tools=args.allowed_tools,
            model_arg=args.model_arg,
            out_dir=Path(args.out_dir) if args.out_dir else None,
            store=Path(args.store),
            dry_run=args.dry_run,
            task_class=args.task_class,
            difficulty=args.difficulty,
        )
    elif args.cmd == "parallel-run":
        tasks_doc = json.loads(Path(args.tasks_json).read_text(encoding="utf-8-sig"))
        tasks_list = tasks_doc.get("tasks") if isinstance(tasks_doc, dict) else tasks_doc
        res = run_parallel_tasks(
            list(tasks_list or []),
            concurrency=args.concurrency,
            project=Path(args.project),
            store=Path(args.store),
            out_dir=Path(args.out_dir) if args.out_dir else None,
            dry_run=args.dry_run,
            default_max_steps=args.max_steps,
            default_timeout=args.timeout,
        )
    elif args.cmd == "route":
        devin_state = {"status": args.devin_status} if args.devin_status else {}
        res = recommend_route(
            {"task_class": args.task_class, "difficulty": args.difficulty, "goal": args.goal},
            project=Path(args.project),
            devin_state=devin_state,
        )
        res = {"ok": True, **res}
    elif args.cmd == "handoff-export":
        res = export_handoff(
            task_id=args.task_id,
            from_agent=args.from_agent,
            to_agent=args.to_agent,
            replaces_run_id=args.replaces,
            goal=args.goal,
            context=args.context,
            acceptance=args.accept or ["verify"],
            allowed_paths=args.allowed_path,
            project=Path(args.project),
            out_file=Path(args.out) if args.out else None,
        )
    elif args.cmd == "handoff-import":
        res = import_handoff(Path(args.packet), Path(args.project))
    elif args.cmd == "toggle":
        en = True if args.enable else (False if args.disable else None)
        res = toggle_roles_config(enable=en, max_concurrent=args.max_concurrent, root=Path(args.project))
    else:
        ap.print_help()
        return 2

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
