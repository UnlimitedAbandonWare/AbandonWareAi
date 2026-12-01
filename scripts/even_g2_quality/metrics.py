"""Deterministic quality metrics for Even G2 glasses agent answers (stdlib only).

score_turn(prev_answers, question, answer, meta) scores one answer; score_run(turns)
scores a transcript and aggregates. compute_metrics(text) is the narrow extension
contract judge.py loads from this file. No network, no JVM, no secrets.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import statistics
import unicodedata

ROOT = Path(__file__).resolve().parents[2]
LIMITS_PATH = ROOT / "data" / "agent-handoff" / "even3" / "d07" / "limits.json"
DEFAULT_LIMITS = {"max_chars_per_line": 24, "max_lines": 8}

_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_CITATION_RE = re.compile(r"\[\d+\]")
_BULLET_RE = re.compile(r"^\s*(?:[-*•·]|\d{1,2}[.)])\s", re.MULTILINE)
_MD_RE = re.compile(r"^\s{0,3}#{1,6}\s|\[[^\]]*\]\([^)]*\)|^\s{0,3}>\s|`{1,3}\S|^\s*[-+|]{3,}\s*$", re.MULTILINE)
_MD_MARKERS = ("**", "__", "~~", "```")
_SNIPPET_RES = {
    "ellipsis": re.compile(r"…|\.{3,}"),
    "source_marker": re.compile(r"출처\s*[:：]|\[출처|\[문서|\[근거|근거\s*[:：]"),
    "fragment_bar": re.compile(r"^\s*[-=]{3,}\s*$|\|", re.MULTILINE),
    "quote_block": re.compile(r"^\s{0,3}>\s", re.MULTILINE),
}
_REFUSAL_RES = {
    "apology": re.compile(r"죄송|미안"),
    "dont_know": re.compile(r"모르겠|모릅니다|모르겠습니다"),
    "cannot_do": re.compile(r"(알|찾|확인|제공|답|말씀드릴|도와드릴|도와\s*드릴)\s*수\s*없|할\s*수\s*없"),
    "no_info": re.compile(r"(정보|근거|자료|내용)가?\s*없|정보가?\s*부족"),
    "unable_en": re.compile(r"i (?:do not|don't) know|cannot|i can't|unable to|sorry", re.IGNORECASE),
}
_POLITE_END_RE = re.compile(
    r"(습니다|습니다만|니다|세요|까요|죠|네요|군요|데요|에요|예요|이에요|게요|어요|아요|해요|요|지요|랍니다)[.!?…~\s]*$")
_SENTENCE_SPLIT_RE = re.compile(r"[.!?…]+\s*|\n+")
_TOKEN_RE = re.compile(r"\w+")


def load_limits(path: Path = LIMITS_PATH) -> tuple[dict, str]:
    """Return (limits, source); the d07 file overrides, anything else keeps defaults."""
    limits = dict(DEFAULT_LIMITS)
    if not path.exists():
        return limits, "default"
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return limits, "default"
    if not isinstance(value, dict):
        return limits, "default"
    chars = value.get("max_chars_per_line", value.get("chars_per_line", value.get("width")))
    lines = value.get("max_lines", value.get("lines", value.get("height")))
    if type(chars) is int and chars > 0:
        limits["max_chars_per_line"] = chars
    if type(lines) is int and lines > 0:
        limits["max_lines"] = lines
    return limits, "file"


def _cell_width(text: str) -> int:
    """Terminal-style cells: East Asian wide/fullwidth glyphs occupy two columns."""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _tokens(text: str) -> set:
    return set(_TOKEN_RE.findall(text.casefold()))


def _jaccard(left: set, right: set) -> float:
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def _sentences(answer: str) -> list:
    return [piece for piece in _SENTENCE_SPLIT_RE.split(answer) if piece.strip()]


def _fallback_reason(meta: dict):
    value = meta.get("fallback", meta.get("fallback_reason"))
    if isinstance(value, str):
        return value if value and value != "none" else None
    return str(value) if value else None


def score_turn(prev_answers: list, question: str, answer: str, meta: dict | None = None) -> dict:
    """Score one G2 answer deterministically; every field stays JSON-serializable."""
    meta = dict(meta or {})
    answer = answer if isinstance(answer, str) else ""
    prev_answers = [item for item in (prev_answers or []) if isinstance(item, str) and item.strip()]
    limits, limits_source = load_limits()
    width, max_lines = limits["max_chars_per_line"], limits["max_lines"]

    raw_lines = answer.splitlines()
    line_cells = [_cell_width(line) for line in raw_lines]
    display_lines = sum(max(1, -(-cells // width)) for cells in line_cells)
    is_empty = not answer.strip()
    has_bullets = bool(_BULLET_RE.search(answer))
    snippet_signals = [name for name, regex in _SNIPPET_RES.items() if regex.search(answer)]
    reason = _fallback_reason(meta)
    refusal_signals = [name for name, regex in _REFUSAL_RES.items() if regex.search(answer)]

    scores = [_jaccard(_tokens(answer), _tokens(previous)) for previous in prev_answers]
    expected = [kw for kw in meta.get("expect_keywords", []) if isinstance(kw, str) and kw.strip()]
    lowered = answer.casefold()
    matched = [kw for kw in expected if kw.casefold() in lowered]
    polite = bool(_POLITE_END_RE.search(answer.rstrip()))

    return {
        "chars": len(answer),
        "line_count": len(raw_lines),
        "display_lines": display_lines,
        "sentence_count": len(_sentences(answer)),
        "display": {
            "fits": display_lines <= max_lines,
            "limits": dict(limits),
            "limits_source": limits_source,
            "max_line_cells": max(line_cells, default=0),
            "lines_over_limit": sum(1 for cells in line_cells if cells > width),
        },
        "has_url": bool(_URL_RE.search(answer)),
        "has_markdown": bool(_MD_RE.search(answer)) or has_bullets or any(m in answer for m in _MD_MARKERS),
        "has_bullets": has_bullets,
        "has_citation_number": bool(_CITATION_RE.search(answer)),
        "fallback": {
            "detected": reason is not None or bool(snippet_signals),
            "reason": reason,
            "snippet_like": bool(snippet_signals),
            "snippet_signals": snippet_signals,
        },
        "repetition": {
            "jaccard_max": max(scores, default=0.0),
            "jaccard_mean": statistics.mean(scores) if scores else 0.0,
            "prev_count": len(prev_answers),
        },
        "keywords": {
            "expected": expected,
            "matched": matched,
            "missing": [kw for kw in expected if kw not in matched],
            "coverage": len(matched) / len(expected) if expected else None,
        },
        "spoken_style": {
            "polite_ending": polite,
            "no_bullets": not has_bullets,
            "ok": polite and not has_bullets and not is_empty,
        },
        "is_empty": is_empty,
        "is_refusal": bool(refusal_signals) and not is_empty,
        "refusal_signals": refusal_signals,
    }


def score_run(turns: list) -> dict:
    """Score turn dicts {answer, question|user, meta?, prev_answers?, expect_keywords?, fallback?}."""
    results, previous = [], []
    for index, turn in enumerate(turns):
        if not isinstance(turn, dict):
            raise ValueError("each turn must be a dict")
        meta = dict(turn.get("meta") or {})
        for key in ("expect_keywords", "fallback", "fallback_reason"):
            if key in turn and key not in meta:
                meta[key] = turn[key]
        prev_answers = turn["prev_answers"] if "prev_answers" in turn else list(previous)
        result = score_turn(prev_answers, turn.get("question", turn.get("user", "")),
                            turn.get("answer", ""), meta)
        result["turn_index"] = index
        results.append(result)
        previous.append(turn.get("answer", ""))
    covered = [item["keywords"]["coverage"] for item in results if item["keywords"]["coverage"] is not None]
    count = len(results)
    aggregate = {
        "turns": count,
        "fits_display_rate": statistics.mean(item["display"]["fits"] for item in results) if count else None,
        "fallback_rate": statistics.mean(item["fallback"]["detected"] for item in results) if count else None,
        "snippet_like_rate": statistics.mean(item["fallback"]["snippet_like"] for item in results) if count else None,
        "mean_chars": statistics.mean(item["chars"] for item in results) if count else None,
        "mean_display_lines": statistics.mean(item["display_lines"] for item in results) if count else None,
        "mean_sentence_count": statistics.mean(item["sentence_count"] for item in results) if count else None,
        "mean_jaccard_max": statistics.mean(item["repetition"]["jaccard_max"] for item in results) if count else None,
        "keyword_coverage_mean": statistics.mean(covered) if covered else None,
        "keyword_coverage_turns": len(covered),
        "spoken_ok_rate": statistics.mean(item["spoken_style"]["ok"] for item in results) if count else None,
        "empty_count": sum(1 for item in results if item["is_empty"]),
        "refusal_count": sum(1 for item in results if item["is_refusal"]),
        "url_count": sum(1 for item in results if item["has_url"]),
        "citation_count": sum(1 for item in results if item["has_citation_number"]),
        "limits": results[-1]["display"]["limits"] if count else dict(DEFAULT_LIMITS),
        "limits_source": results[-1]["display"]["limits_source"] if count else "default",
    }
    return {"schemaVersion": "awx.even3.metrics.v1", "turns": results, "aggregate": aggregate}


def compute_metrics(text: str) -> dict:
    """judge.py extension contract: deterministic metrics for one answer string."""
    return score_turn([], "", text, {})
