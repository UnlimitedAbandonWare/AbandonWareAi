#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""omni_agent_failover_mesh.py — Omni-Agent Mutual Resilience & Failover Mesh.

Provides an automated mutual-fallback, resilience, and complementary execution bridge
across:
  1. Codex CLI (SOL 6.1 / codex exec)
  2. Codex Desktop (auto_route supervisor)
  3. GrokBot (Desktop / memsync peer)
  4. Grok CLI (grok-controller / lightweight tasks)
  5. Devin (SWE-2 Max Agency runner)
  6. Antigravity (AGY: Deep Web Grounding & Multi-Perspective Reasoning Sentinel)

When any agent collapses, encounters rate-limits, gets trapped in repetitive diff loops,
or lacks environment/system agency, the Mesh automatically captures the state,
constructs a zero-loss handoff packet, and routes the work to the complementary agent.

Usage:
  python -B scripts/omni_agent_failover_mesh.py status
  python -B scripts/omni_agent_failover_mesh.py detect
  python -B scripts/omni_agent_failover_mesh.py failover --from-agent codex --to-agent devin --topic "test-fix" --goal "..."
  python -B scripts/omni_agent_failover_mesh.py synthesize-agy --task "task-id" --error "AssertionError in FooTest"
  python -B scripts/omni_agent_failover_mesh.py dispatch-failover --from-agent codex --goal "..." --files "..."
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

# Ensure standard UTF-8 stream
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "data" / "agent-handoff"
FAILOVER_DIR = DATA_DIR / "failover-mesh"
FAILOVER_DIR.mkdir(parents=True, exist_ok=True)
DOSSIER_DIR = FAILOVER_DIR / "dossiers"
DOSSIER_DIR.mkdir(parents=True, exist_ok=True)
LEDGER_FILE = FAILOVER_DIR / "failover_ledger.json"

DOWNLOADS_DIR = Path(r"C:\Users\nninn\Downloads")
GROK_TOOLS_DIR = Path(r"C:\Users\nninn\grokbot-tools")
AUTO_ROUTE_CMD = GROK_TOOLS_DIR / "auto-route" / "auto_route.cmd"
DEVIN_DISPATCH_PS1 = GROK_TOOLS_DIR / "devin-dispatch" / "devin_dispatch.ps1"
CODEX_DISPATCH_PS1 = GROK_TOOLS_DIR / "codex-dispatch" / "codex_dispatch.ps1"

MEMSYNC_PY = REPO_ROOT / "scripts" / "memsync.py"
AGY_DEVIN_PY = REPO_ROOT / "scripts" / "agy_devin.py"
DEVIN_RUNNER_PY = REPO_ROOT / "scripts" / "devin_runner.py"

# Supported Agents
AGENTS = ["codex", "codex-desktop", "grokbot", "grok-cli", "devin", "antigravity"]

# Failure Signatures
FAIL_SIGNATURES = {
    "TIMEOUT": "Execution exceeded timebox (>1500s codex / >120s devin idle)",
    "RATE_LIMIT": "HTTP 429 provider rate limit; wait for the provider time, do not replay",
    "AUTH": "HTTP 401/403; do not retry that provider",
    "DIFF_LOOP": "Repetitive edit loop on same files without test progression",
    "NEEDS_SHELL": "Subsystem requires native shell, service restart, or admin powershell",
    "PROMPT_STALL": "Waiting for interactive terminal or user confirmation prompt",
    "SEMANTIC_DEADLOCK": "Agent reports complete or gives up, but verification/smoke test fails",
    "SESSION_DISCONNECTED": "Peer agent session PID vanished or terminated unexpectedly",
}

# Failover Routing Matrix (Primary Source -> Optimal Complementary Target)
FAILOVER_MATRIX = {
    "codex": {
        "NEEDS_SHELL": "devin",
        "TIMEOUT": "devin",
        "DIFF_LOOP": "antigravity",
        "SEMANTIC_DEADLOCK": "antigravity",
        "RATE_LIMIT": "grokbot",
    },
    "codex-desktop": {
        "SEMANTIC_DEADLOCK": "antigravity",
        "NEEDS_SHELL": "devin",
        "TIMEOUT": "codex",
    },
    "devin": {
        "PROMPT_STALL": "antigravity",
        "DIFF_LOOP": "codex",
        "SEMANTIC_DEADLOCK": "antigravity",
        "RATE_LIMIT": "codex",
    },
    "grokbot": {
        "NEEDS_SHELL": "devin",
        "DIFF_LOOP": "codex",
        "SEMANTIC_DEADLOCK": "antigravity",
    },
    "grok-cli": {
        "NEEDS_SHELL": "devin",
        "DIFF_LOOP": "codex",
        "TIMEOUT": "devin",
    },
}


