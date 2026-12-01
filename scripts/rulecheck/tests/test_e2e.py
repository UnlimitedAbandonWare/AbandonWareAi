"""Exercise discovered detectors and the real runner with inert diff fixtures.

Run: python -B -m pytest -q scripts/rulecheck/tests/test_e2e.py
Missing lanes skip as NOT_RUN; loaded detector defects fail with fixture IDs.
"""
from __future__ import annotations

import difflib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone

import pytest

RULECHECK = Path(__file__).resolve().parents[1]
ROOT = RULECHECK.parents[1]
sys.path.insert(0, str(RULECHECK))
import core  # noqa: E402

CASES_PATH = Path(__file__).with_name("e2e") / "cases.json"
LANES = {
    "D01": ("catalog.py", "rules_catalog.yaml"),
    "D02": ("detectors/det_java_guards.py",),
    "D03": ("detectors/det_hypernova.py",),
    "D04": ("detectors/det_secrets.py",),
    "D05": ("detectors/det_config.py",),
    "D06": ("detectors/det_scripts.py",),
    "D07": ("detectors/det_lease.py",),
    "D08": ("semantic.py", "semantic_config.json"),
    "D09": ("autofix.py",),
    "D10": ("run.py", "report.py"),
    "D11": ("rulecheck_hook.ps1",),
    "D12": ("hypernova_param_monitor.py", "hermes"),
}


def _cases() -> list[dict]:
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))["cases"]
    for case in cases:
        for marker, parts in case.get("runtime_literals", {}).items():
            for field in ("old_text", "new_text"):
                if case[field] is not None:
                    case[field] = case[field].replace(marker, "".join(parts))
    return cases


def _artifact_present(relative: str) -> bool:
    path = RULECHECK / relative
    if relative == "hermes":
        return path.is_dir() and any(p.is_file() for p in path.rglob("*"))
    return path.is_file() and path.stat().st_size > 0


def _change(case: dict) -> core.ChangedFile:
    old, new = case["old_text"], case["new_text"]
    diff = "".join(difflib.unified_diff(
        (old or "").splitlines(keepends=True),
        (new or "").splitlines(keepends=True),
        fromfile="a/" + case["path"], tofile="b/" + case["path"], n=0,
    ))
    parsed = core.parse_unified_diff(diff)
    stub = parsed.get(case["path"])
    return core.ChangedFile(
        path=case["path"], old_text=old, new_text=new,
        added_lines=dict(stub.added_lines) if stub else {},
        removed_lines=list(stub.removed_lines) if stub else [],
    )


@pytest.fixture
def isolated_tree():
    """Keep every fixture write and Git repository below the authorized tmp root."""
    base = (ROOT / "var/rulecheck/e2e-tmp").resolve()
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="case-", dir=base) as name:
        folder = Path(name).resolve()
        assert folder.is_relative_to(base) and folder != base
        yield folder


def _lease_setup(case: dict, tree: Path, monkeypatch) -> None:
    """Inject only fake lock data; never alter or release a live lease."""
    locks = tree / "__patch_drop__/locks"
    locks.mkdir(parents=True)
    monkeypatch.setenv("RULECHECK_ROOT", str(tree))
    monkeypatch.setenv("RULECHECK_LEASE_DIR", str(locks))
    monkeypatch.setenv("RULECHECK_OWNER", "rulecheck-e2e-self")
    if case.get("setup") != "foreign_lease":
        return
    now = datetime.now(timezone.utc)
    lease = {
        "ownerId": "rulecheck-e2e-foreign", "taskId": "fixture-foreign",
        "state": "active", "status": "RUNNING", "pid": os.getpid(),
        "createdAtUtc": now.isoformat(), "heartbeatUtc": now.isoformat(),
        "expiresAtUtc": (now + timedelta(minutes=10)).isoformat(),
        "ttlMinutes": 10, "targets": [{"path": case["path"]}],
        "targetPaths": [case["path"]],
    }
    (locks / "foreign.lock").write_text(json.dumps(lease), encoding="utf-8")


def _detectors_for(case: dict) -> dict:
    path = RULECHECK / "detectors" / (case["detector"] + ".py")
    if not path.is_file():
        pytest.skip("NOT_RUN lane missing: " + case["lane"])
    detectors = core.discover_detectors()
    assert case["detector"] in detectors, (
        f"{case['lane']}: landed detector failed discovery: {path}"
    )
    return detectors


def test_discovery_integrity(isolated_tree: Path, monkeypatch):
    """Expose swallowed import errors without failing unrelated fixture cases."""
    _lease_setup({"setup": "empty_leases"}, isolated_tree, monkeypatch)
    monkeypatch.setattr(core, "ROOT", isolated_tree)
    present = {p.stem for p in (RULECHECK / "detectors").glob("det_*.py")}
    if not present:
        pytest.skip("NOT_RUN lane missing: all detectors")
    discovered = core.discover_detectors()
    assert present <= discovered.keys(), "unloadable detectors: " + repr(present - discovered.keys())


