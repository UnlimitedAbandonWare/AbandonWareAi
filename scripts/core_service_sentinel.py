#!/usr/bin/env python3
"""core_service_sentinel.py — demo-1 core service duplicate/zombie gatekeeper.

Guards the project's core ports and singleton background services:

  services: rag-backend (18180/18190 java), rationale-hub (18310
            hub_server.py), hermes-gateway (hermes_cli.main gateway run +
            %LOCALAPPDATA%\\hermes\\gateway.pid/lock), ollama (11434),
            caddy (443)

Subcommands:
  scan    List listeners on monitored ports + service-matched processes.
  audit   Evaluate every signature-matched process: KEEP reasons vs
          duplicate/zombie candidates.  Dry-run unless --apply.
  health  Single unified health probe for all expected services.
  locks   Verify PID lock/mutex files (hermes gateway.pid/gateway.lock/
          gateway_state.json + --lock-file extras).

Safety model (any gate => KEEP, never touched):
  - process does not match a managed service signature and does not hold a
    monitored port => out of scope entirely
  - whitelisted agent/OS names (zombie_process_detector.is_whitelisted_process)
  - self or ancestor of this sentinel
  - recorded owner in a live PID lock file (lockfile-owner)
  - holder of the service's primary TCP port (port-owner)
  - ancestor/descendant of the verified live owner (launcher trees kept)
  - younger than --min-age seconds
  - AccessDenied on inspection
  - no verified live owner for the service (never pick a winner blindly)

A process is a reclaim candidate only when ALL hold:
  - matches a managed service signature
  - a DIFFERENT process is the verified live owner (lockfile pid, or
    health-responsive port owner, else newest matching process)
  - not in the owner's ancestor/descendant tree
  - age >= --min-age
Reclaim = terminate() + wait; kill() only with --force.  Default is DRY-RUN.

JSONL receipts: var/core-service-sentinel/<cmd>-<ts>.jsonl
Exit: 0 ok, 1 = health check failed an expected service, 2 = scan/internal error.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import socket
import sys
import time
import urllib.request

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

try:
    from zombie_process_detector import is_whitelisted_process
except Exception:  # pragma: no cover - fallback if detector deps missing
    _WL = re.compile(
        r"^(antigravity|devin|codex|ollama(_llama_server)?|grok\s*bot|chatgpt|"
        r"code|idea64|cursor|explorer|svchost|system|registry|smss|csrss|"
        r"services|wininit|lsass)(\.exe)?$", re.I)

    def is_whitelisted_process(name, cmdline=None):
        return bool(_WL.search((name or "").lower().strip()))

PROJECT_ROOT = Path(r"C:\AbandonWare\demo-1\demo-1\src")
HERMES_DIR = Path(os.environ.get("LOCALAPPDATA", "")) / "hermes"
LOG_DIR = REPO_ROOT / "var" / "core-service-sentinel"

# Ports that belong to demo-1 core services (plus brief-listed extras).
MONITORED_PORTS = {18180, 18190, 18310, 8000, 8080, 5173, 9898, 3000, 443, 11434}
PID_REUSE_SKEW_S = 120  # lock mtime may slightly predate process create_time


def _low(s):
    return (s or "").lower().replace("/", "\\")


def _cmd(proc):
    try:
        return " ".join(proc.cmdline() or [])
    except Exception:
        return ""


def _m_rag(name, exe, cmd):
    return name in ("java.exe", "javaw.exe") and (
        "demo-1" in cmd or "g2-runtime" in cmd or "abandonware" in cmd)


def _m_hub(name, exe, cmd):
    return "hub_server.py" in cmd and "rationale_hub" in cmd


def _m_hermes(name, exe, cmd):
    return "hermes_cli" in cmd and "gateway" in cmd and "run" in cmd


def _m_ollama(name, exe, cmd):
    # Only the server role: tray app / ollama_llama_server are separate
    # components, not duplicates of `ollama serve`.
    return name == "ollama.exe" and "serve" in cmd


def _m_caddy(name, exe, cmd):
    return "caddy" in name or "caddy" in exe


SERVICES = [
    {"id": "rag-backend", "match": _m_rag, "ports": (18180, 18190),
     "health": ("http", "http://127.0.0.1:18180/chat"), "locks": ()},
    {"id": "rationale-hub", "match": _m_hub,
     "ports": (int(os.environ.get("RAT_HUB_PORT", "18310")),),
     "health": ("http", "http://127.0.0.1:18310/healthz"), "locks": ()},
    {"id": "hermes-gateway", "match": _m_hermes, "ports": (),
     "health": ("lockfile", HERMES_DIR / "gateway_state.json"),
     "locks": (HERMES_DIR / "gateway.pid", HERMES_DIR / "gateway.lock",
               HERMES_DIR / "gateway_state.json")},
    {"id": "ollama", "match": _m_ollama, "ports": (11434,),
     "health": ("http", "http://127.0.0.1:11434/api/version"), "locks": ()},
    {"id": "caddy", "match": _m_caddy, "ports": (443,),
     "health": ("listener", 443), "locks": ()},
]
SVC_BY_ID = {s["id"]: s for s in SERVICES}


def classify(name, exe, cmd):
    """Return service id or None for a process signature."""
    for svc in SERVICES:
        try:
            if svc["match"](_low(name), _low(exe), _low(cmd)):
                return svc["id"]
        except Exception:
            continue
    return None


def proc_snapshot():
    """pid -> {pid, ppid, name, exe, cmd, create_time, service, children[]}."""
    snap = {}
    if not psutil:
        return snap
    for p in psutil.process_iter(["pid", "ppid", "name", "exe", "cmdline",
                                  "create_time"]):
        try:
            info = p.info
            name = info.get("name") or ""
            exe = info.get("exe") or ""
            cmd = " ".join(info.get("cmdline") or [])
            snap[info["pid"]] = {
                "pid": info["pid"], "ppid": info.get("ppid") or 0,
                "name": name, "exe": exe, "cmd": cmd,
                "create_time": info.get("create_time") or 0.0,
                "service": classify(name, exe, cmd),
                "whitelisted": is_whitelisted_process(
                    name, info.get("cmdline") or []),
            }
        except (psutil.NoSuchProcess, psutil.AccessDenied,
                psutil.ZombieProcess):
            continue
    for rec in snap.values():
        parent = snap.get(rec["ppid"])
        if parent is not None:
            parent.setdefault("children", []).append(rec["pid"])
    return snap


def listeners(ports=None):
    """Monitored-port LISTEN sockets -> [{port, addr, pid}]."""
    want = set(ports or MONITORED_PORTS)
    out = []
    if not psutil:
        return out
    try:
        conns = psutil.net_connections("tcp")
    except Exception:
        return out
    for c in conns:
        if c.status != "LISTEN" or not c.laddr:
            continue
        if c.laddr.port in want:
            out.append({"port": c.laddr.port, "addr": c.laddr.ip,
                        "pid": c.pid or 0})
    return sorted(out, key=lambda r: (r["port"], r["addr"]))


def self_chain():
    """This sentinel's pid + ancestor pids."""
    chain = {os.getpid()}
    if psutil:
        try:
            p = psutil.Process()
            while True:
                p = p.parent()
                if p is None:
                    break
                chain.add(p.pid)
        except Exception:
            pass
    return chain


