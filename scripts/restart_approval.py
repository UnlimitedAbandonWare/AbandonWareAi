#!/usr/bin/env python3
"""restart_approval — one-shot restart approval tokens (no re-asking).

Token file: <dir>/<task>.json  (default var/restart-approval/).
Flow: the user approves a restart once -> `grant` writes a token. Before the
restart the agent runs `check`; a valid token means proceed WITHOUT asking the
user again, then `consume` burns one use afterwards. Asking while a valid
token exists is a rule violation (docs/agents-rules/DEMO1-NO-QUESTION-AUTO.md).

Commands:
  grant   --task <id> [--ttl-hours 6] [--uses 1] [--by <who>] [--note <text>]
  check   --task <id> [--json]   exit 0 VALID | 4 missing | 5 expired | 6 exhausted
  consume --task <id> [--json]   burn one use; same failure exits as check
  status  [--json]               list all tokens (read-only)

task ids match [A-Za-z0-9][A-Za-z0-9_.-]* — the id is a file name, no slashes.

Every grant/check/consume appends one NDJSON record to <dir>/trace.jsonl
(pure file I/O — CREATE_NO_WINDOW-safe by construction). `check`/`consume`
accept `--notify-window`: on a NO_TOKEN or EXHAUSTED verdict it opens a
non-blocking visible signal window (Windows only) so the HOLD reaches the
user without a question card; skipped when AWX_SUPPRESS_UI_ALERTS=1.
"""
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DIR = ROOT / "var" / "restart-approval"
TASK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,119}$")
SCHEMA = "awx.restart-approval.v1"
TRACE_NAME = "trace.jsonl"
TRACE_SCHEMA = "awx.restart-approval.trace.v1"
NOTIFY_VERDICTS = ("NO_TOKEN", "EXHAUSTED")
_IS_WINDOWS = os.name == "nt"


def utcnow():
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def parse_iso(text):
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def token_path(directory, task):
    if not TASK_ID.match(task or ""):
        raise ValueError("invalid task id")
    return Path(directory) / (task + ".json")


def read_token(directory, task):
    path = token_path(directory, task)
    if not path.is_file():
        return None, "missing"
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None, "corrupt"
    if doc.get("task") != task or doc.get("schemaVersion") != SCHEMA:
        return None, "corrupt"
    return doc, None


def evaluate(doc, now):
    """-> (exitCode, word, detail) for a loaded token."""
    if doc is None:
        return 4, "NO_TOKEN", "no approval token on file; ask the user once, then grant"
    exp = parse_iso(doc.get("expiresAtUtc"))
    if exp is not None and now > exp:
        return 5, "EXPIRED", "token expired at %s; ask once, then re-grant" % doc["expiresAtUtc"]
    if int(doc.get("usesRemaining") or 0) <= 0:
        return 6, "EXHAUSTED", "token uses exhausted; ask once, then re-grant"
    return 0, "VALID", "valid token - proceed without re-asking; consume after the restart"


def write_token(directory, doc):
    path = token_path(directory, doc["task"])
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def event(doc, action, by):
    doc.setdefault("events", []).append({"at": iso(utcnow()), "action": action, "by": by or "agent"})


def ui_alerts_suppressed():
    return os.environ.get("AWX_SUPPRESS_UI_ALERTS", "").strip().lower() in ("1", "true", "yes", "on")


