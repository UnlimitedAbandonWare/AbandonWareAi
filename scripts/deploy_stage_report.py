#!/usr/bin/env python3
"""deploy_stage_report — per-file deployment STAGE table (read-only).

Ends the '미적용/아직' loop: every input file gets exactly one STAGE word —
PREPARED / SOURCE_APPLIED / SERVED / DEVICE_CONFIRMED — with the evidence
behind it, so reports can say precisely where a change sits in the chain
준비 -> 소스 적용 -> 서버 송출 -> 실기기.

STAGE ladder (per file):
  PREPARED          prepared copy (--prepared-dir) exists but worktree differs/absent
  SOURCE_APPLIED    worktree bytes == prepared bytes (or no prepared dir given)
  SERVED            served bytes == source bytes (URL-mappable static files), OR
                    the JVM holding --jvm-port started after the file mtime
                    (non-servable files like .java/.yml)
  DEVICE_CONFIRMED  SERVED + >=1 event for --session in the events file
                    (logs/debug-events.ndjson by default)

RAG server-affecting rows use the five reflection stages. Give
--reflection-evidence a verifier JSON receipt to prove the current source
is reflected, or --build-and-test-passed / --reflection-pending to record
the corresponding earlier state.

--session <id> also prints session-vs-global error counts from the events
file; no matching events -> GLOBAL_ONLY(기기 귀속 불가) so a global count is
never presented as belonging to a device session.

Usage:
  python -B scripts/deploy_stage_report.py <file...>
      [--prepared-dir <dir>] [--base http://127.0.0.1:18180] [--no-fetch]
      [--jvm-port 18180] [--jvm-start-ms <ms>]
      [--session <id>] [--events <ndjson>] [--json]
"""
import hashlib
import json
import os
import subprocess
import sys
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = "awx.deploy-stage-report.v1"
SESSION_KEYS = ("sessionId", "sessionHash", "clientId", "ownerHash", "activationHash",
                "deviceId", "lensId", "sid", "traceId", "requestId")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def sha12(path):
    try:
        return sha256(Path(path).read_bytes())[:12]
    except OSError:
        return None


def url_for(rel, base):
    rel = rel.replace("\\", "/")
    for marker in ("static/", "resources/main/"):
        if marker in rel:
            return base.rstrip("/") + "/" + rel.split(marker, 1)[1].lstrip("/")
    return None


def fetch_sha(url, timeout=8):
    try:
        req = urllib.request.Request(url, headers={"Cache-Control": "no-cache"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, sha256(r.read())
    except urllib.error.HTTPError as e:
        return e.code, None
    except (OSError, ValueError) as e:
        return "error:%s" % type(e).__name__, None


def jvm_start_ms(port):
    """CreationDate (epoch ms) of the process listening on <port>; None if none."""
    ps = (
        "$__o=Get-NetTCPConnection -LocalPort %d -State Listen "
        "-ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty OwningProcess;"
        "if($__o){$__p=Get-CimInstance Win32_Process -Filter \"ProcessId=$__o\";"
        "if($__p){[int64]([DateTimeOffset]$__p.CreationDate.ToUniversalTime()).ToUnixTimeMilliseconds()}}"
    ) % port
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                             capture_output=True, timeout=30)
        text = out.stdout.decode("ascii", "replace").strip()
        return int(text) if text.isdigit() else None
    except (OSError, ValueError):
        return None


def load_events(path, limit=None):
    events = []
    p = Path(path)
    if not p.is_file():
        return events
    try:
        with p.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    events.append(json.loads(line))
                except ValueError:
                    continue
                if limit and len(events) >= limit:
                    break
    except OSError:
        pass
    return events


def event_fields(ev):
    """All identifier-ish fields of one debug event (top level + data)."""
    fields = {}
    for k in SESSION_KEYS:
        if ev.get(k):
            fields[k] = str(ev[k])
    data = ev.get("data") if isinstance(ev.get("data"), dict) else {}
    for k in SESSION_KEYS:
        if data.get(k):
            fields.setdefault(k, str(data[k]))
    return fields


def match_session(ev, sid):
    return any(v == sid for v in event_fields(ev).values())


def is_error_event(ev):
    if str(ev.get("level") or "").upper() in ("ERROR", "FATAL"):
        return True
    if ev.get("error"):
        return True
    data = ev.get("data") if isinstance(ev.get("data"), dict) else {}
    for k in ("httpStatus", "status"):
        try:
            if int(data.get(k) or 0) >= 400:
                return True
        except (TypeError, ValueError):
            pass
    where = str(ev.get("where") or data.get("stage") or "").lower()
    return "error" in where or "exception" in where or "fail" in where


def event_ts_ms(ev):
    for key in ("tsMs", "observedAtMs"):
        try:
            v = ev.get(key) or (ev.get("data") or {}).get(key)
            if v:
                return int(v)
        except (TypeError, ValueError):
            pass
    ts = ev.get("ts")
    if isinstance(ts, str):
        try:
            return int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() * 1000)
        except ValueError:
            pass
    return None


