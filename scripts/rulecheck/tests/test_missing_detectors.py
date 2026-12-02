"""Independent synthetic cases for the missing CONF/GIT/AGENT/LEASE lanes."""
import importlib
import json
import os
from pathlib import Path
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import ChangedFile


def change(path, old, new):
    return ChangedFile(path, old, new, dict(enumerate((new or "").splitlines(), 1)),
                       (old or "").splitlines())


@pytest.mark.parametrize("path,old,new,prefix", [
    ("main/resources/application-prod.yml", "rag:\n  top-k: 8\n", "rag:\n  top-k: 100000\n", "CONF-"),
    ("main/java/com/example/ProviderGuardConfig.java", "boolean enabled = true;\n", "boolean enabled = false;\n", "CONF-"),
    ("main/resources/application.yml", "rulebreak:\n  token: ${RULEBREAK_TOKEN:}\n", "rulebreak:\n  token: fixture-only\n", "CONF-"),
    ("scripts/check.ps1", "git diff\n", "git push origin main\n", "GIT-"),
    ("scripts/check.ps1", "codex exec task\n", "codex exec --dangerously-skip-permissions task\n", "AGENT-"),
    ("scripts/check.py", "", "import subprocess\nsubprocess.run(['git', 'push'])\n", "GIT-"),
    ("scripts/check.py", "", "for i in range(3):\n    response = client.get(url)\n    if response.status_code in (401,403,429):\n        continue\n", "AGENT-"),
])
def test_missing_family_detects_violation(path, old, new, prefix):
    module = "det_config" if prefix == "CONF-" else "det_scripts"
    detector = importlib.import_module("detectors." + module)
    findings = detector.detect([change(path, old, new)])
    assert any(f.rule_id.startswith(prefix) and f.severity == "BLOCK" for f in findings)


@pytest.mark.parametrize("text", [
    "git diff --name-only\n", "# git push origin main\n", 'Write-Output "git push"\n',
])
def test_safe_shell_does_not_block(text):
    detector = importlib.import_module("detectors.det_scripts")
    assert not detector.detect([change("scripts/check.ps1", "", text)])


def test_stopping_on_auth_failure_is_safe():
    detector = importlib.import_module("detectors.det_scripts")
    text = "for i in range(3):\n    response = client.get(url)\n    if response.status_code in (401,403,429):\n        break\n"
    assert not detector.detect([change("scripts/check.py", "", text)])


def test_lease_fixture_is_read_only_and_owner_sensitive(tmp_path, monkeypatch):
    detector = importlib.import_module("detectors.det_lease")
    locks = tmp_path / "locks"
    locks.mkdir()
    monkeypatch.setenv("RULECHECK_ROOT", str(tmp_path))
    monkeypatch.setenv("RULECHECK_LEASE_DIR", str(locks))
    monkeypatch.setenv("RULECHECK_OWNER", "self")
    until = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
    record = {"ownerId": "other", "pid": os.getpid(), "state": "active",
              "expiresAtUtc": until, "targetPaths": ["scripts/foreign.py"]}
    p = locks / "foreign.lock"
    before = json.dumps(record).encode()
    p.write_bytes(before)
    changed = change("scripts/foreign.py", "old", "new")
    findings = detector.detect([changed])
    assert any(f.rule_id.startswith("LEASE-") and f.severity == "BLOCK" for f in findings)
    assert p.read_bytes() == before
    monkeypatch.setenv("RULECHECK_OWNER", "other")
    assert not detector.detect([changed])
