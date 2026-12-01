#!/usr/bin/env python3
"""Offline verification for agy account-switch resilience (stdlib only).

Covers D1-D4 of PASTE_DEVIN_AGY_ACCOUNT_SWITCH_RESILIENCE_20261005:
  - agy_presence.py set/get/is-available + stale-SWITCHING collapse
  - account masking + zero secret-like material in JSON artifacts
  - orchestra route-rules.json AGY_RESEARCH fallback
  - agy_session_seed.py --on-exit snapshot + --launcher resume line
  - retired launcher and auth stay detached from presence writes

Runs fully offline against temporary presence and seed files. Live presence
and the desktop's resume checkpoint are independent of the test fixtures.

Exits 0 with 'ALL PASS' on success, 1 otherwise.
"""

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import agy_session_seed as seed

ROOT = Path(__file__).resolve().parent.parent
PRESENCE_PY = ROOT / "scripts" / "agy_presence.py"
RULES = ROOT / "scripts" / "fixtures" / "orchestra" / "route-rules.json"
BAT = ROOT / "Start-Agy-CLI.bat"
PS1 = ROOT / "scripts" / "agy_auth_switch.ps1"
KST = timezone(timedelta(hours=9))

SECRETISH = re.compile(
    r"(?i)(api[_-]?key|token|secret|password|passwd|credential|bearer)"
    r"[\s:=\"']+[^\s\"']{4,}")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("PASS" if cond else "FAIL"), name, detail)


def run_presence(*args, env=None):
    e = dict(os.environ)
    e.update(env or {})
    return subprocess.run([sys.executable, "-B", str(PRESENCE_PY), *args],
                          capture_output=True, text=True, env=e, cwd=ROOT)


def run_seed(root, snap, *args):
    output = io.StringIO()
    with patch.object(seed, "ROOT", root), patch.object(seed, "EXIT_SNAP", snap), \
            patch.object(seed, "SEED", root / "latest.md"), \
            patch.object(seed, "git", return_value=""), \
            patch.object(seed, "recent_paste_files", return_value=[]), \
            patch.object(seed, "recent_status_lines", return_value=["fixture handoff DONE"]), \
            patch.object(seed, "quota_hit_6h", return_value=False), \
            patch.object(sys, "argv", ["agy_session_seed.py", *args]), \
            contextlib.redirect_stdout(output):
        rc = seed.main()
    return subprocess.CompletedProcess(args, rc, stdout=output.getvalue())


