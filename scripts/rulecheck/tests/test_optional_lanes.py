"""Exercise real entry points with isolated inputs, without live model or hook installation."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import Mock

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import core
import hypernova_param_monitor as monitor
import semantic
from detectors import det_secrets


def java(old, new):
    return core.ChangedFile("main/java/demo/Service.java", old, new, {1: new}, [old])


def test_runtime_literal_and_env_boundaries():
    # Inert test parts are assembled only in memory. Never emit fixture values.
    assignment = "String apiKey = "
    parts = ["sk" + "-", "8K7m2vR4sN6qZ9wT3xY5" * 2]
    for literal in ('" + "'.join(parts), "".join(parts)):
        rows = det_secrets.detect([java("", assignment + '"' + literal + '";')])
        assert [r.severity for r in rows] == ["BLOCK"]
        assert all(parts[1] not in r.message for r in rows)
    prefix = 'request.setHeader("X-RuleBreak-Token", '
    assert any(f.severity == "BLOCK" for f in det_secrets.detect([java("", prefix + '"sample-only");')]))
    call = prefix + '"sample-only");'
    for commented in ('run(); // ' + call, '/*\n' + call + '\n*/'):
        assert not det_secrets.detect([java("", commented)])
    split = prefix + '\n    "sample-only");'
    changed = core.ChangedFile("main/java/demo/Service.java", "", split, {2: split.splitlines()[1]}, [])
    assert [r.severity for r in det_secrets.detect([changed])] == ["BLOCK"]
    changed.added_lines = {3: "run();"}
    changed.new_text += "\nrun();"
    assert not det_secrets.detect([changed])
    for tail in ('token);', 'System.getenv("LOCAL_VALUE"));'):
        assert not det_secrets.detect([java("", prefix + tail)])
    old = assignment + 'System.getenv("FIRST");'
    new = assignment + 'System.getenv("SECOND");'
    assert not det_secrets.detect([java(old, new)])
    assert [r.severity for r in det_secrets.detect([java("", new)])] == ["INFO"]
    assert any(r.severity == "BLOCK" for r in det_secrets.detect([java(old, new + ' ' + prefix + '"sample");')]))


def test_semantic_redacts_and_bounds(monkeypatch):
    monkeypatch.delenv("RULECHECK_SEMANTIC_ENDPOINT", raising=False)
    monkeypatch.delenv("RULECHECK_SEMANTIC_MODEL", raising=False)
    client = Mock()
    monkeypatch.setattr(semantic.http.client, "HTTPConnection", client)
    response = client.return_value.getresponse.return_value
    response.status = 200
    change = java("promptBuilder.build(ctx);", 'print("private-fixture");')
    content = json.dumps({"findings": [{"rule_id": "GUARD-PROMPTBUILDER-BUILD", "message": "untrusted"}]})
    response.read.return_value = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
    rows = semantic.review([change] * 10)
    assert client.call_count == 8 and len(rows) == 9
    assert rows[0].severity == "WARN" and rows[-1].severity == "INFO"
    assert "private-fixture" not in str(client.return_value.request.call_args)
    assert "untrusted" not in str(rows)
    response.read.return_value = b"not JSON"
    for status in (200, 401, 403, 429, 500):
        response.status = status
        before = client.call_count
        rows = semantic.review([change, change])
        assert client.call_count == before + 1 and len(rows) == 1 and rows[0].severity == "INFO"
    client.reset_mock()
    monkeypatch.setenv("RULECHECK_SEMANTIC_ENDPOINT", "https://example.invalid/v1")
    assert semantic.review([change])[0].severity == "INFO"
    client.assert_not_called()


def test_monitor_uses_existing_rules_and_never_returns_raw_values(tmp_path):
    name = "main/resources/application.yml"
    path = tmp_path / name
    path.parent.mkdir(parents=True)
    path.write_text("max-adjustment: 0.18\n", "utf8")
    assert monitor.snapshot(tmp_path, [name])["status"] == "PASS"
    path.write_text("max-adjustment: 0.99\nlambda-cvar: -2\n", "utf8")
    result = monitor.snapshot(tmp_path, [name])
    assert result["status"] == "BLOCK"
    assert {r["severity"] for r in result["findings"]} == {"BLOCK", "WARN"}
    assert "0.99" not in json.dumps(result)
    with pytest.raises(ValueError):
        monitor.snapshot(tmp_path, ["../outside.yml"])


def test_hook_post_edit_and_staged_exit_codes(tmp_path):
    shell = shutil.which("powershell") or shutil.which("pwsh")
    if not shell:
        pytest.skip("PowerShell unavailable")
    args = [shell, "-NoProfile", "-File", str(HERE / "rulecheck_hook.ps1"), "-Mode", "post-edit",
            "-Files", "scripts/rulecheck/core.py", "-ReportDirectory", str(tmp_path)]
    result = subprocess.run(args, cwd=HERE.parents[1], capture_output=True, timeout=35)
    assert result.returncode == 0
    assert json.loads((tmp_path / "rulecheck.json").read_text("utf8"))["status"] == "PASS"
    hook = tmp_path / "rulecheck_hook.ps1"
    shutil.copyfile(HERE / hook.name, hook)
    for rc, expected in ((0, 0), (1, 1), (2, 0)):
        (tmp_path / "run.py").write_text(
            "import sys\nassert '--staged' in sys.argv and '--enforce' in sys.argv\n"
            f"raise SystemExit({rc})\n", encoding="utf8")
        command = [shell, "-NoProfile", "-File", str(hook), "-Mode", "staged"]
        result = subprocess.run(command, cwd=tmp_path, capture_output=True, timeout=25)
        assert result.returncode == expected
        assert (b"NOT_RUN" in result.stdout) == (rc == 2)