def append_trace(directory, entry):
    """Append one NDJSON record to <dir>/trace.jsonl. Pure file I/O (no
    subprocess), so it is CREATE_NO_WINDOW-safe by construction. Never raises."""
    try:
        d = Path(directory)
        d.mkdir(parents=True, exist_ok=True)
        rec = {"schemaVersion": TRACE_SCHEMA, "ts": iso(utcnow())}
        rec.update(entry)
        with open(d / TRACE_NAME, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _sanitize_alert_text(text, limit=180):
    safe = re.sub(r"[^A-Za-z0-9 ._\-\[\]:/=()]", " ", text)
    return re.sub(r"\s+", " ", safe).strip()[:limit]


def spawn_notify_window(title, message):
    """Open a non-blocking visible signal window (Windows only).
    Never raises, never waits — the caller's turn keeps moving."""
    if not _IS_WINDOWS:
        return False
    try:
        msg = _sanitize_alert_text(message)
        subprocess.Popen(
            ["cmd.exe", "/c", "start", _sanitize_alert_text(title, 60),
             "cmd.exe", "/c", "echo %s & echo. & timeout /t 20 >nul" % msg],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL, close_fds=True)
        return True
    except Exception:
        return False


def _trace_and_notify(args, task, verdict, code, detail):
    """Record the structured trace line, then optionally raise the visible
    signal window for NO_TOKEN/EXHAUSTED (skipped under AWX_SUPPRESS_UI_ALERTS=1)."""
    requested = bool(getattr(args, "notify_window", False))
    if not requested:
        state = "not-requested"
    elif verdict not in NOTIFY_VERDICTS:
        state = "verdict-clear"
    elif ui_alerts_suppressed():
        state = "suppressed"
    else:
        spawned = spawn_notify_window(
            "AWX-RESTART-APPROVAL",
            "[AWX] restart-approval %s task=%s :: %s" % (verdict, task, detail))
        state = "spawned" if spawned else "spawn-failed"
    append_trace(args.dir, {"action": args.cmd, "task": task, "verdict": verdict,
                            "exitCode": code, "detail": (detail or "")[:300],
                            "notifyWindow": state})
    return state


def cmd_grant(args):
    now = utcnow()
    ttl = timedelta(hours=args.ttl_hours)
    old, _ = read_token(args.dir, args.task)
    doc = {
        "schemaVersion": SCHEMA,
        "task": args.task,
        "grantedBy": args.by or "user",
        "grantedAtUtc": iso(now),
        "expiresAtUtc": iso(now + ttl),
        "usesTotal": args.uses,
        "usesRemaining": args.uses,
        "note": args.note or "",
        "events": (old or {}).get("events", [])[-20:],
    }
    event(doc, "grant", args.by)
    write_token(args.dir, doc)
    _trace_and_notify(args, args.task, "GRANTED", 0, "granted ttl=%sh uses=%d" % (args.ttl_hours, args.uses))
    out = {"action": "grant", "task": args.task, "expiresAtUtc": doc["expiresAtUtc"],
           "usesRemaining": doc["usesRemaining"], "file": str(token_path(args.dir, args.task))}
    print(json.dumps(out, ensure_ascii=False) if args.json
          else "granted task=%s expires=%s uses=%d" % (args.task, doc["expiresAtUtc"], doc["usesRemaining"]))
    return 0


def cmd_check(args):
    doc, load_err = read_token(args.dir, args.task)
    code, word, detail = evaluate(doc, utcnow())
    if load_err == "corrupt":
        code, word, detail = 4, "CORRUPT", "token file unreadable; treat as no token"
    _trace_and_notify(args, args.task, word, code, detail)
    out = {"action": "check", "task": args.task, "verdict": word, "exitCode": code,
           "detail": detail}
    if doc:
        out.update({k: doc.get(k) for k in
                    ("grantedBy", "grantedAtUtc", "expiresAtUtc", "usesRemaining", "note")})
    print(json.dumps(out, ensure_ascii=False, indent=2 if args.json else None)
          if args.json else "%s task=%s :: %s" % (word, args.task, detail))
    return code


def cmd_consume(args):
    doc, load_err = read_token(args.dir, args.task)
    code, word, detail = evaluate(doc, utcnow())
    if load_err == "corrupt":
        code, word, detail = 4, "CORRUPT", "token file unreadable"
    if code != 0:
        _trace_and_notify(args, args.task, word, code, detail)
        out = {"action": "consume", "task": args.task, "verdict": word, "exitCode": code, "detail": detail}
        print(json.dumps(out, ensure_ascii=False) if args.json else "%s :: %s" % (word, detail))
        return code
    doc["usesRemaining"] = int(doc["usesRemaining"]) - 1
    event(doc, "consume", args.by)
    write_token(args.dir, doc)
    _trace_and_notify(args, args.task, "CONSUMED", 0,
                      "token consumed; usesRemaining=%d" % doc["usesRemaining"])
    out = {"action": "consume", "task": args.task, "verdict": "CONSUMED",
           "usesRemaining": doc["usesRemaining"]}
    print(json.dumps(out, ensure_ascii=False) if args.json
          else "consumed task=%s remaining=%d" % (args.task, doc["usesRemaining"]))
    return 0


def cmd_status(args):
    directory = Path(args.dir)
    rows = []
    if directory.is_dir():
        for path in sorted(directory.glob("*.json")):
            try:
                doc = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
            code, word, _ = evaluate(doc, utcnow())
            rows.append({"task": doc.get("task"), "verdict": word,
                         "expiresAtUtc": doc.get("expiresAtUtc"),
                         "usesRemaining": doc.get("usesRemaining"),
                         "grantedBy": doc.get("grantedBy")})
    if args.json:
        print(json.dumps({"action": "status", "tokens": rows}, ensure_ascii=False, indent=2))
    else:
        for r in rows:
            print("%s task=%s uses=%s expires=%s by=%s"
                  % (r["verdict"], r["task"], r["usesRemaining"], r["expiresAtUtc"], r["grantedBy"]))
        if not rows:
            print("no tokens")
    return 0


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", default=str(DEFAULT_DIR), help="token directory")
    ap.add_argument("--json", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("grant", "check", "consume"):
        sp = sub.add_parser(name)
        sp.add_argument("--task", required=True)
        sp.add_argument("--by", default="")
        if name in ("check", "consume"):
            sp.add_argument("--notify-window", dest="notify_window", action="store_true",
                            help="on NO_TOKEN/EXHAUSTED open a non-blocking visible signal "
                                 "window (skipped under AWX_SUPPRESS_UI_ALERTS=1)")
        if name == "grant":
            sp.add_argument("--ttl-hours", type=float, default=6.0)
            sp.add_argument("--uses", type=int, default=1)
            sp.add_argument("--note", default="")
    sub.add_parser("status")
    args = ap.parse_args(argv)
    try:
        return {"grant": cmd_grant, "check": cmd_check,
                "consume": cmd_consume, "status": cmd_status}[args.cmd](args)
    except ValueError as e:
        print("error: %s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
