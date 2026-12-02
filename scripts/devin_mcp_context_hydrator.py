#!/usr/bin/env python3
"""devin_mcp_context_hydrator.py — High Agent & Codex MCP Memory Reload & Hydration Tool.

데빈(SWE-2)이 세션 진행 중 기억 누락이나 컨텍스트 소실이 발생했을 때,
하이 에이전트의 공유 메모리(DOT_MEMORY_PACK.md, MEMORY_FOR_DOT.md, L0~L5 위계)를
동적으로 리로드(Reload)하고 필수 작업 맥락을 즉시 재장착(Hydrate)하는 도구입니다.

CLI 직호출 및 MCP-compatible JSON-RPC 인터페이스를 지원합니다.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
HANDOFF_DIR = REPO_ROOT / "data" / "agent-handoff"
MEMORY_PACK_PATH = HANDOFF_DIR / "DOT_MEMORY_PACK.md"
MEMORY_FOR_DOT_PATH = HANDOFF_DIR / "MEMORY_FOR_DOT.md"
DYNAMIC_MEMORY_RULE = REPO_ROOT / "docs" / "agents-rules" / "DEMO1-DYNAMIC-MEMORY-SWITCHING.md"

# --- Dynamic phase-aware tool hydration -------------------------------------
# Prompt budget: stay safely within the 40k-token context cap. The estimator is
# deliberately conservative (3 chars/token) and the effective budget keeps a
# 10% safety margin below the caller-supplied cap.
DEFAULT_TOKEN_CAP = 40000
TOKEN_SAFETY_FACTOR = 0.9
CHARS_PER_TOKEN = 3.0

# Aliases normalize caller-supplied phase names to the canonical phases.
PHASE_ALIASES = {
    "plan": "plan", "design": "plan", "brief": "plan",
    "implement": "implement", "edit": "implement", "build": "implement", "fix": "implement",
    "verify": "verify", "test": "verify", "smoke": "verify", "validate": "verify",
    "report": "report", "handoff": "report", "close": "report",
    "recover": "recover", "reload": "recover",
    "all": "all",
}

# Registry of MCP tool schemas the hydrator may inject, in priority order.
# "phases" lists the canonical phases where the schema earns prompt space.
TOOL_SCHEMA_CATALOG: List[Dict[str, Any]] = [
    {
        "name": "high_agent_memory_reload",
        "phases": {"plan", "recover", "all"},
        "schema": {
            "name": "high_agent_memory_reload",
            "description": "Reloads authoritative memory and rules from High Agent (Codex/Dot)",
            "inputSchema": {"type": "object", "properties": {"max_lines": {"type": "integer"}}},
        },
    },
    {
        "name": "high_agent_context_hydrate",
        "phases": {"plan", "implement", "all"},
        "schema": {
            "name": "high_agent_context_hydrate",
            "description": "Hydrates anti-drift context packet for a Devin task",
            "inputSchema": {
                "type": "object",
                "required": ["topic", "targets", "goal"],
                "properties": {
                    "topic": {"type": "string"},
                    "targets": {"type": "array", "items": {"type": "string"}},
                    "goal": {"type": "string"},
                    "phase": {"type": "string"},
                    "token_cap": {"type": "integer"},
                },
            },
        },
    },
    {
        "name": "devin_file_lease_claim",
        "phases": {"plan", "implement"},
        "schema": {
            "name": "devin_file_lease_claim",
            "description": "Claims a file/target lease before editing in a shared tree",
            "inputSchema": {
                "type": "object",
                "required": ["targets"],
                "properties": {"targets": {"type": "array", "items": {"type": "string"}}},
            },
        },
    },
    {
        "name": "devin_focused_test_run",
        "phases": {"verify"},
        "schema": {
            "name": "devin_focused_test_run",
            "description": "Runs only the scoped tests named by the brief (no blanket :test)",
            "inputSchema": {
                "type": "object",
                "required": ["command"],
                "properties": {"command": {"type": "string"}},
            },
        },
    },
    {
        "name": "devin_live_smoke_check",
        "phases": {"verify"},
        "schema": {
            "name": "devin_live_smoke_check",
            "description": "Hits the live verification surface (18180/chat) for proof",
            "inputSchema": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
            },
        },
    },
    {
        "name": "devin_work_journal_close",
        "phases": {"report"},
        "schema": {
            "name": "devin_work_journal_close",
            "description": "Closes the work-journal entry for the dispatched task (--no-status-doc)",
            "inputSchema": {
                "type": "object",
                "required": ["task"],
                "properties": {"task": {"type": "string"}, "verdict": {"type": "string"}},
            },
        },
    },
    {
        "name": "devin_channel_post",
        "phases": {"report"},
        "schema": {
            "name": "devin_channel_post",
            "description": "Appends the single completion line to GROK_DOT_CHANNEL.md",
            "inputSchema": {
                "type": "object",
                "required": ["line"],
                "properties": {"line": {"type": "string"}},
            },
        },
    },
]


def estimate_tokens(text: str) -> int:
    """Conservative ~3 chars/token estimate; never returns negative."""
    if not text:
        return 0
    return int(len(text) / CHARS_PER_TOKEN) + 1


def normalize_phase(phase: Optional[str]) -> str:
    """Maps a caller phase to a canonical phase; unknown -> 'all' (safe superset)."""
    if not phase:
        return "all"
    return PHASE_ALIASES.get(str(phase).strip().lower(), "all")


def select_phase_tools(
    phase: Optional[str],
    token_cap: int = DEFAULT_TOKEN_CAP,
    catalog: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Selects only phase-relevant MCP tool schemas that fit the token budget.

    Schemas are tried in catalog (priority) order; each is serialized and its
    token cost estimated. Anything that would push the running total past the
    effective budget (cap * TOKEN_SAFETY_FACTOR) is dropped with a reason.
    """
    canonical = normalize_phase(phase)
    effective_cap = int(token_cap * TOKEN_SAFETY_FACTOR)
    entries = TOOL_SCHEMA_CATALOG if catalog is None else catalog

    selected: List[Dict[str, Any]] = []
    dropped: List[Dict[str, Any]] = []
    used = 0
    for entry in entries:
        if canonical != "all" and canonical not in entry.get("phases", set()) and "all" not in entry.get("phases", set()):
            dropped.append({"name": entry["name"], "reason": f"not relevant to phase '{canonical}'"})
            continue
        schema_text = json.dumps(entry["schema"], ensure_ascii=False)
        cost = estimate_tokens(schema_text)
        if used + cost > effective_cap:
            dropped.append({"name": entry["name"], "reason": "over token budget"})
            continue
        used += cost
        selected.append(entry["schema"])

    return {
        "phase_requested": phase,
        "phase": canonical,
        "token_cap": token_cap,
        "effective_cap": effective_cap,
        "estimated_tokens": used,
        "tools": selected,
        "dropped": dropped,
    }