def session_stats(events, sid):
    if not sid:
        return None
    mine = [e for e in events if match_session(e, sid)]
    return {
        "session": sid,
        "sessionEvents": len(mine),
        "sessionErrors": sum(1 for e in mine if is_error_event(e)),
        "globalErrors": sum(1 for e in events if is_error_event(e)),
        "globalOnly": not mine,
        "newestEventTsMs": max((t for t in (event_ts_ms(e) for e in mine) if t), default=None),
    }


def compute_stage(row):
    """Pure STAGE decision over one gathered row. -> (stage, evidence)."""
    if not row["exists"]:
        return "MISSING", "source file absent"
    ev = []
    if row.get("preparedChecked"):
        if not row.get("preparedExists"):
            ev.append("noPreparedCopy")
        elif row.get("preparedSha") != row.get("srcSha"):
            return "PREPARED", "isolated copy only (source sha differs)"
        else:
            ev.append("prepared==source")
    from rag_reflection_verifier import reflection_decision, server_affecting_paths

    path = row.get("path")
    affected = row.get("serverAffecting")
    if affected is True or (affected is None and path and server_affecting_paths([path])):
        proof = row.get("reflectionEvidence")
        if path and isinstance(proof, dict) and row.get("reflectionPostimages") is None:
            images = proof.get("sourcePostimages")
            if not isinstance(images, dict) or path.replace("\\", "/") not in images:
                proof = {}
        stage, reason = reflection_decision(
            proof, postimages=row.get("reflectionPostimages"),
            target=row.get("reflectionTarget"), built=row.get("buildAndTestPassed") is True,
            pending=row.get("reflectionPending") is True)
        return stage, reason or "fingerprint-and-feature-verified"
    stage = "SOURCE_APPLIED"
    if row.get("url"):
        st, served = row.get("fetched", (None, None))
        if served is not None:
            if served == row.get("srcSha"):
                stage = "SERVED"
                ev.append("served-sha %s" % served[:12])
            else:
                ev.append("served-differs served=%s" % served[:12])
        elif st is not None:
            ev.append("served-status %s" % st)
    else:
        jvm, mt = row.get("jvmStartMs"), row.get("mtimeMs")
        if jvm and mt and jvm >= mt:
            stage = "SERVED"
            ev.append("jvm-start>mtime")
        elif jvm:
            ev.append("jvm-older-than-mtime")
        else:
            ev.append("no-jvm-evidence")
    if stage == "SERVED" and row.get("sessionConfirmed"):
        stage = "DEVICE_CONFIRMED"
        ev.append("session-event")
    elif stage == "SERVED" and row.get("sessionGiven"):
        ev.append("no-session-event")
    return stage, "; ".join(ev) or "-"


