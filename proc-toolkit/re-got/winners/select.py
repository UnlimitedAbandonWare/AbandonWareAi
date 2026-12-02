"""Select scored proc-toolkit implementations and invoke their fixture CLI."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import sys


TOOLKIT = Path(__file__).resolve().parents[2]
TOOLS = ("portscan", "proctree", "textparse", "errnorm")
CASES = ("crash", "zombie", "timeout", "permission", "schema")
_IMPL = re.compile(r"impl-[1-9][0-9]*\Z")
_SUMMARY = re.compile(
    r"^\s*[-*]\s+(portscan|proctree|textparse|errnorm):\s*"
    r"(impl-[1-9][0-9]*)\s+score=([^\s]+)"
)
_JSON_WINNER = re.compile(r"^(impl-[1-9][0-9]*)\s+\(([^()]+)\)$")


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        number = float(value.strip().strip("`*_ ") if isinstance(value, str) else value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _candidate(tool: object, impl: object, score: object, elapsed: object = None):
    if not isinstance(tool, str) or tool not in TOOLS:
        return None
    if not isinstance(impl, str) or not _IMPL.fullmatch(impl):
        return None
    number = _number(score)
    if number is None:
        return None
    milliseconds = _number(elapsed)
    return tool, impl, number, milliseconds if milliseconds is not None else math.inf


def _markdown_rows(text: str):
    headers = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("|"):
            cells = [cell.strip().strip("`*_ ") for cell in stripped.strip("|").split("|")]
            names = [cell.lower() for cell in cells]
            if {"tool", "impl", "score"}.issubset(names):
                headers = names
            elif headers and len(cells) == len(headers):
                row = dict(zip(headers, cells))
                candidate = _candidate(
                    row.get("tool"), row.get("impl"), row.get("score"),
                    row.get("ms", row.get("elapsed_ms")),
                )
                if candidate:
                    yield candidate
        match = _SUMMARY.match(stripped)
        if match:
            candidate = _candidate(*match.groups())
            if candidate:
                yield candidate


def _json_rows(value: object, tool_hint: str | None = None):
    if isinstance(value, dict):
        candidate = _candidate(
            value.get("tool", tool_hint), value.get("impl"), value.get("score"),
            value.get("elapsed_ms", value.get("ms")),
        )
        if candidate:
            yield candidate
        for key, child in value.items():
            if isinstance(child, (dict, list)) or key in TOOLS:
                yield from _json_rows(child, key if key in TOOLS else tool_hint)
    elif isinstance(value, list):
        for child in value:
            yield from _json_rows(child, tool_hint)
    elif isinstance(value, str) and tool_hint:
        match = _JSON_WINNER.fullmatch(value.strip())
        if match:
            candidate = _candidate(tool_hint, *match.groups())
            if candidate:
                yield candidate


def select_winners(scores_dir: str | Path | None = None) -> dict:
    """Return scored winners; an absent/unreadable score source is a soft miss.

    The optional scores_dir is for isolated callers/tests. Runner paths always
    come from its sibling tool directories, never from untrusted score fields.
    """
    scores = Path(scores_dir) if scores_dir is not None else TOOLKIT / "scores"
    toolkit = scores.resolve().parent
    candidates = []
    try:
        candidates.extend(_markdown_rows((scores / "SCOREBOARD.md").read_text(encoding="utf-8-sig")))
    except (OSError, UnicodeError):
        pass
    try:
        reports = sorted(scores.glob("*.json"))
    except OSError:
        reports = []
    for report in reports:
        try:
            payload = json.loads(report.read_text(encoding="utf-8-sig"))
            candidates.extend(_json_rows(payload, report.stem if report.stem in TOOLS else None))
        except (OSError, UnicodeError, ValueError, RecursionError):
            continue

    best = {}
    for tool, impl, score, elapsed in candidates:
        rank = (-score, elapsed, impl)
        if tool not in best or rank < best[tool][0]:
            best[tool] = (rank, impl, score)
    return {
        tool: {
            "impl": best[tool][1],
            "score": int(best[tool][2]) if best[tool][2].is_integer() else best[tool][2],
            "run_py": str(toolkit / tool / best[tool][1] / "run.py"),
        }
        for tool in TOOLS if tool in best
    }


def invoke(tool, case, fixture, out, timeout_ms=800) -> dict | None:
    """Run one winner via INTERFACE.md; return its JSON object or None.

    Only the child started here is subject to the subprocess timeout. Child
    output is discarded, and a stale result.json cannot stand in for a result.
    """
    # Lazy import also avoids shadowing stdlib select when this file is a CLI.
    import subprocess

    if tool not in TOOLS or case not in CASES:
        return None
    if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int) or timeout_ms <= 0:
        return None
    winner = select_winners().get(tool)
    if not winner or not Path(winner["run_py"]).is_file():
        return None
    try:
        fixture_path = Path(fixture).resolve()
        if not fixture_path.is_file():
            return None
        output = Path(out).resolve()
        output.mkdir(parents=True, exist_ok=True)
        result_path = output / "result.json"
        result_path.unlink(missing_ok=True)
        completed = subprocess.run(
            [sys.executable, "-B", winner["run_py"], "--case", case,
             "--fixture", str(fixture_path), "--out", str(output),
             "--timeout-ms", str(timeout_ms)],
            cwd=str(TOOLKIT.parent), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=timeout_ms / 1000.0, check=False,
        )
        if completed.returncode != 0:
            return None
        result = json.loads(result_path.read_text(encoding="utf-8-sig"))
        return result if isinstance(result, dict) else None
    except (OSError, UnicodeError, ValueError, subprocess.TimeoutExpired):
        return None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tool", choices=TOOLS, help="print only this tool's run.py path")
    args = parser.parse_args(argv)
    winners = select_winners()
    if args.tool:
        print(winners.get(args.tool, {}).get("run_py", ""))
    else:
        print(json.dumps(winners, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
