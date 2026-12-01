#!/usr/bin/env python3
"""Codex fast-context injector (session-intelligence D4).

Merges the D1/D2/D3 lane outputs into one compressed brief a fresh Codex
session can read in a single call:

    D1  d1-session-timelines/LATEST_SESSION_DIGESTS.json  (session timeline)
    D2  d2-friction-diagnosis/friction_signatures.json    (friction/errors)
    D3  d3-action-backlog/open_issues.json                (open action cards)

Modes:
    python -B scripts/codex_fast_context.py --summary
    python -B scripts/codex_fast_context.py --next-action
    python -B scripts/codex_fast_context.py --brief-out <path>
    python -B scripts/codex_fast_context.py --data-dir <path>   (override intake dir)

Pure standard library (json/pathlib/argparse/sys); designed to finish well
under 0.5s. Every source is optional: missing files, malformed JSON, or
schema drift degrade to an explicit fallback line instead of an exception.
"""
import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    # nmb1110: best-effort — cp949 콘솔에서 깨짐 방지용 재설정; 실패해도 출력은 진행됨
    except (AttributeError, ValueError, OSError):
        pass

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = ROOT / "data" / "agent-handoff" / "codex-session-intelligence"

SOURCES = {
    "d1": {
        "json": "d1-session-timelines/LATEST_SESSION_DIGESTS.json",
        "md": "d1-session-timelines/TIMELINE_REPORT.md",
        "list_keys": ("sessions", "digests", "items", "entries"),
        "gen": "python -B scripts/codex_session_summarizer.py --today "
               "--out-json <d1>/LATEST_SESSION_DIGESTS.json",
    },
    "d2": {
        "json": "d2-friction-diagnosis/friction_signatures.json",
        "md": "d2-friction-diagnosis/FRICTION_AND_ERRORS.md",
        "list_keys": ("signatures", "friction", "events", "items", "top"),
        "gen": "python -B scripts/codex_friction_diagnoser.py --today "
               "--out-json <d2>/friction_signatures.json",
    },
    "d3": {
        "json": "d3-action-backlog/open_issues.json",
        "md": "d3-action-backlog/ACTIONABLE_BACKLOG.md",
        "list_keys": ("action_cards", "open_issues", "issues", "items", "backlog"),
        "gen": "python -B scripts/codex_action_item_extractor.py --today "
               "--out-json <d3>/open_issues.json",
    },
}

PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2}


def _load_json(path):
    """Return parsed JSON or None on any failure (missing/malformed/dir)."""
    try:
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
    except (OSError, ValueError):
        return None


def _pick(d, *keys):
    if isinstance(d, dict):
        for k in keys:
            v = d.get(k)
            if v not in (None, "", [], {}):
                return v
    return None


def _scalar(v, limit=220):
    """Flatten a value to one bounded line."""
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        v = ", ".join(_scalar(x, 60) for x in v if x is not None)
    elif isinstance(v, dict):
        v = _pick(v, "path", "file", "name", "id", "summary", "text", "value") or json.dumps(
            v, ensure_ascii=False)
    s = " ".join(str(v).split())
    return s if len(s) <= limit else s[: limit - 3] + "..."


def _items(obj, preferred_keys):
    """First list-of-dicts under a preferred key, else any nested list."""
    if isinstance(obj, list):
        return [x for x in obj if isinstance(x, dict)]
    if isinstance(obj, dict):
        for k in preferred_keys:
            v = obj.get(k)
            if isinstance(v, list) and any(isinstance(i, dict) for i in v):
                return [x for x in v if isinstance(x, dict)]
        for v in obj.values():
            if isinstance(v, list) and any(isinstance(i, dict) for i in v):
                return [x for x in v if isinstance(x, dict)]
            if isinstance(v, dict):
                for vv in v.values():
                    if isinstance(vv, list) and any(isinstance(i, dict) for i in vv):
                        return [x for x in vv if isinstance(x, dict)]
    return []


