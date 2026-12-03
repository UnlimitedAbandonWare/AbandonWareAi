#!/usr/bin/env python3
"""Shared .bat/.cmd run ledger for demo-1 (directive devin-bat-run-ledger-58a6f2c1).

Appends one JSONL line per phase to var\\bat-runs\\YYYYMMDD.jsonl
(schema awx.bat_run.v1): ts_kst, bat, args(masked), caller, cwd, head, exit,
duration_s, runId, result_path, phase, runKey. Optional additive fields:
traceId, executionMode (headless|interactive|reused), workerReused, logPath,
stderrPath, errorSummary (redacted, <=300 chars), failureSignature,
approvalVerdict, alertWindowSpawned, callerMode, decisionState, reflectionStage,
failureReason (redacted, <=300 chars).

Usage:
  bat_run_ledger.py newrun                              -> prints "<runKey> <epoch_ms>"
  bat_run_ledger.py begin-hook --bat N [--args S]       -> one spawn: appends
                           the hook begin record AND prints "<runKey> <epoch_ms>"
  bat_run_ledger.py append [--phase begin|end] --bat N [--args S] [--runkey K]
                           [--exit N] [--t0 MS] [--runid R] [--result PATH]
                           [--trace-id S] [--execution-mode M] [--worker-reused [0|1]]
                           [--log-path P] [--stderr-path P] [--error-summary S]
                           [--failure-signature S] [--approval-verdict S]
                           [--alert-window-spawned [0|1]]
  begin-hook and append also accept --caller-mode S, --decision-state S,
                           --reflection-stage S, --failure-reason S
  bat_run_ledger.py tail [--days N] [--bat NAME]
  bat_run_ledger.py summary --days N
  bat_run_ledger.py should-run <bat>     (advisory: RUN=0 / SKIP_RECENT_OK=3 / FIX_FIRST=4)
  bat_run_ledger.py backfill --from var\\rag-launcher --days N
"""
import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone

SCHEMA = "awx.bat_run.v1"
KST = timezone(timedelta(hours=9))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEDGER_DIR = os.environ.get("AWX_BATRUN_DIR") or os.path.join(ROOT, "var", "bat-runs")

_SECRET_NAMES = (
    r"token|key|secret|password|passwd|api[-_]?key|auth|authorization|credential|"
    r"bearer|client[-_]secret|cookie"
)
_SECRET_VALUE = (
    r""""(?:\\[\s\S]|[^"\\])*(?:"|\\?$)"""
    r"""|'(?:\\[\s\S]|[^'\\])*(?:'|\\?$)"""
    # A comma or semicolon is part of the value unless it introduces another field.
    r"""|(?:[^\s;,"']|[;,](?![ \t]+[\w.-]+[ \t]*=))+"""
)
_SECRET = re.compile(
    r"""(?i)(?P<url>\b[a-z][a-z0-9+.-]*://)[^\s/:@<>"']+:[^\s/?#<>"']+@"""
    r"""|(?P<cookie>\bcookie[ \t]*[:=][ \t]*)(?!["']|\[REDACTED\])[^\r\n]+"""
    rf"""|(?P<field>(?:\b|[_-])(?:{_SECRET_NAMES})["']?[ \t]*[:=][ \t]*"""
    rf"""|(?<![\w-])--(?:[\w-]+[-_])?(?:{_SECRET_NAMES})[ \t]+)"""
    rf"""(?:(?:bearer|basic)[ \t]+)?(?:{_SECRET_VALUE})"""
    rf"""|(?P<scheme>\b(?:bearer|basic)[ \t]+)(?:{_SECRET_VALUE})"""
    r"""|\b(?:sk|xai|gsk|gh[pousr]|github_pat|xox[baprs])[-_][A-Za-z0-9_-]{12,}"""
    r"""|\bAIza[A-Za-z0-9_-]{20,}|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}"""
)
_LIFECYCLE_FIELDS = (
    ("caller_mode", "callerMode", 64),
    ("decision_state", "decisionState", 64),
    ("reflection_stage", "reflectionStage", 64),
    ("failure_reason", "failureReason", 300),
)
_REDACTED_FIELDS = (("args", 1000), ("errorSummary", 300)) + tuple(
    (field, limit) for _, field, limit in _LIFECYCLE_FIELDS
)
ENV_SECRET_NAME = re.compile(
    r"(?i)(token|key|secret|password|passwd|credential|bearer)")

