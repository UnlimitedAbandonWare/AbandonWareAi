"""pex collect - live read-only process snapshot producer (pex.snapshot/1).

Public API: collect(scope="dev"|"all", timeout_ms=5000, with_conns=True) -> snapshot dict,
load(path) -> snapshot, validate(snap) -> list[str] human schema errors.
CLI: collector.py [--scope dev|all] [--fixture f] [--timeout-ms N] [--no-conns] [--out snap.json]

Perf note: per-proc as_dict/direct getters cost ~50-150ms each on a ~950-proc Windows
host, so enumeration is process_iter() (cheap) + one bulk Get-CimInstance hydration
(the documented fallback, promoted inside the psutil path for speed). psutil still
drives enumeration, exception classes, enrichment (user/status/cpu) and conns.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import sys
import time

try:  # psutil 7.x is preferred; ImportError -> PowerShell CIM fallback
    import psutil
except Exception:  # noqa: BLE001 - any import failure must degrade, never crash
    psutil = None

SCHEMA = "pex.snapshot/1"
ERROR_CLASSES = ("crash", "zombie", "timeout", "permission", "schema")
COLLECTORS = ("psutil", "cim", "fixture")
ATTRS = ("pid", "ppid", "name", "exe", "cmdline", "create_time", "username",
         "status", "memory_info", "num_threads", "num_handles")
DEV_NAMES = frozenset(
    "java javaw node python pythonw py devin codex codex-code-mode-host gradle gradlew "
    "caddy ollama cmd powershell pwsh bash git cline code cursor go cargo uv npm npx "
    "deno bun docker".split())
_CPU_SAMPLE_S = 0.3


class _NeverRaised(Exception):
    """except fallback when a psutil exception class is absent (fake modules)."""


def _exc(name: str):
    if psutil is None:
        return _NeverRaised
    got = getattr(psutil, name, _NeverRaised)
    return got if isinstance(got, type) and issubclass(got, BaseException) else _NeverRaised


# --- redaction -------------------------------------------------------------
_SECRET_KEY = re.compile(
    r"(token|api[_-]?key|password|passwd|secret|client[_-]?secret|access[_-]?token|auth)", re.I)
_FLAG_EQ = re.compile(r"^(--?[A-Za-z][\w.-]*)(=)(.*)$", re.DOTALL)
_SECRET_FLAG = re.compile(
    r"^--?(token|api[_-]?key|password|passwd|secret|client[_-]?secret|access[_-]?token)$", re.I)
_SHORT_P = re.compile(r"^-p\S+")
_BEARER = re.compile(r"^Bearer\s+\S+", re.I)
_URL_AUTH = re.compile(r"(https?://)[^\s/@:]+:[^\s/@]+@", re.I)
_TOKENISH = (
    re.compile(r"^sk-[A-Za-z0-9_-]{6,}$"),
    re.compile(r"^ghp_[A-Za-z0-9]{20,}$"),
    re.compile(r"^xox[bp]-\S+$"),
    re.compile(r"^AKIA[0-9A-Z]{16}$"),
    re.compile(r"^[A-Za-z0-9+/=_-]{32,}$"),
)


def _local_redact_cmdline(argv):
    out = []
    mask_next = False
    for raw in argv:
        s = str(raw)
        if mask_next:
            out.append("***")
            mask_next = False
            continue
        if _SECRET_FLAG.match(s):
            out.append(s)
            mask_next = True
            continue
        m = _FLAG_EQ.match(s)
        if m and _SECRET_KEY.search(m.group(1)):
            out.append(m.group(1) + m.group(2) + "***")
            continue
        if _SHORT_P.match(s):
            out.append("-p***")
            continue
        if _BEARER.match(s):
            out.append("Bearer ***")
            continue
        if s == "Bearer":
            out.append(s)
            mask_next = True
            continue
        if _URL_AUTH.search(s):
            out.append(_URL_AUTH.sub(r"\1***:***@", s))
            continue
        if any(p.match(s) for p in _TOKENISH):
            out.append("***")
            continue
        out.append(s)
    return out


def _load_redact():
    path = Path(__file__).resolve().parent.parent / "redact" / "redact.py"
    if path.is_file():
        try:
            spec = importlib.util.spec_from_file_location("pex_redact", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if callable(getattr(mod, "redact_cmdline", None)):
                return mod
        except Exception:  # noqa: BLE001 - broken sibling lane must not break collect
            pass
    return None


_REDACT_MOD = _load_redact()


def _redact(argv):
    if _REDACT_MOD is not None:
        try:
            return [str(x) for x in _REDACT_MOD.redact_cmdline(list(argv))]
        except Exception:  # noqa: BLE001
            pass
    return _local_redact_cmdline(argv)


def _cmd_hash(argv) -> str:
    if _REDACT_MOD is not None and callable(getattr(_REDACT_MOD, "cmd_hash", None)):
        try:
            return str(_REDACT_MOD.cmd_hash(list(argv)))[:12]
        except Exception:  # noqa: BLE001
            pass
    return hashlib.sha1("\x00".join(argv).encode("utf-8", "replace")).hexdigest()[:12]


# --- helpers ---------------------------------------------------------------
def _err(errors, stage, klass, detail):
    errors.append({"stage": str(stage), "error_class": str(klass),
                   "detail": str(detail)[:300]})


def _now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _norm_name(name) -> str:
    n = str(name or "").strip().lower()
    return n[:-4] if n.endswith(".exe") else n


def _addr(endpoint):
    """Return (ip, port) from psutil addr namedtuple, tuple, dict, or str."""
    if endpoint in (None, (), ""):
        return None, None
    ip = getattr(endpoint, "ip", None)
    port = getattr(endpoint, "port", None)
    if ip is not None or port is not None:
        return ip, port
    if isinstance(endpoint, dict):
        return endpoint.get("ip") or endpoint.get("host"), endpoint.get("port")
    if isinstance(endpoint, (tuple, list)) and endpoint:
        return endpoint[0], endpoint[1] if len(endpoint) > 1 else None
    s = str(endpoint)
    if ":" in s:
        host, _, tail = s.rpartition(":")
        try:
            return host or None, int(tail)
        except ValueError:
            return s, None
    return s, None


def _proc_record(pid, info, cpu):
    mi = info.get("memory_info")
    rss = getattr(mi, "rss", None)
    if rss is None and isinstance(mi, dict):
        rss = mi.get("rss")
    rss_mb = round(float(rss) / 1048576.0, 1) if isinstance(rss, (int, float)) else None
    raw_cmd = info.get("cmdline") or []
    cmdline = _redact([str(x) for x in raw_cmd if x is not None])
    ct = info.get("create_time")
    create_time = float(ct) if isinstance(ct, (int, float)) else None
    ch = _cmd_hash(cmdline)
    name = str(info.get("name") or "")
    return {
        "pid": int(pid),
        "ppid": info.get("ppid") if isinstance(info.get("ppid"), int) else None,
        "uid": "%d@%d" % (int(pid), int(create_time or 0)),
        "name": name,
        "exe": info.get("exe") or None,
        "cmdline": cmdline,
        "cmd_hash": ch,
        "key": "%s|%s" % (name.lower(), ch),
        "create_time": create_time,
        "user": info.get("username") or None,
        "status": info.get("status") or None,
        "cpu_pct": float(cpu) if isinstance(cpu, (int, float)) else None,
        "rss_mb": rss_mb,
        "threads": info.get("num_threads") if isinstance(info.get("num_threads"), int) else None,
        "handles": info.get("num_handles") if isinstance(info.get("num_handles"), int) else None,
    }


# --- CIM bulk (Win32_Process via one PowerShell query) -----------------------
_CIM_PS = ("Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name,"
           "ExecutablePath,CommandLine,CreationDate,ThreadCount,HandleCount,WorkingSetSize"
           " | ConvertTo-Json -Depth 2 -Compress")


def _cim_epoch(value):
    if value is None:
        return None
    m = re.search(r"/Date\((-?\d+)", str(value))
    if m:
        try:
            return int(m.group(1)) / 1000.0
        except ValueError:
            return None
    try:
        return datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _cim_info(row):
    try:
        pid = int(row.get("ProcessId"))
    except (TypeError, ValueError):
        return None
    raw_cmd = row.get("CommandLine") or ""
    try:
        argv = [t.strip('"') for t in shlex.split(raw_cmd, posix=False)]
    except ValueError:
        argv = raw_cmd.split()
    return {
        "pid": pid,
        "ppid": row.get("ParentProcessId") if isinstance(row.get("ParentProcessId"), int) else None,
        "name": row.get("Name") or None,
        "exe": row.get("ExecutablePath") or None,
        "cmdline": argv,
        "create_time": _cim_epoch(row.get("CreationDate")),
        "num_threads": row.get("ThreadCount") if isinstance(row.get("ThreadCount"), int) else None,
        "num_handles": row.get("HandleCount") if isinstance(row.get("HandleCount"), int) else None,
        "memory_info": {"rss": row.get("WorkingSetSize")}
        if isinstance(row.get("WorkingSetSize"), (int, float)) else None,
        "status": "running",
        "username": None,
    }


def _cim_map(errors, deadline):
    """pid -> info dict for every Win32_Process row; {} on any failure."""
    if os.name != "nt":
        return {}
    try:
        run = subprocess.run(
            ["powershell", "-NoProfile", "-Command", _CIM_PS],
            capture_output=True, text=True,
            timeout=max(1.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        _err(errors, "procs", "timeout", "Get-CimInstance timed out")
        return {}
    except OSError as exc:
        _err(errors, "procs", "crash", "powershell: %s" % type(exc).__name__)
        return {}
    if run.returncode != 0 or not run.stdout.strip():
        _err(errors, "procs", "crash", "Get-CimInstance exit %d" % run.returncode)
        return {}
    try:
        data = json.loads(run.stdout)
    except ValueError:
        _err(errors, "procs", "schema", "Get-CimInstance returned invalid JSON")
        return {}
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        _err(errors, "procs", "schema", "Get-CimInstance JSON shape unexpected")
        return {}
    out = {}
    for row in data:
        if isinstance(row, dict):
            info = _cim_info(row)
            if info is not None:
                out[info["pid"]] = info
    return out


# --- psutil path -----------------------------------------------------------
# process_iter() gives cheap pid enumeration; heavy fields are hydrated from the
# single CIM query (or per-proc as_dict when CIM is unavailable). That keeps the
# whole table under the timeout_ms budget on ~950-proc Windows hosts.
def _collect_psutil(errors, deadline, perm):
    ad, nsp = _exc("AccessDenied"), _exc("NoSuchProcess")
    rows = []
    try:
        it = iter(psutil.process_iter())
    except Exception as exc:  # noqa: BLE001
        _err(errors, "procs", "crash", "process_iter failed: %s" % type(exc).__name__)
        return rows
    while True:
        if time.monotonic() > deadline:
            _err(errors, "collect", "timeout", "timeout_ms exceeded during process iteration")
            break
        try:
            proc = next(it)
        except StopIteration:
            break
        except nsp:
            continue
        except ad:
            perm["anon"] += 1
            continue
        except Exception as exc:  # noqa: BLE001
            _err(errors, "procs", "crash", "iter: %s" % type(exc).__name__)
            continue
        pid = getattr(proc, "pid", None)
        if not isinstance(pid, int) or isinstance(pid, bool):
            continue
        try:
            info = getattr(proc, "info", None)
            info = dict(info) if isinstance(info, dict) and info else {"pid": pid}
        except nsp:
            continue
        except ad:
            perm["pids"].add(pid)
            info = {"pid": pid}
            try:
                info["name"] = proc.name()
            except Exception:  # noqa: BLE001
                pass
        except Exception as exc:  # noqa: BLE001
            _err(errors, "procs", "crash", "info: %s" % type(exc).__name__)
            info = {"pid": pid}
        info["pid"] = pid
        rows.append((proc, info))
    _hydrate(rows, errors, deadline, perm)
    return rows


def _hydrate(rows, errors, deadline, perm):
    """Fill missing name/ppid/create_time/etc: CIM bulk join, then per-proc
    as_dict/getters for the remainder. Perm counter folds into one entry."""
    ad, nsp = _exc("AccessDenied"), _exc("NoSuchProcess")
    need = [i for _p, i in rows
            if i.get("name") is None or i.get("ppid") is None or i.get("create_time") is None]
    if need:
        cmap = _cim_map(errors, deadline)
        for info in need:
            row = cmap.get(info["pid"])
            if row:
                for k, v in row.items():
                    if info.get(k) is None and v is not None:
                        info[k] = v
    drop = set()
    for proc, info in rows:
        if info.get("name") is not None and info.get("ppid") is not None \
                and info.get("create_time") is not None:
            continue
        if time.monotonic() > deadline:
            _err(errors, "hydrate", "timeout", "timeout_ms exceeded during hydration")
            return
        try:
            extra = proc.as_dict(attrs=list(ATTRS)) \
                if callable(getattr(proc, "as_dict", None)) else None
        except nsp:
            drop.add(info["pid"])
            continue
        except ad:
            perm["pids"].add(info["pid"])
            extra = None
        except Exception:  # noqa: BLE001
            extra = None
        if isinstance(extra, dict):
            for k, v in extra.items():
                if info.get(k) is None and v is not None:
                    info[k] = v
        for meth in ("name", "ppid", "create_time"):
            if info.get(meth) is None:
                try:
                    fn = getattr(proc, meth, None)
                    val = fn() if callable(fn) else None
                except Exception:  # noqa: BLE001
                    val = None
                if val is not None:
                    info[meth] = val
    if drop:
        rows[:] = [(p, i) for p, i in rows if i["pid"] not in drop]


def _enrich(rows, by_pid, keep, errors, deadline):
    """Best-effort per-proc fills for kept procs only (silent on AccessDenied):
    remaining fields via getters, then cpu_pct two-sample."""
    nsp = _exc("NoSuchProcess")
    live = [(proc, info) for proc, info in rows if info["pid"] in keep and proc is not None]
    for proc, info in live:  # cheap pass first: user/status for every kept proc
        if deadline - time.monotonic() < 1.2:
            break  # soft margin: optional enrichment stops quietly, fields stay null
        d = by_pid[info["pid"]]
        for dkey, meth in (("user", "username"), ("status", "status")):
            if d[dkey] is None:
                try:
                    fn = getattr(proc, meth, None)
                    val = fn() if callable(fn) else None
                except Exception:  # noqa: BLE001
                    val = None
                if val is not None:
                    d[dkey] = val
    getters = (("exe", "exe"), ("threads", "num_threads"), ("handles", "num_handles"))
    for proc, info in live:
        if deadline - time.monotonic() < 1.2:
            break
        d = by_pid[info["pid"]]
        for dkey, meth in getters:
            if d[dkey] is None:
                try:
                    fn = getattr(proc, meth, None)
                    val = fn() if callable(fn) else None
                except Exception:  # noqa: BLE001
                    val = None
                if val is not None:
                    d[dkey] = val
        if d["rss_mb"] is None:
            try:
                mi = proc.memory_info()
                rss = getattr(mi, "rss", None)
                if rss is None and isinstance(mi, dict):
                    rss = mi.get("rss")
                if isinstance(rss, (int, float)):
                    d["rss_mb"] = round(float(rss) / 1048576.0, 1)
            except Exception:  # noqa: BLE001
                pass
        if not d["cmdline"]:
            try:
                raw = proc.cmdline()
            except Exception:  # noqa: BLE001
                raw = None
            if raw:
                cl = _redact([str(x) for x in raw if x is not None])
                d["cmdline"] = cl
                d["cmd_hash"] = _cmd_hash(cl)
                d["key"] = "%s|%s" % (d["name"].lower(), d["cmd_hash"])
        if d["create_time"] is None:
            try:
                ct = proc.create_time()
            except Exception:  # noqa: BLE001
                ct = None
            if isinstance(ct, (int, float)):
                d["create_time"] = float(ct)
                d["uid"] = "%d@%d" % (d["pid"], int(ct))
    if deadline - time.monotonic() < 1.6:
        return  # not enough budget for a meaningful cpu two-sample; cpu_pct stays null
    for proc, _info in live:  # first cpu_percent sample primes the counters
        if deadline - time.monotonic() < 1.6:
            break
        try:
            cpu_fn = getattr(proc, "cpu_percent", None)
            if callable(cpu_fn):
                cpu_fn(None)
        except Exception:  # noqa: BLE001
            pass
    remain = deadline - time.monotonic() - 0.9
    if remain > 0:
        time.sleep(min(_CPU_SAMPLE_S, remain))
    for proc, info in live:
        if deadline - time.monotonic() < 0.5:
            break
        try:
            cpu_fn = getattr(proc, "cpu_percent", None)
            if callable(cpu_fn):
                cpu = cpu_fn(None)
                if isinstance(cpu, (int, float)):
                    by_pid[info["pid"]]["cpu_pct"] = float(cpu)
        except nsp:
            continue
        except Exception:  # noqa: BLE001
            pass


def _conns_psutil(errors):
    out = []
    for c in psutil.net_connections(kind="inet"):
        ctype = getattr(c, "type", None)
        proto = "tcp" if ctype == socket.SOCK_STREAM else \
            "udp" if ctype == socket.SOCK_DGRAM else str(ctype)
        laddr, lport = _addr(getattr(c, "laddr", None))
        raddr, rport = _addr(getattr(c, "raddr", None))
        out.append({"pid": getattr(c, "pid", None), "proto": proto,
                    "laddr": laddr or "", "lport": int(lport or 0),
                    "raddr": raddr,
                    "rport": int(rport) if isinstance(rport, int) else None,
                    "state": str(getattr(c, "status", "") or "")})
    return out


# --- netstat fallback ------------------------------------------------------
def _split_ep(text):
    text = (text or "").strip()
    if not text or text == "*:*":
        return None, None
    host, _, tail = text.rpartition(":")
    try:
        return host or None, int(tail)
    except ValueError:
        return text, None


def _conns_netstat(errors, deadline):
    try:
        run = subprocess.run(["netstat", "-ano"], capture_output=True, text=True,
                             timeout=max(1.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        _err(errors, "conns", "timeout", "netstat -ano timed out")
        return []
    except OSError as exc:
        _err(errors, "conns", "crash", "netstat: %s" % type(exc).__name__)
        return []
    if run.returncode != 0:
        _err(errors, "conns", "crash", "netstat exit %d" % run.returncode)
        return []
    out = []
    for line in run.stdout.splitlines():
        parts = line.split()
        if not parts or parts[0] not in ("TCP", "UDP"):
            continue
        if parts[0] == "TCP" and len(parts) >= 5:
            laddr, lport = _split_ep(parts[1])
            raddr, rport = _split_ep(parts[2])
            state = {"LISTENING": "LISTEN"}.get(parts[3], parts[3])
            pid_s = parts[4]
        elif parts[0] == "UDP" and len(parts) >= 4:
            laddr, lport = _split_ep(parts[1])
            raddr = rport = None
            state = ""
            pid_s = parts[3]
        else:
            continue
        try:
            pid = int(pid_s)
        except ValueError:
            continue
        out.append({"pid": pid, "proto": parts[0].lower(), "laddr": laddr or "",
                    "lport": int(lport or 0), "raddr": raddr, "rport": rport,
                    "state": state})
    return out


# --- scope -----------------------------------------------------------------
def _dev_filter(procs):
    by_pid = {p["pid"]: p for p in procs}

    def chain(proc):
        seen, out = set(), []
        cur = proc
        while cur is not None and cur["pid"] not in seen:
            seen.add(cur["pid"])
            ppid = cur.get("ppid")
            out.append(ppid)
            cur = by_pid.get(ppid) if isinstance(ppid, int) else None
        return out

    dev_pids = {p["pid"] for p in procs if _norm_name(p.get("name")) in DEV_NAMES}
    keep = set(dev_pids)
    for dp in list(dev_pids):  # ancestors of a dev process stay visible
        keep.update(x for x in chain(by_pid[dp]) if isinstance(x, int))
    for p in procs:  # descendants of a dev process stay visible
        if any(isinstance(a, int) and a in dev_pids for a in chain(p)):
            keep.add(p["pid"])
    return [p for p in procs if p["pid"] in keep]


# --- public API ------------------------------------------------------------
def collect(scope: str = "dev", timeout_ms: int = 5000, with_conns: bool = True) -> dict:
    """Return a live pex.snapshot/1 dict. Read-only; never raises for OS-level gaps."""
    if scope not in ("dev", "all"):
        raise ValueError("scope must be 'dev' or 'all'")
    t0 = time.monotonic()
    deadline = t0 + max(0.05, float(timeout_ms) / 1000.0)
    errors = []
    perm = {"pids": set(), "anon": 0}
    if psutil is None:
        collector = "cim"
        rows = [(None, i) for i in _cim_map(errors, deadline).values()]
    else:
        collector = "psutil"
        rows = _collect_psutil(errors, deadline, perm)
    denied = len(perm["pids"]) + perm["anon"]
    if denied:
        _err(errors, "procs", "permission",
             "AccessDenied on %d process(es); fields set to null" % denied)
    procs = [_proc_record(info["pid"], info, None) for _p, info in rows]
    if scope == "dev":
        procs = _dev_filter(procs)
    keep = {p["pid"] for p in procs}
    conns = []
    if with_conns and time.monotonic() <= deadline:
        if collector == "psutil" and callable(getattr(psutil, "net_connections", None)):
            try:
                conns = _conns_psutil(errors)
            except _exc("AccessDenied"):
                _err(errors, "conns", "permission", "net_connections AccessDenied; netstat fallback")
                conns = _conns_netstat(errors, deadline)
            except Exception as exc:  # noqa: BLE001
                _err(errors, "conns", "crash",
                     "net_connections: %s; netstat fallback" % type(exc).__name__)
                conns = _conns_netstat(errors, deadline)
        else:
            conns = _conns_netstat(errors, deadline)
        if scope == "dev":
            conns = [c for c in conns if c.get("pid") in keep or c.get("pid") is None]
    if collector == "psutil" and keep:
        by_pid = {p["pid"]: p for p in procs}
        _enrich(rows, by_pid, keep, errors, deadline)
    return {
        "schema": SCHEMA,
        "taken_at": _now_iso(),
        "host": socket.gethostname(),
        "source": "live",
        "procs": procs,
        "conns": conns,
        "errors": errors,
        "meta": {"elapsed_ms": int((time.monotonic() - t0) * 1000),
                 "collector": collector, "count": len(procs), "scope": scope},
    }


def load(path) -> dict:
    """Read a snapshot JSON file. Malformed JSON returns a stub dict that validate() flags."""
    raw = Path(path).read_bytes()
    try:
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = raw.decode("utf-16")
        else:
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("cp949")
    except UnicodeError:
        return {"_parse_error": "invalid text encoding"}
    try:
        return json.loads(text)
    except ValueError as exc:
        return {"_parse_error": "invalid JSON: %s" % exc}


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def validate(snap) -> list:
    """Return human-readable schema errors for a pex.snapshot/1 dict; never raises."""
    errs = []
    if not isinstance(snap, dict):
        return ["schema: snapshot must be a JSON object, got %s" % type(snap).__name__]
    if snap.get("_parse_error"):
        errs.append("schema: %s" % snap["_parse_error"])
    if snap.get("schema") != SCHEMA:
        errs.append("schema: expected %r, got %r" % (SCHEMA, snap.get("schema")))
    if not isinstance(snap.get("taken_at"), str):
        errs.append("taken_at: expected str")
    if not isinstance(snap.get("host"), str):
        errs.append("host: expected str")
    if snap.get("source") not in ("live", "fixture"):
        errs.append("source: expected 'live'|'fixture', got %r" % snap.get("source"))
    procs = snap.get("procs")
    if not isinstance(procs, list):
        errs.append("procs: expected list, got %s" % type(procs).__name__)
        procs = []
    req = ("pid", "ppid", "uid", "name", "exe", "cmdline", "cmd_hash", "key",
           "create_time", "user", "status", "cpu_pct", "rss_mb", "threads", "handles")
    for i, p in enumerate(procs):
        if not isinstance(p, dict):
            errs.append("procs[%d]: expected object" % i)
            continue
        for k in req:
            if k not in p:
                errs.append("procs[%d].%s: missing" % (i, k))
        if not _is_int(p.get("pid")):
            errs.append("procs[%d].pid: expected int, got %r" % (i, p.get("pid")))
        if p.get("ppid") is not None and not _is_int(p.get("ppid")):
            errs.append("procs[%d].ppid: expected int|null" % i)
        uid = p.get("uid")
        m = re.fullmatch(r"(\d+)@(\d+)", uid) if isinstance(uid, str) else None
        if not m:
            errs.append("procs[%d].uid: expected '<pid>@<int(create_time)>', got %r" % (i, uid))
        else:
            if _is_int(p.get("pid")) and int(m.group(1)) != p["pid"]:
                errs.append("procs[%d].uid: pid mismatch %r" % (i, uid))
            if _is_num(p.get("create_time")) and int(m.group(2)) != int(p["create_time"]):
                errs.append("procs[%d].uid: create_time mismatch %r" % (i, uid))
        if not isinstance(p.get("name"), str):
            errs.append("procs[%d].name: expected str" % i)
        if p.get("exe") is not None and not isinstance(p.get("exe"), str):
            errs.append("procs[%d].exe: expected str|null" % i)
        cl = p.get("cmdline")
        if not isinstance(cl, list) or any(not isinstance(x, str) for x in cl):
            errs.append("procs[%d].cmdline: expected list[str]" % i)
            cl = None
        ch = p.get("cmd_hash")
        if not isinstance(ch, str) or not re.fullmatch(r"[0-9a-f]{12}", ch):
            errs.append("procs[%d].cmd_hash: expected 12 hex chars, got %r" % (i, ch))
        elif cl is not None:
            want = hashlib.sha1("\x00".join(cl).encode("utf-8", "replace")).hexdigest()[:12]
            if ch != want:
                errs.append("procs[%d].cmd_hash: mismatch, recomputed %s" % (i, want))
        if isinstance(p.get("name"), str) and isinstance(ch, str):
            want_key = "%s|%s" % (p["name"].lower(), ch)
            if p.get("key") != want_key:
                errs.append("procs[%d].key: expected %r, got %r" % (i, want_key, p.get("key")))
        if p.get("create_time") is not None and not _is_num(p.get("create_time")):
            errs.append("procs[%d].create_time: expected number|null" % i)
        if p.get("user") is not None and not isinstance(p.get("user"), str):
            errs.append("procs[%d].user: expected str|null" % i)
        if p.get("status") is not None and not isinstance(p.get("status"), str):
            errs.append("procs[%d].status: expected str|null" % i)
        if p.get("cpu_pct") is not None and not _is_num(p.get("cpu_pct")):
            errs.append("procs[%d].cpu_pct: expected number|null" % i)
        if p.get("rss_mb") is not None and not _is_num(p.get("rss_mb")):
            errs.append("procs[%d].rss_mb: expected number|null" % i)
        if p.get("threads") is not None and not _is_int(p.get("threads")):
            errs.append("procs[%d].threads: expected int|null" % i)
        if p.get("handles") is not None and not _is_int(p.get("handles")):
            errs.append("procs[%d].handles: expected int|null" % i)
    conns = snap.get("conns")
    if not isinstance(conns, list):
        errs.append("conns: expected list, got %s" % type(conns).__name__)
        conns = []
    for i, c in enumerate(conns):
        if not isinstance(c, dict):
            errs.append("conns[%d]: expected object" % i)
            continue
        if c.get("pid") is not None and not _is_int(c.get("pid")):
            errs.append("conns[%d].pid: expected int|null" % i)
        if c.get("proto") not in ("tcp", "udp"):
            errs.append("conns[%d].proto: expected 'tcp'|'udp', got %r" % (i, c.get("proto")))
        if not isinstance(c.get("laddr"), str):
            errs.append("conns[%d].laddr: expected str" % i)
        if not _is_int(c.get("lport")):
            errs.append("conns[%d].lport: expected int" % i)
        if c.get("raddr") is not None and not isinstance(c.get("raddr"), str):
            errs.append("conns[%d].raddr: expected str|null" % i)
        if c.get("rport") is not None and not _is_int(c.get("rport")):
            errs.append("conns[%d].rport: expected int|null" % i)
        if not isinstance(c.get("state"), str):
            errs.append("conns[%d].state: expected str" % i)
    errors = snap.get("errors")
    if not isinstance(errors, list):
        errs.append("errors: expected list, got %s" % type(errors).__name__)
    else:
        for i, e in enumerate(errors):
            if not isinstance(e, dict):
                errs.append("errors[%d]: expected object" % i)
                continue
            if not isinstance(e.get("stage"), str):
                errs.append("errors[%d].stage: expected str" % i)
            if e.get("error_class") not in ERROR_CLASSES:
                errs.append("errors[%d].error_class: expected one of %s, got %r"
                            % (i, "/".join(ERROR_CLASSES), e.get("error_class")))
            if not isinstance(e.get("detail"), str):
                errs.append("errors[%d].detail: expected str" % i)
    meta = snap.get("meta")
    if not isinstance(meta, dict):
        errs.append("meta: expected object")
    else:
        if meta.get("collector") not in COLLECTORS:
            errs.append("meta.collector: expected one of %s, got %r"
                        % ("/".join(COLLECTORS), meta.get("collector")))
        if meta.get("scope") not in ("all", "dev"):
            errs.append("meta.scope: expected 'all'|'dev', got %r" % meta.get("scope"))
        if not _is_num(meta.get("elapsed_ms")):
            errs.append("meta.elapsed_ms: expected number")
        if not _is_int(meta.get("count")):
            errs.append("meta.count: expected int")
        elif isinstance(snap.get("procs"), list) and meta["count"] != len(snap["procs"]):
            errs.append("meta.count: %d != len(procs) %d" % (meta["count"], len(snap["procs"])))
    return errs


# --- CLI -------------------------------------------------------------------
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scope", choices=("dev", "all"), default="dev",
                        help="dev = DEV_NAMES + descendants + ancestors (default)")
    parser.add_argument("--fixture", metavar="F",
                        help="load+validate a snapshot file instead of collecting live")
    parser.add_argument("--timeout-ms", type=int, default=5000, dest="timeout_ms",
                        help="overall budget; exceeded -> partial snapshot + timeout error")
    parser.add_argument("--no-conns", action="store_true", help="skip connection collection")
    parser.add_argument("--out", metavar="F", help="write snapshot JSON here (default: stdout)")
    args = parser.parse_args(argv)
    if args.fixture:
        try:
            snap = load(args.fixture)
        except OSError as exc:
            print("collector: cannot read fixture (%s)" % type(exc).__name__, file=sys.stderr)
            return 1
    else:
        try:
            snap = collect(scope=args.scope, timeout_ms=args.timeout_ms,
                           with_conns=not args.no_conns)
        except Exception as exc:  # noqa: BLE001
            print("collector: internal error %s: %s" % (type(exc).__name__, exc),
                  file=sys.stderr)
            return 1
    errs = validate(snap)
    text = json.dumps(snap, ensure_ascii=False, indent=1)
    if args.out:
        try:
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(text + "\n", encoding="utf-8")
            print("wrote %s: %d procs, %d conns, %d errors, %dms"
                  % (out_path, len(snap.get("procs", [])), len(snap.get("conns", [])),
                     len(snap.get("errors", [])), snap.get("meta", {}).get("elapsed_ms", -1)))
        except OSError as exc:
            print("collector: cannot write output (%s)" % type(exc).__name__, file=sys.stderr)
            return 1
    else:
        print(text)
    if errs:
        for e in errs[:20]:
            print("schema: %s" % e, file=sys.stderr)
        return 2
    if any(e.get("error_class") == "timeout" for e in snap.get("errors", [])
           if isinstance(e, dict)):
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
