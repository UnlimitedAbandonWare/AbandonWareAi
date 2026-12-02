"""interrupt_audit.py - read-only "user interruption" counter.

Counts, inside a --since/--until window:
  * codex_approval_requests: actual approval/interrupt calls in Codex rollout
    session jsonl (exec/apply_patch/mcp/elicitation/request_user_input).
  * threads_by_policy: Codex threads created in window, grouped by
    approval_mode + sandbox_policy type (~/.codex/state_5.sqlite).
  * toasts_by_app: Windows toast notifications per app
    (%LOCALAPPDATA%\\Microsoft\\Windows\\Notifications\\wpndatabase.db).
    The live db (+ -wal/-shm) is copied to a temp dir first; only app ids
    and counts are emitted - never notification payload text.
  * hook_blocks: agent-work-guard hook decisions that blocked a tool call
    (var/agent-work-guard/hook-trace.jsonl, decision == block|deny).
  * console_task_runs: non-hidden scheduled tasks whose LastRunTime is in
    the window (schtasks + Get-ScheduledTask).

Read-only: sqlite opened via file:...?mode=ro URI, wpn db copied, no writes.
No secrets/notification bodies/command text are emitted.
"""

import argparse
import csv
import datetime as dt
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile

FILETIME_EPOCH_MS = 11644473600000  # 1601-01-01 -> 1970-01-01 in ms


def _ro(path):
    """Open sqlite read-only via URI (never creates / never writes)."""
    return sqlite3.connect("file:%s?mode=ro" % path.replace("\\", "/"), uri=True)


def parse_dt(s):
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    d = dt.datetime.fromisoformat(s)
    if d.tzinfo is None:
        d = d.astimezone()  # naive -> local tz
    return d


def _ms(d):
    return int(d.timestamp() * 1000)


# ---------------------------------------------------------------- rollouts
APPROVAL_NEEDLE = re.compile(
    rb"approval|elicit|request_user_input|requestUserInput", re.I
)


def classify_approval(ptype, name):
    t = ((ptype or "") + " " + (name or "")).lower()
    if "request_user_input" in t or "requestuserinput" in t:
        return "request_user_input"
    if "elicit" in t:
        return "elicitation"
    if "approval" in t or "permission" in t:
        if "mcp" in t:
            return "mcp"
        if "patch" in t or "file" in t:
            return "apply_patch"
        if "exec" in t or "command" in t or "shell" in t or "tool" in t:
            return "exec"
        return "other"
    return None


def _day_dirs(root, since_d, until_d):
    out = []
    if not os.path.isdir(root):
        return out
    lo = (since_d.date() - dt.timedelta(days=1)).isoformat()
    hi = (until_d.date() + dt.timedelta(days=1)).isoformat()
    for y in os.listdir(root):
        for m in _ls(os.path.join(root, y)):
            for d in _ls(os.path.join(root, y, m)):
                day = "%s-%s-%s" % (y, m, d)
                if lo <= day <= hi:
                    out.append(os.path.join(root, y, m, d))
    return sorted(out)


def _ls(p):
    try:
        return os.listdir(p)
    except OSError:
        return []


def scan_rollouts(sessions_dir, since_ms, until_ms):
    buckets = {"exec": 0, "apply_patch": 0, "mcp": 0,
               "elicitation": 0, "request_user_input": 0, "other": 0}
    raw_types = {}
    files = 0
    for ddir in _day_dirs(sessions_dir,
                          dt.datetime.fromtimestamp(since_ms / 1000),
                          dt.datetime.fromtimestamp(until_ms / 1000)):
        for fn in _ls(ddir):
            if not fn.endswith(".jsonl"):
                continue
            files += 1
            fp = os.path.join(ddir, fn)
            try:
                fh = open(fp, "rb")
            except OSError:
                continue
            with fh:
                for line in fh:
                    if not APPROVAL_NEEDLE.search(line):
                        continue
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    ts = rec.get("timestamp") or rec.get("at")
                    if ts:
                        try:
                            rms = _ms(parse_dt(str(ts)))
                        except ValueError:
                            rms = None
                        if rms is not None and not (since_ms <= rms < until_ms):
                            continue
                    pay = rec.get("payload")
                    if not isinstance(pay, dict):
                        pay = rec if isinstance(rec, dict) else {}
                    ptype = str(pay.get("type") or rec.get("type") or "")
                    name = str(pay.get("name") or pay.get("tool_name") or "")
                    item = pay.get("item")
                    if isinstance(item, dict):
                        ptype += "/" + str(item.get("type") or "")
                        name = name or str(item.get("name") or "")
                    b = classify_approval(ptype, name)
                    if b is None:
                        continue
                    buckets[b] += 1
                    raw_types[ptype] = raw_types.get(ptype, 0) + 1
    total = sum(buckets.values())
    return {"total": total, "by_kind": buckets,
            "raw_types": raw_types, "files_scanned": files}


