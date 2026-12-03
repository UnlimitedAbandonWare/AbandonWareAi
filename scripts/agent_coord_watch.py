#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only multi-session coordination watch (awx.agent-coord-watch.v1).

Extends the existing lock authorities. It does not replace them and it does
not write their stores:

  scripts/agent_scope_lease.py          path leases (read via `who`)
  scripts/agent_change_plane.py         intents.json is read directly
  scripts/central_exec_coordinator.py   state.json is read directly
  scripts/agent_port_lease.py           lease json files are read directly

`change-plane status` and `central status` are not called: those commands
reconcile or reap. This tool never releases a lease, kills a process, or
runs git write commands. `apply` stays refused until a later reviewed step.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = "awx.agent-coord-watch.v1"
STORE_REL = Path("data/agent-handoff/coord-watch")
JOURNAL_HOURS = 36
HEX_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
SECRET_RE = re.compile(r"(?i)(api[_-]?key|secret|token|bearer|\bsk-[a-z0-9])")
BANDS = ("low", "medium", "high", "severe")
ACTIONS = frozenset({
    "keep-parallel", "split-and-share", "hold-later",
    "block-integrate", "report-only", "reuse-existing",
})
OPEN_INTENT = frozenset({
    "proposed", "admitted", "sealed", "blocked", "active",
})
PORT_BUSY = frozenset({"reserved", "starting", "running", "unhealthy"})
STOP = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "only",
    "하는", "하고", "에서", "으로", "하다", "있다", "없다",
})


class WatchError(ValueError):
    pass


def utcnow():
    return datetime.now(timezone.utc)


def iso(moment):
    return moment.astimezone(timezone.utc).isoformat()


def parse_time(value):
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def canon(path_text):
    text = str(path_text or "").strip().replace("\\", "/")
    if not text or re.match(r"^[A-Za-z]:", text):
        return ""
    parts = [p for p in text.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." or p.lower() == ".git" for p in parts):
        return ""
    return "/".join(parts).lower()


def redact(text, limit=160):
    raw = str(text or "").strip()
    if not raw or SECRET_RE.search(raw):
        return "" if not raw else "[redacted]"
    return raw[:limit]


def pid_alive(pid, expected_start_ticks=None):
    """None when pid is missing or access-denied/unverifiable. Never terminates the process."""
    if not isinstance(pid, int) or pid <= 0:
        return None
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return None
        except OSError:
            return None
        return True
    try:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.WaitForSingleObject.restype = ctypes.c_uint32
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.GetProcessTimes.restype = ctypes.c_int
        kernel32.GetProcessTimes.argtypes = [ctypes.c_void_p] * 5
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]

        handle = kernel32.OpenProcess(0x1000 | 0x00100000, False, pid)
        if not handle:
            err = ctypes.get_last_error()
            return False if err == 87 else None
        try:
            wait_rc = kernel32.WaitForSingleObject(handle, 0)
            if wait_rc == 0:  # WAIT_OBJECT_0 -> signaled zombie handle
                return False
            if wait_rc != 0x00000102:
                return None
            if expected_start_ticks is not None:
                times = (ctypes.c_uint64 * 4)()
                if kernel32.GetProcessTimes(
                    handle, ctypes.byref(times), ctypes.byref(times, 8),
                    ctypes.byref(times, 16), ctypes.byref(times, 24),
                ):
                    if int(times[0]) != int(expected_start_ticks):
                        return False
            return True
        finally:
            kernel32.CloseHandle(handle)
    except (OSError, AttributeError, ValueError, TypeError):
        return None


