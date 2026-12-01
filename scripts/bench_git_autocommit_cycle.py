"""Measure a verified local Git retry in disposable fixture repositories."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import tempfile
import time

from git_auto_commit_policy import CycleError, git, git_text, postimages, run, write_json
from test_git_auto_commit_orchestrator import make_repo, write

SCRIPTS = Path(__file__).resolve().parent
PATH = "scripts/candidate.py"
VERIFY = "scripts/verify_candidate.py"
WINDOW = "var/git-commit-window.flag"
MARKER = "var/interrupt-after-verify"
RUNNER = "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); runpy.run_path(sys.argv.pop(1),run_name='__main__')"
VERIFIER = """from datetime import datetime, timezone
import json
from pathlib import Path
path = Path("scripts/candidate.py")
assert compile(path.read_bytes(), str(path), "exec")
marker = Path("var/interrupt-after-verify")
if marker.exists():
    marker.unlink()
    Path("var/git-commit-window.flag").write_text(
        json.dumps({"openedAt": datetime.now(timezone.utc).isoformat(), "ttlMinutes": 5}),
        encoding="utf-8")
"""


def invoke(repo, script, receipt=None):
    args = [sys.executable, "-B", "-c", RUNNER, str(SCRIPTS), str(script),
            "--repo", str(repo), "--path", PATH, "--task-id", "fixture-benchmark",
            "--purpose", "Verify isolated Git cycle benchmark", "--json",
            "--verify-cmd", f'"{Path(sys.executable).as_posix()}" -B {VERIFY}']
    if receipt:
        args.extend(("--reuse-verify-receipt", receipt))
    completed = run(args, repo, timeout=90)
    return completed.returncode, json.loads(completed.stdout)


def measure(repo, script, reuse):
    make_repo(repo)
    write(repo, PATH, "candidate = 1\n")
    write(repo, VERIFY, VERIFIER)
    write(repo, MARKER, "open the fixture commit window once")
    expected = postimages(repo, [PATH])
    started = time.monotonic()
    first_code, first = invoke(repo, script)
    if (first_code, first.get("deferred"), [r["exit"] for r in first["verification"]]) != (
            2, "user-commit-window-open", [0]):
        raise CycleError("benchmark-interruption-did-not-reach-verified-guard")
    (repo / WINDOW).unlink()
    code, retry = invoke(repo, script, first["receipt"] if reuse else None)
    elapsed = round((time.monotonic() - started) * 1000)
    head = git_text(repo, "rev-parse", "--verify", "HEAD")
    changed = git_text(repo, "diff-tree", "--root", "--no-commit-id", "--name-only", "-r", head) if head else ""
    blob = git(repo, "show", f"{head}:{PATH}") if head else None
    hook = (repo / ".git/hook-evidence").is_file()
    valid = (code == 0 and retry.get("outcome") == "committed" and retry.get("committed") == head
             and changed == PATH and retry.get("postimages") == expected and hook
             and blob is not None and blob.returncode == 0 and sha256(blob.stdout).hexdigest() == expected[PATH])
    return {"elapsedMs": elapsed, "attempts": 2, "failures": int(first_code != 0) + int(not valid),
            "redundantVerifications": sum(not row.get("reused") for row in retry["verification"]),
            "validCommits": int(valid), "verificationReuse": retry.get("verificationReuse"),
            "firstExit": first_code, "retryExit": code}


def summarize(rows):
    attempts = sum(row["attempts"] for row in rows)
    failures = sum(row["failures"] for row in rows)
    return {"totalCycleElapsedMs": sum(row["elapsedMs"] for row in rows),
            "failureRatePct": round(100 * failures / attempts, 2),
            "redundantReverificationCount": sum(row["redundantVerifications"] for row in rows),
            "validCommitsProduced": sum(row["validCommits"] for row in rows), "trials": rows}


def benchmark(root, baseline, trials):
    if not re.fullmatch(r"[0-9a-f]{7,40}", baseline) or not 1 <= trials <= 10:
        raise CycleError("invalid-benchmark-input")
    source = git(root, "show", f"{baseline}:scripts/git_auto_commit_orchestrator.py")
    if source.returncode:
        raise CycleError("benchmark-baseline-unavailable")
    with tempfile.TemporaryDirectory(prefix="awx-git-cycle-bench-") as temp:
        directory = Path(temp)
        before = directory / "baseline-orchestrator.py"
        before.write_bytes(source.stdout)
        after = SCRIPTS / "git_auto_commit_orchestrator.py"
        arms = {"before": [], "after": []}
        for n in range(trials):
            for name in (("before", "after") if n % 2 == 0 else ("after", "before")):
                arms[name].append(measure(directory / f"{name}-{n}", before if name == "before" else after,
                                          reuse=name == "after"))
    report = {name: summarize(rows) for name, rows in arms.items()}
    ok = all(arm["validCommitsProduced"] == trials for arm in report.values())
    ok = ok and report["after"]["redundantReverificationCount"] == 0
    return {"schemaVersion": "awx.git-cycle-benchmark.v1", "outcome": "pass" if ok else "fail",
            "surface": "isolated-git-fixtures", "baselineRef": git_text(root, "rev-parse", baseline),
            "scenario": "Identical candidate and verifier. A one-shot commit window defers the first attempt after verification.",
            **report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-ref", required=True)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        report = benchmark(SCRIPTS.parent, args.baseline_ref, args.trials)
        write_json(args.output, report)
    except (CycleError, OSError, ValueError) as exc:
        print(json.dumps({"outcome": "fail", "reason": str(exc)}))
        return 2
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "trials"}
                      for k, v in report.items() if k in {"before", "after"}}))
    return 0 if report["outcome"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