# ---------------------------------------------------------------- threads
def scan_threads(state_db, since_ms, until_ms):
    out = {}
    err = None
    if not os.path.exists(state_db):
        return {"by_policy": out, "error": "missing", "run": "not_observed"}
    try:
        c = _ro(state_db)
        rows = c.execute(
            "select approval_mode, sandbox_policy from threads "
            "where coalesce(created_at_ms, created_at*1000) >= ? "
            "and coalesce(created_at_ms, created_at*1000) < ?",
            (since_ms, until_ms)).fetchall()
        for am, sp in rows:
            stype = "?"
            if sp:
                try:
                    stype = str(json.loads(sp).get("type") or "?")
                except ValueError:
                    stype = "unparsed"
            key = "%s/%s" % (am or "?", stype)
            out[key] = out.get(key, 0) + 1
        c.close()
    except Exception as e:  # noqa: BLE001 - report, never crash audit
        err = str(e)
    return {"by_policy": out, "error": err,
            "run": "ok" if err is None else "error"}


# ---------------------------------------------------------------- toasts
def scan_toasts(wpn_db, since_ms, until_ms):
    out = {"by_app": {}, "error": None, "run": "not_observed"}
    if not os.path.exists(wpn_db):
        out["error"] = "missing"
        return out
    tmp = tempfile.mkdtemp(prefix="interrupt_audit_")
    try:
        dst = os.path.join(tmp, "wpn.db")
        for suf in ("", "-wal", "-shm"):
            src = wpn_db + suf
            if os.path.exists(src):
                shutil.copy2(src, dst + suf)
        c = _ro(dst)
        lo = (since_ms + FILETIME_EPOCH_MS) * 10000
        hi = (until_ms + FILETIME_EPOCH_MS) * 10000
        rows = c.execute(
            "select coalesce(h.PrimaryId,'?'), count(*) "
            "from Notification n left join NotificationHandler h "
            "on n.HandlerId = h.RecordId "
            "where n.ArrivalTime >= ? and n.ArrivalTime < ? "
            "group by 1 order by 2 desc", (lo, hi)).fetchall()
        out["by_app"] = {str(r[0]): r[1] for r in rows}
        c.close()
        out["run"] = "ok"
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)
        out["run"] = "error"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out


# ---------------------------------------------------------------- hooks
def scan_hooks(trace_jsonl, since_ms, until_ms):
    out = {"total": 0, "by_reason": {}, "by_tool": {},
           "error": None, "run": "not_observed"}
    if not os.path.exists(trace_jsonl):
        out["error"] = "missing"
        return out
    n = 0
    try:
        with open(trace_jsonl, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line or '"block"' not in line and '"deny"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if str(rec.get("decision") or "") not in ("block", "deny"):
                    continue
                at = rec.get("at")
                if at:
                    try:
                        rms = _ms(parse_dt(str(at)))
                    except ValueError:
                        continue
                    if not (since_ms <= rms < until_ms):
                        continue
                n += 1
                rc = str(rec.get("reasonCode") or "?")
                tn = str(rec.get("toolName") or "?")
                out["by_reason"][rc] = out["by_reason"].get(rc, 0) + 1
                out["by_tool"][tn] = out["by_tool"].get(tn, 0) + 1
        out["total"] = n
        out["run"] = "ok"
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)
        out["run"] = "error"
    return out


# ---------------------------------------------------------------- item histogram
def scan_item_types(history_db, since_ms, until_ms):
    """Observability only: item_type histogram for the window (full scan)."""
    out = {"by_type": {}, "error": None, "run": "not_observed"}
    if not os.path.exists(history_db):
        out["error"] = "missing"
        return out
    try:
        c = _ro(history_db)
        rows = c.execute(
            "select item_type, count(*) from thread_items "
            "where created_at_ms >= ? and created_at_ms < ? "
            "group by item_type order by 2 desc",
            (since_ms, until_ms)).fetchall()
        out["by_type"] = {str(r[0]): r[1] for r in rows}
        c.close()
        out["run"] = "ok"
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)
        out["run"] = "error"
    return out


# ---------------------------------------------------------------- scheduled tasks
def scan_console_tasks(since_dt, until_dt):
    out = {"count": None, "tasks": [], "error": None, "run": "not_observed"}
    try:
        q = subprocess.run(
            ["schtasks", "/query", "/v", "/fo", "csv"],
            capture_output=True, text=True, timeout=60,
            encoding="utf-8", errors="replace")
        if q.returncode != 0:
            out["error"] = "schtasks rc=%d" % q.returncode
            out["run"] = "error"
            return out
        rows = list(csv.DictReader(io.StringIO(q.stdout)))
        cand = []
        for r in rows:
            lt = (r.get("Last Run Time") or "").strip()
            if not lt or lt.upper() == "N/A":
                continue
            for fmt in ("%m/%d/%Y %I:%M:%S %p", "%Y-%m-%d %H:%M:%S",
                        "%Y-%m-%d %H:%M"):
                try:
                    d = dt.datetime.strptime(lt, fmt).astimezone()
                    break
                except ValueError:
                    d = None
            if d is None or not (since_dt <= d < until_dt):
                continue
            cand.append(r.get("TaskName") or "?")
        if not cand:
            out["count"] = 0
            out["run"] = "ok"
            return out
        # hidden flag needs Get-ScheduledTask; fetch once, join on path+name
        ps = ("Get-ScheduledTask | ForEach-Object { "
              "$p = ($_.TaskPath + $_.TaskName); "
              "[PSCustomObject]@{N=$p; H=[bool]$_.Settings.Hidden} } "
              "| ConvertTo-Json -Compress")
        g = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True, text=True, timeout=120)
        hidden = {}
        if g.returncode == 0 and g.stdout.strip():
            try:
                data = json.loads(g.stdout)
                if isinstance(data, dict):
                    data = [data]
                hidden = {d["N"].lower(): bool(d["H"]) for d in data}
            except ValueError:
                pass
        vis = [t for t in cand
               if not hidden.get(("\\" + t.lstrip("\\")).lower()
                                 if not t.startswith("\\") else t.lower(),
                                 hidden.get(t.lower(), False))]
        out["tasks"] = sorted(vis)
        out["count"] = len(vis)
        out["run"] = "ok"
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)
        out["run"] = "error"
    return out


