#!/usr/bin/env python3
"""Verify that manual agent-free demo-1 dev/ops tools exist and remain standalone."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

REPO_ROOT = Path(__file__).resolve().parents[1]

MANUAL_TOOLS: tuple[dict[str, str], ...] = (
    {"name": "Start-RAG.bat", "role": "server_start", "desc": "Start demo-1 RAG/18180 server stack"},
    {"name": "Close-RAG.bat", "role": "server_stop", "desc": "Stop demo-1 RAG/18180 server stack"},
    {"name": "ForceRestart-RAG.bat", "role": "server_restart", "desc": "Force restart demo-1 RAG stack"},
    {"name": "Status-RAG.bat", "role": "server_status", "desc": "Inspect server health and port status"},
    {"name": "Verify-RAG.bat", "role": "build_verify", "desc": "Verify RAG build and smoke checks"},
    {"name": "Verify-Chat-Fast.bat", "role": "chat_verify", "desc": "Fast /chat verification"},
    {"name": "Debug-RAG.bat", "role": "debug_server", "desc": "Launch RAG debug mode"},
    {"name": "Read-RAG-Debug.bat", "role": "log_analysis", "desc": "Read RAG debug logs"},
    {"name": "Git-Guard-Fast.bat", "role": "git_secret_guard", "desc": "Read-only Git secret scan"},
    {"name": "Git-Ship.bat", "role": "git_ship", "desc": "Manual Git ship engine"},
    {"name": "Git-Ship-Easy.bat", "role": "git_ship_menu", "desc": "Interactive manual Git ship menu"},
    {"name": "gradlew.bat", "role": "gradle_build_test", "desc": "Gradle build and focused JUnit runner"},
    {"name": "Safe-Cleanup.bat", "role": "cleanup_recovery", "desc": "Safe workspace/build residue cleanup"},
)

# Invoking an AI agent CLI is forbidden as a hard dependency inside manual dev/ops BATs.
REQUIRED_AGENT_CALL_RE = re.compile(
    r"(?im)^[ \t]*(?:call[ \t]+)?(?:devin(?:\.exe)?|codex(?:\.exe)?|junie(?:\.exe|\.bat)?)\b"
)


def verify_manual_ops(root: Path = REPO_ROOT) -> dict[str, object]:
    root = root.resolve()
    items: list[dict[str, object]] = []
    missing: list[str] = []
    empty: list[str] = []
    agent_coupled: list[str] = []

    for spec in MANUAL_TOOLS:
        name = spec["name"]
        path = root / name
        exists = path.is_file()
        size = path.stat().st_size if exists else 0
        coupled = False
        if not exists:
            missing.append(name)
        elif size == 0:
            empty.append(name)
        else:
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
                if name != "Doctor-Agents.bat":
                    for line in text.splitlines():
                        stripped = line.strip()
                        if not stripped or stripped.lower().startswith(("rem ", "::", "@rem ")):
                            continue
                        if REQUIRED_AGENT_CALL_RE.search(stripped):
                            coupled = True
                            agent_coupled.append(name)
                            break
            except OSError:
                missing.append(name)
        items.append({
            "name": name,
            "role": spec["role"],
            "exists": exists,
            "sizeBytes": size,
            "agentIndependent": not coupled,
            "ok": exists and size > 0 and not coupled,
        })

    ok = not missing and not empty and not agent_coupled
    return {
        "schema": "awx.manual-ops-verify.v1",
        "ok": ok,
        "root": str(root),
        "checkedCount": len(items),
        "passedCount": sum(1 for it in items if it["ok"]),
        "missing": missing,
        "empty": empty,
        "agentCoupled": agent_coupled,
        "tools": items,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify standalone manual agent-free operations tools")
    ap.add_argument("--root", default=str(REPO_ROOT))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    res = verify_manual_ops(Path(args.root))
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"manual_ops_verify ok={res['ok']} passed={res['passedCount']}/{res['checkedCount']}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