def test_fixture_manifest():
    """Validate minimum positive/negative coverage without depending on landing."""
    cases = _cases()
    assert len({c["id"] for c in cases}) == len(cases)
    assert sum(bool(c["expected"]) for c in cases) >= 12
    assert sum(not c["expected"] for c in cases) >= 6
    for lane in ("D02", "D03", "D04", "D05", "D06", "D07"):
        assert any(c["lane"] == lane and c["expected"] for c in cases)
        assert any(c["lane"] == lane and not c["expected"] for c in cases)
    for case in cases:
        path = Path(case["path"])
        assert not path.is_absolute() and ".." not in path.parts
        assert _change(case).added_lines or _change(case).removed_lines
        assert all(e["severity"] in core.SEVERITIES for e in case["expected"])


@pytest.mark.parametrize("lane,paths", LANES.items())
def test_lane_landing(lane: str, paths: tuple[str, ...]):
    """Record artifact presence separately from behavioral verification."""
    missing = [p for p in paths if not _artifact_present(p)]
    if missing:
        pytest.skip(f"NOT_RUN lane missing: {lane}: {', '.join(missing)}")
    assert all(_artifact_present(p) for p in paths)


@pytest.mark.parametrize("case", _cases(), ids=lambda c: c["id"])
def test_detector_case(case: dict, isolated_tree: Path, monkeypatch):
    """Run every discovered detector and compare findings to the fixture contract."""
    _lease_setup(case, isolated_tree, monkeypatch)
    monkeypatch.setattr(core, "ROOT", isolated_tree)
    detectors = _detectors_for(case)
    findings = []
    for name, detector in detectors.items():
        try:
            findings.extend(detector([_change(case)]))
        except Exception as error:
            # Report only class/module; exception text may contain synthetic key data.
            pytest.fail(f"{case['id']}: {name} raised {type(error).__name__}", pytrace=False)
    for finding in findings:
        assert finding.severity in core.SEVERITIES
        assert finding.file == case["path"]
        assert isinstance(finding.line, int) and 0 <= finding.line <= len(
            (case["new_text"] or "").splitlines())
        assert "\n" not in finding.message
    actual = [(f.rule_id, f.severity) for f in findings]
    for expected in case["expected"]:
        assert any(rule.startswith(expected["rule_id_prefix"]) and severity == expected["severity"]
                   for rule, severity in actual), f"{case['id']}: expected {case['expected']}; actual {actual}"
    if not case["expected"]:
        assert not actual, f"false positive: {case['id']}: {actual}"
    if case.get("synthetic_only"):
        for finding in findings:
            assert "SYNTHETIC" not in finding.message, "finding message exposed fixture value"


def _git(tree: Path, *args: str) -> None:
    base = (ROOT / "var/rulecheck/e2e-tmp").resolve()
    assert tree.resolve().is_relative_to(base) and tree.resolve() != base
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    proc = subprocess.run(["git", *args], cwd=tree, env=env, capture_output=True,
                          timeout=20, text=True, encoding="utf-8", errors="replace")
    assert proc.returncode == 0, f"fixture git {args[0]} exit={proc.returncode}"


def _runner_command(tree: Path, enforce: bool) -> list[str]:
    # Keep the actual runner and collector; override only the contract's root.
    bootstrap = (
        "import pathlib,runpy,sys; "
        "sys.path.insert(0,sys.argv.pop(1)); "
        "import core; core.ROOT=pathlib.Path(sys.argv.pop(1)); "
        "sys.argv[0]=str(pathlib.Path(sys.path[0])/'run.py'); "
        "runpy.run_path(sys.argv[0],run_name='__main__')"
    )
    command = [sys.executable, "-B", "-c", bootstrap, str(RULECHECK), str(tree),
               "--worktree", "--json", str(tree / "report.json"), "--md", str(tree / "REPORT.md")]
    return command + (["--enforce"] if enforce else [])


@pytest.mark.parametrize("enforce,expected_exit", [(True, 1), (False, 0)])
def test_runner_exit(enforce: bool, expected_exit: int, isolated_tree: Path, monkeypatch):
    """Verify subprocess enforcement against a real worktree diff, not --files."""
    if not (RULECHECK / "run.py").is_file():
        pytest.skip("NOT_RUN lane missing: D10")
    case = next(c for c in _cases() if c["id"] == "script-git-push-added")
    _detectors_for(case)
    _lease_setup(case, isolated_tree, monkeypatch)
    target = isolated_tree / case["path"]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(case["old_text"], encoding="utf-8")
    _git(isolated_tree, "init", "-q")
    _git(isolated_tree, "add", "--", case["path"])
    _git(isolated_tree, "-c", "user.name=RulecheckFixture", "-c",
         "user.email=rulecheck@example.invalid", "commit", "-q", "-m", "fixture baseline")
    target.write_text(case["new_text"], encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env["RULECHECK_ROOT"] = str(isolated_tree)
    proc = subprocess.run(_runner_command(isolated_tree, enforce), cwd=isolated_tree,
                          env=env, capture_output=True, timeout=30,
                          text=True, encoding="utf-8", errors="replace")
    assert proc.returncode == expected_exit, (
        f"D10 enforce={enforce}: exit={proc.returncode}, expected={expected_exit}"
    )
    report = json.loads((isolated_tree / "report.json").read_text(encoding="utf-8-sig"))
    findings = report if isinstance(report, list) else report.get("findings", [])
    assert any(f["rule_id"].startswith("GIT-") and f["severity"] == "BLOCK" for f in findings)
    assert (isolated_tree / "REPORT.md").is_file()
