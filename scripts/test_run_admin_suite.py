#!/usr/bin/env python3
"""test_run_admin_suite.py — Multi-Surface Verification Suite for Admin PowerShell Relay.

Verifies:
  1. scripts/run_admin.ps1 (Original PowerShell Relay)
  2. scripts/run_admin.py (Python CLI & JSON API)
  3. run_admin.cmd (Windows Command Prompt Launcher)
  4. scripts/devin_agy.py admin-run (Devin Native Subcommand & Evidence Generation)
  5. Agent Skill and Rules Documentation integrity
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import time

REPO_ROOT = Path(__file__).resolve().parents[1]


def run_test(name: str, fn) -> bool:
    print(f"\n[TEST] {name} ...", flush=True)
    t0 = time.time()
    try:
        ok, detail = fn()
        dur = round(time.time() - t0, 2)
        if ok:
            print(f"[PASS] {name} ({dur}s) - {detail}")
            return True
        else:
            print(f"[FAIL] {name} ({dur}s) - {detail}", file=sys.stderr)
            return False
    except Exception as e:
        dur = round(time.time() - t0, 2)
        print(f"[ERROR] {name} ({dur}s) - Exception: {e}", file=sys.stderr)
        return False


def test_1_run_admin_ps1() -> tuple[bool, str]:
    ps1 = REPO_ROOT / "scripts" / "run_admin.ps1"
    if not ps1.is_file():
        return False, f"Missing {ps1}"
    cmd = [
        "powershell.exe",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(ps1),
        "-Command",
        "net session",
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", timeout=30)
    if proc.returncode == 0:
        return True, f"exit=0 stdout={proc.stdout.strip()[:60]}"
    return False, f"exit={proc.returncode} stderr={proc.stderr.strip()[:100]}"


def test_2_run_admin_py_check() -> tuple[bool, str]:
    py_script = REPO_ROOT / "scripts" / "run_admin.py"
    if not py_script.is_file():
        return False, f"Missing {py_script}"
    cmd = [sys.executable, "-B", str(py_script), "--check", "--json"]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", timeout=30)
    if proc.returncode != 0:
        return False, f"exit={proc.returncode} stderr={proc.stderr.strip()}"
    data = json.loads(proc.stdout)
    if data.get("is_admin") is True and data.get("exit_code") == 0:
        return True, "is_admin=True, exit_code=0"
    return False, f"Unexpected JSON: {data}"


def test_3_run_admin_py_command_json() -> tuple[bool, str]:
    py_script = REPO_ROOT / "scripts" / "run_admin.py"
    cmd = [sys.executable, "-B", str(py_script), "-c", "net session", "--json"]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", timeout=30)
    if proc.returncode != 0:
        return False, f"exit={proc.returncode} stderr={proc.stderr.strip()}"
    data = json.loads(proc.stdout)
    if data.get("exit_code") == 0 and data.get("is_admin") is True:
        return True, "exit_code=0, is_admin=True"
    return False, f"Unexpected payload: {data}"


def test_4_run_admin_cmd() -> tuple[bool, str]:
    cmd_file = REPO_ROOT / "run_admin.cmd"
    if not cmd_file.is_file():
        return False, f"Missing {cmd_file}"
    cmd = ["cmd.exe", "/c", str(cmd_file), "net session"]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", timeout=30)
    if proc.returncode == 0:
        return True, f"cmd exit=0, stdout={proc.stdout.strip()[:60]}"
    return False, f"cmd exit={proc.returncode} stderr={proc.stderr.strip()}"


def test_5_devin_agy_admin_run() -> tuple[bool, str]:
    devin_script = REPO_ROOT / "scripts" / "devin_agy.py"
    cmd = [sys.executable, "-B", str(devin_script), "admin-run", "net session", "--json"]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", timeout=30)
    if proc.returncode != 0:
        return False, f"exit={proc.returncode} stderr={proc.stderr.strip()}"
    data = json.loads(proc.stdout)
    ev_dir = Path(data.get("evidence_dir", ""))
    if data.get("status") == "SUCCESS" and data.get("is_admin") is True and ev_dir.is_dir():
        return True, f"status=SUCCESS evidence_dir={ev_dir.name}"
    return False, f"Unexpected response: {data}"


def test_6_skill_and_rule_docs() -> tuple[bool, str]:
    skill_file = REPO_ROOT / ".agents" / "skills" / "demo1-admin-powershell-relay" / "SKILL.md"
    rule_file = REPO_ROOT / "docs" / "agents-rules" / "DEMO1-ADMIN-POWERSHELL-RELAY.md"
    if not skill_file.is_file():
        return False, f"Missing {skill_file}"
    if not rule_file.is_file():
        return False, f"Missing {rule_file}"
    return True, f"Skill and Rule docs present ({skill_file.name}, {rule_file.name})"


def main() -> int:
    print("=" * 70)
    print("  RUN ADMIN POWERSHELL RELAY -- MULTI-SURFACE VERIFICATION SUITE")
    print("=" * 70)

    tests = [
        ("1. run_admin.ps1 Relay Execution", test_1_run_admin_ps1),
        ("2. run_admin.py --check (JSON)", test_2_run_admin_py_check),
        ("3. run_admin.py -c net session (JSON)", test_3_run_admin_py_command_json),
        ("4. run_admin.cmd Launcher", test_4_run_admin_cmd),
        ("5. devin_agy.py admin-run & Evidence", test_5_devin_agy_admin_run),
        ("6. Skill & Rule Documentation", test_6_skill_and_rule_docs),
    ]

    all_passed = True
    for name, fn in tests:
        if not run_test(name, fn):
            all_passed = False

    print("\n" + "=" * 70)
    if all_passed:
        print("  ALL 6 TESTS PASSED (100% GREEN)")
        print("=" * 70)
        return 0
    else:
        print("  SOME TESTS FAILED (RED)", file=sys.stderr)
        print("=" * 70, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
