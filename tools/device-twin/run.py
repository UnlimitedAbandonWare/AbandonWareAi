#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Device-twin E2E harness — one command entry.

  python -B tools/device-twin/run.py --scenarios all --json

Drives headless Chromium (existing ms-playwright binary) with fake mic audio
against the LOCAL display server (default http://127.0.0.1:18180), one isolated
test channel per scenario, then judges each run ONLY against that run's
session-scoped debug events + captured DOM evidence.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import device_twin_verdict as dv  # noqa: E402

NODE = r"C:\Program Files\nodejs\node.exe"
TWIN = Path(__file__).resolve().parent / "twin.cjs"
SCENARIOS = Path(__file__).resolve().parent / "scenarios.json"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
FIXTURE_MAKER = Path(__file__).resolve().parent / "make-fixtures.ps1"
RUNS_ROOT = ROOT / "data" / "agent-handoff" / "devin-device-twin-e2e-20261011" / "runs"
LIVE_TEST_MARKER = ROOT / "var" / "live-test" / "active.json"
DEFAULT_BASE = "http://127.0.0.1:18180"
DRIVER_TIMEOUT_S = 300
DRIVER_OVERHEAD_S = 150  # launch, open, api, probes, shots


def driver_timeout_s(scen: dict) -> int:
    """Per-scenario wall-clock budget: all step waits + overhead."""
    budget = DRIVER_OVERHEAD_S
    for st in scen.get("steps") or []:
        if st.get("do") in ("waitDom", "waitEvent"):
            budget += (st.get("timeoutMs") or 15000) // 1000
        elif st.get("do") == "micReady":
            budget += ((st.get("timeoutMs") or 60000)
                       + (st.get("retryMs") or 90000)) // 1000
        elif st.get("do") in ("waitMs", "finalWaitMs"):
            budget += (st.get("ms") or 0) // 1000
    budget += (scen.get("finalWaitMs") or 0) // 1000
    return max(DRIVER_TIMEOUT_S, budget)


def event_files() -> list[str]:
    files = []
    main_log = ROOT / "logs" / "debug-events.ndjson"
    if main_log.exists():
        files.append(str(main_log))
    dbg = ROOT / "var" / "abnadon" / "debug"
    if dbg.is_dir():
        files.extend(str(p) for p in sorted(dbg.glob("*.ndjson")))
    return files


def ensure_fixtures() -> list[str]:
    need = ["silence.wav", "nova-q.wav", "devin.wav", "luna.wav",
            "nova-clean.wav", "talk.wav"]
    missing = [n for n in need if not (FIXTURES / n).exists()]
    if not missing:
        return []
    r = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
         "-File", str(FIXTURE_MAKER)],
        capture_output=True, text=True, timeout=300)
    still = [n for n in need if not (FIXTURES / n).exists()]
    return still


