"""Regression test: friction-stability of wiki_lint and selfask_triad (d1).

Verifies both tools execute cleanly without permission or missing-IO errors.
Run: python -B tests/test_friction_stability_d1.py -> exit 0 on success.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
TIMEOUT = 90

# Exception/missing-IO signatures that must never appear in tool output.
FRICTION = re.compile(
    r"Traceback \(most recent call last\)|PermissionError|FileNotFoundError|"
    r"Permission denied|Access is denied|\[Errno 13\]|\[Errno 2\]",
    re.IGNORECASE)

_failures: list[str] = []


def run(script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", script, *args],
        cwd=str(ROOT), capture_output=True, text=True, timeout=TIMEOUT)


def check(name: str, proc: subprocess.CompletedProcess, want_rc: int | set[int],
          parse_json: bool = True) -> dict:
    allowed = {want_rc} if isinstance(want_rc, int) else want_rc
    blob = f"{proc.stdout}\n{proc.stderr}"
    if proc.returncode not in allowed:
        _failures.append(f"{name}: exit {proc.returncode} not in {sorted(allowed)}")
    for hit in FRICTION.findall(blob):
        _failures.append(f"{name}: friction signature {hit!r} in output")
    if not parse_json:
        return {}
    try:
        # JSON payload is the first stdout line; stderr may carry a verdict note.
        return json.loads(proc.stdout.splitlines()[0])
    except (IndexError, json.JSONDecodeError) as exc:
        _failures.append(f"{name}: stdout JSON unreadable ({exc})")
        return {}


def expect(payload: dict, name: str, **kv) -> None:
    for key, want in kv.items():
        if payload.get(key) != want:
            _failures.append(f"{name}: {key}={payload.get(key)!r} want {want!r}")


def main() -> int:
    # 1. wiki_lint must lint docs/wiki cleanly -> PASS, exit 0.
    payload = check("wiki_lint", run("scripts/wiki_lint.py"), 0)
    expect(payload, "wiki_lint", status="PASS")

    # 2. selfask_triad offline paths: rewrite and run with mode OFF (no adapter).
    q = "d1 friction stability regression"
    p = check("triad.rewrite", run("scripts/selfask_triad.py", "rewrite",
              "--question", q, "--mode", "OFF",
              "--paths", "scripts/wiki_lint.py"), 0)
    expect(p, "triad.rewrite", action="rewrite", bypass="mode_off")

    p = check("triad.run", run("scripts/selfask_triad.py", "run",
              "--question", q, "--mode", "OFF"), 0)
    expect(p, "triad.run", action="run", dispatchCount=0)

    # 3. packet writes three role prompts into a scratch dir (no repo writes).
    with tempfile.TemporaryDirectory(prefix="triad-packet-") as tmp:
        p = check("triad.packet", run("scripts/selfask_triad.py", "packet",
                  "--question", q, "--out", tmp), 0)
        expect(p, "triad.packet", action="packet")
        for role in ("definer", "aliaser", "challenger"):
            target = p.get("files", {}).get(role)
            if not target or not Path(target).is_file():
                _failures.append(f"triad.packet: missing prompt file for {role}")

    # 4. judge on all-NOT_RUN branches -> HOLD verdict (exit 4 is a verdict,
    #    not an I/O failure); proves the judge path runs without file errors.
    p = check("triad.judge", run("scripts/selfask_triad.py", "judge",
              "NOT_RUN", "NOT_RUN", "NOT_RUN", "--root", "."), {4})
    expect(p, "triad.judge", action="judge", verdict="HOLD")

    for failure in _failures:
        print(f"FAIL {failure}")
    print(f"friction-stability d1: {'PASS' if not _failures else 'FAIL'} "
          f"checks=5 failures={len(_failures)}")
    return 0 if not _failures else 1


if __name__ == "__main__":
    sys.exit(main())