# W06: hook-spawned children must never flash a console window.
_CREATE_NO_WINDOW = (getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
                     if os.name == "nt" else 0)


def _now_kst():
    return datetime.now(KST)


def _ts_kst(dt=None):
    return (dt or _now_kst()).isoformat(timespec="seconds")


def _redact(value, limit):
    def replace(match):
        if match.group("url"):
            return match.group("url") + "[REDACTED]@"
        prefix = match.group("cookie") or match.group("field") or match.group("scheme") or ""
        return prefix + "[REDACTED]"

    return _SECRET.sub(replace, str(value))[:limit]


def mask_args(s):
    return _redact(s, 1000) if s else ""


def detect_caller(env=None):
    env = env if env is not None else os.environ
    if env.get("AWX_CALLER"):
        return env["AWX_CALLER"][:32]
    # Only active-session identifiers count as agent callers. Credential-like
    # vars (*_API_KEY, *_TOKEN, *_SECRET) are machine-global and must never
    # attribute a run (a persistent DEVIN_API_KEY used to force "devin").
    if any(env.get(n) for n in
           ("DEVIN", "DEVIN_SESSION_ID", "DEVIN_ACTIVE", "DEVIN_TASK_ID")):
        return "devin"
    if any(env.get(n) for n in
           ("CODEX", "CODEX_SESSION", "CODEX_THREAD_ID", "CODEX_ACTIVE")):
        return "codex"
    if env.get("ANTIGRAVITY") or env.get("AGY_SESSION"):
        return "agy"
    if env.get("AGENT_SESSION") or env.get("AWX_AGENT_WORKER"):
        return "agent"
    return "user"


def _nmb_note(func, exc):
    print("[NMB] %s: %s: %s" % (func, type(exc).__name__, str(exc)[:80]),
          file=sys.stderr)


def git_head(root=ROOT):
    for git in (os.environ.get("AWX_GIT"), "F:\\git\\cmd\\git.exe", "git"):
        try:
            out = subprocess.run(
                [git, "-C", root, "rev-parse", "--short", "HEAD"],
                capture_output=True, text=True, timeout=10,
                creationflags=_CREATE_NO_WINDOW,
                env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})
            if out.returncode == 0:
                return out.stdout.strip()
        # nmb1110: best-effort — try the next git candidate; total failure already surfaces as head=None
        except Exception:
            continue
    return None


def tree_dirty(root=ROOT):
    """True when tracked working tree differs (untracked files ignored)."""
    for git in (os.environ.get("AWX_GIT"), "F:\\git\\cmd\\git.exe", "git"):
        try:
            out = subprocess.run(
                [git, "-C", root, "status", "--porcelain", "--untracked-files=no"],
                capture_output=True, text=True, timeout=20,
                creationflags=_CREATE_NO_WINDOW,
                env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})
            if out.returncode == 0:
                return bool(out.stdout.strip())
            return None
        # nmb1110: best-effort — try the next git candidate; failure surfaces as None -> callers print "tree check failed"
        except Exception:
            continue
    return None


def ledger_path(day=None):
    day = day or _now_kst().strftime("%Y%m%d")
    return os.path.join(LEDGER_DIR, day + ".jsonl")


def _redact_record_fields(rec):
    for field, limit in _REDACTED_FIELDS:
        value = rec.get(field)
        if value is not None:
            rec[field] = mask_args(value) if field == "args" else _redact(value, limit)


