#!/usr/bin/env python3
"""runtime_launcher_classify — who owns the main chat port? (read-only).

Classifies the process listening on the main port (default 18180) so an agent
can tell the normal Start-RAG/gradlew runtime apart from a foreign in-flight
start BEFORE restarting. Read-only process/port inspection; never kills,
never restarts. stdlib only (process data via one powershell CIM query).

Verdicts / exit codes:
  MAIN_LAUNCHER    exit 0 — holder chain is gradlew/bootRun -> java (normal ops)
  NONE             exit 0 — nothing listens on the port
  SECOND_INSTANCE  exit 3 — holder is a --awx.runtime.role=verify lane
  FOREIGN_RESTART  exit 3 — a launcher/bootRun outside the holder chain is live
  UNKNOWN          exit 2 — port held but the chain matches no known pattern

Usage:
  python -B scripts/runtime_launcher_classify.py [--port 18180] [--json]
      [--recent-seconds 120] [--procs-json <snapshot.json>]

A normal launcher is NOT a restart conflict — do not HOLD on MAIN_LAUNCHER.
"""
import json
import os
import re
import subprocess
import sys
import urllib.parse  # noqa: F401  (kept for parity with sibling tools; no net use)
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SELF_MARK = "AWXLC-SELF"          # embedded in our own powershell cmdline -> excluded
SECRETISH = re.compile(
    r"([A-Za-z_.-]*(?:key|token|secret|password|passwd|credential|authorization)[A-Za-z_.-]*)"
    r"(=|:)([^\s\"']+)", re.IGNORECASE)

GRADLE_CHAIN = re.compile(
    r"gradlew|GradleWrapperMain|GradleMain|GradleDaemon|gradle\.bat|\bbootRun\b", re.IGNORECASE)
VERIFY_MARK = re.compile(r"--awx\.runtime\.role=verify|run-id=second-", re.IGNORECASE)
MAIN_RUNTIME_MARK = re.compile(
    r"--awx\.runtime\.role=dev|run-id=awx-chat-runtime-|spring\.profiles\.active=\S*meta-display",
    re.IGNORECASE)
# a live process that means "someone is starting a runtime right now";
# gradlew test/other tasks are excluded — only bootRun or launcher scripts count
FOREIGN_LAUNCHER = re.compile(
    r"start_rag_stack|Start-RAG\.(bat|ps1)|\bbootRun\b",
    re.IGNORECASE)
NOT_A_START = re.compile(r"-CheckOnly|dev_reload_watch|debug_rag_stack|runtime_launcher_classify",
                         re.IGNORECASE)


def mask(cmd):
    return SECRETISH.sub(lambda m: m.group(1) + m.group(2) + "***", cmd or "")


def collect(port):
    """One powershell call: listening owners + full process table, epoch ms."""
    ps = (
        "$__p=%d; # %s\n"
        "$__o=@(Get-NetTCPConnection -LocalPort $__p -State Listen "
        "-ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique)\n"
        "$__t=[DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()\n"
        "$__r=Get-CimInstance Win32_Process | ForEach-Object { "
        "[pscustomobject]@{pid=[int]$_.ProcessId;ppid=[int]$_.ParentProcessId;"
        "name=$_.Name;cmd=$_.CommandLine;"
        "ms=[int64]([DateTimeOffset]$_.CreationDate.ToUniversalTime()).ToUnixTimeMilliseconds()} }\n"
        "@{owners=$__o;nowMs=$__t;procs=$__r} | ConvertTo-Json -Compress -Depth 3"
    ) % (port, SELF_MARK)
    out = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
        capture_output=True, timeout=60)
    text = out.stdout.decode("ascii", "replace")  # ConvertTo-Json escapes non-ASCII
    return json.loads(text)


def chain_of(holder_pid, procs_by_pid, max_depth=12):
    chain, cur = [], holder_pid
    for _ in range(max_depth):
        p = procs_by_pid.get(cur)
        if p is None:
            break
        chain.append(p)
        cur = p.get("ppid") or 0
        if not cur or cur == p.get("pid"):
            break
    return chain


def is_foreign_launcher(proc, chain_pids, self_pids):
    if proc.get("pid") in chain_pids or proc.get("pid") in self_pids:
        return False
    cmd = proc.get("cmd") or ""
    if SELF_MARK in cmd or NOT_A_START.search(cmd):
        return False
    return bool(FOREIGN_LAUNCHER.search(cmd))


