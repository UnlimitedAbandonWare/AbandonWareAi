#!/usr/bin/env python3
"""bat_doubleclick_probe.py (push5h 2026-10-22, devin)

Simulates an Explorer double-click on the demo-1 BAT launchers and records what
happens, read-only to source:

  cmd.exe /c set PSExecutionPolicyPreference= && <bat>

Clearing PSExecutionPolicyPreference inside the cmd session reproduces the
double-click environment (no inherited process policy -> effective policy falls
back to the registry value, typically Restricted). It does NOT change any
ExecutionPolicy scope, adds no Bypass/RemoteSigned default, and needs no admin.

Reports per BAT: exit code, PREFLIGHT lines, first error line (the red-text
PowerShell failure), and the log path mentioned in the output.

Selected BATs execute their real start/stop behavior; this is not a dry run.
Default targets are Verify-RAG.bat and Close-Meta-Display.bat; --all adds starters.
Regression tests replace native execution rather than running these BATs.

Exit codes: 0=all selected BAT commands completed, 1=known BAT failure,
2=unknown outcome (including timeout), 3=not run (missing/empty selection).
Completion alone does not independently verify runtime, model, or freshness.

Usage:
  python -B scripts\\bat_doubleclick_probe.py [--all] [--bats a.bat,b.bat]
      [--timeout 90] [--out <path.json>] [--transcript <path.txt>]
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SAFE_BATS = ["Verify-RAG.bat", "Close-Meta-Display.bat"]
ALL_BATS = [
    "Start-RAG.bat",
    "Start-Meta-Display.bat",
    "Close-Meta-Display.bat",
    "Verify-RAG.bat",
]

ERR_RE = re.compile(
    r"UnauthorizedAccess|not recognized|CategoryInfo|FullyQualifiedErrorId"
    r"|RuntimeException|FAILED|\berror\b",
    re.IGNORECASE,
)
LOG_RE = re.compile(r"(?:log[s]?|Log)\s*[:=]\s*([A-Za-z]:\\[^\s\"']+\.log)", re.IGNORECASE)


def probe(bat: str, timeout: int) -> dict:
    env = dict(os.environ)
    env.pop("PSExecutionPolicyPreference", None)
    env["AWX_RAG_NO_PAUSE"] = "1"  # keep headless; does not affect policy path
    cmdline = f'cmd.exe /c set PSExecutionPolicyPreference= && "{bat}"'
    rec = {"bat": bat, "cmdline": cmdline, "timeout_s": timeout}
    t0 = time.time()
    try:
        p = subprocess.run(
            cmdline,
            cwd=str(ROOT),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=timeout,
        )
        rec["exit"] = p.returncode
        out = p.stdout or ""
    except subprocess.TimeoutExpired as e:
        rec["exit"] = None
        rec["timed_out"] = True
        out = (e.stdout or "") if isinstance(e.stdout, str) else ""
    rec["elapsed_s"] = round(time.time() - t0, 2)

    lines = [ln.rstrip() for ln in out.splitlines() if ln.strip()]
    rec["preflight_lines"] = [ln for ln in lines if "PREFLIGHT" in ln]
    rec["first_error_line"] = next((ln for ln in lines if ERR_RE.search(ln)), None)
    rec["log_path"] = next(
        (m.group(1) for ln in lines for m in [LOG_RE.search(ln)] if m), None
    )
    rec["output_tail"] = lines[-8:]
    rec["output_line_count"] = len(lines)
    return rec


def main() -> int:
    ap = argparse.ArgumentParser(description="Double-click simulation probe for demo-1 BATs")
    ap.add_argument("--all", action="store_true", help="probe all four BATs incl. starters")
    ap.add_argument("--bats", help="comma-separated BAT names to probe")
    ap.add_argument("--timeout", type=int, default=90)
    ap.add_argument("--out", help="write JSON results here")
    ap.add_argument("--transcript", help="write human-readable transcript here")
    args = ap.parse_args()

    if args.bats:
        bats = [b.strip() for b in args.bats.split(",") if b.strip()]
    elif args.all:
        bats = ALL_BATS
    else:
        bats = SAFE_BATS

    print("[PROBE] double-click simulation: cmd /c set PSExecutionPolicyPreference= && <bat>")
    print("[PROBE] no policy is changed; read-only to source")
    results = []
    for bat in bats:
        if not (ROOT / bat).is_file():
            print(f"[PROBE] {bat}: SKIP (file missing)")
            results.append({"bat": bat, "skipped": "missing"})
            continue
        rec = probe(bat, args.timeout)
        results.append(rec)
        status = "TIMEOUT" if rec.get("timed_out") else f"exit={rec['exit']}"
        print(f"[PROBE] {bat}: {status} elapsed={rec['elapsed_s']}s")
        for ln in rec.get("preflight_lines", []):
            print(f"  PREFLIGHT> {ln}")
        if rec.get("first_error_line"):
            print(f"  FIRST_ERROR> {rec['first_error_line'][:220]}")
        if rec.get("log_path"):
            print(f"  LOG> {rec['log_path']}")

    if any(r.get("exit") not in (0, None) for r in results):
        status, exit_code = "FAIL", 1
    elif any(not r.get("skipped") and (r.get("timed_out") or r.get("exit") is None) for r in results):
        status, exit_code = "UNKNOWN", 2
    elif not results or any(r.get("skipped") for r in results):
        status, exit_code = "NOT_RUN", 3
    else:
        status, exit_code = "COMPLETED", 0
    print(f"[PROBE] status={status} scope=bat_exit_only; runtime/model/freshness not independently verified")
    payload = {
        "schemaVersion": "awx.bat_doubleclick_probe.v1",
        "status": status,
        "exitCode": exit_code,
        "proofScope": "bat_exit_only",
        "root": str(ROOT),
        "results": results,
    }
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"[PROBE] json -> {args.out}")
    if args.transcript:
        Path(args.transcript).parent.mkdir(parents=True, exist_ok=True)
        with Path(args.transcript).open("w", encoding="utf-8") as f:
            for rec in results:
                f.write(f"===== {rec.get('bat')} exit={rec.get('exit')} "
                        f"elapsed={rec.get('elapsed_s')}s =====\n")
                for ln in rec.get("output_tail", []):
                    f.write(ln + "\n")
        print(f"[PROBE] transcript -> {args.transcript}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