def now_kst_str() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S KST")


def read_json_safe(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
    except Exception:
        return default


def write_json_safe(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".tmp_{os.getpid()}")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


class OmniAgentMesh:
    """Core controller for multi-agent health tracking and mutual failover."""

    def __init__(self, ledger_path: Optional[Path] = None):
        self.ledger_path = ledger_path or LEDGER_FILE
        self._ensure_ledger()

    def _ensure_ledger(self) -> None:
        if not self.ledger_path.exists():
            initial_data = {
                "version": "1.0.0",
                "createdAt": now_kst_str(),
                "activeFailovers": [],
                "completedFailovers": [],
                "agentHealth": {a: {"status": "HEALTHY", "lastSeen": now_kst_str(), "incidents": 0} for a in AGENTS},
            }
            write_json_safe(self.ledger_path, initial_data)

    def load_ledger(self) -> Dict[str, Any]:
        return read_json_safe(self.ledger_path, default={})

    def save_ledger(self, data: Dict[str, Any]) -> None:
        write_json_safe(self.ledger_path, data)

    def get_status(self) -> Dict[str, Any]:
        ledger = self.load_ledger()
        health = ledger.get("agentHealth", {})
        active = ledger.get("activeFailovers", [])
        return {
            "timestamp": now_kst_str(),
            "agents": health,
            "activeCount": len(active),
            "completedCount": len(ledger.get("completedFailovers", [])),
            "activeFailovers": active,
        }

    def record_incident(self, agent: str, signature: str, details: str) -> None:
        ledger = self.load_ledger()
        if "agentHealth" not in ledger:
            ledger["agentHealth"] = {}
        if agent not in ledger["agentHealth"]:
            ledger["agentHealth"][agent] = {"status": "HEALTHY", "incidents": 0}

        entry = ledger["agentHealth"][agent]
        entry["status"] = "DEGRADED" if entry.get("status") == "HEALTHY" else "STALLED"
        entry["lastIncident"] = {
            "signature": signature,
            "details": details,
            "timestamp": now_kst_str(),
        }
        entry["incidents"] = entry.get("incidents", 0) + 1
        entry["lastSeen"] = now_kst_str()
        self.save_ledger(ledger)

    def resolve_target_agent(self, from_agent: str, signature: str) -> str:
        """Determines best complementary agent using the Failover Matrix."""
        matrix = FAILOVER_MATRIX.get(from_agent, {})
        target = matrix.get(signature)
        if not target:
            # Fallback default: if Codex fails -> Devin; if Devin fails -> Antigravity/Codex
            if from_agent in ("codex", "codex-desktop"):
                target = "devin"
            elif from_agent == "devin":
                target = "antigravity"
            elif from_agent in ("grokbot", "grok-cli"):
                target = "devin"
            else:
                target = "antigravity"
        return target

    def create_failover_packet(
        self,
        from_agent: str,
        to_agent: str,
        topic: str,
        goal: str,
        signature: str,
        files: Optional[List[str]] = None,
        error_snippet: str = "",
        context_notes: str = "",
    ) -> Dict[str, Any]:
        """Creates a zero-loss failover packet persisted to disk."""
        task_id = f"failover_{from_agent}_to_{to_agent}_{int(time.time())}"
        packet = {
            "taskId": task_id,
            "createdAt": now_kst_str(),
            "fromAgent": from_agent,
            "toAgent": to_agent,
            "signature": signature,
            "signatureDesc": FAIL_SIGNATURES.get(signature, "Custom Incident"),
            "topic": topic,
            "goal": goal,
            "files": files or [],
            "errorSnippet": error_snippet,
            "contextNotes": context_notes,
            "status": "QUEUED",
            "dispatchResult": None,
        }

        # Save packet to dossier
        packet_path = DOSSIER_DIR / f"{task_id}.json"
        write_json_safe(packet_path, packet)

        # Update ledger
        ledger = self.load_ledger()
        ledger.setdefault("activeFailovers", []).append(packet)
        self.save_ledger(ledger)

        # Sync to memsync if available
        self._notify_memsync(from_agent, to_agent, signature, goal)

        return packet

    def _notify_memsync(self, from_agent: str, to_agent: str, signature: str, goal: str) -> None:
        """Records failover handover into shared memsync stream."""
        if not MEMSYNC_PY.is_file():
            return
        cmd = [
            sys.executable,
            "-B",
            str(MEMSYNC_PY),
            "note",
            "--agent",
            "dot",
            "--kind",
            "HANDOFF",
            "--text",
            f"Failover trigger: {from_agent} collapsed ({signature}) -> Complementary handoff to {to_agent}: {goal[:120]}",
        ]
        try:
            subprocess.run(cmd, capture_output=True, timeout=10, check=False)
        except Exception:
            pass

    def synthesize_antigravity_dossier(
        self,
        task_id: str,
        goal: str,
        error_text: str,
        files: Optional[List[str]] = None,
        hypothesis: str = "",
    ) -> Path:
        """Generates an Antigravity Deep Recovery Dossier.
        
        This bridges the exact gap where Codex/Devin got stuck, providing deep
        architectural grounding, root cause analysis, and a structured fix recipe.
        """
        dossier_path = DOSSIER_DIR / f"AGY_RECOVERY_DOSSIER_{task_id}.md"
        clean_files = ", ".join(files) if files else "N/A"
        
        content = f"""# 🛡️ Antigravity Deep Recovery Dossier — {task_id}
> **Generated At**: {now_kst_str()}  
> **Source Target**: Autonomous Agent Failover Mesh  
> **Objective**: {goal}

---

## 1. 🛑 Failure Analysis & Symptom
- **Target Files**: `{clean_files}`
- **Captured Error / Blocker**:
```text
{error_text.strip()}
```

## 2. 🔍 Antigravity Grounding Hypothesis
- **Root Cause Vector**: {hypothesis or "Autonomous agent encountered semantic loop or missing contextual grounding."}
- **Why Codex/Devin stalled**: 
  - Codex lacks live web search / live server inspection in restricted sandboxes.
  - Devin may have halted on interactive prompts or requires high-level architectural invariants.
  - Antigravity's high context window & DeepMind reasoning provides zero-loss resolution.

## 3. 🛠️ Prescribed Remediation Recipe
1. **Invariant Enforcement**: Do NOT modify unrelated configuration or package files.
2. **Minimal Surgical Edit**: Focus exclusively on `{clean_files}`.
3. **Verification Harness**: Run focused offline test or smoke test to guarantee RED -> GREEN transition.

## 4. 🚀 Execution Plan
- If dispatching to Devin: Pass this dossier as contextual anchor in SWE-2 brief.
- If handling in Antigravity: Apply surgical diff and verify via local harness.
"""
        dossier_path.write_text(content, encoding="utf-8")
        return dossier_path

    def dispatch_failover_to_devin(
        self,
        topic: str,
        goal: str,
        files: List[str],
        error_context: str = "",
        steps: Optional[List[str]] = None,
        wait: bool = False,
    ) -> Tuple[int, str]:
        """Dispatches an escalated task directly to Devin via agy_devin.py."""
        if not AGY_DEVIN_PY.is_file():
            return 1, "agy_devin.py not found"

        enriched_goal = f"[FAILOVER-COMPLEMENT] {goal}"
        if error_context:
            enriched_goal += f" (Prior Failure Context: {error_context[:200]})"

        cmd = [
            sys.executable,
            "-B",
            str(AGY_DEVIN_PY),
            "launch",
            "--topic",
            topic,
            "--goal",
            enriched_goal,
            "--files",
            ",".join(files),
        ]
        if steps:
            cmd.extend(["--steps", ";".join(steps)])
        if wait:
            cmd.append("--wait")

        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
            output = (res.stdout or "") + (res.stderr or "")
            return res.returncode, output.strip()
        except Exception as e:
            return 1, f"Failed to dispatch to Devin: {e}"

    def scan_for_active_failures(self) -> List[Dict[str, Any]]:
        """Scans system telemetry, locks, and memsync for active agent failures."""
        findings = []

        # 1. Scan memsync recent API_FAIL entries
        memsync_log = REPO_ROOT / "data" / "agent-handoff" / "MEMORY_FOR_DOT.md"
        if memsync_log.is_file():
            try:
                text = memsync_log.read_text(encoding="utf-8", errors="ignore")
                for line in text.splitlines():
                    if "API_FAIL" in line or "rate_limit" in line or "429" in line:
                        findings.append({
                            "source": "memsync",
                            "agent": "codex",
                            "signature": "RATE_LIMIT",
                            "detail": line.strip()[:140],
                        })
            except Exception:
                pass

        # 2. Scan Devin dead locks / stalled runs
        devin_locks_dir = GROK_TOOLS_DIR / "devin-dispatch" / "locks"
        if devin_locks_dir.is_dir():
            now = time.time()
            for lock in devin_locks_dir.glob("*.json"):
                try:
                    mtime = lock.stat().st_mtime
                    if now - mtime > 7200:  # > 2 hours stale
                        findings.append({
                            "source": "devin_locks",
                            "agent": "devin",
                            "signature": "TIMEOUT",
                            "detail": f"Stale lock {lock.name} (elapsed {(now - mtime) / 60:.1f}m)",
                        })
                except Exception:
                    pass

        return findings


def cmd_status(mesh: OmniAgentMesh) -> int:
    status = mesh.get_status()
    print("=" * 65)
    print(f"[MESH] OMNI-AGENT RESILIENCE & FAILOVER MESH ({status['timestamp']})")
    print("=" * 65)
    print(f"Active Failovers:    {status['activeCount']}")
    print(f"Completed Failovers: {status['completedCount']}")
    print("\n--- Agent Health Matrix ---")
    for agent, h in status.get("agents", {}).items():
        st = h.get("status", "UNKNOWN")
        icon = "[OK]  " if st == "HEALTHY" else ("[WARN]" if st == "DEGRADED" else "[STAL]")
        inc = h.get("incidents", 0)
        seen = h.get("lastSeen", "N/A")
        print(f"  {icon} {agent:<15} [{st:<8}] | Incidents: {inc:<2} | Last Seen: {seen}")

    if status.get("activeFailovers"):
        print("\n--- Active Failover Routes ---")
        for f in status["activeFailovers"][:5]:
            print(f"  -> [{f['fromAgent']} -> {f['toAgent']}] {f['taskId']}: {f['goal'][:60]} ({f['signature']})")

    print("=" * 65)
    return 0


def cmd_detect(mesh: OmniAgentMesh) -> int:
    findings = mesh.scan_for_active_failures()
    print(f"[DETECT] Scanned system telemetry: {len(findings)} potential failure signature(s) detected.")
    for f in findings:
        print(f"  [ALERT] [{f['agent'].upper()}] {f['signature']}: {f['detail']}")
    return 0


def _standin_for_devin_limit(args: argparse.Namespace, from_agent: str, sig: str):
    """Rate-limit and auth leave Devin stopped. The complement ledger picks the stand-in."""
    if sig not in ("RATE_LIMIT", "AUTH") or from_agent != "devin":
        return None
    if getattr(args, "dispatch", False):
        print("[HOLD] rate_limit_no_replay")
        return 2
    from agent_complement_admit import DEFAULT_TRACE, TraceStore

    files = [item.strip() for item in (args.files or "").split(",") if item.strip()]
    event = {
        "type": "provider_limit",
        "kind": "auth" if sig == "AUTH" else "rate_limit",
        "runId": "mesh-%s" % args.topic,
        "accountScope": sig == "AUTH",
        "task": {
            "goal": args.goal,
            "files": files,
            "difficulty": "high",
            "progress": args.notes or "",
            "verify": "not_run",
            "open": [args.error or "provider limit"],
            "mcpOk": True,
        },
    }
    decision = TraceStore(DEFAULT_TRACE).update(event)
    if decision.get("action") not in ("handoff", "handoff_no_replay"):
        print("[HOLD] %s" % decision.get("action"))
        return {"hold": decision.get("action")}
    lane = decision.get("lane") or "grok-cli"
    mapped = {"sol": "codex", "mcp": "grok-cli", "grok-cli": "grok-cli"}.get(lane, "grok-cli")
    print("[STAND-IN] %s -> %s (%s)" % (from_agent, mapped, decision.get("action")))
    return mapped


def cmd_failover(mesh: OmniAgentMesh, args: argparse.Namespace) -> int:
    from_agent = args.from_agent.lower()
    sig = args.signature.upper()
    if sig in ("RATE_LIMIT", "AUTH") and (args.to_agent or "").lower() == "devin" and getattr(args, "dispatch", False):
        print("[HOLD] rate_limit_no_replay")
        return 2
    standin = _standin_for_devin_limit(args, from_agent, sig)
    if standin == 2:
        return 2
    if isinstance(standin, dict):
        return 0
    to_agent = standin or (args.to_agent.lower() if args.to_agent else mesh.resolve_target_agent(from_agent, sig))

    raw_files = [f.strip() for f in (args.files or "").split(",") if f.strip()]
    packet = mesh.create_failover_packet(
        from_agent=from_agent,
        to_agent=to_agent,
        topic=args.topic,
        goal=args.goal,
        signature=sig,
        files=raw_files,
        error_snippet=args.error or "",
        context_notes=args.notes or "",
    )

    print(f"[FAILOVER CREATED] Task: {packet['taskId']}")
    print(f"  Route: {from_agent} -> {to_agent} (Signature: {sig})")
    print(f"  Goal: {packet['goal']}")

    # If target is Devin and dispatch requested:
    if to_agent == "devin" and getattr(args, "dispatch", False):
        print("\n[AUTO-DISPATCH] Dispatching immediately to Devin via agy_devin.py...")
        rc, out = mesh.dispatch_failover_to_devin(
            topic=args.topic,
            goal=args.goal,
            files=raw_files,
            error_context=args.error or "",
        )
        print(f"Dispatch result (exit {rc}): {out}")
        packet["dispatchResult"] = {"exit": rc, "output": out}
        mesh.save_ledger(mesh.load_ledger())
        return rc

    return 0


def cmd_synthesize_agy(mesh: OmniAgentMesh, args: argparse.Namespace) -> int:
    dossier_path = mesh.synthesize_antigravity_dossier(
        task_id=args.task,
        goal=args.goal or "Target issue resolution",
        error_text=args.error,
        files=[f.strip() for f in (args.files or "").split(",") if f.strip()],
        hypothesis=args.hypothesis or "",
    )
    print(f"[ANTIGRAVITY DOSSIER CREATED] {dossier_path}")
    print("Dossier contains architectural root-cause grounding and minimal surgical fix recipe.")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Omni-Agent Mutual Resilience & Failover Mesh")
    subparsers = parser.add_subparsers(dest="action", required=True)

    # status
    subparsers.add_parser("status", help="Show health status of all agents and active failovers")

    # detect
    subparsers.add_parser("detect", help="Scan for active agent stalls, rate-limits, and deadlocks")

    # failover
    p_fail = subparsers.add_parser("failover", help="Initiate mutual failover handover")
    p_fail.add_argument("--from-agent", required=True, choices=AGENTS, help="Origin agent that stalled/failed")
    p_fail.add_argument("--to-agent", choices=AGENTS, help="Target complementary agent (auto-resolved if omitted)")
    p_fail.add_argument("--signature", default="SEMANTIC_DEADLOCK", choices=list(FAIL_SIGNATURES.keys()),
                        help="Failure signature")
    p_fail.add_argument("--topic", default="failover-task", help="Brief topic name")
    p_fail.add_argument("--goal", required=True, help="Task goal description")
    p_fail.add_argument("--files", help="Comma-separated target files")
    p_fail.add_argument("--error", help="Error snippet or failure trace")
    p_fail.add_argument("--notes", help="Context notes from prior agent")
    p_fail.add_argument("--dispatch", action="store_true", help="Instantly auto-dispatch to target agent CLI")

    # synthesize-agy
    p_syn = subparsers.add_parser("synthesize-agy", help="Generate Antigravity Deep Recovery Dossier")
    p_syn.add_argument("--task", required=True, help="Task identifier")
    p_syn.add_argument("--goal", help="Task goal")
    p_syn.add_argument("--error", required=True, help="Captured error text")
    p_syn.add_argument("--files", help="Target files")
    p_syn.add_argument("--hypothesis", help="Hypothesis / Root cause hint")

    args = parser.parse_args(argv)
    mesh = OmniAgentMesh()

    if args.action == "status":
        return cmd_status(mesh)
    elif args.action == "detect":
        return cmd_detect(mesh)
    elif args.action == "failover":
        return cmd_failover(mesh, args)
    elif args.action == "synthesize-agy":
        return cmd_synthesize_agy(mesh, args)

    return 1


if __name__ == "__main__":
    sys.exit(main())
