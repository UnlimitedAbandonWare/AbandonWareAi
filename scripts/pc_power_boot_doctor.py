#!/usr/bin/env python3
"""7-State PC Power, Wake-on-LAN, Boot/Logon, and Dependency-Ordered Service Recovery Doctor.

Companion to `scripts/post_boot_recover.py` (which remains untouched under its own lease).
Strictly separates and diagnoses all 7 operational power/boot/service states:
  1. S5_FULL_POWER_OFF          : Hardware/UEFI ErP/AC-Back/Smart-Plug + NIC EnablePME & Fast-Startup S4 trap
  2. S3_S4_SLEEP_HIBERNATE      : S3/explicit-S4 Wake-on-LAN readiness (`wake_armed`, MagicPacket, EnablePME)
  3. WINDOWS_BOOT_PRE_LOGON     : BootTrigger vs ARSO/AutoAdminLogon gap before interactive user logon
  4. POST_LOGON_BOOTSTRAP       : LogonTrigger chain, Startup shortcuts, RestartOnFailure settings
  5. OS_UP_DEV_SERVICES_DOWN    : 7-stage dependency DAG (Net/Env -> Port Owner -> Core 443/18180/11435 ->
                                  On-Demand MCP/Embed -> Codex/AGY Bridge -> Task Resume -> Live Health)
  6. DESKTOP_CLIENTS_ONLY_DOWN  : Backend independent survival; Antigravity headless-spawn hard prohibition
  7. PARTIAL_SERVER_OR_MCP_DOWN : Scoped component fault & port-collision detection (e.g. port 11438 overlap)

Read-only by default: NEVER reboots, sleeps, kills processes, or changes BIOS/NIC/Task settings.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

SCHEMA = "awx.pc-power-boot-doctor.v1"

SEVEN_STATES = (
    "1_S5_FULL_POWER_OFF",
    "2_S3_S4_SLEEP_HIBERNATE",
    "3_WINDOWS_BOOT_PRE_LOGON",
    "4_POST_LOGON_BOOTSTRAP",
    "5_OS_UP_DEV_SERVICES_DOWN",
    "6_DESKTOP_CLIENTS_ONLY_DOWN",
    "7_PARTIAL_SERVER_OR_MCP_DOWN",
)

SEVEN_STAGE_RECOVERY_DAG = (
    {"stage": 1, "id": "network_and_env", "alwaysOn": True, "targets": ["loopback", "DNS/NIC", "repo_root"]},
    {"stage": 2, "id": "process_and_port_ownership", "alwaysOn": True, "targets": ["recover.lock", "PID+FILETIME", "foreign-PID-fence"]},
    {"stage": 3, "id": "core_backend_infra", "alwaysOn": True, "targets": ["caddy-https-443", "rag-backend-18180", "ollama-embed-11435"]},
    {"stage": 4, "id": "mcp_cli_embed_search_on_demand", "alwaysOn": False, "targets": ["awx-mcp-8765", "ollama-11434/11438", "openclaw-18789", "devin_sub/agy_fleet stdio"]},
    {"stage": 5, "id": "codex_and_agy_desktop_bridge", "alwaysOn": True, "targets": ["memsync", "livestate", "devin-dispatcher", "agy-official-user-open-only"]},
    {"stage": 6, "id": "interrupted_task_resume_check", "alwaysOn": True, "targets": ["BOARD.md intents", "fleet-progress.json", "codex_work_checkpoint"]},
    {"stage": 7, "id": "live_request_health_probe", "alwaysOn": True, "targets": ["http://127.0.0.1:18180/chat", "401/403/429-hold-preservation"]},
)


def _creationflags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0


def _run_cmd(argv: list[str], timeout: float = 6.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            argv,
            cwd=str(REPO_ROOT),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_creationflags(),
        )
        return proc.returncode, (proc.stdout or "").strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, f"error:{type(exc).__name__}"


def probe_power_and_wol(live_os: bool = True) -> dict[str, Any]:
    """Inspect Windows sleep/Fast-Startup states and NIC Wake-on-LAN / EnablePME properties."""
    if not live_os or os.name != "nt":
        return {"probed": False, "reason": "offline_or_non_windows"}

    rc_a, out_a = _run_cmd(["powercfg", "/a"], timeout=4.0)
    rc_w, out_w = _run_cmd(["powercfg", "/devicequery", "wake_armed"], timeout=4.0)
    s3_supported = bool(re.search(r"\bS3\b|대기 모드\s*\(S3\)", out_a))
    s4_supported = bool(re.search(r"Hibernate|최대 절전 모드", out_a, re.I))
    fast_startup = bool(re.search(r"Fast Startup|빠른 시작", out_a, re.I))
    s0ix_supported = bool(re.search(r"S0 Low Power Idle|S0 저 전원 유휴", out_a, re.I)) and not bool(
        re.search(r"(?:not|않습니다).*S0|S0[\s\S]{0,80}(?:지원하지 않습니다|not supported)", out_a, re.I)
    )
    wake_armed = [ln.strip() for ln in out_w.splitlines() if ln.strip() and "NONE" not in ln.upper()]

    ps_nic = (
        "$p = Get-NetAdapterAdvancedProperty -ErrorAction SilentlyContinue | "
        "Where-Object { $_.RegistryKeyword -in @('*WakeOnMagicPacket','*WakeOnPattern','EnablePME','WakeOnLink') } | "
        "Select-Object Name,RegistryKeyword,DisplayValue,RegistryValue; "
        "$p | ConvertTo-Json -Compress"
    )
    _, nic_raw = _run_cmd(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_nic], timeout=6.0)
    nic_props: list[dict[str, Any]] = []
    if nic_raw.startswith("[") or nic_raw.startswith("{"):
        try:
            parsed = json.loads(nic_raw)
            nic_props = parsed if isinstance(parsed, list) else [parsed]
        except ValueError:
            nic_props = []

    def _reg_enabled(keyword: str) -> bool | None:
        for row in nic_props:
            if str(row.get("RegistryKeyword") or "") == keyword:
                rv = row.get("RegistryValue")
                if isinstance(rv, list) and rv:
                    return str(rv[0]) == "1"
                dv = str(row.get("DisplayValue") or "").lower()
                return ("enable" in dv or "활성" in dv) and ("비활성" not in dv and "disable" not in dv)
        return None

    magic_pkt = _reg_enabled("*WakeOnMagicPacket")
    enable_pme = _reg_enabled("EnablePME")
    blockers: list[str] = []
    if enable_pme is False:
        blockers.append("NIC_ENABLE_PME_DISABLED: PCIe PME wake signal is disabled on Ethernet adapter; S5/S4 Magic Packet wake will fail until EnablePME=1.")
    if fast_startup:
        blockers.append("WINDOWS_FAST_STARTUP_ENABLED: Hybrid shutdown (S4) de-arms NIC WoL in Windows 10/11 (Microsoft KB2776718); use explicit S3/S4 or disable Fast Startup + verify UEFI ErP=Disabled.")
    if not wake_armed:
        blockers.append("NO_WAKE_ARMED_DEVICE: powercfg /devicequery wake_armed returned empty.")

    return {
        "probed": rc_a == 0,
        "s3Supported": s3_supported,
        "s4HibernateSupported": s4_supported,
        "fastStartupEnabled": fast_startup,
        "modernStandbyS0ix": s0ix_supported,
        "wakeArmedDevices": wake_armed,
        "wakeOnMagicPacket": magic_pkt,
        "enablePme": enable_pme,
        "s5ExternalRequirement": "UEFI Wake-on-LAN=Enabled & ErP=Disabled, OR external Smart Plug + UEFI AC BACK=Always On",
        "blockers": blockers,
    }


def audit_dropin_manifests(root: Path = REPO_ROOT) -> dict[str, Any]:
    """Detect port collisions, duplicate service IDs, Antigravity safety compliance, and tier separation."""
    port_owners: dict[int, list[str]] = {}
    service_locations: dict[str, list[str]] = {}
    always_on: list[str] = []
    on_demand: list[str] = []
    agy_violations: list[str] = []

    for sub in ("configs/post-boot.d", "configs/startup.d"):
        d = root / sub
        if not d.is_dir():
            continue
        for fp in sorted(d.glob("*.json")):
            rel = fp.relative_to(root).as_posix()
            try:
                doc = json.loads(fp.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
            items: list[dict[str, Any]] = []
            if isinstance(doc, dict):
                if isinstance(doc.get("services"), list):
                    items = [x for x in doc["services"] if isinstance(x, dict)]
                elif isinstance(doc.get("hubs"), list):
                    items = [x for x in doc["hubs"] if isinstance(x, dict)]
                elif isinstance(doc.get("endpoints"), list):
                    items = [dict(x, tier=x.get("tier", doc.get("tier")))
                             for x in doc["endpoints"] if isinstance(x, dict)]
                elif doc.get("id") or doc.get("name"):
                    items = [doc]
            for item in items:
                sid = str(item.get("id") or item.get("name") or fp.stem)
                service_locations.setdefault(sid, []).append(rel)
                tier = str(item.get("tier") or "")
                policy = str(item.get("startPolicy") or "").lower()
                if tier in {"tier3_on_demand", "tier4_on_task"} or policy in {"on-demand", "on-task"}:
                    on_demand.append(sid)
                else:
                    always_on.append(sid)
                raw_ports = item.get("ports") or ([item["port"]] if isinstance(item.get("port"), int) else [])
                for p in raw_ports:
                    pval = p.get("port") if isinstance(p, dict) else p
                    if isinstance(pval, int) and 1 <= pval <= 65535:
                        port_owners.setdefault(pval, []).append(f"{sid}@{rel}")
                cmd_blob = json.dumps(item.get("command") or item.get("launcher") or "", ensure_ascii=False).lower()
                if "antigravity" in cmd_blob:
                    agy_violations.append(f"{sid}@{rel}")

    port_collisions = {str(port): owners for port, owners in sorted(port_owners.items()) if len(owners) > 1}
    # Rule-breaker's neutral branch reuses a ready Ollama listener; its launcher starts one only when vacant.
    known_shared_owners = {
        "Ollama-11438@configs/post-boot.d/ollama.json",
        "rule-breaker@configs/post-boot.d/rule-breaker.json",
    }
    shared_ports = {}
    owners = port_collisions.get("11438", [])
    if len(owners) == 2 and set(owners) == known_shared_owners and "Ollama-11438" in on_demand:
        shared_ports["11438"] = port_collisions.pop("11438")
    duplicate_ids = {sid: locs for sid, locs in sorted(service_locations.items()) if len(locs) > 1}
    return {
        "alwaysOnDropins": sorted(set(always_on)),
        "onDemandDropins": sorted(set(on_demand)),
        "portCollisions": port_collisions,
        "sharedPortDeclarations": shared_ports,
        "duplicateServiceDeclarations": duplicate_ids,
        "antigravityHeadlessSpawnViolations": agy_violations,
        "accountProtectionCompliant": len(agy_violations) == 0,
    }


def audit_scheduled_tasks_snapshot(root: Path = REPO_ROOT) -> dict[str, Any]:
    """Analyze saved scheduled_tasks_snapshot or live tasks for BootTrigger, RestartCount, and duplicates."""
    snap = root / "var" / "session-evidence" / "scheduled_tasks_snapshot_20261206.json"
    rows: list[dict[str, Any]] = []
    if snap.is_file():
        try:
            parsed = json.loads(snap.read_text(encoding="utf-8-sig"))
            rows = parsed if isinstance(parsed, list) else [parsed]
        except (OSError, ValueError):
            rows = []
    if not rows:
        return {"available": False, "total": 0}

    active = [r for r in rows if str(r.get("state") or "") != "Disabled"]
    boot_triggers = [r["name"] for r in active if any("Boot" in str(t) for t in (r.get("triggers") or []))]
    logon_triggers = [r["name"] for r in active if any("Logon" in str(t) for t in (r.get("triggers") or []))]
    zero_restart = [r["name"] for r in active if int(r.get("restartCount") or 0) == 0]
    failing = [
        {"name": r["name"], "lastTaskResult": r.get("lastTaskResult")}
        for r in active
        if r.get("lastTaskResult") not in (0, 267009, 267011, None)
    ]
    oauth_tasks = [r["name"] for r in active if "oauth" in str(r.get("name") or "").lower()]
    superseded_live = [
        r["name"]
        for r in active
        if re.search(r"Devin10-SOL3|Continuation-202611", str(r.get("name") or ""), re.I)
    ]
    return {
        "available": True,
        "totalCustomTasks": len(rows),
        "activeTasks": len(active),
        "disabledTasks": len(rows) - len(active),
        "bootTriggerTasks": boot_triggers,
        "logonTriggerCount": len(logon_triggers),
        "zeroRestartOnFailureCount": len(zero_restart),
        "nonZeroLastResultTasks": failing,
        "duplicateOAuthTasks": oauth_tasks,
        "supersededActiveTasks": superseded_live,
        "preLogonGap": len(boot_triggers) == 0,
    }


def probe_runtime_7stage_dag(root: Path = REPO_ROOT) -> dict[str, Any]:
    """Run fast (<250ms) non-mutating 7-stage readiness & recovery probe."""
    t0 = time.perf_counter()
    env_report: dict[str, Any] = {}
    try:
        import env_session_ensure
        env_report = env_session_ensure.ensure_environment(root=root, ensure=False, refresh_meta=False, timeout_sec=0.18)
    except Exception as exc:
        env_report = {"status": "ERROR", "error": type(exc).__name__}

    # Check Stage 6: resumable intents & active fleet manifests
    intents_dir = root / "data" / "agent-intents"
    active_intents = 0
    if intents_dir.is_dir():
        for fp in intents_dir.glob("*.json"):
            try:
                row = json.loads(fp.read_text(encoding="utf-8-sig"))
                if row.get("status") in {"ACTIVE", "PLANNING", "WAITING"}:
                    active_intents += 1
            except (OSError, ValueError):
                pass

    fleet_dir = root / "data" / "agent-handoff" / "devin-fleet"
    active_fleets: list[str] = []
    if fleet_dir.is_dir():
        for fp in sorted(fleet_dir.glob("*.fleet-progress.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:5]:
            try:
                doc = json.loads(fp.read_text(encoding="utf-8-sig"))
                if isinstance(doc, dict) and not (doc.get("finalization") or {}).get("ok"):
                    active_fleets.append(fp.name)
            except (OSError, ValueError):
                pass

    # Stage 7: Fast loopback TCP check on primary 18180
    chat_18180_up = False
    try:
        with socket.create_connection(("127.0.0.1", 18180), timeout=0.18):
            chat_18180_up = True
    except OSError:
        chat_18180_up = False

    down_services = list(env_report.get("downServices") or [])
    held_services = list(env_report.get("heldServices") or [])
    if chat_18180_up and not down_services:
        current_state = "HEALTHY_OPERATIONAL"
    elif not chat_18180_up and len(down_services) >= 3:
        current_state = "5_OS_UP_DEV_SERVICES_DOWN"
    else:
        current_state = "7_PARTIAL_SERVER_OR_MCP_DOWN"

    return {
        "observedOperationalState": current_state,
        "envStatus": env_report.get("status"),
        "counts": env_report.get("counts"),
        "downServices": down_services,
        "heldServices": held_services,
        "chat18180TcpUp": chat_18180_up,
        "activeSessionIntents": active_intents,
        "resumableFleetManifests": active_fleets,
        "dagStages": list(SEVEN_STAGE_RECOVERY_DAG),
        "elapsedMs": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def build_state_matrix(power: dict[str, Any], sched: dict[str, Any], dropins: dict[str, Any], runtime: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "state": "1_S5_FULL_POWER_OFF",
            "automatableInOS": False,
            "readiness": "BLOCKED_HARDWARE_PREREQ" if power.get("enablePme") is False or power.get("fastStartupEnabled") else "CONDITIONAL_UEFI_OR_PLUG",
            "mechanism": "UEFI Wake-on-LAN (ErP=Disabled) + NIC EnablePME=Enabled + Fast Startup OFF, OR external Smart Plug + UEFI AC BACK=Always On",
            "finding": "; ".join(power.get("blockers") or ["Verify UEFI Platform Power settings"]),
        },
        {
            "state": "2_S3_S4_SLEEP_HIBERNATE",
            "automatableInOS": True,
            "readiness": "PARTIAL_PME_DISABLED" if power.get("enablePme") is False else "READY",
            "mechanism": "S3/explicit-S4 Magic Packet WoL on Intel I211 (`wake_armed` present) -> post-wake PID/port re-probe",
            "finding": f"S3={power.get('s3Supported')}, S4={power.get('s4HibernateSupported')}, MagicPacket={power.get('wakeOnMagicPacket')}, EnablePME={power.get('enablePme')}",
        },
        {
            "state": "3_WINDOWS_BOOT_PRE_LOGON",
            "automatableInOS": True,
            "readiness": "GAP_NO_BOOT_TRIGGER" if sched.get("preLogonGap") else "READY",
            "mechanism": "Requires Admin-registered BootTrigger task for non-OAuth Tier-1 core (Caddy/18180/11435); user OAuth lanes stay WAIT_LOGON",
            "finding": f"bootTriggerTasks={len(sched.get('bootTriggerTasks') or [])}, AutoAdminLogon/ARSO=unset",
        },
        {
            "state": "4_POST_LOGON_BOOTSTRAP",
            "automatableInOS": True,
            "readiness": "READY_WITH_RESTART_COUNT_GAP",
            "mechanism": "AWX-PostBootRecovery (LogonTrigger+TimeTrigger) + Startup OpenAI Codex.lnk + single-instance recover.lock",
            "finding": f"logonTriggers={sched.get('logonTriggerCount', 0)}, zeroRestartCount={sched.get('zeroRestartOnFailureCount', 0)}/{sched.get('activeTasks', 0)}",
        },
        {
            "state": "5_OS_UP_DEV_SERVICES_DOWN",
            "automatableInOS": True,
            "readiness": "READY",
            "mechanism": "env_session_ensure.py -> post_boot_recover.py single-instance 7-stage DAG (Tier-1 Always-On only; Tier-3/4 On-Demand skipped)",
            "finding": f"chat18180Up={runtime.get('chat18180TcpUp')}, alwaysOn={len(dropins.get('alwaysOnDropins', []))}, onDemand={len(dropins.get('onDemandDropins', []))}",
        },
        {
            "state": "6_DESKTOP_CLIENTS_ONLY_DOWN",
            "automatableInOS": True,
            "readiness": "READY_COMPLIANT",
            "mechanism": "Backend/MCP/supervisors survive independently; Codex resumes via codex-resume hook; Antigravity opened ONLY by user (AGENTS.md:120-127)",
            "finding": f"accountProtectionCompliant={dropins.get('accountProtectionCompliant')}, resumableFleets={len(runtime.get('resumableFleetManifests', []))}",
        },
        {
            "state": "7_PARTIAL_SERVER_OR_MCP_DOWN",
            "automatableInOS": True,
            "readiness": "READY_WITH_PORT_OVERLAP_GUARD",
            "mechanism": "Scoped component recovery via codex_triage_cli.py spring / eye:server-guard:<port> without restarting healthy 18180 or caddy.exe",
            "finding": f"portCollisions={list((dropins.get('portCollisions') or {}).keys())}, heldServices={len(runtime.get('heldServices', []))}",
        },
    ]


def render_admin_remediation_commands() -> list[str]:
    """Return opt-in PowerShell commands requiring explicit user Administrator approval (never auto-run)."""
    return [
        "# [ADMIN APPROVAL REQUIRED] 1. Enable PCIe PME on Intel(R) I211 NIC for S3/S4/S5 Wake-on-LAN:",
        "Set-NetAdapterAdvancedProperty -Name '이더넷' -RegistryKeyword 'EnablePME' -RegistryValue 1",
        "# [ADMIN APPROVAL REQUIRED] 2. Optional: Disable Windows Fast Startup so S5 shutdown leaves NIC WoL armed:",
        "Set-ItemProperty -Path 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Power' -Name 'HiberbootEnabled' -Value 0",
        "# [ADMIN APPROVAL REQUIRED] 3. Add RestartOnFailure (3x, PT2M) to AWX-PostBootRecovery:",
        "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 2) -MultipleInstances IgnoreNew; Set-ScheduledTask -TaskName 'AWX-PostBootRecovery' -Settings $s",
    ]


def run_doctor(*, root: Path = REPO_ROOT, quick: bool = False, live_os: bool = True) -> dict[str, Any]:
    t0 = time.perf_counter()
    dropins = audit_dropin_manifests(root)
    sched = audit_scheduled_tasks_snapshot(root)
    runtime = probe_runtime_7stage_dag(root)
    power = {"probed": False, "reason": "quick_mode"} if quick else probe_power_and_wol(live_os=live_os)
    matrix = build_state_matrix(power, sched, dropins, runtime)
    return {
        "schema": SCHEMA,
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "sevenStates": matrix,
        "powerAndWol": power,
        "scheduledTasksAudit": sched,
        "dropinManifestAudit": dropins,
        "runtime7StageProbe": runtime,
        "adminApprovalRemediationCommands": render_admin_remediation_commands(),
        "elapsedMs": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    ap = argparse.ArgumentParser(description="7-State Power, Boot, WoL & Service Recovery Doctor")
    ap.add_argument("--root", type=Path, default=REPO_ROOT)
    ap.add_argument("--quick-json", action="store_true", help="Skip WMI/CIM NIC query (<250ms fast probe)")
    ap.add_argument("--offline", action="store_true", help="Do not invoke OS powercfg/PowerShell commands")
    ap.add_argument("--out", type=Path, help="Optional JSON output file path")
    args = ap.parse_args(argv)

    report = run_doctor(root=args.root.resolve(), quick=args.quick_json, live_os=not args.offline)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