def get_high_agent_memory(max_lines: int = 50) -> Dict[str, Any]:
    """Retrieves authoritative memory packet from the High Agent."""
    memory_data: Dict[str, Any] = {
        "status": "ready",
        "timestamp": datetime.now().isoformat(),
        "tier1_core": [],
        "l0_l5_rules": "L0(User+Anchor) > L1(Rules/SSOT) > L2(Vendor/Web) > L3(Live Verified) > L4(Agent Claims) > L5(Old Snapshots)",
        "forbidden_rules": [
            "No git push/pull/merge/rebase/reset/clean/history rewrite",
            "No git add -A / add . / commit -a (agent_git_vibe_commit.py only)",
            "No secrets/keys/passwords reading or logging (env names only)",
            "No paid API external real calls without explicit quota",
            "Never weaken assertions or skip tests to fake PASS",
            "Fixes count only when verified on live 18180 (source=build=server=HTTP)",
        ],
        "sources": [],
    }

    if MEMORY_PACK_PATH.is_file():
        text = MEMORY_PACK_PATH.read_text(encoding="utf-8", errors="replace")
        lines = [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]
        memory_data["tier1_core"] = lines[:max_lines]
        memory_data["sources"].append(str(MEMORY_PACK_PATH))

    if DYNAMIC_MEMORY_RULE.is_file():
        memory_data["sources"].append(str(DYNAMIC_MEMORY_RULE))

    return memory_data


def hydrate_context_packet(
    topic: str,
    targets: List[str],
    goal: str,
    phase: Optional[str] = None,
    token_cap: int = DEFAULT_TOKEN_CAP,
) -> Dict[str, Any]:
    """Generates an anti-drift, high-density context hydration packet for Devin.

    When ``phase`` is given, only phase-relevant MCP tool schemas are hydrated
    into the packet (see ``select_phase_tools``) and the serialized packet is
    trimmed to stay under the token budget.
    """
    memory = get_high_agent_memory(max_lines=25)

    packet = {
        "schema": "high-agent-mcp-context-hydration.v1",
        "topic": topic,
        "goal": goal,
        "targets": targets,
        "anchors": {
            "project_root": "C:\\AbandonWare\\demo-1\\demo-1\\src",
            "truth_hierarchy": memory["l0_l5_rules"],
            "verification_surface": "http://127.0.0.1:18180/chat",
            "forbidden": memory["forbidden_rules"],
            "high_agent_memory_summary": memory["tier1_core"][:10],
        },
        "hydration_prompt": (
            f"[HIGH-AGENT-CONTEXT-HYDRATION]\n"
            f"Topic: {topic}\n"
            f"Goal: {goal}\n"
            f"Allowed Targets: {', '.join(targets)}\n"
            f"Truth Hierarchy: {memory['l0_l5_rules']}\n"
            f"Verification: Live proof on 18180 required. No fake passes. Zero secrets.\n"
            f"[ANTI-DRIFT] Do not modify files outside targets. Do not stop until verified."
        ),
    }

    if phase is not None:
        selection = select_phase_tools(phase=phase, token_cap=token_cap)
        tool_names = [s["name"] for s in selection["tools"]]
        packet["phase"] = selection["phase"]
        packet["mcp_tools"] = selection["tools"]
        packet["token_budget"] = {
            "cap": token_cap,
            "effective_cap": selection["effective_cap"],
            "tool_schema_tokens": selection["estimated_tokens"],
            "dropped": selection["dropped"],
        }
        packet["hydration_prompt"] += (
            f"\nPhase: {selection['phase']}\n"
            f"MCP tools for this phase: {', '.join(tool_names) if tool_names else 'none'}"
        )
        _trim_packet_to_budget(packet, selection["effective_cap"])

    return packet