def _session(sid, agent, paths, **extra):
    symbols = []
    for raw in extra.get("symbols") or []:
        text = str(raw).strip().replace("\\", "/")
        if "::" not in text:
            continue
        path, name = text.split("::", 1)
        path = canon(path)
        if path and name:
            symbols.append(path + "::" + name)
    pid = extra.get("pid")
    alive = extra.get("pidAlive")
    return {
        "id": str(sid or "unconfirmed"),
        "agent": redact(agent or "unconfirmed", 80) or "unconfirmed",
        "taskId": redact(extra.get("taskId") or "", 80),
        "paths": sorted({p for p in (canon(x) for x in paths) if p}),
        "symbols": sorted(set(symbols)),
        "baseCommit": extra.get("baseCommit") if HEX_RE.match(str(extra.get("baseCommit") or "")) else None,
        "baseUnconfirmed": bool(extra.get("baseUnconfirmed")),
        "ports": sorted({int(p) for p in (extra.get("ports") or []) if str(p).isdigit()}),
        "resources": sorted({str(x) for x in (extra.get("resources") or []) if x}),
        "state": str(extra.get("state") or "unknown"),
        "pid": pid if isinstance(pid, int) and pid > 0 else None,
        "pidAlive": alive if alive in (True, False, None) else None,
        "lastActivityUtc": extra.get("lastActivityUtc"),
        "confirmed": bool(extra.get("confirmed")),
        "purpose": redact(extra.get("purpose") or ""),
        "source": str(extra.get("source") or "snapshot"),
    }


def _later(left, right):
    left_at, right_at = parse_time(left.get("lastActivityUtc")), parse_time(right.get("lastActivityUtc"))
    if left_at and right_at and left_at != right_at:
        return left if left_at > right_at else right
    return left if str(left.get("id")) >= str(right.get("id")) else right


def _tokens(text):
    words = re.findall(r"[0-9A-Za-z가-힣_]{2,}", str(text or "").lower())
    return {word for word in words if word not in STOP}


def _jaccard(left, right):
    if not left or not right:
        return 0.0
    return len(left & right) / float(len(left | right))


def _exact_overlap(left, right):
    return sorted(set(left.get("paths") or []) & set(right.get("paths") or []))


def _prefix_overlap(left, right):
    hits = []
    for one in left.get("paths") or []:
        for two in right.get("paths") or []:
            if one != two and (one.startswith(two + "/") or two.startswith(one + "/")):
                hits.append(one + "|" + two)
    return sorted(set(hits))


def _file_symbols(session, path):
    prefix = path + "::"
    return {item for item in session.get("symbols") or [] if item.startswith(prefix)}


def _finding(band, kind, sessions, action, **extra):
    if action not in ACTIONS:
        raise WatchError("action-not-allowed:" + action)
    return {
        "band": band, "kind": kind,
        "sessions": [session.get("id") for session in sessions],
        "action": action, "holdIds": list(extra.get("holdIds") or []),
        "paths": list(extra.get("paths") or []),
        "symbols": list(extra.get("symbols") or []),
        "note": redact(extra.get("note") or "", 240),
    }


def _path_findings(left, right):
    exact, prefix = _exact_overlap(left, right), _prefix_overlap(left, right)
    if not exact and not prefix:
        return []
    if prefix and not exact:
        return [_finding(
            "medium", "unknown-symbol-overlap", (left, right), "split-and-share",
            paths=prefix, note="directory and file claims overlap; symbols are unconfirmed")]
    same, unknown, parallel = [], [], []
    for path in exact:
        own, other = _file_symbols(left, path), _file_symbols(right, path)
        shared = sorted(own & other)
        if shared:
            same.extend(shared)
        elif own and other:
            parallel.append(path)
        else:
            unknown.append(path)
    if same:
        return [_finding(
            "high", "same-symbol", (left, right), "hold-later",
            holdIds=[_later(left, right)["id"]], paths=exact, symbols=same,
            note="hold only the later session; the other keeps working")]
    if unknown:
        return [_finding(
            "medium", "unknown-symbol-overlap", (left, right), "split-and-share",
            paths=unknown, note="same file, symbols not both declared")]
    return [_finding(
        "low", "parallel-functions", (left, right), "keep-parallel",
        paths=parallel, note="same file, declared symbols are disjoint")]


def _base_finding(left, right, head):
    paths = _exact_overlap(left, right) or _prefix_overlap(left, right)
    if not paths:
        return None
    known = [session["id"] for session in (left, right)
             if session.get("baseCommit") and head
             and session["baseCommit"].lower() != str(head).lower()]
    if known:
        return _finding(
            "severe", "stale-base", (left, right), "block-integrate",
            paths=paths, note="base commit differs from HEAD; block auto-integrate only")
    if any(session.get("baseUnconfirmed") for session in (left, right)):
        return _finding(
            "medium", "unconfirmed-base", (left, right), "split-and-share",
            paths=paths, note="start commit is explicitly unconfirmed; do not auto-integrate")
    return None


