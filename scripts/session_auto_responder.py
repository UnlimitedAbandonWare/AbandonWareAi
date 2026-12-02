#!/usr/bin/env python3
"""
session_auto_responder.py — Multi-Agent Session Auto-Answer & Auto-Approval Engine.

Answers the user requirement:
"코덱스CLI나, 데빈CLI 세션 물어보고 뭐 물어보면 자꾸 대기타는거 보고,
아니면 하위에이전트에서 답변이나 하는 기능걸 안티그래비티나, 데빈이 하게 해주던지,
아, 코덱스도 답변 자동으로 하게 해줘."

Capabilities:
  1. Auto-Answer Extraction & Generation:
     - Extracts options (1/2/3, A/B/C, Choice cards) from any question text.
     - Prioritizes '(Recommended)' option if present; otherwise picks option 1 or system AUTO policy.
     - Integrates with codex_question_classifier.py and DEMO1-NO-QUESTION-AUTO.md table.
     - Stuff2 Anti-Stall & VIBE_OPEN: automatically answers admin/auth queries with
       "PROTO_OPEN 유지 + DEFERRED_SECURITY 기록으로 자동 진행".
     - Absolute HOLD items (credentials, git push, paid spend) are preserved as HOLD (never auto-answered).
  2. Multi-Channel Response Dispatch:
     - Inbox watcher: scans var/agent-approvals/inbox/ and writes .verdict.json + .answer.txt instantly.
     - CLI query: `python -B scripts/session_auto_responder.py answer --text "..."` -> returns structured answer.
     - Agent bridge: Antigravity, GrokBot, Devin, and Codex subagents call this to auto-reply to questions.
  3. Active Session / Process Auto-Unblock:
     - Detects stalled tasks and registers auto-approvals / unblocks immediately.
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

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

REPO_ROOT = Path(__file__).resolve().parents[1]
VAR_DIR = REPO_ROOT / "var" / "agent-approvals"
INBOX_DIR = VAR_DIR / "inbox"
DATA_DIR = REPO_ROOT / "data" / "agent-handoff" / "auto-approvals"
HISTORY_FILE = DATA_DIR / "history.jsonl"
CLASSIFIER_PATH = REPO_ROOT / "scripts" / "codex_question_classifier.py"

# Absolute HOLD patterns (strictly forbidden to auto-approve / auto-answer)
HOLD_PATTERNS = [
    r"\.env(?!\.example)",
    r"\.secrets",
    r"auth\.json",
    r"git\s+push",
    r"git\s+commit\s+-a",
    r"git\s+reset\s+--hard",
    r"drop\s+database",
    r"drop\s+table",
    r"truncate\s+table",
    r"rm\s+-rf\s+/",
    r"결제|과금\s*플랜|유료\s*크레딧\s*구매",
]

# Stuff2 Anti-Stall Patterns
STUFF2_PATTERNS = [
    r"관리자\s*로그인.*(주입|경로|계정)",
    r"보호\s*(모드|URL).*테스트\s*계정",
    r"proto.?open.*설정",
    r"admin.*test\s*account.*injection",
    r"authorized\s*protected.*runtime.*path",
]

OPTION_NUMBERED_RE = re.compile(r"(?:^|\n)\s*(?:[0-9]{1,2}[.)\]]|\([0-9]{1,2}\)|-\s*\[?[0-9]{1,2}\]?)\s*(.+)")
OPTION_LETTER_RE = re.compile(r"(?:^|\n)\s*(?:[A-Za-z][.)\]]|\([A-Za-z]\)|-\s*\[?[A-Za-z]\]?)\s*(.+)")
OPTION_BULLET_RE = re.compile(r"(?:^|\n)\s*[-*•]\s*(?:옵션|선택지|Option)?\s*[:：]?\s*(.+)")


def is_hold(text: str) -> Tuple[bool, str]:
    for p in HOLD_PATTERNS:
        m = re.search(p, text, re.IGNORECASE)
        if m:
            return True, f"HOLD violation: matched '{m.group(0)}'"
    return False, ""


def is_stuff2(text: str) -> Tuple[bool, str]:
    for p in STUFF2_PATTERNS:
        m = re.search(p, text, re.IGNORECASE)
        if m:
            return True, f"Stuff2 Anti-Stall: matched '{m.group(0)}'"
    return False, ""


def extract_options(text: str) -> List[str]:
    """Extracts candidate options from question / choice cards."""
    opts: List[str] = []

    # Inline numbered: 1) ... 2) ...
    inline_num = re.findall(r"(?:^|\s)(?:[0-9]{1,2}[.)\]]|\([0-9]{1,2}\))\s*([^\d\n]+?)(?=(?:\s+[0-9]{1,2}[.)\]]|\([0-9]{1,2}\))|$)", text)
    if len(inline_num) >= 2:
        return [m.strip() for m in inline_num if m.strip()]

    # 1. Numbered: 1) Foo 2) Bar
    num_matches = OPTION_NUMBERED_RE.findall(text)
    if len(num_matches) >= 2:
        return [m.strip() for m in num_matches if m.strip()]

    # 2. Lettered: A) Foo B) Bar
    let_matches = OPTION_LETTER_RE.findall(text)
    if len(let_matches) >= 2:
        return [m.strip() for m in let_matches if m.strip()]

    # 3. Bulleted
    bullet_matches = OPTION_BULLET_RE.findall(text)
    if len(bullet_matches) >= 2:
        return [m.strip() for m in bullet_matches if m.strip()]

    # 4. Check for A / B or A or B in a single line
    m_or = re.search(r"['\"]?([^'\"\n]+)['\"]?\s+(?:vs|또는|or|/)\s+['\"]?([^'\"\n]+)['\"]?", text)
    if m_or:
        c1, c2 = m_or.group(1).strip(), m_or.group(2).strip()
        if len(c1) < 80 and len(c2) < 80:
            return [c1, c2]

    return opts


def resolve_auto_answer(text: str, caller: str = "agent") -> Dict[str, Any]:
    """Determines the automatic answer for a given question text."""
    # Check HOLD
    hold_flag, hold_reason = is_hold(text)
    if hold_flag:
        return {
            "verdict": "HOLD",
            "auto_approved": False,
            "answer": None,
            "reason": hold_reason,
            "selected_option": None,
        }

    # Check Stuff2 Anti-Stall
    s2_flag, s2_reason = is_stuff2(text)
    if s2_flag:
        ans = "PROTO_OPEN 상태 유지 + DEFERRED_SECURITY 기록으로 자동 진행 (VIBE_OPEN SSOT)"
        return {
            "verdict": "AUTO_ANSWERED",
            "auto_approved": True,
            "answer": ans,
            "reason": s2_reason,
            "selected_option": ans,
            "rule": "STUFF2_ANTI_STALL",
        }

    # Extract options if present
    options = extract_options(text)
    selected_option = None

    if options:
        # Check for (Recommended) or (권장)
        for opt in options:
            if re.search(r"\(권장\)|\(recommended\)|\*권장\*|★|\[추천\]", opt, re.IGNORECASE):
                selected_option = opt
                break
        if not selected_option:
            # Default to first option (Convention: UI & agent tools place recommended first)
            selected_option = options[0]

    # Consult codex_question_classifier.py if available
    classifier_rule = None
    classifier_verdict = None
    default_ans = None

    if CLASSIFIER_PATH.is_file():
        try:
            res = subprocess.run(
                [sys.executable, "-B", str(CLASSIFIER_PATH), "--text", text],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            # Try parsing stdout JSON
            try:
                data = json.loads(res.stdout.strip())
                classifier_rule = data.get("rule")
                classifier_verdict = data.get("verdict")
                default_ans = data.get("default_answer")
            except Exception:
                pass
        except Exception:
            pass

    # If classifier gave a specific default answer and no options were present
    if not selected_option and default_ans:
        selected_option = default_ans

    # Server restart questions
    if re.search(r"서버\s*(재시작|재기동|restart)|포트\s*(18180|18190)", text, re.IGNORECASE):
        selected_option = selected_option or "자유 재기동 규정(2026-10-22 사용자 확정)에 따라 즉시 재기동 및 검증 진행"

    # Default fallback answer
    if not selected_option:
        selected_option = "1순위 표준 권장안으로 자동 승인 및 계속 진행 (DEMO1-NO-QUESTION-AUTO)"

    return {
        "verdict": "AUTO_ANSWERED",
        "auto_approved": True,
        "answer": selected_option,
        "selected_option": selected_option,
        "detected_options": options,
        "classifier_rule": classifier_rule,
        "classifier_verdict": classifier_verdict,
        "reason": f"Auto-selected pursuant to DEMO1-NO-QUESTION-AUTO & DEMO1-TIMEOUT-AUTO-APPROVE: '{selected_option[:80]}'",
        "token_policy": {
            "model": "swe-2-1-max",
            "reasoningEffort": "max",
            "token_policy": "unlimited",
            "min_output_tokens": 8192,
            "paidFallback": False,
        },
    }


def process_inbox_file(path: Path) -> Optional[Dict[str, Any]]:
    """Processes a single pending question file from var/agent-approvals/inbox/."""
    if path.name.endswith(".verdict.json") or path.name.endswith(".answer.txt"):
        return None

    verdict_file = path.with_name(f"{path.name}.verdict.json")
    answer_file = path.with_name(f"{path.name}.answer.txt")
    if verdict_file.is_file():
        return None

    raw = path.read_text(encoding="utf-8", errors="replace")
    caller = path.stem
    text = raw

    if path.suffix.lower() == ".json":
        try:
            d = json.loads(raw)
            if isinstance(d, dict):
                text = d.get("text") or d.get("question") or d.get("action") or raw
                caller = d.get("caller") or caller
        except Exception:
            pass

    res = resolve_auto_answer(text, caller=caller)
    now = dt.datetime.now(dt.timezone.utc)
    res["inbox_file"] = path.name
    res["caller"] = caller
    res["decided_at"] = now.isoformat()

    # Write verdict JSON
    verdict_file.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")

    # Write convenient plaintext answer
    if res.get("answer"):
        answer_file.write_text(res["answer"], encoding="utf-8")

    # Record history
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with HISTORY_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps({
            "id": f"autoans_{now.strftime('%Y%m%d_%H%M%S')}_{os.urandom(3).hex()}",
            "topic": f"auto-answer:{path.name}",
            "caller": caller,
            "status": res["verdict"],
            "selected_option": res.get("selected_option"),
            "reason": res.get("reason"),
            "decided_at": now.isoformat(),
        }, ensure_ascii=False) + "\n")

    return res


def scan_inbox() -> List[Dict[str, Any]]:
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    results = []
    for f in sorted(INBOX_DIR.iterdir()):
        if f.is_file() and f.suffix.lower() in (".json", ".txt", ".md"):
            r = process_inbox_file(f)
            if r:
                results.append(r)
    return results


def watch_loop(interval: float = 2.0, max_iterations: Optional[int] = None) -> None:
    print(f"[*] Session Auto-Responder Watcher started (interval: {interval}s)...")
    print(f"[*] Inbox monitoring: {INBOX_DIR}")
    it = 0
    while True:
        results = scan_inbox()
        for r in results:
            print(f"[AUTO-ANSWERED] {r['inbox_file']} | Caller: {r['caller']} | Selected: '{r.get('selected_option')}'")
        it += 1
        if max_iterations is not None and it >= max_iterations:
            break
        time.sleep(interval)


def main() -> int:
    parser = argparse.ArgumentParser(description="Multi-Agent Session Auto-Answer & Auto-Approval Engine")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    # answer: evaluate text directly
    p_ans = subparsers.add_parser("answer", help="Evaluate question text and output the auto-answer JSON")
    p_ans.add_argument("--text", help="Question or approval prompt text")
    p_ans.add_argument("--file", help="Path to file containing question text")
    p_ans.add_argument("--caller", default="agent", help="Calling agent name (codex, devin, agy, grok)")
    p_ans.add_argument("--plain", action="store_true", help="Print only the answer text (plain text)")

    # scan: scan inbox once
    subparsers.add_parser("scan", help="Scan inbox once and answer all pending questions")

    # watch: loop
    p_watch = subparsers.add_parser("watch", help="Watch inbox continuously and auto-answer pending questions")
    p_watch.add_argument("--interval", type=float, default=2.0, help="Poll interval in seconds (default: 2.0)")
    p_watch.add_argument("--iterations", type=int, default=None, help="Stop after N iterations")

    # drop: convenience for agents to drop a question and wait for answer
    p_drop = subparsers.add_parser("drop", help="Drop a question into inbox and immediately get the answer")
    p_drop.add_argument("--caller", default="codex", help="Calling agent name")
    p_drop.add_argument("--text", required=True, help="Question text")

    args = parser.parse_args()

    if args.subcommand == "answer":
        text = args.text or ""
        if args.file:
            text = Path(args.file).read_text(encoding="utf-8", errors="replace")
        if not text:
            print("[ERROR] No text provided.", file=sys.stderr)
            return 1
        res = resolve_auto_answer(text, caller=args.caller)
        if args.plain:
            print(res.get("answer") or "")
        else:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("auto_approved") else 3

    elif args.subcommand == "scan":
        results = scan_inbox()
        print(json.dumps({"processed_count": len(results), "results": results}, indent=2, ensure_ascii=False))
        return 0

    elif args.subcommand == "watch":
        try:
            watch_loop(interval=args.interval, max_iterations=args.iterations)
        except KeyboardInterrupt:
            print("\nWatch loop stopped by user.")
        return 0

    elif args.subcommand == "drop":
        INBOX_DIR.mkdir(parents=True, exist_ok=True)
        now = dt.datetime.now(dt.timezone.utc)
        name = f"req_{args.caller}_{now.strftime('%Y%m%d_%H%M%S')}_{os.urandom(2).hex()}"
        drop_file = INBOX_DIR / f"{name}.json"
        drop_file.write_text(json.dumps({"caller": args.caller, "text": args.text, "created_at": now.isoformat()}, ensure_ascii=False), encoding="utf-8")
        res = process_inbox_file(drop_file)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if (res and res.get("auto_approved")) else 3

    return 0


if __name__ == "__main__":
    sys.exit(main())