def _md_hints(path, max_lines=6):
    """First meaningful non-header lines of the sibling MD report."""
    try:
        if not path.is_file():
            return []
        out = []
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            s = raw.strip()
            if s and not s.startswith("#") and not set(s) <= set("-|=: "):
                out.append(s)
            if len(out) >= max_lines:
                break
        return out
    except OSError:
        return []


_ENV_CTX_RE = re.compile(r"<environment_context>.*?(?:</environment_context>|$)",
                         re.DOTALL)
_WRAPPER_RE = re.compile(
    r"</?(?:external_codex_apps_open_page|user_instructions|filesystem|"
    r"workspace_roots|permission_profile|cwd|shell|current_date|timezone)[^>]*>")
_BRIEF_MARK_RE = re.compile(r"-{2,}\s*BRIEF FOLLOWS\s*-{2,}", re.IGNORECASE)
_BOILER_PREFIXES = (
    "side conversation boundary",
    "auto_route(",
    "# dispatch header",
    "[dispatch header",
    "you are a side-conversation assistant",
)


def _clean_goal(raw):
    """Reduce a raw first-turn prompt to the real user ask, or a marker."""
    s = _ENV_CTX_RE.sub(" ", str(raw))
    s = _WRAPPER_RE.sub(" ", s)
    m = _BRIEF_MARK_RE.search(s)
    if m:
        s = s[m.end():]
    s = " ".join(s.split())
    if not s:
        return "(환경 컨텍스트만 기록됨)"
    if s.lower().startswith(_BOILER_PREFIXES):
        return "(시스템 프리앰블만 기록됨 — 실질 목표는 원본 세션 참조)"
    return s


def _first_elem(v):
    return v[0] if isinstance(v, list) and v else v


def _norm_session(item):
    goal = _pick(item, "goal", "objective", "initial_goal",
                 "first_user_prompt", "user_goal", "summary", "task")
    cleaned = _clean_goal(goal) if goal else ""
    return {
        "id": _scalar(_pick(item, "session_id", "id", "rollout", "file")),
        "goal": _scalar(cleaned),
        "goal_real": bool(cleaned) and not cleaned.startswith("("),
        "status": _scalar(_pick(item, "end_state", "final_status", "status",
                                "result", "outcome", "verdict", "exit")),
        "files": _scalar(_pick(item, "files_changed", "modified_files",
                               "files", "changed_files", "touched_files")),
        "ended": _scalar(_pick(item, "ended_at_local", "ended_at", "end_time",
                               "ended_at_utc", "mtime", "timestamp", "date")),
    }


def _norm_friction(item):
    return {
        "type": _scalar(_pick(item, "class", "type", "category",
                              "kind", "signature"), 60) or "unknown",
        "count": _pick(item, "count", "n", "occurrences", "hits"),
        "command": _scalar(_pick(item, "command", "signature", "example",
                                 "evidence", "sample", "cmd"), 120),
        "fix": _scalar(_first_elem(_pick(item, "recommendedFixes",
                                         "recommended_fixes", "fix",
                                         "recommended_fix", "prescription",
                                         "remedy", "guide", "recommendation"))),
    }


def _norm_action(item):
    return {
        "id": _scalar(_pick(item, "task_id", "id", "name"), 40),
        "priority": (_scalar(_pick(item, "priority", "prio", "p"), 8) or "P2").upper(),
        "objective": _scalar(_pick(item, "objective", "goal", "title",
                                   "task", "summary")),
        "targets": _scalar(_pick(item, "target_files", "targets", "files",
                                 "target", "file")),
        "verify": _scalar(_pick(item, "verification_command", "verify",
                                "verification", "check", "verify_command")),
    }


def _sort_key_priority(card):
    return (PRIORITY_ORDER.get(card["priority"], 9), card["id"])


