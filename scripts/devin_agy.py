#!/usr/bin/env python3
"""Model-free UAW routing and the existing local admin tooling."""
from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
HANDOFF_DIR = REPO_ROOT / "data" / "agent-handoff" / "devin-agy"
COMPACT_STATUS_BUDGET_BYTES = 2048


def sanitize_filename_token(text: str, max_len: int = 30) -> str:
    """Produces a filesystem-safe short token."""
    cleaned = "".join(c if (c.isalnum() or c in "-_") else "-" for c in text.strip().lower())
    cleaned = "-".join(part for part in cleaned.split("-") if part)
    return cleaned[:max_len] or "task"


def utf8_size(text: str) -> int:
    return len(text.encode("utf-8", errors="replace"))


def bound_text_bytes(text: str, max_bytes: int) -> tuple[str, bool]:
    """Returns ``(excerpt, truncated)`` with excerpt <= ``max_bytes`` UTF-8 bytes.

    Prefers ending the excerpt on the last newline inside the budget so the
    head stays on whole lines; falls back to a hard byte cut that never emits
    a partial UTF-8 sequence.
    """
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= max_bytes:
        return text, False
    clipped = raw[:max_bytes]
    nl = clipped.rfind(b"\n")
    if nl > max_bytes // 2:
        clipped = clipped[:nl]
    out = clipped.decode("utf-8", errors="ignore").rstrip()
    while out and utf8_size(out) > max_bytes:
        out = out[:-1]
    return out, True


