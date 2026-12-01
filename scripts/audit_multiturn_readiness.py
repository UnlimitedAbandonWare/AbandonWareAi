#!/usr/bin/env python3
"""Multi-turn integration readiness audit for devin-mt20 (read-only).

Summarizes, for each worker lane w01..wNN under a handoff directory:
  * whether the worker's result.json exists, parses, and its status/verdict
  * whether the brief's allowed-edit target files (Java/test/script) exist
  * acceptance pass counts reported by each worker

No writes, no secrets, no network. Secret-looking paths (.env, .secrets,
auth.json) are never opened; only existence is reported for explicit target
paths.

Usage:
    python -B scripts/audit_multiturn_readiness.py            # text table
    python -B scripts/audit_multiturn_readiness.py --json     # machine JSON
    python -B scripts/audit_multiturn_readiness.py --root PATH --handoff DIR
"""
import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ALLOWED_RE = re.compile(r"^\s*수정 허용\s*[:：]\s*(.+?)\s*$", re.M)
WORKER_DIR_RE = re.compile(r"^w(\d{2,})$")
BRIEF_RE = re.compile(r"PASTE_DEVIN_mt20-(w\d{2,})-.*\.txt$", re.I)
SECRET_NAME_RE = re.compile(r"(^|[\\/])(\.env|\.secrets|auth\.json|secret)", re.I)
RESULT_ARTIFACT_RE = re.compile(r"(^|[\\/])w\d{2,}[\\/]result\.(json|md)$", re.I)

SOURCE_KINDS = {
    ".java": "java",
    ".py": "script",
    ".ps1": "script",
    ".bat": "script",
    ".js": "script",
    ".ts": "script",
}

DEFAULT_HANDOFF = Path("data/agent-handoff/devin-mt20-20261125")


def project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def kind_of(rel: str) -> str:
    ext = Path(rel).suffix.lower()
    if ext == ".java":
        return "java-test" if re.match(r"src[\\/]test[\\/]", rel) else "java"
    return SOURCE_KINDS.get(ext, "other")


def parse_allowed_files(brief_path: Path):
    """Return the target (non-ledger) paths a brief permits editing."""
    try:
        text = brief_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    m = ALLOWED_RE.search(text)
    if not m:
        return []
    out = []
    for raw in m.group(1).split(","):
        rel = raw.strip().strip(".")
        if not rel or RESULT_ARTIFACT_RE.search(rel) or SECRET_NAME_RE.search(rel):
            continue
        out.append(rel)
    return out


def read_result(result_path: Path):
    """Summarize a worker result.json without leaking file contents."""
    info = {
        "present": result_path.is_file(),
        "parseOk": False,
        "status": None,
        "verdict": None,
        "acceptanceTotal": 0,
        "acceptancePass": 0,
        "acceptanceFail": 0,
        "acceptanceNotRun": 0,
    }
    if not info["present"]:
        return info
    try:
        data = json.loads(result_path.read_text(encoding="utf-8", errors="replace"))
        info["parseOk"] = True
        info["status"] = data.get("status")
        info["verdict"] = data.get("verdict")
        acc = data.get("acceptance") or []
        info["acceptanceTotal"] = len(acc)
        for item in acc:
            st = str(item.get("status", "")).upper()
            if st == "PASS":
                info["acceptancePass"] += 1
            elif st == "FAIL":
                info["acceptanceFail"] += 1
            else:
                info["acceptanceNotRun"] += 1
    except (OSError, json.JSONDecodeError, AttributeError):
        pass
    return info


def audit(root: Path, handoff: Path):
    handoff_abs = (root / handoff).resolve() if not handoff.is_absolute() else handoff
    briefs_dir = handoff_abs / "briefs"
    workers = sorted(
        {p.name for p in handoff_abs.iterdir() if p.is_dir() and WORKER_DIR_RE.match(p.name)}
        | {BRIEF_RE.match(p.name).group(1) for p in briefs_dir.glob("*.txt") if BRIEF_RE.match(p.name)}
    ) if handoff_abs.is_dir() else []

    rows = []
    missing_targets = []
    verdicts = {}
    for w in workers:
        brief = next(iter(sorted(briefs_dir.glob(f"PASTE_DEVIN_mt20-{w}-*.txt"))), None)
        targets = parse_allowed_files(brief) if brief else []
        trows = []
        for rel in targets:
            exists = (root / rel).is_file()
            if not exists:
                missing_targets.append(f"{w}:{rel}")
            trows.append({"path": rel, "kind": kind_of(rel), "exists": exists})
        res = read_result(handoff_abs / w / "result.json")
        verdict = res["verdict"] or res["status"] or ("MISSING" if not res["present"] else "INVALID")
        verdicts[verdict] = verdicts.get(verdict, 0) + 1
        rows.append({
            "worker": w,
            "brief": str(brief.relative_to(root)) if brief else None,
            "result": res,
            "verdict": verdict,
            "targets": trows,
            "allTargetsExist": all(t["exists"] for t in trows),
        })

    return {
        "tool": "audit_multiturn_readiness",
        "generatedUtc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "root": str(root),
        "handoffDir": str(handoff),
        "workers": rows,
        "summary": {
            "workerCount": len(rows),
            "resultJsonPresent": sum(1 for r in rows if r["result"]["present"]),
            "resultJsonParsed": sum(1 for r in rows if r["result"]["parseOk"]),
            "verdicts": verdicts,
            "targetCount": sum(len(r["targets"]) for r in rows),
            "missingTargets": missing_targets,
            "missingTargetCount": len(missing_targets),
        },
    }


def print_text(report: dict) -> None:
    s = report["summary"]
    print(f"handoff: {report['handoffDir']}  workers={s['workerCount']} "
          f"resultJson={s['resultJsonPresent']}/{s['workerCount']} parsed={s['resultJsonParsed']}")
    print(f"verdicts: {s['verdicts']}  targets={s['targetCount']} missing={s['missingTargetCount']}")
    for r in report["workers"]:
        t_bad = [t["path"] for t in r["targets"] if not t["exists"]]
        flag = f"  MISSING_TARGET={len(t_bad)}" if t_bad else ""
        print(f"{r['worker']}: verdict={r['verdict']} acc={r['result']['acceptancePass']}"
              f"/{r['result']['acceptanceTotal']} targets={len(r['targets'])}{flag}")
        for p in t_bad:
            print(f"    ! {p}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="devin-mt20 multi-turn readiness audit (read-only)")
    ap.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    ap.add_argument("--root", type=Path, default=project_root(), help="project root")
    ap.add_argument("--handoff", type=Path, default=DEFAULT_HANDOFF,
                    help="handoff dir (relative to --root or absolute)")
    ap.add_argument("--out", type=Path, default=None, help="optional file to write the JSON report")
    args = ap.parse_args(argv)

    report = audit(args.root.resolve(), args.handoff)
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(payload + "\n", encoding="utf-8")
    if args.json:
        print(payload)
    else:
        print_text(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