def mtime_ms(path):
    try:
        return int(Path(path).stat().st_mtime * 1000)
    except OSError:
        return None


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--prepared-dir", help="isolated copy dir; <dir>/<basename> is compared")
    ap.add_argument("--base", default="http://127.0.0.1:18180")
    ap.add_argument("--no-fetch", action="store_true")
    ap.add_argument("--jvm-port", type=int, default=18180)
    ap.add_argument("--jvm-start-ms", type=int, default=None)
    ap.add_argument("--session", default=None)
    ap.add_argument("--events", default=str(ROOT / "logs" / "debug-events.ndjson"))
    ap.add_argument("--reflection-evidence", type=Path, help="JSON receipt from rag_reflection_verifier")
    ap.add_argument("--reflection-target", choices=("main", "dev"), default="main")
    ap.add_argument("--build-and-test-passed", action="store_true")
    ap.add_argument("--reflection-pending", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    from rag_reflection_verifier import inspect_sources, read_receipt, server_affecting_paths

    proof = read_receipt(args.reflection_evidence.absolute()) if args.reflection_evidence else None
    events = load_events(args.events) if args.session else []
    stats = session_stats(events, args.session) if args.session else None

    jvm_ms = args.jvm_start_ms
    rows = []
    for f in args.files:
        src = Path(f)
        if not src.is_absolute():
            src = ROOT / f
        row = {"path": f, "exists": src.is_file(),
               "srcSha": sha12(src) if src.is_file() else None,
               "mtimeMs": mtime_ms(src)}
        if args.prepared_dir:
            row["preparedChecked"] = True
            prep = Path(args.prepared_dir) / src.name
            row["preparedExists"] = prep.is_file()
            row["preparedSha"] = sha12(prep) if prep.is_file() else None
        if row["exists"]:
            try:
                rel = src.relative_to(ROOT).as_posix()
            except ValueError:
                rel = f.replace("\\", "/")
            affected = bool(server_affecting_paths([rel]))
            row["serverAffecting"] = affected
            if affected:
                images, _, failed = inspect_sources(ROOT, [rel]) if proof else ({}, None, False)
                row.update(reflectionEvidence={} if failed else proof,
                           reflectionPostimages=images, reflectionTarget=args.reflection_target,
                           buildAndTestPassed=args.build_and_test_passed,
                           reflectionPending=args.reflection_pending)
            url = None if affected else url_for(rel, args.base)
            row["url"] = url
            if url and not args.no_fetch:
                row["fetched"] = fetch_sha(url)
            elif url:
                row["fetched"] = (None, None)
            elif not affected:
                if jvm_ms is None and args.jvm_port:
                    jvm_ms = jvm_start_ms(args.jvm_port)
                row["jvmStartMs"] = jvm_ms
            if args.session and stats:
                ts = stats.get("newestEventTsMs")
                row["sessionGiven"] = True
                row["sessionConfirmed"] = bool(
                    stats["sessionEvents"] and (ts is None or row["mtimeMs"] is None
                                                or ts >= row["mtimeMs"]))
        row["stage"], row["evidence"] = compute_stage(row)
        row.pop("reflectionEvidence", None)
        row.pop("reflectionPostimages", None)
        rows.append(row)

    out = {"schemaVersion": SCHEMA, "files": rows, "sessionStats": stats}
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print("%-16s %-60s %s" % ("STAGE", "PATH", "EVIDENCE"))
        for r in rows:
            print("%-16s %-60s %s" % (r["stage"], r["path"], r["evidence"]))
        if stats:
            if stats["globalOnly"]:
                print("session=%s GLOBAL_ONLY(기기 귀속 불가) globalErrors=%d"
                      % (stats["session"], stats["globalErrors"]))
            else:
                print("session=%s sessionEvents=%d sessionErrors=%d globalErrors=%d"
                      % (stats["session"], stats["sessionEvents"],
                         stats["sessionErrors"], stats["globalErrors"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
