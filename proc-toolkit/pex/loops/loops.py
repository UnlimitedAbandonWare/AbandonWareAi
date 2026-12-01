"""pex loops - restart-loop / crash-loop detector across snapshot series.

Process Explorer shows one instant; pex keeps history. This lane groups procs by
`key` (lower(name)|cmd_hash) across a time-ordered series of pex.snapshot/1
snapshots and flags incarnations that churn faster than a window allows.

Public API:
  detect(snaps, window_s=600, min_restarts=3) -> [finding]
      finding = {"key","name","restarts","uids","first","last","period_s",
                 "score","error_class"}; "detail" added for non-crash classes.
      crash: >= min_restarts DISTINCT uids of one key whose first-seen event
      times fit inside some window_s window. restarts = uid count inside the
      widest window. period_s = mean gap of those event times (None if 1 uid).
      score = min(1, restarts/(min_restarts*2)); *1.5 boost (cap 1.0) when
      period_s < 120. first/last = min/max event epoch seconds (float).
      zombie: one finding per uid observed with status zombie/defunct in ANY
      snap (score 0.9, restarts=1, period_s=None).
      schema/permission/...: snapshot-level errors[] entries (incl. malformed
      files surfaced by load_series) pass through as findings (score 0.5).
  load_series(dir) -> [snap]
      Reads *.json (sorted by taken_at) and *.ndjson lines that are full
      snapshots. Unparseable/structurally invalid input is skipped and
      returned as a pseudo-snap {"procs":[],"errors":[{error_class:"schema"}]}
      so detect() reports a schema finding - never a traceback.

CLI: loops.py --dir D [--window 600] [--min 3] [--format json|text]
      exit 2 when any finding (incl. schema), exit 0 when clean,
      exit 1 when dir unreadable / --state backend unavailable.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
import sys

ZOMBIE_STATUS = frozenset({"zombie", "defunct", "dead"})
_ERROR_CLASS_ORDER = {"crash": 0, "zombie": 1, "timeout": 2, "permission": 3, "schema": 4}


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _epoch(value):
    """ISO-8601 -> epoch seconds (float); None when unparseable."""
    if _is_num(value):
        return float(value)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        pass
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(text, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            continue
    return None


def _snap_time(snap):
    return _epoch(snap.get("taken_at")) if isinstance(snap, dict) else None


def _procs(snap):
    if not isinstance(snap, dict):
        return []
    return [p for p in snap.get("procs") or [] if isinstance(p, dict)]


def _event_time(proc, snap_ts):
    ct = proc.get("create_time")
    if _is_num(ct):
        return float(ct)
    return snap_ts


def detect(snaps, window_s=600, min_restarts=3) -> list:
    """Restart-loop / zombie / passthrough-error findings over a snap series."""
    findings = []
    if not isinstance(snaps, (list, tuple)):
        snaps = [snaps]
    if not _is_num(window_s) or window_s <= 0:
        window_s = 600.0
    window_s = float(window_s)
    if not isinstance(min_restarts, int) or isinstance(min_restarts, bool) or min_restarts < 1:
        min_restarts = 3

    # key -> {uid: {"t": earliest event epoch or None, "name": name}}
    by_key = {}
    zombie = {}  # uid -> {"key","name","first","last"}
    seen_errors = set()

    ordered = [s for s in snaps if isinstance(s, dict)]
    ordered.sort(key=lambda s: (_snap_time(s) is None, _snap_time(s) or 0.0))

    for snap in ordered:
        snap_ts = _snap_time(snap)
        for err in snap.get("errors") or []:
            if not isinstance(err, dict):
                continue
            klass = str(err.get("error_class") or "schema")
            if klass not in _ERROR_CLASS_ORDER:
                klass = "schema"
            detail = str(err.get("detail") or err.get("stage") or "")[:300]
            sig = (klass, str(err.get("stage") or ""), detail)
            if sig in seen_errors:
                continue
            seen_errors.add(sig)
            findings.append({"key": None, "name": str(err.get("stage") or "input"),
                             "restarts": 0, "uids": [], "first": None, "last": None,
                             "period_s": None, "score": 0.5, "error_class": klass,
                             "detail": detail or "snapshot-level error"})
        for proc in _procs(snap):
            key = proc.get("key")
            uid = proc.get("uid")
            if not isinstance(key, str) or not key or not isinstance(uid, str) or not uid:
                continue
            name = proc.get("name")
            et = _event_time(proc, snap_ts)
            slot = by_key.setdefault(key, {})
            cur = slot.get(uid)
            if cur is None:
                slot[uid] = {"t": et, "name": name}
            else:
                if cur["t"] is None or (et is not None and et < cur["t"]):
                    cur["t"] = et if et is not None else cur["t"]
                if cur["name"] is None:
                    cur["name"] = name
            status = str(proc.get("status") or "").lower()
            if status in ZOMBIE_STATUS:
                z = zombie.setdefault(uid, {"key": key, "name": name,
                                            "first": et, "last": et})
                if et is not None:
                    z["first"] = et if z["first"] is None else min(z["first"], et)
                    z["last"] = et if z["last"] is None else max(z["last"], et)

    for key, uids_map in by_key.items():
        timed = [(u, m["t"]) for u, m in uids_map.items()]
        timed_known = sorted(((u, t) for u, t in timed if t is not None),
                             key=lambda ut: (ut[1], ut[0]))
        timed_unknown = [u for u, t in timed if t is None]
        best = list(timed_unknown)  # undated uids always count (evidence exists)
        for _, t0 in timed_known:
            w = [u for u, t in timed_known if t0 <= t <= t0 + window_s]
            if len(w) + len(timed_unknown) > len(best):
                best = list(timed_unknown) + w
        restarts = len(best)
        if restarts < min_restarts:
            continue
        counted = [m for u, m in uids_map.items() if u in set(best)]
        times = sorted(m["t"] for m in counted if m["t"] is not None)
        if len(times) >= 2:
            gaps = [b - a for a, b in zip(times, times[1:])]
            period_s = sum(gaps) / len(gaps)
        else:
            period_s = None
        score = min(1.0, restarts / (min_restarts * 2.0))
        if period_s is not None and period_s < 120.0:
            score = min(1.0, score * 1.5)
        order = {u: i for i, (u, _) in enumerate(timed_known)}
        best.sort(key=lambda u: (order.get(u, len(order)), u))
        name = next((m["name"] for u, m in uids_map.items() if m.get("name")), None)
        findings.append({"key": key, "name": name, "restarts": restarts,
                         "uids": best,
                         "first": times[0] if times else None,
                         "last": times[-1] if times else None,
                         "period_s": period_s, "score": round(score, 6),
                         "error_class": "crash"})

    for uid, z in zombie.items():
        findings.append({"key": z["key"], "name": z["name"], "restarts": 1,
                         "uids": [uid], "first": z["first"], "last": z["last"],
                         "period_s": None, "score": 0.9, "error_class": "zombie",
                         "detail": "status zombie/defunct observed"})

    findings.sort(key=lambda f: (-f["score"],
                                 _ERROR_CLASS_ORDER.get(f["error_class"], 9),
                                 str(f.get("key") or ""), str(f.get("detail") or "")))
    return findings


def _pseudo_snap(detail, stage="load_series"):
    return {"schema": "pex.snapshot/1", "taken_at": None, "source": "fixture",
            "procs": [], "conns": [],
            "errors": [{"stage": stage, "error_class": "schema", "detail": detail}],
            "meta": {"collector": "fixture", "count": 0, "scope": "all"}}


def _looks_like_snap(obj):
    return isinstance(obj, dict) and isinstance(obj.get("procs"), list)


def _read_json_file(path):
    """(snap_or_None, detail_or_None) - detail set when the file is malformed."""
    try:
        obj = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeError) as exc:
        return None, "%s: unreadable/invalid JSON (%s)" % (Path(path).name, type(exc).__name__)
    if not _looks_like_snap(obj):
        return None, "%s: not a pex.snapshot/1 object (no procs list)" % Path(path).name
    return obj, None


def load_series(dir_path) -> list:
    """Read *.json + *.ndjson snapshots from a dir, sorted by taken_at.

    Malformed entries are skipped but surface as pseudo-snaps carrying a
    schema error so detect() reports them as schema findings.
    """
    root = Path(dir_path)
    snaps = []
    try:
        entries = sorted(root.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return [_pseudo_snap("%s: directory unreadable" % root.name)]
    for path in entries:
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        if suffix == ".json":
            snap, detail = _read_json_file(path)
            snaps.append(snap if snap is not None else _pseudo_snap(detail))
        elif suffix == ".ndjson":
            try:
                lines = path.read_text(encoding="utf-8-sig").splitlines()
            except (OSError, UnicodeError):
                snaps.append(_pseudo_snap("%s: unreadable" % path.name))
                continue
            for i, line in enumerate(lines, 1):
                text = line.strip()
                if not text:
                    continue
                try:
                    obj = json.loads(text)
                except ValueError:
                    snaps.append(_pseudo_snap("%s:%d: invalid JSON line" % (path.name, i)))
                    continue
                if _looks_like_snap(obj):
                    snaps.append(obj)
                elif isinstance(obj, dict):
                    continue  # history record line, not a snapshot
                else:
                    snaps.append(_pseudo_snap("%s:%d: not a snapshot object" % (path.name, i)))
    snaps.sort(key=lambda s: (_snap_time(s) is None, _snap_time(s) or 0.0))
    return snaps


def _load_gitstate():
    path = Path(__file__).resolve().parent.parent / "gitstate" / "gitstate.py"
    if path.is_file():
        try:
            spec = importlib.util.spec_from_file_location("pex_gitstate", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if callable(getattr(mod, "log", None)) and callable(getattr(mod, "show", None)):
                return mod
        except Exception:  # noqa: BLE001
            pass
    return None


def _emit_error(klass, detail):
    print(json.dumps({"ok": False, "error_class": str(klass),
                      "detail": str(detail)[:300]}, ensure_ascii=True))


def _render_text(findings):
    lines = []
    for f in findings:
        if f["error_class"] == "crash":
            period = "-" if f["period_s"] is None else ("%gs" % f["period_s"])
            lines.append("CRASH %s restarts=%d period=%s score=%.3f uids=%d" % (
                f["key"], f["restarts"], period, f["score"], len(f["uids"])))
        elif f["error_class"] == "zombie":
            lines.append("ZOMBIE %s uid=%s" % (f["key"], f["uids"][0] if f["uids"] else "?"))
        else:
            lines.append("%s %s %s" % (f["error_class"].upper(),
                                       f.get("name") or "-", f.get("detail") or ""))
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--dir", metavar="D",
                     help="directory of snapshot *.json / *.ndjson files")
    src.add_argument("--state", metavar="STORE", nargs="?", const="",
                     help="read snapshots from the gitstate store (gitstate lane)")
    parser.add_argument("--window", type=float, default=600.0, metavar="S",
                        help="restart counting window in seconds (default 600)")
    parser.add_argument("--min", dest="min_restarts", type=int, default=3, metavar="N",
                        help="minimum distinct uids per key inside window (default 3)")
    parser.add_argument("--format", choices=("json", "text"), default="json",
                        help="stdout format (default json)")
    args = parser.parse_args(argv)

    if args.state is not None:
        gs = _load_gitstate()
        if gs is None:
            _emit_error("schema", "gitstate lane unavailable; use --dir")
            return 1
        store = args.state or None
        try:
            snaps = [gs.show(store, rev["commit"]) for rev in gs.log(store, n=50)]
        except Exception as exc:  # noqa: BLE001
            _emit_error("schema", "state store read failed (%s)" % type(exc).__name__)
            return 1
    else:
        if not Path(args.dir).is_dir():
            _emit_error("schema", "not a directory: %s" % args.dir)
            return 1
        snaps = load_series(args.dir)

    findings = detect(snaps, window_s=args.window, min_restarts=args.min_restarts)
    counts = {}
    for f in findings:
        counts[f["error_class"]] = counts.get(f["error_class"], 0) + 1
    report = {"ok": True, "snaps_loaded": len(snaps),
              "window_s": args.window, "min_restarts": args.min_restarts,
              "findings": findings, "counts": counts}
    if args.format == "text":
        out = _render_text(findings)
        if out:
            print(out)
    else:
        print(json.dumps(report, ensure_ascii=True, indent=1))
    return 2 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