def owner_relatives(snap, owner_pid):
    """Return (ancestors, descendants) pid sets around the owner."""
    ancestors, cur = set(), snap.get(owner_pid, {}).get("ppid", 0)
    while cur and cur not in ancestors and cur in snap:
        ancestors.add(cur)
        cur = snap[cur]["ppid"]
    descendants, stack = set(), list(snap.get(owner_pid, {})
                                    .get("children") or [])
    while stack:
        pid = stack.pop()
        if pid in descendants:
            continue
        descendants.add(pid)
        stack.extend(snap.get(pid, {}).get("children") or [])
    return ancestors, descendants


def http_ok(url, timeout=3.0):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return True, r.status
    except urllib.error.HTTPError as e:  # server answered => alive
        return True, e.code
    except Exception as e:
        return False, f"{type(e).__name__}"


def tcp_ok(port, host="127.0.0.1", timeout=0.5):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def verify_pid_file(path, service_id=None):
    """Validate a PID lock file. Returns {verdict, pid, detail}."""
    p = Path(path)
    if not p.exists():
        return {"file": str(p), "verdict": "lock-missing", "pid": None}
    try:
        raw = p.read_text(encoding="utf-8", errors="replace").strip()
    except OSError as e:
        return {"file": str(p), "verdict": "lock-unreadable",
                "pid": None, "detail": str(e)[:120]}
    pid = None
    try:
        pid = int(json.loads(raw).get("pid"))
    except Exception:
        m = re.search(r"\b(\d{2,7})\b", raw)
        if m:
            pid = int(m.group(1))
    if not pid or pid <= 0:
        return {"file": str(p), "verdict": "lock-unparseable", "pid": None}
    if not psutil or not psutil.pid_exists(pid):
        return {"file": str(p), "verdict": "lock-stale-pid-dead", "pid": pid}
    try:
        proc = psutil.Process(pid)
        cmd = " ".join(proc.cmdline() or [])
        if service_id and classify(proc.name(), proc.exe() or "", cmd) \
                != service_id:
            return {"file": str(p), "verdict": "lock-signature-mismatch",
                    "pid": pid}
        mtime = p.stat().st_mtime
        if proc.create_time() and proc.create_time() > mtime + PID_REUSE_SKEW_S:
            return {"file": str(p), "verdict": "lock-stale-pid-reused",
                    "pid": pid}
    except (psutil.NoSuchProcess,):
        return {"file": str(p), "verdict": "lock-stale-pid-dead", "pid": pid}
    except (psutil.AccessDenied, psutil.ZombieProcess):
        return {"file": str(p), "verdict": "lock-unverifiable", "pid": pid}
    return {"file": str(p), "verdict": "lock-ok", "pid": pid}