def _trim_packet_to_budget(packet: Dict[str, Any], effective_cap: int) -> None:
    """Shrinks a hydrated packet in place until it fits the effective cap.

    Trims the memory summary first (least critical), then drops trailing tool
    schemas. Records the final estimate under token_budget.packet_tokens.
    """
    def packet_tokens() -> int:
        return estimate_tokens(json.dumps(packet, ensure_ascii=False))

    summary = packet["anchors"]["high_agent_memory_summary"]
    while summary and packet_tokens() > effective_cap:
        summary.pop()
    while packet.get("mcp_tools") and packet_tokens() > effective_cap:
        dropped_schema = packet["mcp_tools"].pop()
        packet["token_budget"]["dropped"].append(
            {"name": dropped_schema.get("name", "?"), "reason": "packet over token budget"}
        )
    packet["token_budget"]["packet_tokens"] = packet_tokens()
    packet["token_budget"]["fits"] = packet_tokens() <= effective_cap


def audit_session_omissions(report_path: Path, expected_targets: List[str]) -> Dict[str, Any]:
    """Audits if a Devin session report missed critical requirements."""
    if not report_path.is_file():
        return {
            "status": "missing_report",
            "omissions": ["Report file does not exist"],
            "passed": False,
        }

    content = report_path.read_text(encoding="utf-8", errors="replace")
    omissions = []

    # Check live verification
    if "18180" not in content and "exit=0" not in content and "PASS" not in content:
        omissions.append("Missing live verification or test pass evidence")

    # Check targets covered
    for target in expected_targets:
        target_name = Path(target).name
        if target_name not in content:
            omissions.append(f"Expected target '{target_name}' not mentioned in report")

    # Check secrets leak or suspicious markers
    if "api_key" in content.lower() or "secret_key" in content.lower():
        omissions.append("Suspicious raw secret references found in report")

    return {
        "status": "audited",
        "passed": len(omissions) == 0,
        "omissions": omissions,
        "audit_timestamp": datetime.now().isoformat(),
    }


def handle_mcp_request(request: Dict[str, Any]) -> Dict[str, Any]:
    """Handles an MCP-style tool call request."""
    method = request.get("method")
    params = request.get("params", {})

    if method == "tools/list":
        return {
            "tools": [
                {
                    "name": "high_agent_memory_reload",
                    "description": "Reloads authoritative memory and rules from High Agent (Codex/Dot)",
                    "inputSchema": {"type": "object", "properties": {"max_lines": {"type": "integer"}}},
                },
                {
                    "name": "high_agent_context_hydrate",
                    "description": "Hydrates anti-drift context packet for a Devin task; optional 'phase' hydrates only phase-relevant MCP tool schemas under 'token_cap'",
                    "inputSchema": {
                        "type": "object",
                        "required": ["topic", "targets", "goal"],
                        "properties": {
                            "topic": {"type": "string"},
                            "targets": {"type": "array", "items": {"type": "string"}},
                            "goal": {"type": "string"},
                            "phase": {"type": "string"},
                            "token_cap": {"type": "integer"},
                        },
                    },
                },
            ]
        }
    elif method == "tools/call":
        tool_name = params.get("name")
        arguments = params.get("arguments", {})
        if tool_name == "high_agent_memory_reload":
            max_lines = arguments.get("max_lines", 30)
            mem = get_high_agent_memory(max_lines=max_lines)
            return {"content": [{"type": "text", "text": json.dumps(mem, ensure_ascii=False, indent=2)}]}
        elif tool_name == "high_agent_context_hydrate":
            pkt = hydrate_context_packet(
                topic=arguments.get("topic", "unnamed"),
                targets=arguments.get("targets", []),
                goal=arguments.get("goal", ""),
                phase=arguments.get("phase"),
                token_cap=arguments.get("token_cap", DEFAULT_TOKEN_CAP),
            )
            return {"content": [{"type": "text", "text": json.dumps(pkt, ensure_ascii=False, indent=2)}]}

    return {"error": {"code": -32601, "message": f"Method {method} not found"}}


