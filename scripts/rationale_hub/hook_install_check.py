"""Inspect rationale hook installation and recent note coverage without writing.

Usage: python -B scripts/rationale_hub/hook_install_check.py --root . --recent 5
Prints JSON; exit 0 = all checks pass, 1 = failed/unavailable checks, 2 = usage error.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess

HOOK_NAMES = ("post-commit", "pre-commit", "pre-push")
NOTES_REF = "refs/notes/rationale"


def _command(argv: list[str], root: Path):
    # These are local read-only commands; suppress optional Git lock acquisition.
    env = os.environ.copy()
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    try:
        return subprocess.run(argv, cwd=root, env=env, capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _find_sh(git: str) -> str | None:
    if os.name == "nt":
        # Prefer the shell shipped with the Git executable actually being checked.
        for ancestor in list(Path(git).resolve().parents)[:3]:
            candidate = ancestor / "usr/bin/sh.exe"
            if candidate.is_file():
                return str(candidate)
    return shutil.which("sh")


def _hook_checks(root: Path, sh: str | None) -> dict:
    checks = {}
    for name in HOOK_NAMES:
        path = root / ".githooks" / name
        exists = path.is_file()
        item = {"exists": exists, "syntax": "NOT_RUN"}
        if exists and sh:
            # -n parses only: never invoke pre-commit guards or pre-push publication.
            result = _command([sh, "-n", str(path)], root)
            if result is not None:
                item["syntax"] = "PASS" if result.returncode == 0 else "FAIL"
        checks[name] = item
    return checks


def _note_checks(root: Path, git: str, recent: int) -> dict:
    summary = {"status": "NOT_RUN", "checked": 0, "noted": 0, "missing": 0,
               "commits": []}
    history = _command([git, "log", f"--max-count={recent}", "--format=%H"], root)
    notes = _command([git, "notes", "--ref", NOTES_REF, "list"], root)
    if history is None or notes is None or history.returncode or notes.returncode:
        return summary
    # Inspect object IDs only; note bodies and private commit messages stay private.
    noted = {fields[1] for line in notes.stdout.decode("ascii", "replace").splitlines()
             if len(fields := line.split()) == 2}
    commits = history.stdout.decode("ascii", "replace").splitlines()
    summary["commits"] = [{"commit": sha[:12], "hasNote": sha in noted} for sha in commits]
    summary["checked"] = len(commits)
    summary["noted"] = sum(sha in noted for sha in commits)
    summary["missing"] = len(commits) - summary["noted"]
    summary["status"] = "PASS" if commits and not summary["missing"] else "FAIL"
    return summary


def check_install(root: Path, recent: int = 5) -> dict:
    """Return settings, shell syntax, and note coverage using local reads only."""
    if not 1 <= recent <= 100:
        raise ValueError("recent must be between 1 and 100")
    result = {"schemaVersion": 1, "ok": False,
              "hooksPath": {"expected": ".githooks", "matches": False},
              "hooks": {}, "recentCommits": {"status": "NOT_RUN"}}
    git = shutil.which("git")
    if not git:
        result["reason"] = "git-unavailable"
        return result
    root = Path(root).resolve()
    top = _command([git, "rev-parse", "--show-toplevel"], root)
    if top is None or top.returncode:
        result["reason"] = "not-a-git-repository"
        return result
    root = Path(os.fsdecode(top.stdout).strip())
    hooks_path = _command([git, "config", "--get", "core.hooksPath"], root)
    result["hooksPath"]["matches"] = bool(
        hooks_path is not None and hooks_path.returncode == 0
        and hooks_path.stdout.strip() == b".githooks")
    sh = _find_sh(git)
    result["syntaxEngine"] = ("git-for-windows-sh" if os.name == "nt" else "sh") if sh else None
    result["hooks"] = _hook_checks(root, sh)
    result["recentCommits"] = _note_checks(root, git, recent)
    result["ok"] = (result["hooksPath"]["matches"]
                    and all(h["exists"] and h["syntax"] == "PASS"
                            for h in result["hooks"].values())
                    and result["recentCommits"]["status"] == "PASS")
    return result


def main(argv: list[str] | None = None) -> int:
    """Print one redacted JSON result for the selected repository."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--recent", type=int, choices=range(1, 101), default=5,
                        metavar="1..100")
    args = parser.parse_args(argv)
    result = check_install(args.root, args.recent)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