def service_live_owner(svc, matched, snap, ls_by_port):
    """Pick the verified live owner for a service. Returns (pid, how)."""
    for lf in svc["locks"]:
        v = verify_pid_file(lf, svc["id"])
        if v["verdict"] == "lock-ok" and v["pid"] in matched:
            return v["pid"], "lockfile-owner"
    holders = []
    for port in svc["ports"]:
        for row in ls_by_port.get(port, []):
            if row["pid"] in matched:
                ok, _ = http_ok(f"http://127.0.0.1:{port}/", timeout=1.5)
                holders.append((ok, matched[row["pid"]]["create_time"],
                                row["pid"]))
    if holders:
        holders.sort(key=lambda t: (t[0], t[1]), reverse=True)
        return holders[0][2], "port-owner"
    if matched:
        newest = max(matched.values(), key=lambda r: r["create_time"])
        return newest["pid"], "newest-match"
    return None, "none"


def audit(ports=None, min_age=300, apply=False, force=False,
          include_whitelisted=False):
    if not psutil:
        return {"error": "psutil-unavailable"}, 2
    snap = proc_snapshot()
    ls = listeners(ports)
    ls_by_port = {}
    for row in ls:
        ls_by_port.setdefault(row["port"], []).append(row)
    now = time.time()
    me = self_chain()

    matched = {}
    for pid, rec in snap.items():
        if rec["service"]:
            matched.setdefault(rec["service"], {})[pid] = rec

    rows, plan = [], []
    for svc in SERVICES:
        mine = matched.get(svc["id"], {})
        if not mine:
            rows.append({"service": svc["id"], "pid": None,
                         "action": "ABSENT", "reason": "no-process"})
            continue
        owner_pid, how = service_live_owner(svc, mine, snap, ls_by_port)
        ancestors, descendants = owner_relatives(snap, owner_pid) \
            if owner_pid else (set(), set())
        for pid, rec in sorted(mine.items()):
            age = max(0.0, now - rec["create_time"])
            base = {"service": svc["id"], "pid": pid, "name": rec["name"],
                    "age_s": int(age), "ppid": rec["ppid"],
                    "cmd": rec["cmd"][:160]}
            if pid in me:
                rows.append({**base, "action": "KEEP",
                             "reason": "self-ancestor"})
            elif owner_pid is None:
                rows.append({**base, "action": "KEEP",
                             "reason": "no-verified-owner"})
            elif pid == owner_pid:
                rows.append({**base, "action": "KEEP", "reason": how})
            elif pid in ancestors:
                rows.append({**base, "action": "KEEP",
                             "reason": "live-ancestor"})
            elif pid in descendants:
                rows.append({**base, "action": "KEEP",
                             "reason": "live-descendant"})
            elif age < min_age:
                rows.append({**base, "action": "KEEP", "reason": "too-young"})
            elif rec["whitelisted"] and not include_whitelisted:
                # e.g. ollama.exe: still surface the duplicate, never kill.
                rows.append({**base, "action": "SKIP-PROTECTED",
                             "reason": "dup-stale+whitelisted"})
            else:
                reasons = ["dup-stale"]
                if rec["ppid"] not in snap:
                    reasons.append("dead-parent")
                holds = [r for r in ls if r["pid"] == pid]
                if not holds:
                    reasons.append("no-listener")
                plan.append((pid, rec))
                rows.append({**base, "action": "RECLAIM"
                             if apply else "WOULD-RECLAIM",
                             "reason": "+".join(reasons)})

    # Monitored ports held by processes outside every signature: report only.
    seen_pids = {p for svc_map in matched.values() for p in svc_map}
    for row in ls:
        if row["pid"] and row["pid"] not in seen_pids:
            rec = snap.get(row["pid"], {})
            rows.append({"service": "foreign-listener",
                         "port": row["port"], "pid": row["pid"],
                         "name": rec.get("name", "?"),
                         "action": "KEEP",
                         "reason": "outside-project-scope",
                         "cmd": _low(rec.get("cmd", ""))[:120]})

    results = []
    if apply:
        for pid, rec in plan:
            try:
                p = psutil.Process(pid)
                if p.create_time() != rec["create_time"]:
                    results.append({"pid": pid, "status": "skip-pid-reused"})
                    continue
                p.terminate()
                try:
                    p.wait(timeout=3)
                    results.append({"pid": pid, "status": "terminated"})
                except psutil.TimeoutExpired:
                    if force:
                        p.kill()
                        results.append({"pid": pid, "status": "killed"})
                    else:
                        results.append({"pid": pid,
                                        "status": "terminate-pending"})
            except psutil.NoSuchProcess:
                results.append({"pid": pid, "status": "already-gone"})
            except psutil.AccessDenied:
                results.append({"pid": pid, "status": "access-denied"})
            except Exception as e:  # noqa: BLE001
                results.append({"pid": pid,
                                "status": f"error:{type(e).__name__}"})
    return {"ts": dt.datetime.now().isoformat(timespec="seconds"),
            "mode": "apply" if apply else "dry-run", "min_age": min_age,
            "rows": rows, "reclaim_plan": [p for p, _ in plan],
            "results": results}, 0