def _goal_finding(left, right):
    if _jaccard(_tokens(left.get("purpose")), _tokens(right.get("purpose"))) < 0.55:
        return None
    paths = _exact_overlap(left, right)
    if paths:
        return _finding(
            "high", "duplicate-goal", (left, right), "reuse-existing",
            holdIds=[_later(left, right)["id"]], paths=paths,
            note="similar purpose on the same paths; reuse, hold only the later one")
    return _finding(
        "medium", "duplicate-goal", (left, right), "reuse-existing",
        note="similar purpose on different paths; compare before a second implementation")


def _port_finding(left, right):
    if not (set(left.get("ports") or []) & set(right.get("ports") or [])):
        return None
    resources = set(left.get("resources") or []) | set(right.get("resources") or [])
    if "port-authority" in resources or "restart" in resources:
        return _finding(
            "high", "port-overlap", (left, right), "hold-later",
            holdIds=[_later(left, right)["id"]],
            note="one restart authority; hold only the later claimant")
    return _finding(
        "medium", "port-overlap", (left, right), "split-and-share",
        note="shared port without a restart claim; keep both, share the resource")


def _solo_findings(session):
    rows = []
    if session.get("state") == "expired":
        if session.get("pidAlive") is False:
            rows.append(_finding(
                "low", "recoverable-lease", (session,), "report-only",
                note="owner pid is dead; report only and leave the lease in place"))
        else:
            rows.append(_finding(
                "medium", "unconfirmed-active", (session,), "report-only",
                note="lease is expired but the owner is alive or unconfirmed"))
    if not session.get("confirmed"):
        rows.append(_finding(
            "low", "unconfirmed-session", (session,), "report-only",
            note="session internals were not visible; left unconfirmed"))
    return rows


def _pairs(sessions, head):
    findings, hot = [], set()
    for index, left in enumerate(sessions):
        for right in sessions[index + 1:]:
            rows = _path_findings(left, right)
            for row in (_base_finding(left, right, head), _goal_finding(left, right), _port_finding(left, right)):
                if row:
                    rows.append(row)
            blocking = [row for row in rows if row["band"] in ("medium", "high", "severe")
                        and row["kind"] != "unconfirmed-base"]
            if blocking:
                hot.add(frozenset((left["id"], right["id"])))
            findings.extend(rows)
    return findings, hot


def classify(snapshot):
    sessions = [_session(
        row.get("id"), row.get("agent"), row.get("paths") or [],
        symbols=row.get("symbols"), baseCommit=row.get("baseCommit"),
        baseUnconfirmed=row.get("baseUnconfirmed"),
        ports=row.get("ports"), resources=row.get("resources"),
        state=row.get("state"), pid=row.get("pid"), pidAlive=row.get("pidAlive"),
        lastActivityUtc=row.get("lastActivityUtc"), confirmed=row.get("confirmed"),
        purpose=row.get("purpose"), taskId=row.get("taskId"), source=row.get("source"))
        for row in (snapshot.get("sessions") or [])]
    head = snapshot.get("head") if HEX_RE.match(str(snapshot.get("head") or "")) else None
    findings = []
    for session in sessions:
        findings.extend(_solo_findings(session))
    pair_rows, hot = _pairs(sessions, head)
    findings.extend(pair_rows)
    pair_count = len(sessions) * (len(sessions) - 1) // 2
    held = sorted({item for row in findings for item in row["holdIds"]})
    counts = {band: sum(1 for row in findings if row["band"] == band) for band in BANDS}
    return {
        "schemaVersion": SCHEMA, "head": head, "sessions": sessions, "findings": findings,
        "metrics": {
            "sessionCount": len(sessions), "pairCount": pair_count,
            "parallelPairs": pair_count - len(hot),
            "conflictCount": counts["medium"] + counts["high"] + counts["severe"],
            "duplicatePairs": sum(1 for row in findings if row["kind"] == "duplicate-goal"),
            "heldSessions": len(held), "bands": counts,
        },
        "heldIds": held, "autoApply": False,
    }


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig")), None
    except (OSError, ValueError) as exc:
        return None, type(exc).__name__


