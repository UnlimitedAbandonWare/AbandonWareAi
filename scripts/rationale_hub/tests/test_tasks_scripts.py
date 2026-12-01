#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Scheduled-task script tests (install/uninstall/run_hub/run_hourly).

Safety contract: nothing in this file may register, start, stop or
unregister a real scheduled task. Only ``-WhatIf`` (plan JSON, no writes)
and ``-Status`` (read-only queries) are executed; everything else is a
static parse / ASCII / content check on the .ps1 sources.
"""
import json
import re
import subprocess
from pathlib import Path

HUB = Path(__file__).resolve().parents[1]
INSTALL = HUB / "install_tasks.ps1"
UNINSTALL = HUB / "uninstall_tasks.ps1"
RUN_HUB = HUB / "run_hub.ps1"
RUN_HOURLY = HUB / "run_hourly.ps1"
ALL_PS1 = (INSTALL, UNINSTALL, RUN_HUB, RUN_HOURLY)
TASKS = ("GrokBot-RationaleHub", "GrokBot-RationaleHourly")


def run_ps(script: Path, *args) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
         "-File", str(script)] + [str(a) for a in args],
        capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=120,
    )


def ps_parse(script: Path) -> subprocess.CompletedProcess:
    cmd = (
        "$t=$null;$e=$null;"
        "[void][System.Management.Automation.Language.Parser]::ParseFile"
        "('{p}',[ref]$t,[ref]$e);"
        "if($e -and $e.Count -gt 0)"
        "{{$e|ForEach-Object{{$_.Message}};exit 1}}else{{exit 0}}"
    ).format(p=str(script).replace("'", "''"))
    return subprocess.run(
        ["powershell", "-NoProfile", "-Command", cmd],
        capture_output=True, text=True, timeout=60,
    )


def test_parse_install_tasks():
    r = ps_parse(INSTALL)
    assert r.returncode == 0, r.stdout + r.stderr


def test_parse_uninstall_tasks():
    r = ps_parse(UNINSTALL)
    assert r.returncode == 0, r.stdout + r.stderr


def test_parse_run_hub():
    r = ps_parse(RUN_HUB)
    assert r.returncode == 0, r.stdout + r.stderr


def test_parse_run_hourly():
    r = ps_parse(RUN_HOURLY)
    assert r.returncode == 0, r.stdout + r.stderr


def test_scripts_ascii_only():
    for p in ALL_PS1:
        bad = [b for b in p.read_bytes() if b > 127]
        assert not bad, f"non-ascii bytes in {p.name}: {bad[:8]}"


def test_install_whatif_plan_json():
    r = run_ps(INSTALL, "-WhatIf")
    assert r.returncode == 0, r.stdout + r.stderr
    plan = json.loads(r.stdout)
    assert plan["whatif"] is True
    names = {t["name"] for t in plan["tasks"]}
    assert set(TASKS) <= names
    for t in plan["tasks"]:
        assert "run_hub.ps1" in t["action"] or "run_hourly.ps1" in t["action"]


def test_whatif_exits_before_register():
    src = INSTALL.read_text(encoding="utf-8", errors="replace")
    assert "[switch]$WhatIf" in src
    early = re.search(r"if \(\$WhatIf\)", src)
    assert early, "no early -WhatIf branch"
    assert early.start() < src.index("Register-ScheduledTask"), (
        "-WhatIf branch must precede Register-ScheduledTask")


def test_install_status_readonly():
    r = run_ps(INSTALL, "-Status")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "GrokBot-RationaleHub" in r.stdout
    assert "GrokBot-RationaleHourly" in r.stdout
    assert "healthz" in r.stdout


def test_uninstall_whatif_plan_json():
    r = run_ps(UNINSTALL, "-WhatIf")
    assert r.returncode == 0, r.stdout + r.stderr
    plan = json.loads(r.stdout)
    assert plan["whatif"] is True
    names = {t["name"] for t in plan["tasks"]}
    assert set(TASKS) <= names
    assert "removed" not in r.stdout


def test_run_hub_rotates_log_over_5mb():
    src = RUN_HUB.read_text(encoding="utf-8", errors="replace")
    assert re.search(r"\.Length\s*-gt\s*5MB", src)
    assert re.search(r"Move-Item.*\$log\.1|Move-Item.*\"\$log\.1\"", src)


def test_run_hourly_rotates_log_over_5mb():
    src = RUN_HOURLY.read_text(encoding="utf-8", errors="replace")
    assert re.search(r"\.Length\s*-gt\s*5MB", src)
    assert re.search(r"Move-Item.*\$log\.1|Move-Item.*\"\$log\.1\"", src)