# ---------------------------------------------------------------- main
def default_paths():
    home = os.path.expanduser("~")
    la = os.environ.get("LOCALAPPDATA",
                        os.path.join(home, "AppData", "Local"))
    return {
        "sessions": os.path.join(home, ".codex", "sessions"),
        "state": os.path.join(home, ".codex", "state_5.sqlite"),
        "history": os.path.join(home, ".codex", "thread_history_1.sqlite"),
        "wpn": os.path.join(la, "Microsoft", "Windows",
                            "Notifications", "wpndatabase.db"),
        "hook_trace": os.path.join("var", "agent-work-guard",
                                   "hook-trace.jsonl"),
    }


def audit(since, until=None, paths=None, items_histogram=True):
    until = until or dt.datetime.now().astimezone()
    paths = paths or default_paths()
    sm, um = _ms(since), _ms(until)
    approvals = scan_rollouts(paths["sessions"], sm, um)
    threads = scan_threads(paths["state"], sm, um)
    toasts = scan_toasts(paths["wpn"], sm, um)
    hooks = scan_hooks(paths["hook_trace"], sm, um)
    tasks = scan_console_tasks(since, until)
    res = {
        "window": {"since": since.isoformat(), "until": until.isoformat()},
        "codex_approval_requests": {
            "total": approvals["total"],
            "exec": approvals["by_kind"]["exec"],
            "apply_patch": approvals["by_kind"]["apply_patch"],
            "mcp": approvals["by_kind"]["mcp"],
            "elicitation": approvals["by_kind"]["elicitation"],
            "request_user_input": approvals["by_kind"]["request_user_input"],
            "other": approvals["by_kind"]["other"],
            "raw_types": approvals["raw_types"],
            "files_scanned": approvals["files_scanned"],
        },
        "threads_by_policy": threads["by_policy"],
        "toasts_by_app": toasts["by_app"],
        "hook_blocks": hooks["total"],
        "hook_blocks_detail": {"by_reason": hooks["by_reason"],
                               "by_tool": hooks["by_tool"]},
        "console_task_runs": {"count": tasks["count"],
                              "tasks": tasks["tasks"]},
        "run_status": {
            "threads": threads["run"], "toasts": toasts["run"],
            "hooks": hooks["run"], "console_tasks": tasks["run"],
        },
        "errors": {k: v for k, v in (
            ("threads", threads["error"]), ("toasts", toasts["error"]),
            ("hooks", hooks["error"]), ("console_tasks", tasks["error"]))
            if v},
    }
    if items_histogram:
        it = scan_item_types(paths["history"], sm, um)
        res["thread_items_by_type"] = it["by_type"]
        res["run_status"]["thread_items"] = it["run"]
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--since", required=True,
                    help="window start, e.g. 2026-11-01T12:00")
    ap.add_argument("--until", default=None, help="window end (default now)")
    ap.add_argument("--json", action="store_true", help="JSON output")
    ap.add_argument("--no-items-histogram", action="store_true",
                    help="skip the ~1min thread_items type scan")
    a = ap.parse_args(argv)
    since = parse_dt(a.since)
    until = parse_dt(a.until) if a.until else None
    res = audit(since, until, items_histogram=not a.no_items_histogram)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        car = res["codex_approval_requests"]
        print("window %s -> %s" % (res["window"]["since"],
                                   res["window"]["until"]))
        print("codex_approval_requests: %d %s" % (
            car["total"], {k: v for k, v in car.items()
                           if k not in ("total", "raw_types",
                                        "files_scanned") and v}))
        print("threads_by_policy: %s" % res["threads_by_policy"])
        print("toasts_by_app: %s" % res["toasts_by_app"])
        print("hook_blocks: %d %s" % (res["hook_blocks"],
                                      res["hook_blocks_detail"]["by_reason"]))
        print("console_task_runs: %s" % res["console_task_runs"]["count"])
        if res["errors"]:
            print("errors: %s" % res["errors"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
