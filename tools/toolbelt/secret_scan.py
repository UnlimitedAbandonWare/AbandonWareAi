"""Gitleaks adapter: emit rule/file/line counts; never return matches."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent


def project_finding(row):
    return {"rule": row.get("RuleID"), "file": row.get("File"), "line": row.get("StartLine")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--staged", action="store_true")
    ap.add_argument("--path", type=Path)
    args = ap.parse_args()
    if not args.staged and not args.path:
        ap.error("choose --staged or one explicit non-sensitive --path")
    if args.path:
        if any(p.lower() in (".secrets", ".auth") or p.lower().startswith(".env") for p in args.path.parts):
            ap.error("sensitive scan target refused")
    with tempfile.TemporaryDirectory(prefix="tb-gitleaks-") as tmp:
        report = Path(tmp) / "redacted.json"
        command = [str(HERE / ".runtime/gitleaks.exe"), "git" if args.staged else "dir",
                   *(["--staged"] if args.staged else [str(args.path)]),
                   "--redact=100", "--no-banner", "--report-format=json", f"--report-path={report}"]
        result = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        findings = json.loads(report.read_text(encoding="utf-8")) if report.exists() else []
        print(json.dumps({"status": "PASS" if result.returncode == 0 else "FINDINGS" if result.returncode == 1 else "FAIL",
                          "exit": result.returncode, "count": len(findings),
                          "findings": [project_finding(r) for r in findings]}))
        return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