def health():
    """Unified probe for every expected service."""
    snap = proc_snapshot()
    ls = listeners()
    checks = []
    for svc in SERVICES:
        kind, target = svc["health"]
        mine = {r["pid"]: r for r in snap.values()
                if r["service"] == svc["id"]}
        pid_hint = None
        for port in svc["ports"]:
            pid_hint = next(
                (row["pid"] for row in ls
                 if row["port"] == port and row["pid"] in mine), None) or pid_hint
        if pid_hint is None and mine:
            pid_hint = next(iter(mine))
        if kind == "http":
            ok, detail = http_ok(target)
        elif kind == "listener":
            ok = any(r["port"] == target for r in ls)
            detail = "listen" if ok else "no-listener"
        elif kind == "lockfile":
            v = verify_pid_file(target, svc["id"])
            ok = v["verdict"] == "lock-ok"
            detail = v["verdict"]
            pid_hint = v["pid"] or pid_hint
        else:
            ok, detail = False, "unknown-probe"
        checks.append({"service": svc["id"], "ok": ok, "pid": pid_hint,
                       "probe": kind, "detail": str(detail)})
    return checks


def write_receipt(name, payload):
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        path = LOG_DIR / f"{name}-{stamp}.jsonl"
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
        return str(path)
    except OSError:
        return None


