# -*- coding: utf-8 -*-
"""Validate contract-shaped D-auto lane report JSON files.

The checker reads only report paths explicitly passed on the command line. It
never scans a root or target asset tree by itself.

Exit 0: every supplied lane report satisfies the contract shape.
Exit 2: any report is unreadable, malformed, or violates the contract shape.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Iterable

VERDICTS = frozenset({"protect", "recover", "merge", "quarantine", "hold"})
REQUIRED_KEYS = (
    "lane",
    "root",
    "verdict",
    "protected",
    "recover",
    "merge",
    "quarantine",
    "hold",
    "counts",
    "evidence",
)
CLASS_KEYS = ("protected", "recover", "merge", "quarantine", "hold")


def _nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _plain_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_report(data: Any) -> list[str]:
    """Return contract violation codes for one decoded lane report."""
    if not isinstance(data, dict):
        return ["root-not-object"]

    problems: list[str] = []
    for key in REQUIRED_KEYS:
        if key not in data:
            problems.append(f"missing-{key}")

    if "lane" in data and not _nonempty_string(data.get("lane")):
        problems.append("invalid-lane")
    if "root" in data and not _nonempty_string(data.get("root")):
        problems.append("invalid-root")

    verdict = data.get("verdict")
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        problems.append("invalid-verdict")

    counts = data.get("counts")
    if not isinstance(counts, dict):
        problems.append("invalid-counts")
    else:
        for key, value in counts.items():
            if not isinstance(key, str) or not _plain_int(value):
                problems.append("counts-value-not-integer")
                break

    if not isinstance(data.get("evidence"), dict):
        problems.append("invalid-evidence")

    for key in CLASS_KEYS:
        rows = data.get(key)
        if not isinstance(rows, list):
            problems.append(f"invalid-{key}")
            continue
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                problems.append(f"{key}-{index}-not-object")

    quarantine = data.get("quarantine")
    if isinstance(quarantine, list):
        for index, row in enumerate(quarantine):
            if not isinstance(row, dict):
                continue
            for field in ("path", "why", "evidence"):
                if not _nonempty_string(row.get(field)):
                    problems.append(f"quarantine-{index}-invalid-{field}")
            if row.get("refs") != 0 or not _plain_int(row.get("refs")):
                problems.append(f"quarantine-{index}-refs-not-zero")

    return problems


def validate_file(path: Path) -> list[str]:
    """Return violation codes for one report file."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ["read-error"]
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return ["invalid-json"]
    return validate_report(data)


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate one or more contract-shaped D-auto lane report JSON files."
    )
    parser.add_argument("reports", nargs="+", type=Path, help="lane report JSON path")
    args = parser.parse_args(argv)

    failed = False
    for path in args.reports:
        problems = validate_file(path)
        if problems:
            failed = True
            print(f"{path}: FAIL ({', '.join(problems)})")
        else:
            print(f"{path}: PASS")
    return 2 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
