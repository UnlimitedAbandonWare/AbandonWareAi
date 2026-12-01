#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
batch10 acceptance gate: convergence verifier for the devin-batch-10
Antigravity orchestration run.

Checks, per invocation:
  1. Receipt scan - each expected output dir (output-01 .. output-09) must
     contain result.json with status == "DONE". PARTIAL / FAILED / BLOCKED /
     missing or unreadable receipts are flagged individually.
  2. Live health  - GET on the 18180 live URL must return HTTP 200.
  3. Smoke test   - optional regression command (--smoke); NOT_RUN by default
     and does not block convergence unless provided.

Commands:
  check   one-shot evaluation, exit 0 when fully converged else 1.
  watch   poll until converged or --max-wait seconds elapse.

Structured output: human summary by default, --json for machine-readable
(envelope consumed by the Antigravity orchestrator).
"""

import argparse
import datetime
import glob
import json
import os
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

EXPECTED_COUNT = 9
DEFAULT_LIVE_URL = "http://127.0.0.1:18180/"
BATCH_DIR = os.path.join("data", "agent-handoff", "devin-batch-10")
MANIFEST_NAME = "ORCHESTRATION_MANIFEST.json"

# Fallback slot names matching ORCHESTRATION_MANIFEST.json outputDir values,
# used when the manifest itself is absent or unreadable.
FALLBACK_SLOTS = [
    "output-01-cua",
    "output-02-polling",
    "output-03-context",
    "output-04-lease",
    "output-05-cwd",
    "output-06-subagent",
    "output-07-mcp",
    "output-08-search",
    "output-09-secret",
]


def repo_root(arg_root):
    if arg_root:
        return os.path.abspath(arg_root)
    # scripts/<this file> -> project root is parent of scripts/
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def expected_slots(root):
    """Return ordered list of expected output dir names for workers 01..09."""
    manifest_path = os.path.join(root, BATCH_DIR, MANIFEST_NAME)
    slots = []
    try:
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = json.load(f)
        for role in manifest.get("roles", []):
            rid = str(role.get("id", ""))
            # worker slots only: b10-01 .. b10-09 (verifier b10-10 excluded)
            if rid.startswith("b10-") and rid != "b10-10" and role.get("outputDir"):
                slots.append(os.path.basename(role["outputDir"].rstrip("/\\")))
        slots.sort()
    except Exception:
        slots = []
    if len(slots) != EXPECTED_COUNT:
        # Manifest missing/incomplete: merge with on-disk dirs + fallback names.
        on_disk = sorted(
            os.path.basename(p)
            for p in glob.glob(os.path.join(root, BATCH_DIR, "output-*"))
            if os.path.isdir(p) and "output-10" not in os.path.basename(p)
        )
        merged = list(dict.fromkeys(slots + on_disk + FALLBACK_SLOTS))
        slots = merged[:EXPECTED_COUNT] if len(merged) >= EXPECTED_COUNT else merged
    return slots[:EXPECTED_COUNT]


def scan_receipts(root, slots):
    """Read each expected slot's result.json and classify its status."""
    receipts = []
    for slot in slots:
        out_dir = os.path.join(root, BATCH_DIR, slot)
        result_path = os.path.join(out_dir, "result.json")
        rec = {
            "slot": slot,
            "dirPresent": os.path.isdir(out_dir),
            "resultPath": os.path.join(BATCH_DIR, slot, "result.json").replace("\\", "/"),
            "status": "MISSING",
            "summary": None,
            "mtimeIso": None,
        }
        if not rec["dirPresent"]:
            rec["status"] = "MISSING_DIR"
        elif not os.path.isfile(result_path):
            rec["status"] = "MISSING_RESULT"
        else:
            try:
                st = os.stat(result_path)
                rec["mtimeIso"] = datetime.datetime.fromtimestamp(
                    st.st_mtime, datetime.timezone.utc
                ).isoformat()
                with open(result_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                rec["status"] = str(data.get("status", "NO_STATUS")).upper()
                summary = data.get("summary")
                rec["summary"] = (summary[:160] + "...") if isinstance(summary, str) and len(summary) > 160 else summary
            except Exception as e:
                rec["status"] = "UNREADABLE"
                rec["summary"] = f"{type(e).__name__}: {e}"
        receipts.append(rec)
    return receipts


def check_http(url, timeout):
    """GET url; ok only on HTTP 200."""
    result = {"url": url, "ok": False, "statusCode": None, "reason": None, "elapsedMs": None}
    started = time.monotonic()
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read(64)
            result["statusCode"] = resp.status
            result["elapsedMs"] = int((time.monotonic() - started) * 1000)
            if resp.status == 200:
                result["ok"] = True
            else:
                result["reason"] = f"HTTP status {resp.status} != 200"
    except urllib.error.HTTPError as e:
        result["statusCode"] = e.code
        result["elapsedMs"] = int((time.monotonic() - started) * 1000)
        result["reason"] = f"HTTP error {e.code}"
    except Exception as e:
        result["elapsedMs"] = int((time.monotonic() - started) * 1000)
        result["reason"] = f"Connection failed: {e}"
    return result


def run_smoke(cmd, timeout, cwd):
    """Optional regression smoke command; NOT_RUN when not configured."""
    if not cmd:
        return {"status": "NOT_RUN", "command": None, "exitCode": None, "reason": "no --smoke configured"}
    try:
        proc = subprocess.run(
            shlex.split(cmd),
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return {
            "status": "PASS" if proc.returncode == 0 else "FAIL",
            "command": cmd,
            "exitCode": proc.returncode,
            "reason": None if proc.returncode == 0 else (proc.stderr or proc.stdout or "").strip()[-300:],
        }
    except subprocess.TimeoutExpired:
        return {"status": "FAIL", "command": cmd, "exitCode": None, "reason": f"timeout after {timeout}s"}
    except Exception as e:
        return {"status": "FAIL", "command": cmd, "exitCode": None, "reason": f"{type(e).__name__}: {e}"}


def evaluate(root, live_url, http_timeout, smoke_cmd, smoke_timeout):
    slots = expected_slots(root)
    receipts = scan_receipts(root, slots)
    done = [r for r in receipts if r["status"] == "DONE"]
    flagged = [r for r in receipts if r["status"] != "DONE"]
    http = check_http(live_url, http_timeout)
    smoke = run_smoke(smoke_cmd, smoke_timeout, root)

    smoke_ok = smoke["status"] in ("NOT_RUN", "PASS")
    converged = len(done) == EXPECTED_COUNT and http["ok"] and smoke_ok

    return {
        "gate": "batch10-acceptance",
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "converged": converged,
        "completion": {"done": len(done), "expected": EXPECTED_COUNT, "rate": f"{len(done)}/{EXPECTED_COUNT}"},
        "receipts": receipts,
        "flagged": [{"slot": r["slot"], "status": r["status"], "resultPath": r["resultPath"]} for r in flagged],
        "live": http,
        "smoke": smoke,
    }


def print_summary(rep):
    state = "CONVERGED" if rep["converged"] else "INCOMPLETE"
    print(f"BATCH10 ACCEPTANCE GATE {rep['timestamp']} -> {state}")
    print(f"receipts: {rep['completion']['rate']} DONE")
    for r in rep["receipts"]:
        print(f"  [{r['status']:<15}] {r['slot']}")
    live = rep["live"]
    live_str = f"{live['statusCode']}" if live["statusCode"] is not None else "no-response"
    print(f"live: {live['url']} -> {live_str} ({live['elapsedMs']}ms)" + (f" [{live['reason']}]" if live["reason"] else ""))
    smoke = rep["smoke"]
    print(f"smoke: {smoke['status']}" + (f" (exit {smoke['exitCode']})" if smoke["exitCode"] is not None else ""))
    if rep["flagged"]:
        print("flagged: " + ", ".join(f"{f['slot']}={f['status']}" for f in rep["flagged"]))


def emit(rep, as_json):
    if as_json:
        print(json.dumps(rep, indent=2, ensure_ascii=False))
    else:
        print_summary(rep)


def build_parser():
    p = argparse.ArgumentParser(description="devin-batch-10 convergence acceptance gate")
    p.add_argument("--root", help="repo root override (default: parent of scripts/)")
    p.add_argument("--json", action="store_true", help="print machine-readable JSON")
    sub = p.add_subparsers(dest="command", required=True)

    c = sub.add_parser("check", help="one-shot convergence check")
    c.add_argument("--live-url", default=DEFAULT_LIVE_URL)
    c.add_argument("--http-timeout", type=float, default=5.0)
    c.add_argument("--smoke", help="optional regression smoke command")
    c.add_argument("--smoke-timeout", type=float, default=300.0)

    w = sub.add_parser("watch", help="poll until converged or --max-wait expires")
    w.add_argument("--poll-interval", type=float, default=15.0)
    w.add_argument("--max-wait", type=float, default=1800.0)
    w.add_argument("--live-url", default=DEFAULT_LIVE_URL)
    w.add_argument("--http-timeout", type=float, default=5.0)
    w.add_argument("--smoke", help="optional regression smoke command")
    w.add_argument("--smoke-timeout", type=float, default=300.0)
    return p


def main():
    args = build_parser().parse_args()
    root = repo_root(args.root)

    if args.command == "check":
        rep = evaluate(root, args.live_url, args.http_timeout, args.smoke, args.smoke_timeout)
        emit(rep, args.json)
        sys.exit(0 if rep["converged"] else 1)

    # watch
    deadline = time.monotonic() + args.max_wait
    last = None
    while True:
        rep = evaluate(root, args.live_url, args.http_timeout, args.smoke, args.smoke_timeout)
        last = rep
        if args.json:
            print(json.dumps(rep, ensure_ascii=False), flush=True)
        else:
            remaining = max(0.0, deadline - time.monotonic())
            print(
                f"[{rep['timestamp']}] {rep['completion']['rate']} DONE "
                f"http={'OK' if rep['live']['ok'] else 'FAIL'} "
                f"smoke={rep['smoke']['status']} remaining={int(remaining)}s",
                flush=True,
            )
        if rep["converged"]:
            break
        if time.monotonic() >= deadline:
            break
        time.sleep(args.poll_interval)

    if not args.json:
        print("--- final ---")
        print_summary(last)
    else:
        print(json.dumps({"final": last["converged"], "report": last}, ensure_ascii=False))
    sys.exit(0 if last["converged"] else 1)


if __name__ == "__main__":
    main()