def collect(data_dir):
    """Load all three sources; return a normalized model + per-source status."""
    model = {"sessions": [], "frictions": [], "actions": []}
    status = {}
    for name, spec in SOURCES.items():
        jpath = data_dir / spec["json"]
        mpath = data_dir / spec["md"]
        obj = _load_json(jpath)
        items = _items(obj, spec["list_keys"]) if obj is not None else []
        if items:
            status[name] = "JSON"
        elif jpath.is_file():
            status[name] = "JSON_UNREADABLE"
        elif mpath.is_file():
            status[name] = "MD_ONLY"
        else:
            status[name] = "MISS"
        if name == "d1":
            model["sessions"] = [_norm_session(i) for i in items]
        elif name == "d2":
            model["frictions"] = [_norm_friction(i) for i in items]
            model["frictions"].sort(
                key=lambda f: -(f["count"] if isinstance(f["count"], int) else 0))
        else:
            model["actions"] = [_norm_action(i) for i in items]
            model["actions"].sort(key=_sort_key_priority)
    return model, status


def _section_context(model, status, data_dir):
    """Section 1: latest session context."""
    lines = ["[1. 직전 세션 맥락]"]
    if model["sessions"]:
        s = model["sessions"][-1]
        if s["id"]:
            lines.append("- 세션: %s%s" % (s["id"], " (%s)" % s["ended"] if s["ended"] else ""))
        lines.append("- 목표: %s" % (s["goal"] or "(미기록)"))
        lines.append("- 종료 결과: %s" % (s["status"] or "(미기록)"))
        if s["files"]:
            lines.append("- 수정 파일: %s" % s["files"])
        if not s["goal_real"]:
            for prev in reversed(model["sessions"][:-1]):
                if prev["goal_real"]:
                    lines.append("- 이전 실질 목표: %s" % prev["goal"])
                    break
        if len(model["sessions"]) > 1:
            lines.append("- (요약된 세션 %d개; 최신 1건만 표시)" % len(model["sessions"]))
    elif status["d1"] == "MD_ONLY":
        lines.append("- JSON 없음; TIMELINE_REPORT.md 힌트:")
        lines += ["  %s" % h for h in _md_hints(data_dir / SOURCES["d1"]["md"])] or ["  (본문 없음)"]
    else:
        lines.append("- 데이터 없음: %s 미생성" % SOURCES["d1"]["json"])
        lines.append("  생성: %s" % SOURCES["d1"]["gen"])
    return lines


def _section_friction(model, status, data_dir):
    """Section 2: recent failure causes + what never to do."""
    lines = ["[2. 장애 및 회피 가이드]"]
    if model["frictions"]:
        for f in model["frictions"][:5]:
            cnt = " x%s" % f["count"] if f["count"] not in (None, "") else ""
            head = "- %s%s" % (f["type"], cnt)
            if f["command"]:
                head += " (예: %s)" % f["command"]
            lines.append(head)
            if f["fix"]:
                lines.append("  처방: %s" % f["fix"])
    elif status["d2"] == "MD_ONLY":
        lines.append("- JSON 없음; FRICTION_AND_ERRORS.md 힌트:")
        lines += ["  %s" % h for h in _md_hints(data_dir / SOURCES["d2"]["md"])] or ["  (본문 없음)"]
    else:
        lines.append("- 데이터 없음: %s 미생성" % SOURCES["d2"]["json"])
        lines.append("  생성: %s" % SOURCES["d2"]["gen"])
    return lines


