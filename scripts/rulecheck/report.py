"""Write value-free JSON and Markdown rulecheck reports.

Used by run.py; reports contain findings and metadata, never source snapshots.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import re

from collection import InputError, safe_path


def _message(finding) -> str:
    if finding.rule_id.startswith("SECRET-"):
        return "Secret-policy finding; content and values omitted."
    text = finding.message.replace("\r", " ").replace("\n", " ")
    text = re.sub(r"(?i)(?:bearer\s+|sk-|ghp_|github_pat_)[A-Za-z0-9_./+=-]+", "[REDACTED]", text)
    return re.sub(r"(?i)((?:api[_-]?key|token|password|secret)\s*[:=]\s*)[^,;\s]+",
                  r"\1[REDACTED]", text)[:500]


def build(findings, files, mode: str, error: bool = False) -> dict:
    """Keep Fix.old/new private even when a detector supplies a fix."""
    rows = []
    for f in sorted(findings, key=lambda x: (x.file, x.line, x.rule_id, x.severity)):
        rows.append({"rule_id": f.rule_id, "severity": f.severity, "file": f.file,
                     "line": f.line, "message": _message(f), "fix": None, "source": f.source})
    counts = dict(Counter(f["severity"] for f in rows))
    return {"schemaVersion": "rulecheck.report.v1", "mode": mode,
            "createdAtUtc": datetime.now(timezone.utc).isoformat(),
            "status": "ERROR" if error else ("BLOCK" if counts.get("BLOCK") else "PASS"),
            "files": list(files), "counts": counts, "findings": rows}


def output_path(root: Path, raw: str | Path, inputs=()) -> Path:
    candidate = Path(raw)
    if candidate.is_absolute():
        try:
            candidate = candidate.relative_to(root.resolve())
        except ValueError:
            raise InputError("report-outside-root") from None
    path, finding = safe_path(root, candidate.as_posix())
    if finding or path in inputs:
        raise InputError("unsafe-report-target")
    target = root / path
    if target.exists() and (not target.is_file() or target.stat().st_nlink > 1):
        raise InputError("linked-report-target")
    return target


def write(data: dict, json_path: Path, md_path: Path) -> None:
    if json_path == md_path:
        raise InputError("report-paths-collide")
    rows = ["# Rulecheck: " + data["status"], "", "Mode: " + data["mode"], "",
            "| Rule | Severity | File:line | Message |", "|---|---|---|---|"]
    for f in data["findings"]:
        cells = [f["rule_id"], f["severity"], f'{f["file"]}:{f["line"]}', f["message"]]
        rows.append("| " + " | ".join(str(c).replace("|", "\\|") for c in cells) + " |")
    for p in (json_path, md_path):
        p.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(data, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    md_path.write_text("\n".join(rows) + "\n", encoding="utf-8")
