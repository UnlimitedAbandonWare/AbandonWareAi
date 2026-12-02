#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Device-twin verdict engine (demo-1).

Reads a scenario spec + a twin.cjs run result + server debug-event ndjson files
and emits a per-scenario PASS / FAIL / BLOCKED verdict with evidence lines.

Design rules (see tools/device-twin/README.md):
  * Only events whose data.sessionHash matches the run's own assistId hash
    (or data.activationHash / data.requestHash hashes we computed) count.
    Global log counts are never evidence.
  * focus_first_visible / focus_presentation_done prove only a DOM callback
    (evidenceBoundary=dom_callback_only). They never prove physical optics.
  * A check that could not run (missing hook, no audio, no page) is BLOCKED,
    never FAIL and never PASS.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

HEX12 = re.compile(r"^hash:[0-9a-f]{12}$")

VERDICT_PASS = "PASS"
VERDICT_FAIL = "FAIL"
VERDICT_BLOCKED = "BLOCKED"
VERDICT_NOT_RUN = "NOT_RUN"


def hash12(value: str) -> str:
    """Match SafeRedactor.hashValue: 'hash:' + sha256(utf8(trim))[:12]."""
    digest = hashlib.sha256(value.strip().encode("utf-8")).hexdigest()
    return "hash:" + digest[:12]


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _iter_event_files(event_paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for raw in event_paths:
        p = Path(raw)
        if p.is_dir():
            files.extend(sorted(p.glob("*.ndjson")))
        elif p.is_file():
            files.append(p)
    return files


def load_events(event_paths: list[str]):
    """Yield (path, lineno, dict) for every ndjson line across given files."""
    for path in _iter_event_files(event_paths):
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for lineno, line in enumerate(fh, 1):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        yield str(path), lineno, json.loads(line)
                    except json.JSONDecodeError:
                        continue
        except OSError:
            continue


_ISO_TS = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?(?:Z|([+-]\d{2}):?(\d{2}))?\s*$")


def event_ts(event: dict):
    """Epoch seconds (float) or None.

    Sources, in order: data.observedAtMs (authoritative emit ms, mirror files),
    ts/time/timestamp as epoch-s|ms number or numeric string, or ISO-8601
    ts/time/timestamp string (log mirror files). ISO without a zone is UTC.
    """
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    v = data.get("observedAtMs")
    if isinstance(v, (int, float)):
        return v / 1000.0 if v > 10_000_000_000 else float(v)
    for key in ("ts", "time", "timestamp"):
        v = event.get(key)
        if isinstance(v, (int, float)):
            return v / 1000.0 if v > 10_000_000_000 else float(v)
        if isinstance(v, str):
            v = v.strip()
            m = re.match(r"^(\d{10,13})(?:\.\d+)?$", v)
            if m:
                n = float(m.group(1))
                return n / 1000.0 if n > 10_000_000_000 else n
            im = _ISO_TS.match(v)
            if im:
                import datetime
                frac = (im.group(7) or "0")[:6].ljust(6, "0")
                off_h, off_m = im.group(8), im.group(9)
                if off_h is None:
                    tz = datetime.timezone.utc
                else:
                    sign = -1 if off_h.startswith("-") else 1
                    tz = datetime.timezone(
                        datetime.timedelta(
                            hours=sign * int(off_h[1:]), minutes=sign * int(off_m or 0)))
                dt = datetime.datetime(
                    int(im.group(1)), int(im.group(2)), int(im.group(3)),
                    int(im.group(4)), int(im.group(5)), int(im.group(6)),
                    int(frac), tzinfo=tz)
                return dt.timestamp()
    return None


def match_event(event: dict, flt: dict) -> bool:
    """flt keys: message|probe|where|stage|outcome|reasonCode|event (dotted data.*)."""
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    for key, want in flt.items():
        if key in ("withinMs", "maxCount", "name", "note"):
            continue
        if key in ("stage", "outcome", "reasonCode", "sessionHash",
                   "activationHash", "requestHash", "ownerHash", "event"):
            got = data.get(key)
        else:
            got = event.get(key)
        if isinstance(want, list):
            if got not in want:
                return False
        elif got != want:
            return False
    return True


def filter_run_events(events, session_hash: str, run_start_ts: float | None):
    """Keep only events bound to this run's session, at/after run start.

    run_start_ts has a small tolerance so an event stamped a few ms before the
    recorded driver start still counts (clock granularity).
    """
    out = []
    for src, lineno, ev in events:
        data = ev.get("data") if isinstance(ev.get("data"), dict) else {}
        if data.get("sessionHash") != session_hash:
            continue
        ts = event_ts(ev)
        if run_start_ts is not None and ts is not None and ts < run_start_ts - 2.0:
            continue
        out.append((src, lineno, ts, ev))
    # server API returns newest-first; sequence checks need ascending time.
    out.sort(key=lambda t: (t[2] is None, t[2] or 0.0))
    return out


def check_sequence(events, spec: dict):
    """Ordered-stage check.

    spec["expect"]: [{stage|message|where, outcome?, reasonCode?, withinMs?}]
    withinMs = max delay from previous matched stage (or run start for first).
    Returns (check_dict, matched_event_refs).
    """
    expect = spec.get("expect") or []
    checks = []
    idx = 0
    prev_ts = spec.get("runStartTs")
    matched_refs = []
    for step_i, want in enumerate(expect):
        hit = None
        while idx < len(events):
            src, lineno, ts, ev = events[idx]
            idx += 1
            if match_event(ev, want):
                hit = (src, lineno, ts, ev)
                break
        name = want.get("stage") or want.get("message") or want.get("where") or "?"
        if hit is None:
            checks.append({
                "name": f"expect[{step_i}]={name}",
                "status": "FAIL",
                "reason": "stage_not_observed",
                "evidence": None,
            })
            prev_ts = None
            continue
        src, lineno, ts, ev = hit
        ref = f"{src}:{lineno}"
        matched_refs.append(ref)
        within = want.get("withinMs")
        gap_note = ""
        status = "PASS"
        if within is not None and prev_ts is not None and ts is not None:
            gap_ms = (ts - prev_ts) * 1000.0
            if gap_ms > within:
                status = "FAIL"
                gap_note = f" gap={gap_ms:.0f}ms>withinMs={within}"
        checks.append({
            "name": f"expect[{step_i}]={name}",
            "status": status,
            "evidence": ref,
            "stage": (ev.get("data") or {}).get("stage"),
            "outcome": (ev.get("data") or {}).get("outcome"),
            "reason": gap_note.strip() or None,
        })
        prev_ts = ts if ts is not None else prev_ts
    return checks, matched_refs


def check_forbidden(events, spec: dict):
    """spec['forbid']: event filters that must not appear in run events."""
    checks = []
    for i, flt in enumerate(spec.get("forbid") or []):
        hits = [(src, ln) for src, ln, _ts, ev in events if match_event(ev, flt)]
        name = flt.get("stage") or flt.get("reasonCode") or flt.get("message") or f"forbid[{i}]"
        over = len(hits) > int(flt.get("maxCount", 0))
        checks.append({
            "name": f"not({name})",
            "status": "FAIL" if over else "PASS",
            "evidence": f"{hits[0][0]}:{hits[0][1]}" if hits else None,
            "reason": f"forbidden_event_seen x{len(hits)}" if over else None,
        })
    return checks


def check_dom(result: dict, spec: dict):
    """DOM evidence captured by twin.cjs (dom_checks entries in result.json)."""
    checks = []
    dom = {d.get("name"): d for d in (result.get("dom") or []) if isinstance(d, dict)}
    for i, want in enumerate(spec.get("dom") or []):
        name = want.get("name") or f"dom[{i}]"
        got = dom.get(name)
        if got is None:
            checks.append({"name": name, "status": "BLOCKED",
                           "reason": "dom_probe_not_collected"})
            continue
        ok = True
        if "nonEmpty" in want:
            ok = ok and bool((got.get("text") or "").strip())
        if "contains" in want:
            ok = ok and want["contains"] in (got.get("text") or "")
        if "equals" in want:
            ok = ok and (got.get("text") or "").strip() == want["equals"]
        if "empty" in want and want["empty"]:
            ok = ok and not (got.get("text") or "").strip()
        if "notContains" in want:
            ok = ok and want["notContains"] not in (got.get("text") or "")
        if "visible" in want:
            ok = ok and bool(got.get("visible")) == bool(want["visible"])
        if "missing" in want:
            ok = ok and bool(got.get("missing")) == bool(want["missing"])
        checks.append({
            "name": name,
            "status": "PASS" if ok else "FAIL",
            "evidence": (got.get("text") or "")[:160],
            "reason": None if ok else "dom_mismatch",
        })
    return checks


def verdict_for(spec: dict, result: dict, events):
    """Return (verdict, report_dict)."""
    checks = []
    blocked_notes = list(result.get("blocked") or [])

    run_events = filter_run_events(
        events, spec["sessionHash"], spec.get("runStartTs"))

    seq_checks, _ = check_sequence(run_events, spec)
    checks.extend(seq_checks)
    checks.extend(check_forbidden(run_events, spec))
    checks.extend(check_dom(result, spec))

    if spec.get("hardwareClaim"):
        # Never allow a DOM-callback run to claim physical optics.
        checks.append({
            "name": "hardwareRenderedObserved",
            "status": "BLOCKED",
            "reason": "dom_callback_only_no_optics_evidence",
        })

    if blocked_notes:
        for note in blocked_notes:
            checks.append({"name": "driver", "status": "BLOCKED", "reason": note})

    has_fail = any(c["status"] == "FAIL" for c in checks)
    has_block = any(c["status"] == "BLOCKED" for c in checks)
    has_pass = any(c["status"] == "PASS" for c in checks)

    if has_fail:
        verdict = VERDICT_FAIL
    elif has_block and has_pass:
        verdict = VERDICT_BLOCKED
    elif has_block:
        verdict = VERDICT_BLOCKED
    elif has_pass:
        verdict = VERDICT_PASS
    else:
        verdict = VERDICT_BLOCKED

    return verdict, {
        "scenario": spec.get("id"),
        "verdict": verdict,
        "sessionHash": spec.get("sessionHash"),
        "channel": spec.get("channel"),
        "runEventCount": len(run_events),
        "checks": checks,
        "boundary": "dom_callback_only",
    }


def build_spec(scenario: dict, run_meta: dict) -> dict:
    """Merge scenario definition with per-run identity."""
    spec = dict(scenario.get("verdict") or {})
    spec["id"] = scenario.get("id")
    spec["channel"] = run_meta.get("channel")
    assist_id = run_meta.get("assistId") or ""
    spec["sessionHash"] = hash12(assist_id) if assist_id else None
    spec["runStartTs"] = run_meta.get("runStartTs")
    return spec


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="device-twin per-scenario verdict")
    ap.add_argument("--run-dir", required=True,
                    help="directory holding spec.json + result.json")
    ap.add_argument("--events", nargs="*", default=[],
                    help="debug-event ndjson files or directories")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    run_dir = Path(args.run_dir)
    spec = load_json(run_dir / "spec.json")
    result_path = run_dir / "result.json"
    result = load_json(result_path) if result_path.exists() else {
        "blocked": ["driver_result_missing"]}

    if not spec.get("sessionHash"):
        report = {"scenario": spec.get("id"), "verdict": VERDICT_BLOCKED,
                  "checks": [{"name": "identity", "status": "BLOCKED",
                              "reason": "sessionHash_missing"}],
                  "boundary": "dom_callback_only"}
    else:
        events = list(load_events(args.events))
        verdict, report = verdict_for(spec, result, events)

    out_path = run_dir / "verdict.json"
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        print(f"{report.get('scenario')}: {report.get('verdict')}")
        for c in report.get("checks", []):
            ev = c.get("evidence") or c.get("reason") or ""
            print(f"  [{c['status']}] {c['name']} {ev}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