def run_scenario(scen: dict, base: str, run_root: Path, events: list[str],
                 channel: str, owner_key: str) -> dict:
    sid = scen["id"]
    run_dir = run_root / sid
    run_dir.mkdir(parents=True, exist_ok=True)
    fold = dict(scen.get("fold") or {})
    if fold.get("audioWav"):
        fold["audioWav"] = str((FIXTURES / fold["audioWav"]).resolve())
    plan = {
        "baseUrl": base, "channel": channel, "ownerKey": owner_key,
        "fold": fold,
        "steps": scen.get("steps") or [],
        "domProbes": scen.get("domProbes") or [],
        "shots": scen.get("shots") or [],
        "eventFiles": events,
        "finalWaitMs": scen.get("finalWaitMs") or 0,
    }
    plan_path = run_dir / "plan.json"
    plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2),
                         encoding="utf-8")
    t0 = time.time()
    try:
        proc = subprocess.run(
            [NODE, str(TWIN), "--plan", str(plan_path), "--out", str(run_dir)],
            capture_output=True, text=True, timeout=driver_timeout_s(scen),
            cwd=str(ROOT))
        driver_line = (proc.stdout or "").strip().splitlines()
        driver_tail = driver_line[-1] if driver_line else ""
        (run_dir / "driver.log").write_text(
            (proc.stdout or "") + "\n---STDERR---\n" + (proc.stderr or ""),
            encoding="utf-8")
    except subprocess.TimeoutExpired:
        driver_tail = "driver_timeout"
        (run_dir / "driver.log").write_text("TIMEOUT", encoding="utf-8")

    result_path = run_dir / "result.json"
    result = {}
    if result_path.exists():
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            result = {"blocked": ["result_json_corrupt"]}
    else:
        result = {"blocked": ["driver_result_missing:" + driver_tail]}

    # snapshot the live in-memory debug store for this run (verdict evidence)
    run_events = run_dir / "events.ndjson"
    try:
        import urllib.request
        with urllib.request.urlopen(
                f"{base.rstrip('/')}/api/diagnostics/debug/events?limit=2000",
                timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        run_events.write_text(
            "\n".join(json.dumps(e, ensure_ascii=False) for e in payload),
            encoding="utf-8")
        verdict_events = [str(run_events)] + events
    except Exception:
        verdict_events = list(events)

    assist_id = result.get("assistId") or ""
    spec = dict(scen.get("verdict") or {})
    spec["id"] = sid
    spec["channel"] = channel
    spec["runStartTs"] = result.get("runStartTs") or t0
    spec["sessionHash"] = dv.hash12(assist_id) if assist_id else None
    (run_dir / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2),
                                       encoding="utf-8")

    verdict = {"scenario": sid, "verdict": "BLOCKED",
               "checks": [{"name": "identity", "status": "BLOCKED",
                           "reason": "assistId_not_captured"}],
               "boundary": "dom_callback_only"}
    if spec["sessionHash"]:
        rc = dv.main(["--run-dir", str(run_dir), "--events", *verdict_events])
        if rc == 0 and (run_dir / "verdict.json").exists():
            verdict = json.loads((run_dir / "verdict.json").read_text(
                encoding="utf-8"))
    verdict["runDir"] = str(run_dir.relative_to(ROOT)).replace("\\", "/")
    verdict["driverOk"] = bool(result.get("finishedAt")) and not result.get("blocked")
    verdict["assistId"] = assist_id or None
    verdict["elapsed_s"] = round(time.time() - t0, 1)
    verdict["shots"] = [s.get("file") for s in (result.get("shots") or [])]
    return verdict


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="device-twin e2e harness")
    ap.add_argument("--scenarios", default="all",
                    help="all or comma-separated scenario ids")
    ap.add_argument("--base-url", default=DEFAULT_BASE)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--runs-root", default=str(RUNS_ROOT))
    ap.add_argument("--gap-s", type=float, default=20.0,
                    help="pause between scenarios (server has a global 60s rate window)")
    ap.add_argument("--channel", default=None,
                    help="relay channel test-[a-f0-9]{16,32}. Default: a fresh "
                         "random channel per run — a channel whose producer "
                         "was claimed by a foreign owner can never be "
                         "re-activated (event_owner_required), so pinning a "
                         "used channel permanently breaks capture")
    ap.add_argument("--owner-key", default="00000000-0000-4000-8000-00000000d311",
                    help="fold browser ownerKey cookie (UUID); a fixed value "
                         "keeps the shared-channel producer same-owner so "
                         "phone-test re-activation is allowed every scenario")
    args = ap.parse_args(argv)
    if args.channel is None:
        args.channel = "test-" + secrets.token_hex(8)
    elif not args.channel.startswith("test-"):
        args.channel = "test-" + args.channel
    if not re.fullmatch(r"test-[a-f0-9]{16,32}", args.channel):
        ap.error("--channel must match test-[a-f0-9]{16,32}")
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", args.owner_key):
        ap.error("--owner-key must be a UUID")

    if LIVE_TEST_MARKER.exists():
        print(json.dumps({"status": "HOLD",
                          "reason": "live_test_marker_present",
                          "marker": str(LIVE_TEST_MARKER)}))
        return 3

    events = event_files()
    doc = json.loads(SCENARIOS.read_text(encoding="utf-8"))
    all_scen = {s["id"]: s for s in doc.get("scenarios", [])}
    if args.scenarios == "all":
        # probe:true rows are fixture-tuning aids — only run when named.
        wanted = [s for s in all_scen.values() if not s.get("probe")]
    else:
        ids = [x.strip() for x in args.scenarios.split(",") if x.strip()]
        wanted = [all_scen[i] for i in ids if i in all_scen]

    missing_fixtures = ensure_fixtures()
    run_root = Path(args.runs_root) / time.strftime("%Y%m%d-%H%M%S")
    run_root.mkdir(parents=True, exist_ok=True)

    summary = {"status": "DONE", "base": args.base_url,
               "channel": args.channel,
               "runRoot": str(run_root.relative_to(ROOT)).replace("\\", "/"),
               "eventFiles": [str(Path(e).relative_to(ROOT)).replace("\\", "/")
                              for e in events],
               "fixtureMissing": missing_fixtures,
               "results": []}
    first = True
    for scen in wanted:
        if not first and args.gap_s > 0:
            time.sleep(args.gap_s)
        first = False
        if missing_fixtures and (scen.get("fold") or {}).get("audioWav"):
            verdict = {"scenario": scen["id"], "verdict": "BLOCKED",
                       "checks": [{"name": "fixtures", "status": "BLOCKED",
                                   "reason": "missing:" + ",".join(missing_fixtures)}]}
        else:
            try:
                verdict = run_scenario(scen, args.base_url, run_root, events,
                                       args.channel, args.owner_key)
            except Exception as exc:  # never lose the scenario result
                verdict = {"scenario": scen["id"], "verdict": "BLOCKED",
                           "checks": [{"name": "driver", "status": "BLOCKED",
                                       "reason": str(exc)[:200]}]}
        summary["results"].append(verdict)
        if not args.json:
            print(f"{verdict.get('scenario')}: {verdict.get('verdict')}",
                  flush=True)

    counts = {}
    for v in summary["results"]:
        counts[v.get("verdict", "?")] = counts.get(v.get("verdict", "?"), 0) + 1
    summary["counts"] = counts
    (run_root / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=None if args.json else 2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