def record_evidence(
    action: str,
    prompt: str,
    stdout: str,
    stderr: str,
    returncode: int,
    duration_sec: float,
    meta: Optional[Dict[str, Any]] = None,
) -> Path:
    """Saves stdout/stderr/meta to data/agent-handoff/devin-agy/<ts>-<action>/."""
    HANDOFF_DIR.mkdir(parents=True, exist_ok=True)
    ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    safe_action = sanitize_filename_token(action, max_len=20)
    session_dir = HANDOFF_DIR / f"{ts}-{safe_action}"
    session_dir.mkdir(parents=True, exist_ok=True)

    (session_dir / "prompt.txt").write_text(prompt, encoding="utf-8")
    (session_dir / "output.txt").write_text(stdout, encoding="utf-8")
    if stderr:
        (session_dir / "stderr.log").write_text(stderr, encoding="utf-8")

    summary = {
        "action": action,
        "timestamp": dt.datetime.now().isoformat(),
        "returncode": returncode,
        "duration_sec": round(duration_sec, 2),
        "prompt_length": len(prompt),
        "output_length": len(stdout),
        "meta": meta or {},
    }
    (session_dir / "meta.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return session_dir


UAW_PLATE_ORDER = ["W1_AUTH", "W2_FRESH", "W3_TECH", "W4_LOCAL"]

# 플레이트별 MCP 도구 자동 연동 경로 (mcp1110 Harmony Bridge)
UAW_PLATE_MCP_MAP = {
    "W1_AUTH": ["deepwiki", "openaiDeveloperDocs"],
    "W2_FRESH": ["exa-code"],
    "W3_TECH": ["exa-code", "deepwiki"],
    "W4_LOCAL": ["codex-review"],
    "AUTO": ["exa-code", "deepwiki", "openaiDeveloperDocs"],
}

# 쿼리 키워드 -> 플레이트 자동 분류 휴리스틱 (--plate AUTO 시에만 적용, 되돌릴 수 있는 부가 기능)
UAW_PLATE_KEYWORDS = {
    "W1_AUTH": ["official", "공식", "documentation", "spec", "명세", "rfc", "standard", "표준", "reference", "wiki"],
    "W2_FRESH": ["latest", "최신", "recent", "changelog", "release", "업데이트", "version", "버전"],
    "W3_TECH": ["api", "sdk", "parameter", "signature", "error", "에러", "exception", "code", "코드", "gradle", "dependency", "endpoint", "options", "config"],
    "W4_LOCAL": ["로컬", "local", "file:", "repo", "레포", "코드베이스", "demo-1", "line "],
}


def classify_plate(query: str) -> Optional[str]:
    """AUTO 모드에서 쿼리 키워드로 최적 UAW 플레이트를 자동 선정한다.

    플레이트별 키워드 매칭 수가 가장 많은 플레이트를 고르고, 동점이면
    UAW_PLATE_ORDER(W1>W2>W3>W4) 우선순위로 결정한다.
    매칭 키워드가 없으면 None을 반환해 기존 AUTO 동작(통합 우선순위 안내)을 유지한다.
    """
    q = query.lower()
    best_plate: Optional[str] = None
    best_score = 0
    for plate in UAW_PLATE_ORDER:
        score = sum(1 for kw in UAW_PLATE_KEYWORDS[plate] if kw in q)
        if score > best_score:
            best_score = score
            best_plate = plate
    return best_plate


def cmd_route(args: argparse.Namespace) -> int:
    """UAW 플레이트 자동 분류 + MCP 도구 경로만 계산해 출력 (agy.exe 미호출, 오프라인 안전)."""
    query = args.query.strip()
    plate = getattr(args, "plate", "AUTO")
    effective = (classify_plate(query) or "AUTO") if plate == "AUTO" else plate
    payload = {
        "action": "route",
        "query": query,
        "plate_requested": plate,
        "plate_effective": effective,
        "mcp_tools": UAW_PLATE_MCP_MAP.get(effective, UAW_PLATE_MCP_MAP["AUTO"]),
        "plate_order": UAW_PLATE_ORDER,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_admin_run(args: argparse.Namespace) -> int:
    """Runs a command with Administrator privileges via scripts/run_admin.ps1 and records evidence."""
    t0 = time.time()
    from scripts.run_admin import run_admin

    cmd_str = args.command
    res = run_admin(command=cmd_str, timeout_sec=args.timeout, direct=getattr(args, "direct", False))
    duration = time.time() - t0

    evidence_dir = record_evidence(
        action="admin-run",
        prompt=cmd_str,
        stdout=res["stdout"],
        stderr=res["stderr"],
        returncode=res["exit_code"],
        duration_sec=duration,
        meta={
            "command": cmd_str,
            "is_admin": res["is_admin"],
            "direct": getattr(args, "direct", False),
        },
    )

    if args.json:
        payload = {
            "status": "SUCCESS" if res["exit_code"] == 0 else "FAIL",
            "returncode": res["exit_code"],
            "output": res["stdout"],
            "stderr": res["stderr"],
            "is_admin": res["is_admin"],
            "evidence_dir": str(evidence_dir),
            "duration_sec": round(duration, 2),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        footer = f"[EVIDENCE] {evidence_dir}"
        out_text = res["stdout"] or ""
        fits = utf8_size(out_text) + utf8_size(footer) + 4 <= COMPACT_STATUS_BUDGET_BYTES
        if getattr(args, "full", False) or fits:
            if out_text:
                print(out_text)
            if res["stderr"]:
                print(res["stderr"], file=sys.stderr)
            if res["exit_code"] != 0:
                print(f"[devin_agy admin-run ERROR] code={res['exit_code']}", file=sys.stderr)
            print(f"\n{footer}")
        else:
            marker = f"[TRUNCATED] {utf8_size(out_text)}B output; full log: {evidence_dir / 'output.txt'}"
            reserved = utf8_size(footer) + utf8_size(marker) + 8
            excerpt, _ = bound_text_bytes(out_text, max(256, COMPACT_STATUS_BUDGET_BYTES - reserved))
            if excerpt:
                print(excerpt)
            print(marker)
            serr, strunc = bound_text_bytes(res["stderr"] or "", COMPACT_STATUS_BUDGET_BYTES)
            if serr:
                print(serr, file=sys.stderr)
            if strunc:
                print(f"[TRUNCATED] stderr; full log: {evidence_dir / 'stderr.log'}", file=sys.stderr)
            if res["exit_code"] != 0:
                print(f"[devin_agy admin-run ERROR] code={res['exit_code']}", file=sys.stderr)
            print(f"\n{footer}")

    return res["exit_code"]


def cmd_escalate_run(args: argparse.Namespace) -> int:
    """Stage 1 (Computer Use) -> Stage 2 (Virtual Browser) -> Stage 3 (Admin Elevation) lifecycle."""
    from scripts.devin_computer_browser_escalator import ComputerBrowserEscalator

    escalator = ComputerBrowserEscalator()
    res = escalator.run_escalation_lifecycle(
        goal=args.goal,
        url=args.url,
        max_computer_retries=args.retries,
        elevate_on_permission_error=not args.no_elevate,
        browser_check=args.browser_check,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        header = (
            f"\n[ESCALATOR STATUS] {res['overall_status']}\n"
            f"[FINAL STAGE] {res['final_stage']}\n"
            f"[DURATION] {res['duration_sec']}s\n"
            f"[RECEIPT] data/agent-handoff/computer-browser-escalation/{res['run_id']}-escalation/\n"
            "\n--- Output ---\n"
        )
        body = res.get("final_output") or ""
        fits = utf8_size(header) + utf8_size(body) + 1 <= COMPACT_STATUS_BUDGET_BYTES
        print(header, end="")
        if getattr(args, "full", False) or fits:
            print(body)
        else:
            marker = f"[TRUNCATED] {utf8_size(body)}B output; full log in escalation receipt dir"
            reserved = utf8_size(header) + utf8_size(marker) + 8
            excerpt, _ = bound_text_bytes(body, max(256, COMPACT_STATUS_BUDGET_BYTES - reserved))
            if excerpt:
                print(excerpt)
            print(marker)
    return 0 if res["overall_status"] == "PASS" else 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Local UAW routing and admin tools",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--json", action="store_true", help="Format stdout as parsable JSON")
    parser.add_argument("--timeout", type=int, default=180, help="Admin command timeout in seconds")
    parser.add_argument("--full", action="store_true", help="Print admin command output without shortening it")

    subparsers = parser.add_subparsers(dest="action", required=True)

    # route
    p_route = subparsers.add_parser("route", help="UAW plate/MCP 자동 경로만 계산해 출력 (agy.exe 미호출)")
    p_route.add_argument("query", help="Keywords or topic to classify")
    p_route.add_argument(
        "--plate",
        choices=UAW_PLATE_ORDER + ["AUTO"],
        default="AUTO",
        help="Force a plate instead of auto-classification",
    )

    # admin-run
    p_admin = subparsers.add_parser("admin-run", help="Run a command with Administrator privileges via GrokBotAdminRelay")
    p_admin.add_argument("command", help="PowerShell command to execute with elevated rights")
    p_admin.add_argument("--direct", action="store_true", help="Use interactive UAC prompt instead of background relay")
    p_admin.add_argument("--json", action="store_true", help="Format output as JSON")

    # escalate-run
    p_esc = subparsers.add_parser("escalate-run", help="Run task with Computer Use -> Virtual Browser -> Admin Elevation")
    p_esc.add_argument("goal", help="Task goal or prompt")
    p_esc.add_argument("--url", default="http://127.0.0.1:18180/chat", help="Target URL for Virtual Browser fallback")
    p_esc.add_argument("--retries", type=int, default=2, help="Max retries for Computer Use before browser fallback")
    p_esc.add_argument("--browser-check", choices=["chat-ui"], help="Verify /chat composer interaction without submitting a question")
    p_esc.add_argument("--no-elevate", action="store_true", help="Disable auto admin privilege elevation")
    p_esc.add_argument("--json", action="store_true", help="Format output as JSON")

    retired = {"ask", "search", "verify", "review", "raw"}
    for action in sorted(retired):
        subparsers.add_parser(action, help="Retired Antigravity execution path")

    args, remaining = parser.parse_known_args(argv)
    if args.action in retired:
        print(json.dumps({"status": "antigravity_external_execution_disabled"}))
        return 3
    if "--json" in remaining:
        args.json = True
    if "--full" in remaining:
        args.full = True
    if args.action == "route":
        return cmd_route(args)
    elif args.action == "admin_run" or args.action == "admin-run":
        return cmd_admin_run(args)
    elif args.action == "escalate_run" or args.action == "escalate-run":
        return cmd_escalate_run(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