def main() -> int:
    parser = argparse.ArgumentParser(description="High Agent & Codex MCP Memory Reload & Hydration Tool")
    subparsers = parser.add_subparsers(dest="command")

    # reload
    reload_p = subparsers.add_parser("reload", help="Reload High Agent memory")
    reload_p.add_argument("--lines", type=int, default=30, help="Max lines")
    reload_p.add_argument("--json", action="store_true", help="Output JSON")

    # hydrate
    hydrate_p = subparsers.add_parser("hydrate", help="Generate hydrated context packet")
    hydrate_p.add_argument("--topic", required=True, help="Task topic")
    hydrate_p.add_argument("--goal", required=True, help="Task goal")
    hydrate_p.add_argument("--targets", nargs="+", required=True, help="Allowed file targets")
    hydrate_p.add_argument("--phase", help="Task phase (plan|implement|verify|report|recover); hydrates only phase-relevant MCP tool schemas")
    hydrate_p.add_argument("--token-cap", type=int, default=DEFAULT_TOKEN_CAP, help="Prompt token cap (default 40000)")
    hydrate_p.add_argument("--json", action="store_true", help="Output JSON")

    # phase-tools
    phase_p = subparsers.add_parser("phase-tools", help="List MCP tool schemas selected for a phase")
    phase_p.add_argument("--phase", required=True, help="Task phase")
    phase_p.add_argument("--token-cap", type=int, default=DEFAULT_TOKEN_CAP, help="Prompt token cap (default 40000)")
    phase_p.add_argument("--json", action="store_true", help="Output JSON")

    # audit
    audit_p = subparsers.add_parser("audit", help="Audit report for omissions")
    audit_p.add_argument("--report", required=True, help="Report path")
    audit_p.add_argument("--targets", nargs="+", required=True, help="Expected targets")
    audit_p.add_argument("--json", action="store_true", help="Output JSON")

    # mcp
    mcp_p = subparsers.add_parser("mcp", help="Run MCP JSON-RPC call from stdin/arg")
    mcp_p.add_argument("--request", help="JSON-RPC request string")

    args = parser.parse_args()

    if args.command == "reload":
        mem = get_high_agent_memory(max_lines=args.lines)
        if args.json:
            print(json.dumps(mem, indent=2, ensure_ascii=False))
        else:
            print(f"=== High Agent Memory Reload ({mem['timestamp']}) ===")
            print(f"Truth Hierarchy: {mem['l0_l5_rules']}")
            print(f"Core Principles ({len(mem['tier1_core'])} items):")
            for line in mem["tier1_core"][:10]:
                print(f" - {line[:80]}...")
    elif args.command == "hydrate":
        pkt = hydrate_context_packet(
            topic=args.topic,
            targets=args.targets,
            goal=args.goal,
            phase=args.phase,
            token_cap=args.token_cap,
        )
        if args.json:
            print(json.dumps(pkt, indent=2, ensure_ascii=False))
        else:
            print(pkt["hydration_prompt"])
            if "token_budget" in pkt:
                tb = pkt["token_budget"]
                print(f"\n[token budget] packet~{tb['packet_tokens']}/{tb['effective_cap']} tokens; dropped {len(tb['dropped'])} schema(s)")
    elif args.command == "phase-tools":
        sel = select_phase_tools(phase=args.phase, token_cap=args.token_cap)
        if args.json:
            print(json.dumps(sel, indent=2, ensure_ascii=False))
        else:
            print(f"Phase: {sel['phase']} | budget {sel['estimated_tokens']}/{sel['effective_cap']} tokens")
            for schema in sel["tools"]:
                print(f" + {schema['name']}")
            for drop in sel["dropped"]:
                print(f" - {drop['name']} ({drop['reason']})")
    elif args.command == "audit":
        aud = audit_session_omissions(report_path=Path(args.report), expected_targets=args.targets)
        if args.json:
            print(json.dumps(aud, indent=2, ensure_ascii=False))
        else:
            print(f"Audit Status: {aud['status']} | Passed: {aud['passed']}")
            if aud["omissions"]:
                print("Omissions detected:")
                for om in aud["omissions"]:
                    print(f"  * {om}")
            else:
                print("No memory omissions detected.")
    elif args.command == "mcp":
        if args.request:
            req = json.loads(args.request)
        else:
            req = json.load(sys.stdin)
        res = handle_mcp_request(req)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        parser.print_help()
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