def _print_rows(rows):
    for r in rows:
        pid = r.get("pid")
        print("  [{action:<14}] {service:<16} pid={pid:<6} {reason}"
              .format(action=r["action"], service=r.get("service", "?"),
                      pid=pid if pid is not None else "-",
                      reason=r.get("reason", "")))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_scan = sub.add_parser("scan", help="list monitored-port listeners + "
                                         "service processes")
    p_scan.add_argument("--ports", type=str, default=None,
                        help="comma ports (default: monitored set)")
    p_scan.add_argument("--json", action="store_true")

    p_audit = sub.add_parser("audit", help="evaluate duplicates/zombies "
                                           "(dry-run default)")
    p_audit.add_argument("--apply", action="store_true",
                         help="terminate flagged duplicates")
    p_audit.add_argument("--force", action="store_true",
                         help="escalate to kill() if terminate() stalls")
    p_audit.add_argument("--include-whitelisted", action="store_true",
                         help="allow reclaim of whitelisted-name duplicates")
    p_audit.add_argument("--min-age", type=int, default=300,
                         help="seconds; younger matches always KEEP")
    p_audit.add_argument("--ports", type=str, default=None)
    p_audit.add_argument("--json", action="store_true")

    p_health = sub.add_parser("health", help="unified service health probe")
    p_health.add_argument("--json", action="store_true")

    p_locks = sub.add_parser("locks", help="verify PID lock/mutex files")
    p_locks.add_argument("--lock-file", action="append", default=[],
                         help="extra pid/lock file to verify")
    p_locks.add_argument("--clean", action="store_true",
                         help="remove files whose recorded pid is dead")
    p_locks.add_argument("--json", action="store_true")

    args = ap.parse_args(argv)
    ports = None
    if getattr(args, "ports", None):
        ports = {int(x) for x in args.ports.split(",") if x.strip().isdigit()}

    if args.cmd == "scan":
        if not psutil:
            print("psutil unavailable", file=sys.stderr)
            return 2
        snap = proc_snapshot()
        ls = listeners(ports)
        rows = []
        for row in ls:
            rec = snap.get(row["pid"], {})
            rows.append({**row, "name": rec.get("name", "?"),
                         "service": rec.get("service") or "unmanaged",
                         "cmd": _low(rec.get("cmd", ""))[:140]})
        svc_procs = [{"pid": r["pid"], "ppid": r["ppid"], "name": r["name"],
                      "service": r["service"],
                      "cmd": r["cmd"][:140]}
                     for r in snap.values() if r["service"]]
        out = {"listeners": rows, "service_processes": svc_procs}
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        else:
            print("=== monitored-port listeners ===")
            for r in rows:
                print("  :{port:<6} {addr:<22} pid={pid:<6} {name:<18} "
                      "svc={service}".format(**r))
            print("=== service-matched processes ===")
            for r in svc_procs:
                print("  pid={pid:<6} ppid={ppid:<6} {name:<18} svc={service}"
                      .format(**r))
        write_receipt("scan", out)
        return 0

    if args.cmd == "audit":
        payload, code = audit(ports=ports, min_age=args.min_age,
                              apply=args.apply, force=args.force,
                              include_whitelisted=args.include_whitelisted)
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        elif "error" in payload:
            print(payload["error"], file=sys.stderr)
        else:
            print("=== core_service_sentinel audit "
                  f"({payload['mode']}, min-age {payload['min_age']}s) ===")
            _print_rows(payload["rows"])
            print("SUMMARY planned={} reclaimed={} kept={}".format(
                len(payload["reclaim_plan"]),
                sum(1 for r in payload["results"]
                    if r["status"] in ("terminated", "killed")),
                sum(1 for r in payload["rows"]
                    if r["action"] == "KEEP")))
            if payload["results"]:
                for r in payload["results"]:
                    print("  result: pid={pid} {status}".format(**r))
        write_receipt("audit", payload)
        return code

    if args.cmd == "health":
        checks = health()
        if args.json:
            print(json.dumps({"checks": checks}, ensure_ascii=False,
                             indent=2))
        else:
            print("=== unified service health ===")
            for c in checks:
                mark = "OK  " if c["ok"] else "DOWN"
                print("  [{mark}] {service:<15} pid={pid} {detail}"
                      .format(mark=mark, service=c["service"],
                              pid=c["pid"], detail=c["detail"]))
        write_receipt("health", {"checks": checks})
        down = [c["service"] for c in checks if not c["ok"]]
        print("HEALTH_RESULT: " +
              ("ALL_HEALTHY" if not down else "DOWN:" + ",".join(down)))
        return 0 if not down else 1

    if args.cmd == "locks":
        targets = [(svc["id"], lf) for svc in SERVICES for lf in svc["locks"]]
        targets += [(None, Path(f)) for f in args.lock_file]
        verdicts, cleaned = [], []
        for svc_id, lf in targets:
            v = verify_pid_file(lf, svc_id)
            v["service"] = svc_id
            verdicts.append(v)
            if args.clean and v["verdict"] == "lock-stale-pid-dead":
                try:
                    Path(lf).unlink()
                    cleaned.append(str(lf))
                except OSError:
                    pass
        if args.json:
            print(json.dumps({"locks": verdicts, "cleaned": cleaned},
                             ensure_ascii=False, indent=2))
        else:
            print("=== PID lock verification ===")
            for v in verdicts:
                print("  [{verdict:<22}] {file} (pid={pid})".format(**v))
            if cleaned:
                print("  cleaned stale locks: " + ", ".join(cleaned))
        write_receipt("locks", {"locks": verdicts, "cleaned": cleaned})
        return 0

    return 2


if __name__ == "__main__":
    sys.exit(main())