def _intent_base(intent):
    base = str(intent.get("base") or "")
    if HEX_RE.match(base):
        return base, False
    return None, bool(base)


def _lease_rows(who):
    agents = {}
    for claim in (who or {}).get("claims") or []:
        if not claim.get("released") and claim.get("taskId"):
            agents[str(claim.get("taskId"))] = claim.get("agent")
    rows = []
    for lease in (who or {}).get("leases") or []:
        pid = lease.get("ownerProcessId")
        stale = lease.get("lifecycle") == "stale" or lease.get("status") == "expired"
        task = lease.get("topic")
        rows.append(_session(
            lease.get("leaseId") or task, agents.get(str(task or "")) or lease.get("role") or "unconfirmed",
            lease.get("targetPaths") or [], taskId=task,
            state="expired" if stale else "active",
            pid=pid if isinstance(pid, int) else None,
            lastActivityUtc=lease.get("expiresAtUtc"),
            confirmed=bool(agents.get(str(task or ""))) or lease.get("ownerState") not in (None, "", "unknown"),
            source="scope-lease"))
    return rows


def _journal_rows(journals, now):
    horizon = now - timedelta(hours=JOURNAL_HOURS)
    rows, historical = [], 0
    for journal in journals or []:
        moment = parse_time(journal.get("updatedAtUtc"))
        if moment is None or moment < horizon:
            historical += 1
            continue
        rows.append(_session(
            "journal:" + str(journal.get("taskId") or "unconfirmed"),
            journal.get("agent") or "unconfirmed", journal.get("plannedScope") or [],
            taskId=journal.get("taskId"), purpose=journal.get("purpose"),
            state="unknown", lastActivityUtc=journal.get("updatedAtUtc"),
            confirmed=False, source="journal"))
    return rows, historical


def _intent_rows(intents):
    rows = []
    for intent in (intents or {}).get("intents") or []:
        if intent.get("state") not in OPEN_INTENT:
            continue
        targets = [item.get("path") for item in (intent.get("targets") or []) if isinstance(item, dict)]
        base, unconfirmed = _intent_base(intent)
        rows.append(_session(
            intent.get("intentId"), intent.get("agent"), targets,
            symbols=intent.get("symbols"), taskId=intent.get("taskId"),
            purpose=intent.get("purpose"), baseCommit=base, baseUnconfirmed=unconfirmed,
            resources=intent.get("surfaces") or [], state=intent.get("state") or "unknown",
            lastActivityUtc=intent.get("admittedAtUtc") or intent.get("proposedAtUtc"),
            confirmed=True, source="change-plane"))
    return rows


def _other_rows(central, ports):
    rows = []
    for claim in (central or {}).get("claims") or []:
        if claim.get("released") or claim.get("state") in ("released", "done"):
            continue
        rows.append(_session(
            "central:" + str(claim.get("worker") or claim.get("id") or "unconfirmed"),
            claim.get("worker") or "unconfirmed", claim.get("paths") or [],
            state="active", pid=claim.get("pid") if isinstance(claim.get("pid"), int) else None,
            confirmed=True, source="central-coord",
            resources=["port-authority"] if claim.get("portAuth") else []))
    for port in ports or []:
        if str(port.get("state") or "") not in PORT_BUSY:
            continue
        rows.append(_session(
            "port:" + str(port.get("leaseId") or port.get("port")),
            port.get("owner") or "unconfirmed", [], taskId=port.get("session"),
            ports=[port.get("port")], state=str(port.get("state")),
            pid=port.get("pid") if isinstance(port.get("pid"), int) else None,
            confirmed=bool(port.get("owner")), source="port-lease"))
    return rows


def _drop_covered_journals(rows):
    owned = {row["taskId"] for row in rows if row.get("confirmed") and row.get("taskId")}
    return [row for row in rows if not (row["source"] == "journal" and row.get("taskId") in owned)]


