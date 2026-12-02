"""Read-only ECONOMY-mode consistency guard (post-MAX-PUSH, 2026-10-11).

Verifies the mode SSOT (docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md) is not
contradicted by leftover MAX-PUSH wording or defaults:

  a) phrase scan over AGENTS.md, docs/agents-rules/*.md, .agents/skills/**/*.md
     and configs/*.{yaml,yml} — flags max-token / read-everything / ultra-as-
     default / unmarked MAX-PUSH / old spend-order wording. A line is exempt
     when it carries an ``economy-ok:<reason>`` marker or an explicit
     end/prohibition marker on the same line (``종료``/``ended`` for MAX-PUSH;
     ``금지``/``never``/``forbidden`` for ultra).
  b) codex_dispatch.ps1 default ``-Effort`` must be a light value
     (medium/low/minimal); a missing file or param is WARN, never FAIL.
  c) configs/agent-api-spend-guard.yaml ``agent_spend_order`` must equal
     SSOT section 3. A missing key is WARN (directive HOLD clause).

Prints ``RESULT PASS`` or ``RESULT FAIL`` plus ``file:line`` findings and
``WARN`` notes. Exit 0 on PASS, 2 on FAIL. Stdlib only; read-only; no secrets.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import io
if sys.stdout and hasattr(sys.stdout, "buffer"):
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    except Exception:
        pass
if sys.stderr and hasattr(sys.stderr, "buffer"):
    try:
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
    except Exception:
        pass
from pathlib import Path

SCHEMA = "awx.economy-mode-guard.v1"
SSOT = "docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md"
SPEND_YAML = "configs/agent-api-spend-guard.yaml"
EXPECTED_ORDER = ["devin_subscription", "external_paid_api", "codex_credits",
                  "free_tier", "local_ollama"]
LIGHT_EFFORTS = {"economy", "minimal", "low", "medium", ""}
DISPATCH_ENV = "DEMO1_CODEX_DISPATCH_PS1"

PATTERNS = [
    ("max-token-wording",
     re.compile(r"토큰\s*최대|토큰을\s*최대|최대한\s*깊게"),
     "max-token wording ended with MAX-PUSH"),
    ("read-everything",
     re.compile(r"끝까지\s*읽"),
     "read-everything wording ended with MAX-PUSH"),
    ("maxpush-ref",
     re.compile(r"\bmax[-_]push\b", re.IGNORECASE),
     "unmarked MAX-PUSH reference (allowed: 종료|ended|economy-ok:)"),
    ("ultra-effort",
     re.compile(r"\bultra\b", re.IGNORECASE),
     "ultra as an allowed effort level (allowed: 금지|never|forbidden|ended|종료)"),
    ("old-spend-order",
     re.compile(r"codex_credits\s*,\s*external_paid_api"),
     "pre-ECONOMY spend order (codex_credits first)"),
]
END_MARKERS = {
    "maxpush-ref": re.compile(r"종료|ended", re.IGNORECASE),
    "ultra-effort": re.compile(r"금지|never|forbidden|forbid|종료|ended", re.IGNORECASE),
}
ALLOW_MARKER = re.compile(r"economy-ok\s*:", re.IGNORECASE)


def iter_scope_files(root: Path):
    files = [root / "AGENTS.md"]
    files += sorted((root / "docs" / "agents-rules").glob("*.md"))
    files += sorted((root / ".agents" / "skills").rglob("*.md"))
    files += sorted((root / "configs").glob("*.yaml"))
    files += sorted((root / "configs").glob("*.yml"))
    for path in files:
        if path.is_file():
            yield path


def scan_phrases(root: Path) -> list[dict]:
    findings = []
    for path in iter_scope_files(root):
        rel = path.relative_to(root).as_posix()
        if rel == SSOT:
            continue
        try:
            lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        except OSError:
            continue
        for lineno, line in enumerate(lines, 1):
            if ALLOW_MARKER.search(line):
                continue
            for rule, pattern, why in PATTERNS:
                if not pattern.search(line):
                    continue
                end = END_MARKERS.get(rule)
                if end and end.search(line):
                    continue
                findings.append({"rule": rule, "file": rel, "line": lineno,
                                 "why": why, "text": line.strip()[:80]})
    return findings


def check_spend_order(root: Path) -> tuple[str, str]:
    path = root / SPEND_YAML
    if not path.is_file():
        return "WARN", f"{SPEND_YAML} missing"
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return "WARN", f"{SPEND_YAML} unreadable"
    match = re.search(r"(?m)^\s*agent_spend_order\s*:\s*\[([^\]]*)\]", text)
    if not match:
        return "WARN", "agent_spend_order key not found (HOLD clause: warn only)"
    order = [item.strip() for item in match.group(1).split(",") if item.strip()]
    if order != EXPECTED_ORDER:
        return "FAIL", f"{SPEND_YAML}: order {order} != ECONOMY SSOT {EXPECTED_ORDER}"
    return "PASS", "agent_spend_order matches ECONOMY SSOT"


def check_dispatch_effort(root: Path) -> tuple[str, str]:
    override = os.environ.get(DISPATCH_ENV, "").strip()
    if override:
        path = Path(override)
    else:
        home = os.environ.get("USERPROFILE") or str(Path.home())
        path = Path(home) / "grokbot-tools" / "codex-dispatch" / "codex_dispatch.ps1"
    if not path.is_file():
        return "WARN", f"codex_dispatch.ps1 not found at {path} (skipped)"
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return "WARN", f"{path} unreadable"
    match = re.search(r"\$Effort\s*=\s*['\"]?([A-Za-z-]+)['\"]?", text)
    if not match:
        return "WARN", f"{path}: no -Effort default found"
    effort = match.group(1).lower()
    if effort not in LIGHT_EFFORTS:
        return "FAIL", f"{path}: default -Effort={match.group(1)} (expected one of {sorted(LIGHT_EFFORTS)})"
    return "PASS", f"codex_dispatch default -Effort={match.group(1)}"


def run(root: Path) -> dict:
    findings = scan_phrases(root)
    warnings = []
    for name, check in (("spend-order", check_spend_order),
                        ("dispatch-effort", check_dispatch_effort)):
        status, detail = check(root)
        if status == "FAIL":
            findings.append({"rule": name, "file": detail.split(":")[0],
                             "line": 0, "why": detail, "text": ""})
        elif status == "WARN":
            warnings.append({"rule": name, "detail": detail})
    return {"schemaVersion": SCHEMA, "result": "FAIL" if findings else "PASS",
            "findings": findings, "warnings": warnings}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    args = parser.parse_args(argv)
    report = run(Path(args.root).resolve())
    for warn in report["warnings"]:
        print(f"WARN {warn['rule']} {warn['detail']}")
    for item in report["findings"]:
        loc = f"{item['file']}:{item['line']}" if item["line"] else item["file"]
        print(f"FAIL {item['rule']} {loc} {item['why']} | {item['text']}")
    print(f"RESULT {report['result']}")
    return 0 if report["result"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
