#!/usr/bin/env python3
"""Unified Jev CLI Toolkit (`scripts/jev_toolkit.py`).

Provides an all-in-one developer and agent CLI for Jev operations on demo-1:
  - status: Check Jev environment, fixtures, boundary compliance, and tool availability.
  - focus: Evaluate immediate task FOCUS vs potential EXPAND gate (jev_focus_tool.py).
  - blend: Softmax & blend ratio probabilistic decision gate (jev_probabilistic_blend.py).
  - guard: Pre-send payload inspection against secrets, PII, ZDR, and forbidden keys.
  - verify-boundary: Check NightmareBreaker & seam boundary isolation (B1~B4).
  - verify-contract: Run factMeta 8-fixture contract verification.

Safe & offline-first: default runs use mock fixtures or deterministic heuristics.
Never prints raw credentials or secret keys.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
FIXTURES_DIR = SCRIPTS_DIR / "fixtures" / "jev"


def _run_subproc(cmd: list[str]) -> tuple[int, str, str]:
    res = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8")
    return res.returncode, res.stdout, res.stderr


def cmd_status(args) -> int:
    cred_env = os.environ.get("AI_GATEWAY_API_KEY")
    has_cred = bool(cred_env and len(cred_env.strip()) > 5)
    
    # Check fixtures
    fact_meta_fix = (FIXTURES_DIR / "jev_fact_meta_fixtures.json").is_file()
    java_req_fix = (FIXTURES_DIR / "java_evaluate_request.json").is_file()
    
    # Check tool availability
    tools = {
        "jev_focus_tool.py": (SCRIPTS_DIR / "jev_focus_tool.py").is_file(),
        "jev_probabilistic_blend.py": (SCRIPTS_DIR / "jev_probabilistic_blend.py").is_file(),
        "jev_payload_guard.py": (SCRIPTS_DIR / "jev_payload_guard.py").is_file(),
        "check_jev_nightmare_boundary.py": (SCRIPTS_DIR / "check_jev_nightmare_boundary.py").is_file(),
        "verify_jev_fact_meta_contract.py": (SCRIPTS_DIR / "verify_jev_fact_meta_contract.py").is_file(),
    }
    
    # Run boundary check
    boundary_code, boundary_out, _ = _run_subproc([sys.executable, "-B", str(SCRIPTS_DIR / "check_jev_nightmare_boundary.py")])
    boundary_pass = (boundary_code == 0 and "RESULT: PASS" in boundary_out)

    data = {
        "status": "healthy" if (all(tools.values()) and boundary_pass and fact_meta_fix and java_req_fix) else "degraded",
        "credentialEnv": {
            "name": "AI_GATEWAY_API_KEY",
            "present": has_cred,
            "masked": (cred_env[:3] + "..." + cred_env[-3:]) if has_cred else "NOT_SET",
        },
        "fixtures": {
            "canonicalDir": str(FIXTURES_DIR.relative_to(ROOT)),
            "factMetaFixtures": fact_meta_fix,
            "javaEvaluateRequest": java_req_fix,
        },
        "boundaryCompliance": {
            "passed": boundary_pass,
            "violations": 0 if boundary_pass else "detected",
        },
        "tools": tools,
    }

    if args.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
    else:
        print("=== Jev Unified Toolkit Status ===")
        print(f"Overall Status: {data['status'].upper()}")
        print(f"Credential: AI_GATEWAY_API_KEY = {'CONFIGURED (' + data['credentialEnv']['masked'] + ')' if has_cred else 'UNCONFIGURED (offline/mock mode active)'}")
        print(f"Fixtures: factMeta={fact_meta_fix}, javaReq={java_req_fix}")
        print(f"Boundary Compliance (B1-B4): {'PASS (0 violations)' if boundary_pass else 'FAIL'}")
        print("Tool Availability:")
        for tool, present in tools.items():
            print(f"  - {tool}: {'OK' if present else 'MISSING'}")

    return 0 if data["status"] == "healthy" else 1


def cmd_focus(args) -> int:
    script = SCRIPTS_DIR / "jev_focus_tool.py"
    if not script.is_file():
        print(f"ERROR: {script} not found", file=sys.stderr)
        return 2

    cmd = [sys.executable, "-B", str(script), "--query", args.query]
    if args.mock:
        cmd.append("--mock")
    if args.threshold is not None:
        cmd.extend(["--threshold", str(args.threshold)])
    if args.probability is not None:
        cmd.extend(["--probability", str(args.probability)])
    if args.json:
        cmd.append("--json")

    code, out, err = _run_subproc(cmd)
    if out:
        sys.stdout.write(out)
    if err:
        sys.stderr.write(err)
    return code


def cmd_blend(args) -> int:
    script = SCRIPTS_DIR / "jev_probabilistic_blend.py"
    if not script.is_file():
        print(f"ERROR: {script} not found", file=sys.stderr)
        return 2

    cmd = [sys.executable, "-B", str(script), "--query", args.query]
    if args.threshold is not None:
        cmd.extend(["--threshold", str(args.threshold)])
    if args.temperature is not None:
        cmd.extend(["--temperature", str(args.temperature)])
    if args.blend_ratio is not None:
        cmd.extend(["--blend-ratio", str(args.blend_ratio)])
    if args.candidates:
        cmd.extend(["--candidates", args.candidates])
    if args.seed is not None:
        cmd.extend(["--seed", str(args.seed)])
    if args.mock:
        cmd.append("--mock")
    if args.json:
        cmd.append("--json")

    code, out, err = _run_subproc(cmd)
    if out:
        sys.stdout.write(out)
    if err:
        sys.stderr.write(err)
    return code


def cmd_guard(args) -> int:
    script = SCRIPTS_DIR / "jev_payload_guard.py"
    if not script.is_file():
        print(f"ERROR: {script} not found", file=sys.stderr)
        return 2

    cmd = [sys.executable, "-B", str(script), args.payload]
    code, out, err = _run_subproc(cmd)
    if out:
        sys.stdout.write(out)
    if err:
        sys.stderr.write(err)
    return code


def cmd_verify_boundary(args) -> int:
    script = SCRIPTS_DIR / "check_jev_nightmare_boundary.py"
    if not script.is_file():
        print(f"ERROR: {script} not found", file=sys.stderr)
        return 2

    code, out, err = _run_subproc([sys.executable, "-B", str(script)])
    if args.json:
        print(json.dumps({"exitCode": code, "output": out.strip(), "clean": code == 0}, indent=2))
    else:
        sys.stdout.write(out)
    return code


def cmd_verify_contract(args) -> int:
    script = SCRIPTS_DIR / "verify_jev_fact_meta_contract.py"
    if not script.is_file():
        print(f"ERROR: {script} not found", file=sys.stderr)
        return 2

    cmd = [sys.executable, "-B", str(script)]
    if args.fixtures:
        cmd.extend(["--fixtures", args.fixtures])
    if args.json:
        cmd.append("--json")

    code, out, err = _run_subproc(cmd)
    if out:
        sys.stdout.write(out)
    if err:
        sys.stderr.write(err)
    return code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Unified Jev Operations Toolkit for demo-1.",
        prog="python -B scripts/jev_toolkit.py"
    )
    sub = parser.add_subparsers(dest="command", help="Subcommand to execute")

    # status
    p_status = sub.add_parser("status", help="Inspect overall Jev health, credentials, and fixtures")
    p_status.add_argument("--json", action="store_true", help="Output as JSON")

    # focus
    p_focus = sub.add_parser("focus", help="Immediate task FOCUS vs EXPAND gate")
    p_focus.add_argument("--query", required=True, help="Instruction or query text")
    p_focus.add_argument("--threshold", type=float, default=0.65, help="Acceptance threshold (default 0.65)")
    p_focus.add_argument("--probability", type=float, default=None, help="Explicit probability override")
    p_focus.add_argument("--mock", action="store_true", default=True, help="Run mock offline heuristic (default True)")
    p_focus.add_argument("--json", action="store_true", help="Output as JSON")

    # blend
    p_blend = sub.add_parser("blend", help="Softmax & blend decision gate")
    p_blend.add_argument("--query", required=True, help="Instruction or query text")
    p_blend.add_argument("--threshold", type=float, default=0.65, help="Acceptance threshold (default 0.65)")
    p_blend.add_argument("--temperature", type=float, default=1.0, help="Softmax temperature (default 1.0)")
    p_blend.add_argument("--blend-ratio", type=float, default=0.0, help="Blend ratio (default 0.0)")
    p_blend.add_argument("--candidates", default="FOCUS,EXPAND", help="Comma-separated candidate labels")
    p_blend.add_argument("--seed", type=int, default=None, help="Deterministic RNG seed")
    p_blend.add_argument("--mock", action="store_true", default=True, help="Run mock offline heuristic")
    p_blend.add_argument("--json", action="store_true", help="Output as JSON")

    # guard
    p_guard = sub.add_parser("guard", help="Inspect payload for secrets, PII, forbidden fields, ZDR")
    p_guard.add_argument("payload", help="Path to JSON payload file")

    # verify-boundary
    p_vbound = sub.add_parser("verify-boundary", help="Verify B1-B4 NightmareBreaker boundary isolation")
    p_vbound.add_argument("--json", action="store_true", help="Output as JSON")

    # verify-contract
    p_vcont = sub.add_parser("verify-contract", help="Verify factMeta 8-fixture contract")
    p_vcont.add_argument("--fixtures", help="Custom fixtures path")
    p_vcont.add_argument("--json", action="store_true", help="Output as JSON")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0

    dispatch = {
        "status": cmd_status,
        "focus": cmd_focus,
        "blend": cmd_blend,
        "guard": cmd_guard,
        "verify-boundary": cmd_verify_boundary,
        "verify-contract": cmd_verify_contract,
    }
    handler = dispatch.get(args.command)
    if not handler:
        parser.print_help()
        return 2
    return handler(args)


if __name__ == "__main__":
    sys.exit(main())