def main() -> int:
    tmp = tempfile.NamedTemporaryFile(prefix="agy-presence-", suffix=".json",
                                      delete=False)
    tmp.close()
    env = {"AWX_AGY_PRESENCE_FILE": tmp.name}

    try:
        # --- T1 schema + set/get roundtrip --------------------------------
        r = run_presence("set", "--status", "ONLINE", "--account", "A", env=env)
        check("T1 set exit0", r.returncode == 0)
        doc = json.loads(Path(tmp.name).read_text(encoding="utf-8"))
        check("T1 schema keys",
              set(doc) == {"status", "account", "updatedAtKst"})
        check("T1 status ONLINE", doc["status"] == "ONLINE")
        r = run_presence("get", env=env)
        out = json.loads(r.stdout)
        check("T1 get effectiveStatus ONLINE",
              out["effectiveStatus"] == "ONLINE" and out["account"] == "A")

        # --- T2 transitions ----------------------------------------------
        for st in ("SWITCHING", "OFFLINE"):
            r = run_presence("set", "--status", st, env=env)
            check(f"T2 transition ->{st}", r.returncode == 0)
            doc = json.loads(Path(tmp.name).read_text(encoding="utf-8"))
            check(f"T2 stored {st}", doc["status"] == st)
        check("T2 account preserved without --account",
              doc["account"] == "A")

        # --- T3 is-available matrix ---------------------------------------
        def avail():
            rr = run_presence("is-available", env=env)
            return rr.returncode, json.loads(rr.stdout)

        run_presence("set", "--status", "ONLINE", env=env)
        rc, out = avail()
        check("T3 fresh ONLINE available", rc == 0 and out["available"])

        run_presence("set", "--status", "OFFLINE", env=env)
        rc, out = avail()
        check("T3 OFFLINE unavailable", rc == 1 and not out["available"])

        run_presence("set", "--status", "SWITCHING", env=env)
        rc, out = avail()
        check("T3 fresh SWITCHING unavailable",
              rc == 1 and not out["available"])

        # stale SWITCHING (>30s) collapses to OFFLINE
        old = (datetime.now(KST) - timedelta(seconds=90)).isoformat(
            timespec="seconds")
        Path(tmp.name).write_text(json.dumps(
            {"status": "SWITCHING", "account": "A", "updatedAtKst": old}),
            encoding="utf-8")
        rc, out = avail()
        check("T3 stale SWITCHING -> OFFLINE",
              out["effectiveStatus"] == "OFFLINE" and not out["available"])

        # stale ONLINE stays ONLINE but is flagged stale
        Path(tmp.name).write_text(json.dumps(
            {"status": "ONLINE", "account": "A", "updatedAtKst": old}),
            encoding="utf-8")
        rc, out = avail()
        check("T3 stale ONLINE still available+flagged",
              rc == 0 and out["available"] and out["stale"])

        # missing file -> unavailable
        env2 = {"AWX_AGY_PRESENCE_FILE": tmp.name + ".gone"}
        rr = run_presence("is-available", env=env2)
        check("T3 missing file unavailable", rr.returncode == 1)

        # --- T4 account masking --------------------------------------------
        run_presence("set", "--status", "ONLINE",
                     "--account", "user@gmail.com", env=env)
        doc = json.loads(Path(tmp.name).read_text(encoding="utf-8"))
        check("T4 email masked", doc["account"] == "MASKED")
        run_presence("set", "--status", "ONLINE", "--account", "B", env=env)
        doc = json.loads(Path(tmp.name).read_text(encoding="utf-8"))
        check("T4 alias kept", doc["account"] == "B")

        # --- T5 zero secret-like material ----------------------------------
        blob = Path(tmp.name).read_text(encoding="utf-8")
        check("T5 presence.json no secretish",
              not SECRETISH.search(blob) and not EMAIL.search(blob))

        # --- T6 route-rules fallback ----------------------------------------
        rules = json.loads(RULES.read_text(encoding="utf-8"))
        check("T6 AGY_RESEARCH fallback present",
              "fallback" in rules["lanes"]["AGY_RESEARCH"])
        check("T6 fallback value",
              rules["lanes"]["AGY_RESEARCH"]["fallback"]
              == "DEVIN_AUTONOMOUS_OR_CACHED_SEED")

        # --- T7 exit snapshot + resume line ---------------------------------
        with tempfile.TemporaryDirectory(prefix="agy-seed-") as directory:
            seed_root = Path(directory)
            snap_path = seed_root / "last_exit_context.json"
            r = run_seed(seed_root, snap_path, "--on-exit")
            check("T7 --on-exit exit0", r.returncode == 0)
            check("T7 snapshot written", snap_path.is_file())
            snap = json.loads(snap_path.read_text(encoding="utf-8"))
            check("T7 snapshot keys", {"exitedAtKst", "lastWork"} <= set(snap))
            blob = snap_path.read_text(encoding="utf-8")
            check("T7 snapshot no secretish/email",
                  not SECRETISH.search(blob) and not EMAIL.search(blob))
            r = run_seed(seed_root, snap_path, "--launcher")
            check("T7 launcher exit0", r.returncode == 0)
            check("T7 resume line printed",
                  "[Start-Agy-CLI] resume: fixture handoff DONE" in r.stdout)

        # --- T8 retired entry points cannot write presence ----------------
        bat = BAT.read_text(encoding="utf-8")
        ps1 = PS1.read_text(encoding="utf-8")
        reason = "antigravity_external_execution_disabled"
        check("T8 CLI launcher retired without a presence writer",
              reason in bat and "agy_presence" not in bat and "%*" not in bat)
        check("T8 auth helper retired without a credential writer",
              reason in ps1 and "agy_presence" not in ps1 and "CredWrite" not in ps1)

        # --- A fresh state remains readable after the simulated launcher exit. ---
        r = run_presence("set", "--status", "OFFLINE", env=env)
        check("T9 fixture presence written after exit", r.returncode == 0)
        blob = Path(tmp.name).read_text(encoding="utf-8")
        check("T9 fixture presence no secretish/email",
              json.loads(blob)["status"] == "OFFLINE" and
              not SECRETISH.search(blob) and not EMAIL.search(blob))
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass

    failed = [n for n, ok, _ in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    if failed:
        print("FAILED:", ", ".join(failed))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