def sessions_from_parts(who=None, intents=None, central=None, ports=None, journals=None, now=None):
    now = now or utcnow()
    journal_rows, historical = _journal_rows(journals, now)
    rows = _lease_rows(who) + journal_rows + _intent_rows(intents) + _other_rows(central, ports)
    return _drop_covered_journals(rows), historical


def _summary_leases(root):
    """Include expired leases that `who` hides in the compact view."""
    try:
        import agent_scope_lease as scope
        summary = scope.lease_summary(Path(root), use_cache=True)
    except Exception:
        return None
    leases = summary.get("sourceLeases") if isinstance(summary, dict) else None
    return leases or None


def _run_json(argv, timeout=90):
    try:
        done = subprocess.run(
            argv, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None, "spawn-failed"
    if done.returncode != 0:
        return None, "exit-%s" % done.returncode
    lines = [line for line in (done.stdout or "").splitlines() if line.strip().startswith("{")]
    if not lines:
        return None, "empty"
    try:
        return json.loads(lines[-1]), None
    except ValueError:
        return None, "json"


def _read_head(root):
    git = os.environ.get("GIT_EXE") or r"F:\git\cmd\git.exe"
    if not Path(git).is_file():
        git = "git"
    env = os.environ.copy()
    env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        done = subprocess.run(
            [git, "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=20, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return None, "spawn-failed"
    if done.returncode != 0:
        return None, "rev-parse-failed"
    head = (done.stdout or "").strip()
    if not HEX_RE.match(head):
        return None, "head-unconfirmed"
    return head, None


def _port_docs(root, errors):
    folder = Path(root) / "var" / "agent-port-lease" / "leases"
    docs = []
    if not folder.is_dir():
        return docs
    for path in sorted(folder.glob("*.json"))[:80]:
        doc, why = _read_json(path)
        if why or not isinstance(doc, dict):
            errors.append("port-lease:" + (why or "not-object"))
            continue
        docs.append({
            "leaseId": doc.get("leaseId") or path.stem, "owner": doc.get("owner"),
            "session": doc.get("session") or doc.get("sessionId"),
            "port": doc.get("port"), "state": doc.get("state"), "pid": doc.get("pid"),
        })
    return docs


def gather(root, who=None, now=None, head=None, source_errors=None):
    root = Path(root)
    now = now or utcnow()
    errors = list(source_errors or [])
    if who is None:
        who, why = _run_json([
            sys.executable, "-B", str(root / "scripts" / "agent_scope_lease.py"),
            "--root", str(root), "who", "--limit", "40"])
        if why:
            errors.append("scope-lease:" + why)
            who = {}
        full = _summary_leases(root)
        if full:
            who["leases"] = full
            who["leasesOmitted"] = 0
        elif int((who or {}).get("leasesOmitted") or 0):
            errors.append("stale-leases-folded-by-who")
    intents, why = _read_json(root / "data" / "agent-handoff" / "change-plane" / "intents.json")
    if why and (root / "data" / "agent-handoff" / "change-plane" / "intents.json").exists():
        errors.append("change-plane:" + why)
    central, why = _read_json(root / "var" / "central-coord" / "state.json")
    if why and (root / "var" / "central-coord" / "state.json").exists():
        errors.append("central-coord:" + why)
    if head is None:
        head, why = _read_head(root)
        if why:
            errors.append("git:" + why)
    rows, historical = sessions_from_parts(
        who=who, intents=intents, central=central, ports=_port_docs(root, errors),
        journals=(who or {}).get("activeJournals") or [], now=now)
    for row in rows:
        if row.get("pid"):
            row["pidAlive"] = pid_alive(row["pid"])
    omitted = int((who or {}).get("leasesOmitted") or 0)
    if omitted:
        errors.append("leases-omitted:%d" % omitted)
    return {
        "head": head, "nowUtc": iso(now), "sessions": rows,
        "sourceErrors": errors, "historicalJournals": historical, "leasesOmitted": omitted,
    }


def _compare(previous, metrics):
    if not previous:
        return {"baseline": True}
    old = previous.get("metrics") or {}
    return {
        "baseline": False,
        "conflictDelta": metrics["conflictCount"] - int(old.get("conflictCount") or 0),
        "duplicateDelta": metrics["duplicatePairs"] - int(old.get("duplicatePairs") or 0),
        "heldDelta": metrics["heldSessions"] - int(old.get("heldSessions") or 0),
        "parallelDelta": metrics["parallelPairs"] - int(old.get("parallelPairs") or 0),
    }


def write_board(root, report):
    store = Path(root) / STORE_REL
    store.mkdir(parents=True, exist_ok=True)
    board = store / "board.json"
    previous = _read_json(board)[0] if board.is_file() else None
    report = dict(report)
    report["comparedToPrevious"] = _compare(previous, report["metrics"])
    report["previousObservedAtUtc"] = (previous or {}).get("observedAtUtc")
    tmp = board.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=True, indent=2), encoding="utf-8")
    os.replace(tmp, board)
    event = {
        "atUtc": report.get("observedAtUtc"),
        "sessionCount": report["metrics"]["sessionCount"],
        "conflictCount": report["metrics"]["conflictCount"],
        "parallelPairs": report["metrics"]["parallelPairs"],
        "heldSessions": report["metrics"]["heldSessions"],
        "autoApply": False,
    }
    with (store / "events.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=True) + "\n")
    (store / "LATEST.md").write_text("\n".join([
        "# coord watch", "",
        "- observed: `%s`" % report.get("observedAtUtc"),
        "- head: `%s`" % (report.get("head") or "unconfirmed"),
        "- sessions: %s" % report["metrics"]["sessionCount"],
        "- parallel pairs: %s" % report["metrics"]["parallelPairs"],
        "- conflicts: %s" % report["metrics"]["conflictCount"],
        "- held sessions: %s" % report["metrics"]["heldSessions"],
        "- autoApply: false", "",
        "Derived from board.json. Deleting this file does not delete the board.",
    ]) + "\n", encoding="utf-8")
    return board


def watch(root):
    snapshot = gather(root)
    report = classify(snapshot)
    report["observedAtUtc"] = snapshot.get("nowUtc")
    report["sourceErrors"] = snapshot.get("sourceErrors") or []
    report["historicalJournals"] = snapshot.get("historicalJournals")
    report["mode"] = "watch"
    return report, write_board(root, report)


def restore(root):
    doc, why = _read_json(Path(root) / STORE_REL / "board.json")
    if why or not isinstance(doc, dict):
        raise WatchError("board-missing")
    return doc


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("watch", help="read-only gather, classify, and persist the board")
    sub.add_parser("restore", help="print the last board without gathering")
    classify_cmd = sub.add_parser("classify", help="classify a snapshot JSON file")
    classify_cmd.add_argument("--snapshot", required=True)
    sub.add_parser("apply", help="refused; auto coordination is not enabled")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    root = Path(args.root)
    if args.action == "apply":
        print(json.dumps({"schemaVersion": SCHEMA, "status": "refused",
                          "reason": "auto-apply-disabled", "autoApply": False}, ensure_ascii=True))
        return 3
    if args.action == "restore":
        try:
            doc = restore(root)
        except WatchError as exc:
            print(json.dumps({"schemaVersion": SCHEMA, "status": "missing",
                              "reason": str(exc)}, ensure_ascii=True))
            return 2
        print(json.dumps({"schemaVersion": SCHEMA, "status": "restored",
                          "observedAtUtc": doc.get("observedAtUtc"),
                          "metrics": doc.get("metrics"), "autoApply": False}, ensure_ascii=True))
        return 0
    if args.action == "classify":
        snapshot, why = _read_json(args.snapshot)
        if why or not isinstance(snapshot, dict):
            print(json.dumps({"schemaVersion": SCHEMA, "status": "bad-snapshot",
                              "reason": why or "not-object"}, ensure_ascii=True))
            return 2
        print(json.dumps(classify(snapshot), ensure_ascii=True))
        return 0
    report, path = watch(root)
    print(json.dumps({
        "schemaVersion": SCHEMA, "status": "watched", "board": str(path),
        "metrics": report["metrics"], "sourceErrors": report.get("sourceErrors") or [],
        "autoApply": False, "heldIds": report.get("heldIds") or [],
    }, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