def classify(port, owners, procs, now_ms, recent_seconds=120, self_pids=None):
    """Pure verdict over a collected snapshot. owners=[pid,...], procs=[{pid,ppid,name,cmd,ms}]."""
    by_pid = {int(p["pid"]): p for p in procs}
    owners = [int(o) for o in (owners or []) if o]
    self_pids = set(self_pids or ())
    result = {"port": port, "verdict": None, "exitCode": None, "reason": "",
              "holderPid": None, "chain": [], "foreignLaunchers": []}

    if not owners:
        result.update(verdict="NONE", exitCode=0, reason="nothing listens on port %d" % port)
        return result

    holder = owners[0]
    result["holderPid"] = holder
    chain = chain_of(holder, by_pid)
    chain_pids = {p["pid"] for p in chain}
    result["chain"] = [
        {"pid": p["pid"], "name": p.get("name"), "ageSeconds": max(0, (now_ms - (p.get("ms") or 0)) // 1000),
         "cmd": mask(p.get("cmd"))[:400]}
        for p in chain]

    holder_cmd = (by_pid.get(holder) or {}).get("cmd") or ""
    holder_name = ((by_pid.get(holder) or {}).get("name") or "").lower()

    if VERIFY_MARK.search(holder_cmd):
        result.update(verdict="SECOND_INSTANCE", exitCode=3,
                      reason="holder is a verify second-instance lane; do not restart it")
        return result

    cutoff = now_ms - recent_seconds * 1000
    foreign = []
    for p in procs:
        if is_foreign_launcher(p, chain_pids, self_pids):
            foreign.append({"pid": p["pid"], "name": p.get("name"),
                            "ageSeconds": max(0, (now_ms - (p.get("ms") or 0)) // 1000),
                            "recent": (p.get("ms") or 0) >= cutoff,
                            "cmd": mask(p.get("cmd"))[:300]})
    result["foreignLaunchers"] = foreign
    if foreign:
        result.update(verdict="FOREIGN_RESTART", exitCode=3,
                      reason="%d launcher/bootRun process(es) outside the holder chain are live "
                             "(recent<=%ds: %s); wait, do not restart"
                             % (len(foreign), recent_seconds,
                                any(f["recent"] for f in foreign)))
        return result

    gradle_hit = any(GRADLE_CHAIN.search(p.get("cmd") or "") for p in chain)
    main_mark = bool(MAIN_RUNTIME_MARK.search(holder_cmd))
    if holder_name.startswith("java") and (gradle_hit or main_mark):
        result.update(verdict="MAIN_LAUNCHER", exitCode=0,
                      reason="normal launcher runtime (gradlew/bootRun chain%s); "
                             "NOT a conflict — a restart here is safe to proceed"
                             % (" + runtime markers" if main_mark else ""))
        return result

    result.update(verdict="UNKNOWN", exitCode=2,
                  reason="port %d held by pid %d (%s) but its chain matches no known pattern"
                         % (port, holder, holder_name or "?"))
    return result


def self_chain_pids(procs):
    """Pids of this python process + ancestors (they must never count as foreign)."""
    by_pid = {int(p["pid"]): p for p in procs}
    return {p["pid"] for p in chain_of(os.getpid(), by_pid)}


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=18180)
    ap.add_argument("--recent-seconds", type=int, default=120)
    ap.add_argument("--procs-json", help="replay a collected snapshot file instead of live query")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if args.procs_json:
        snap = json.loads(Path(args.procs_json).read_text(encoding="utf-8-sig"))
        owners, procs, now_ms = snap.get("owners") or [], snap.get("procs") or [], snap.get("nowMs") or 0
    else:
        snap = collect(args.port)
        owners, procs, now_ms = snap.get("owners") or [], snap.get("procs") or [], snap.get("nowMs") or 0
    if isinstance(owners, int):
        owners = [owners]

    result = classify(args.port, owners, procs, now_ms,
                      recent_seconds=args.recent_seconds,
                      self_pids=self_chain_pids(procs))
    result["schemaVersion"] = "awx.runtime-launcher-classify.v1"
    result["recentSeconds"] = args.recent_seconds

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("verdict=%s exit=%d port=%d" % (result["verdict"], result["exitCode"], result["port"]))
        print("reason: %s" % result["reason"])
        if result["holderPid"]:
            print("holder pid=%d chain:" % result["holderPid"])
            for i, c in enumerate(result["chain"]):
                print("  %d pid=%d %s age=%ds cmd=%s" % (i, c["pid"], c["name"], c["ageSeconds"], c["cmd"][:160]))
        for f in result["foreignLaunchers"]:
            print("  foreign pid=%d %s age=%ds recent=%s cmd=%s"
                  % (f["pid"], f["name"], f["ageSeconds"], f["recent"], f["cmd"][:140]))
    return result["exitCode"]


if __name__ == "__main__":
    sys.exit(main())