def _section_actions(model, status, data_dir):
    """Section 3: action cards to start now."""
    lines = ["[3. 즉시 착수 액션]"]
    if model["actions"]:
        for a in model["actions"][:3]:
            tag = "%s %s" % (a["priority"], a["id"]) if a["id"] else a["priority"]
            lines.append("- %s: %s" % (tag, a["objective"] or "(목표 미기록)"))
            if a["targets"]:
                lines.append("  대상: %s" % a["targets"])
            if a["verify"]:
                lines.append("  검증: %s" % a["verify"])
    elif status["d3"] == "MD_ONLY":
        lines.append("- JSON 없음; ACTIONABLE_BACKLOG.md 힌트:")
        lines += ["  %s" % h for h in _md_hints(data_dir / SOURCES["d3"]["md"])] or ["  (본문 없음)"]
    else:
        lines.append("- 데이터 없음: %s 미생성" % SOURCES["d3"]["json"])
        lines.append("  생성: %s" % SOURCES["d3"]["gen"])
    return lines


def build_summary(data_dir):
    model, status = collect(data_dir)
    src = " ".join("%s=%s" % (k.upper(), v) for k, v in status.items())
    lines = [
        "=== CODEX FAST CONTEXT (D4 인젝터) ===",
        "생성: %s | 소스: %s" % (datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"), src),
        "",
    ]
    lines += _section_context(model, status, data_dir) + [""]
    lines += _section_friction(model, status, data_dir) + [""]
    lines += _section_actions(model, status, data_dir)
    return "\n".join(lines), model, status


def next_action_line(data_dir):
    model, _ = collect(data_dir)
    for a in model["actions"]:
        if a["priority"] in ("P0", "P1"):
            return "%s %s | %s | 대상: %s | 검증: %s" % (
                a["priority"], a["id"] or "-", a["objective"] or "(목표 미기록)",
                a["targets"] or "(미지정)", a["verify"] or "(미지정)")
    if model["actions"]:
        a = model["actions"][0]
        return "%s %s | %s | 대상: %s | 검증: %s" % (
            a["priority"], a["id"] or "-", a["objective"] or "(목표 미기록)",
            a["targets"] or "(미지정)", a["verify"] or "(미지정)")
    return "NEXT-ACTION: 없음 — open_issues.json 미생성. 우선 D3 생성 또는 채널 최신 브리프 확인."


def build_brief_md(data_dir):
    summary, model, status = build_summary(data_dir)
    body = [
        "# CODEX INSTANT BRIEF (D4 통합 상황판)",
        "",
        "> 자동 생성: `python -B scripts/codex_fast_context.py --brief-out <이 파일>`",
        "> 새 세션 시작 시 1회 `--summary` 호출로 동일 내용을 터미널에서 확인 가능.",
        "",
        "## 소스 상태",
        "",
        "| 소스 | 상태 | 기대 경로 |",
        "|---|---|---|",
    ]
    for name, spec in SOURCES.items():
        body.append("| %s | %s | `%s` |" % (name.upper(), status[name], spec["json"]))
    body += ["", "## 압축 요약 (--summary 동일)", "", "```", summary, "```",
             "", "## 단일 최우선 액션 (--next-action 동일)", "",
             "```", next_action_line(data_dir), "```", ""]
    return "\n".join(body)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Codex fast-context injector (D4)")
    ap.add_argument("--summary", action="store_true",
                    help="40~50줄 압축 세션 브리핑 출력 (기본 동작)")
    ap.add_argument("--next-action", action="store_true",
                    help="지금 착수할 최우선 액션 1줄 출력")
    ap.add_argument("--brief-out", metavar="PATH",
                    help="통합 마크다운 상황판을 PATH에 기록")
    ap.add_argument("--data-dir", metavar="PATH", default=str(DEFAULT_DATA_DIR),
                    help="codex-session-intelligence 디렉터리 (기본: 리포지터리 정본)")
    args = ap.parse_args(argv)

    data_dir = Path(args.data_dir)
    ran = False
    if args.brief_out:
        out = Path(args.brief_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(build_brief_md(data_dir), encoding="utf-8")
        print("brief written: %s" % out)
        ran = True
    if args.next_action:
        print(next_action_line(data_dir))
        ran = True
    if args.summary or not ran:
        print(build_summary(data_dir)[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