def append_record(rec, *, hook=False):
    os.makedirs(LEDGER_DIR, exist_ok=True)
    rec = dict(rec)
    if hook and rec.get("phase") == "end":
        # Environment key/t0 are labels, not evidence of a currently open run.
        # Keep the existing three-day reader scope; incomplete history is unknown.
        try:
            matches = [r for r in iter_records(strict=True) if r.get("runKey") == rec.get("runKey")]
        except (ValueError, UnicodeError, TypeError, AttributeError):
            return None
        if len(matches) != 1:
            return None
        begin = matches[0]
        if (begin.get("phase") != "begin" or not isinstance(begin.get("bat"), str)
                or begin["bat"].lower() != rec["bat"].lower()
                or type(begin.get("invocationStartedAtMs")) is not int
                or begin["invocationStartedAtMs"] != rec.get("invocationStartedAtMs")):
            return None
        # Snapshot check only: this read/append pair is not a cross-process CAS.
    _redact_record_fields(rec)
    rec["schemaVersion"] = SCHEMA
    rec.setdefault("ts_kst", _ts_kst())
    rec.setdefault("caller", detect_caller())
    rec.setdefault("head", git_head())
    with io.open(ledger_path(), "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def iter_records(days=3, *, strict=False):
    out = []
    for i in range(days):
        day = (_now_kst() - timedelta(days=i)).strftime("%Y%m%d")
        p = ledger_path(day)
        if not os.path.exists(p):
            continue
        with io.open(p, "r", encoding="utf-8", errors="strict" if strict else "replace") as f:
            for line in f:
                if strict and not line.endswith("\n"):
                    raise ValueError("ledger-history-unconfirmed")
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                    if strict and not isinstance(row, dict):
                        raise ValueError("ledger-history-unconfirmed")
                    out.append(row)
                except Exception as e:
                    if strict:
                        raise ValueError("ledger-history-unconfirmed") from None
                    _nmb_note("iter_records", e)
                    continue
    out.sort(key=lambda r: r.get("ts_kst") or "")
    return out


def failure_sig(rec):
    """Stable signature for 'same failure' comparisons."""
    for k in ("failurePoint", "stage"):
        if rec.get(k):
            return str(rec[k])
    if rec.get("exit") not in (None, 0):
        return "exit:%s" % rec.get("exit")
    if rec.get("status") in ("failed", "error"):
        return "status:%s" % rec.get("status")
    return None


def success(rec):
    if rec.get("phase") != "end":
        return False
    if rec.get("exit") is not None:
        return rec.get("exit") == 0
    return rec.get("status") in ("ready", "ok", "stopped", "dry-run",
                                 "already-stopped", "completed")


def _truthy(v):
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes", "on")


EXECUTION_MODES = ("headless", "interactive", "reused")


def _apply_optional_fields(rec, a):
    """Additive awx.bat_run.v1 fields (W06): optional, never fatal, bounded."""
    get = lambda n: getattr(a, n, None)
    trace = get("trace_id") or os.environ.get("AWX_TRACE_ID")
    if trace:
        rec.setdefault("traceId", str(trace)[:64])
    mode = get("execution_mode") or os.environ.get("AWX_EXECUTION_MODE")
    if mode in EXECUTION_MODES:
        rec["executionMode"] = mode
    wr = get("worker_reused")
    if wr is None:
        wr = os.environ.get("AWX_WORKER_REUSED") or None
    if wr is not None:
        rec["workerReused"] = _truthy(wr)
    if get("log_path"):
        rec["logPath"] = str(get("log_path"))[:500]
    if get("stderr_path"):
        rec["stderrPath"] = str(get("stderr_path"))[:500]
    if get("error_summary"):
        rec["errorSummary"] = get("error_summary")
    if get("failure_signature"):
        rec["failureSignature"] = str(get("failure_signature"))[:200]
    if get("approval_verdict"):
        rec["approvalVerdict"] = str(get("approval_verdict"))[:64]
    aws = get("alert_window_spawned")
    if aws is None:
        aws = os.environ.get("AWX_ALERT_WINDOW_SPAWNED") or None
    if aws is not None:
        rec["alertWindowSpawned"] = _truthy(aws)
    sig = failure_sig(rec)
    if sig:
        rec.setdefault("failureSignature", sig)
    for arg, field, _ in _LIFECYCLE_FIELDS:
        value = get(arg)
        if value is not None:
            rec[field] = value


def _add_optional_field_args(p):
    p.add_argument("--trace-id", help="caller-supplied trace id (env AWX_TRACE_ID fallback)")
    p.add_argument("--execution-mode",
                   help="headless|interactive|reused (env AWX_EXECUTION_MODE fallback)")
    p.add_argument("--worker-reused", nargs="?", const="1",
                   help="1/0/true/false; bare flag means true")
    p.add_argument("--log-path")
    p.add_argument("--stderr-path")
    p.add_argument("--error-summary", help="redacted to <=300 chars")
    p.add_argument("--failure-signature", help="explicit signature; auto-derived from exit/status otherwise")
    # Keep the previously unambiguous prefixes shared with --failure-reason.
    p.add_argument("--f", "--fa", "--fai", "--fail", "--failu", "--failur", "--failure", "--failure-",
                   dest="failure_signature", help=argparse.SUPPRESS)
    p.add_argument("--approval-verdict")
    p.add_argument("--alert-window-spawned", nargs="?", const="1",
                   help="1/0/true/false; bare flag means true")
    for arg, _, limit in _LIFECYCLE_FIELDS:
        p.add_argument("--" + arg.replace("_", "-"), help=f"redacted to <={limit} chars")


def _apply_lifecycle_fields(rec, args):
    for arg, field in (("lifecycle_mode", "lifecycleMode"), ("reason_code", "reasonCode"),
                       ("build_fingerprint", "buildFingerprint")):
        value = getattr(args, arg, None)
        if value is not None:
            rec[field] = _redact(value, 200)
    for arg, field in (("rollback_applied", "rollbackApplied"),
                       ("manual_stop_active", "manualStopActive")):
        value = getattr(args, arg, None)
        if value is not None:
            rec[field] = _truthy(value)


def cmd_newrun(_a):
    print("%s %d" % (uuid.uuid4().hex[:12], int(time.time() * 1000)))
    return 0


def cmd_begin_hook(a):
    """One-spawn hook begin: mint runKey/t0, append the begin record, emit them."""
    if not (a.bat or "").strip():
        print("[BAT_RECEIPT] status=NOT_RUN reason=invalid_hook_arguments runtimeEvidence=UNKNOWN", file=sys.stderr)
        return 2
    run_key = uuid.uuid4().hex[:12]
    t0 = int(time.time() * 1000)
    rec = {
        "phase": "begin",
        "bat": a.bat,
        "args": a.args or "",
        "cwd": a.cwd or os.getcwd(),
        "receiptScope": "bat_wrapper",
        "runtimeEvidence": "UNKNOWN",
        "callerEvidence": "environment_label",
        "runKeyScope": "bat_invocation",
        "runKey": run_key,
        "invocationStartedAtMs": t0,
    }
    _apply_optional_fields(rec, a)
    rec.setdefault("traceId", run_key)
    try:
        saved = append_record(rec, hook=True)
    except PermissionError:
        print("[BAT_RECEIPT] status=FAILED reason=ledger_access_denied runtimeEvidence=UNKNOWN", file=sys.stderr)
        return 13
    except OSError:
        print("[BAT_RECEIPT] status=FAILED reason=ledger_write_failed runtimeEvidence=UNKNOWN", file=sys.stderr)
        return 1
    if saved is None:
        print("[BAT_RECEIPT] status=NOT_RUN reason=begin_unconfirmed runtimeEvidence=UNKNOWN", file=sys.stderr)
        return 3
    print("%s %d" % (run_key, t0))
    return 0


def cmd_append(a):
    if getattr(a, "hook", False):
        # Strict only for the hook producer; legacy UNKNOWN receipts remain
        # recoverable through the existing CLI/open-begin contract.
        try:
            if (not a.bat.strip() or not re.fullmatch(r"[a-f0-9]{12}", a.runkey or "")
                    or not re.fullmatch(r"[0-9]{1,16}", a.t0 or "") or int(a.t0) <= 0
                    or (a.phase == "end" and
                        not re.fullmatch(r"[+-]?[0-9]{1,10}", a.exit or ""))):
                raise ValueError()
        except (TypeError, ValueError):
            print("[BAT_RECEIPT] status=NOT_RUN reason=invalid_hook_arguments runtimeEvidence=UNKNOWN", file=sys.stderr)
            return 2
    rec = {
        "phase": a.phase,
        "bat": a.bat,
        "args": a.args or "",
        "cwd": a.cwd or os.getcwd(),
        "receiptScope": "bat_wrapper",
        "runtimeEvidence": "UNKNOWN",
        "callerEvidence": "environment_label",
        "runKeyScope": "bat_invocation",
    }
    if getattr(a, "hook", False):
        rec["invocationStartedAtMs"] = int(a.t0)
    if a.runkey:
        rec["runKey"] = a.runkey
    if a.exit is not None:
        try:
            rec["exit"] = int(a.exit)
        except ValueError:
            rec["exit"] = a.exit
    if a.t0:
        try:
            rec["duration_s"] = round((time.time() * 1000 - int(a.t0)) / 1000.0, 2)
        except Exception as e:
            _nmb_note("cmd_append", e)
    if a.runid:
        rec["runId"] = a.runid
    if a.result:
        rec["result_path"] = a.result
    _apply_optional_fields(rec, a)
    _apply_lifecycle_fields(rec, a)
    try:
        saved = append_record(rec, hook=getattr(a, "hook", False))
    except PermissionError:
        print("[BAT_RECEIPT] status=FAILED reason=ledger_access_denied runtimeEvidence=UNKNOWN", file=sys.stderr)
        return 13
    except OSError:
        print("[BAT_RECEIPT] status=FAILED reason=ledger_write_failed runtimeEvidence=UNKNOWN", file=sys.stderr)
        return 1
    if saved is None:
        print("[BAT_RECEIPT] status=NOT_RUN reason=begin_unconfirmed runtimeEvidence=UNKNOWN", file=sys.stderr)
        return 3
    return 0


def cmd_tail(a):
    rows = iter_records(a.days)
    if a.bat:
        rows = [r for r in rows if (r.get("bat") or "").lower() == a.bat.lower()]
    open_state = {id(r): s for r, s in open_begins(rows)}
    for r in rows[-(a.limit or 50):]:
        if id(r) in open_state:
            r = dict(r, state=open_state[id(r)])
        print(json.dumps(r, ensure_ascii=False))
    return 0


def _ends(rows):
    """Collapse phases: latest 'end' per runKey else standalone records."""
    ends = []
    for r in rows:
        if r.get("phase") == "end" or "phase" not in r:
            ends.append(r)
    return ends


OPEN_BEGIN_HOURS = 2


def _parse_ts(rec):
    try:
        return datetime.fromisoformat(str(rec.get("ts_kst") or ""))
    # nmb1110: best-effort — a bad ts_kst degrades the begin to ORPHAN, the more visible state, never a masked success
    except Exception:
        return None


def open_begins(rows, now=None, hours=OPEN_BEGIN_HOURS):
    """Return [(rec, state)] for 'begin' records with no matching 'end'.

    A begin is matched when a confirmed 'end' shares its bat and runKey, or — for records with
    no runKey — an 'end' for the same bat exists at a later ts_kst.
    state is "RUNNING/ORPHAN" when the begin is within `hours`, else "ORPHAN".
    """
    now = now or _now_kst()
    confirmed_ends = [r for r in rows if r.get("phase") == "end" and
                      (type(r.get("exit")) is int or
                       (r.get("exit") is None and
                        (success(r) or r.get("status") == "failed")))]
    ended_keys = {((r.get("bat") or "").lower(), r.get("runKey"))
                  for r in confirmed_ends if r.get("runKey")}
    out = []
    for r in rows:
        if r.get("phase") != "begin":
            continue
        key = r.get("runKey")
        if key and ((r.get("bat") or "").lower(), key) in ended_keys:
            continue
        if not key:
            bat = (r.get("bat") or "").lower()
            ts = r.get("ts_kst") or ""
            if any(x.get("phase") == "end" and
                   (x.get("bat") or "").lower() == bat and
                   (x.get("ts_kst") or "") >= ts for x in confirmed_ends):
                continue
        ts = _parse_ts(r)
        recent = bool(ts) and (now - ts) <= timedelta(hours=hours)
        out.append((r, "RUNNING/ORPHAN" if recent else "ORPHAN"))
    return out


def cmd_summary(a):
    all_rows = iter_records(a.days)
    rows = _ends(all_rows)
    opens = open_begins(all_rows)
    per = {}
    for r in rows:
        b = r.get("bat") or "?"
        d = per.setdefault(b, {"n": 0, "ok": 0, "last": None, "streak": 0})
        d["n"] += 1
        if success(r):
            d["ok"] += 1
        d["last"] = r
    for b, d in sorted(per.items(), key=lambda kv: -kv[1]["n"]):
        streak = 0
        last = d["last"] or {}
        for r in reversed([x for x in rows if (x.get("bat") or "?") == b]):
            if success(r):
                break
            streak += 1
        last_sig = failure_sig(last) or ("exit=%s" % last.get("exit"))
        rate = (100.0 * d["ok"] / d["n"]) if d["n"] else 0.0
        print("%-28s runs=%-4d ok=%.0f%% last=%s %-10s streak=%d" % (
            b, d["n"], rate, last.get("ts_kst", "?"), last_sig, streak))
    for r, state in opens:
        print("[%s] %-28s begin=%s runKey=%s caller=%s" % (
            state, r.get("bat") or "?", r.get("ts_kst", "?"),
            r.get("runKey") or "-", r.get("caller") or "?"))
    print("total=%d days=%d open=%d" % (len(rows), a.days, len(opens)))
    return 0


def cmd_should_run(a):
    all_rows = list(iter_records(a.days))
    if any((r.get("bat") or "").lower() == a.bat.lower()
           for r, _ in open_begins(all_rows)):
        print("FIX_FIRST: %s has an unconfirmed begin; recover existing results before rerun" % a.bat)
        return 4
    rows = [r for r in _ends(all_rows) if
            (r.get("bat") or "").lower() == a.bat.lower()]
    if not rows:
        print("RUN: no prior record for %s" % a.bat)
        return 0
    last = rows[-1]
    if not (type(last.get("exit")) is int or
            (last.get("exit") is None and
             (success(last) or last.get("status") == "failed"))):
        print("FIX_FIRST: %s has an unconfirmed end; recover existing results before rerun" % a.bat)
        return 4
    # FIX_FIRST: last 2 runs failed with the same signature
    if len(rows) >= 2:
        s1, s2 = failure_sig(rows[-1]), failure_sig(rows[-2])
        if s1 and s2 and s1 == s2 and not success(rows[-1]) and not success(rows[-2]):
            print("FIX_FIRST: %s failed twice with %s" % (a.bat, s1))
            if last.get("result_path"):
                print("  log: %s" % last["result_path"])
            if last.get("runId"):
                print("  runId: %s -> var\\rag-launcher\\%s" % (last["runId"], last["runId"]))
            return 4
    # SKIP_RECENT_OK: last run ok and HEAD+tree unchanged since
    if success(last):
        head_now = git_head()
        dirty = tree_dirty()
        if head_now and last.get("head") == head_now and dirty is False:
            print("SKIP_RECENT_OK: %s ok at %s, HEAD %s unchanged, tree clean" % (
                a.bat, last.get("ts_kst"), head_now))
            return 3
        why = []
        if last.get("head") != head_now:
            why.append("head %s->%s" % (last.get("head"), head_now))
        if dirty is not False:
            why.append("tree dirty" if dirty else "tree check failed")
        print("RUN: last ok at %s but %s" % (last.get("ts_kst"), ", ".join(why) or "unknown"))
        return 0
    print("RUN: last run %s at %s (sig=%s)" % (
        last.get("status") or ("exit=%s" % last.get("exit")),
        last.get("ts_kst"), failure_sig(last)))
    return 0


def cmd_backfill(a):
    """Import var\\rag-launcher run dirs (read-only) as caller=unknown records."""
    src = os.path.join(ROOT, a.src) if not os.path.isabs(a.src) else a.src
    since = _now_kst() - timedelta(days=a.days)
    existing = set()
    if os.path.isdir(LEDGER_DIR):
        for fn in os.listdir(LEDGER_DIR):
            if not fn.endswith(".jsonl"):
                continue
            with io.open(os.path.join(LEDGER_DIR, fn), encoding="utf-8",
                       errors="replace") as f:
                for line in f:
                    try:
                        rid = json.loads(line).get("runId")
                        if rid:
                            existing.add(rid)
                    except Exception as e:
                        _nmb_note("backfill-dedup", e)
                        continue
    added = skipped = 0
    if not os.path.isdir(src):
        print("backfill source missing: %s" % src)
        return 1
    for d in sorted(os.listdir(src)):
        m = re.match(r"(\d{8})-(\d{6})", d)
        if not m or d in existing:
            skipped += 1 if d in existing else 0
            continue
        try:
            dt = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").replace(tzinfo=KST)
        except Exception as e:
            _nmb_note("cmd_backfill", e)
            skipped += 1
            continue
        if dt < since:
            continue
        p = os.path.join(src, d)
        if not os.path.isdir(p):
            continue
        rec = {"phase": "end", "caller": "unknown", "runId": d,
               "ts_kst": dt.isoformat(timespec="seconds"),
               "bat": "stop_rag_stack.ps1" if "-stop-" in d else "start_rag_stack.ps1",
               "result_path": os.path.relpath(p, ROOT)}
        rj = os.path.join(p, "result.json")
        if os.path.exists(rj):
            try:
                with io.open(rj, encoding="utf-8") as fh:
                    r = json.load(fh)
                rec["status"] = r.get("status")
                rec["stage"] = r.get("stage")
                rec["failurePoint"] = r.get("failurePoint")
                rec["exit"] = 0 if r.get("ok") else 1
                if r.get("status") in ("dry-run", "stopped", "already-stopped"):
                    rec["exit"] = 0
            except Exception as e:
                rec["status"] = "unreadable"
                rec["note"] = str(e)[:120]
        else:
            rec["status"] = "no-result"
            rec["exit"] = None
        rec["head"] = None
        append_record_at(rec, dt)
        added += 1
    print("backfill: added=%d skipped=%d from=%s days=%d" % (added, skipped, a.src, a.days))
    return 0


def append_record_at(rec, dt):
    os.makedirs(LEDGER_DIR, exist_ok=True)
    rec = dict(rec)
    _redact_record_fields(rec)
    rec["schemaVersion"] = SCHEMA
    rec.setdefault("caller", "unknown")
    rec.setdefault("head", None)
    p = os.path.join(LEDGER_DIR, dt.strftime("%Y%m%d") + ".jsonl")
    with io.open(p, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("newrun").set_defaults(fn=cmd_newrun)
    s = sub.add_parser("begin-hook",
                       help="one-spawn hook begin: mints runKey/t0, appends the "
                            "begin record, prints '<runKey> <epoch_ms>'")
    s.add_argument("--bat", required=True)
    s.add_argument("--args", default="")
    s.add_argument("--cwd")
    _add_optional_field_args(s)
    s.set_defaults(fn=cmd_begin_hook)
    s = sub.add_parser("append")
    s.add_argument("--phase", default="end", choices=["begin", "end"])
    s.add_argument("--bat", required=True)
    s.add_argument("--args", default="")
    s.add_argument("--runkey")
    s.add_argument("--exit")
    s.add_argument("--t0")
    s.add_argument("--runid")
    s.add_argument("--result")
    s.add_argument("--cwd")
    s.add_argument("--hook", action="store_true", help="validate the BAT hook producer's receipt arguments")
    _add_optional_field_args(s)
    s.add_argument("--lifecycle-mode")
    s.add_argument("--reason-code")
    s.add_argument("--build-fingerprint")
    s.add_argument("--rollback-applied", type=str.lower, choices=("0", "1", "false", "true"))
    s.add_argument("--manual-stop-active", type=str.lower, choices=("0", "1", "false", "true"))
    s.set_defaults(fn=cmd_append)
    s = sub.add_parser("tail")
    s.add_argument("--days", type=int, default=3)
    s.add_argument("--bat")
    s.add_argument("--limit", type=int, default=50)
    s.set_defaults(fn=cmd_tail)
    s = sub.add_parser("summary")
    s.add_argument("--days", type=int, default=3)
    s.set_defaults(fn=cmd_summary)
    s = sub.add_parser("should-run")
    s.add_argument("bat")
    s.add_argument("--days", type=int, default=3)
    s.set_defaults(fn=cmd_should_run)
    s = sub.add_parser("backfill")
    s.add_argument("--from", dest="src", default="var\\rag-launcher")
    s.add_argument("--days", type=int, default=3)
    s.set_defaults(fn=cmd_backfill)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
