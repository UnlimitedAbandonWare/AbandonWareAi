"""Offline runner contract and input-boundary regression tests.

Run: python -B -m pytest -q scripts/rulecheck/tests/test_runner.py
     python -B -m unittest scripts/rulecheck/tests/test_runner.py
"""
import contextlib
import importlib
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))


@pytest.fixture
def runner(tmp_path, monkeypatch):
    module = importlib.import_module("run")
    monkeypatch.setattr(module.core, "ROOT", tmp_path)
    monkeypatch.setenv("RULECHECK_ROOT", str(tmp_path))
    monkeypatch.setenv("RULECHECK_LEASE_DIR", str(tmp_path / "locks"))
    monkeypatch.setenv("RULECHECK_OWNER", "fixture-self")
    monkeypatch.setattr(socket, "socket", lambda *a, **kw: pytest.fail("network forbidden"))
    return module


def invoke(runner, tmp_path, text, *flags, name="scripts/check.ps1"):
    target = tmp_path / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    report = tmp_path / "report.json"
    md = tmp_path / "REPORT.md"
    code = runner.main(["--files", name, "--json", str(report), "--md", str(md), *flags])
    return code, json.loads(report.read_text(encoding="utf-8")), md.read_text(encoding="utf-8")


def test_broken_active_skill_paths_block_only_new_regressions(runner, tmp_path):
    index = ".agents/skills-intent-index.yaml"
    old = "fallback:\n  primary_skill: legacy-missing\nauto_promote:\n  invariant_guards: [guard]\n"
    index_file = tmp_path / index
    index_file.parent.mkdir()
    index_file.write_text(old, encoding="utf-8")
    guard = ".agents/skills/guard/SKILL.md"
    sibling = ".agents/skills/unrelated/SKILL.md"
    changed = runner.collection.changed_file

    def blocks(*changes):
        findings, failed = runner._detect(list(changes), tmp_path)
        assert not failed
        return [f for f in findings if f.rule_id == "AGENT-ACTIVE-SKILL-PATH"]

    assert not blocks(changed("scripts/example.py", None, "pass\n"))
    assert not blocks(changed(sibling, "# before", "# after"))
    assert not blocks(changed(index, old, old + "# wording only\n"))
    broken = blocks(changed(guard, "# guard", None))
    assert len(broken) == 1 and broken[0].severity == "BLOCK" and broken[0].file == guard
    assert blocks(changed(guard, "# guard", "---\nredirect: new-missing\n---\n"))
    assert blocks(changed(index, old, old.replace("legacy-missing", "new-missing")))


def test_safe_file_passes_offline(runner, tmp_path):
    code, report, md = invoke(runner, tmp_path, "git diff --name-only\n", "--enforce")
    assert code == 0
    assert report["status"] == "PASS"
    assert not any(f["severity"] == "BLOCK" for f in report["findings"])
    assert "PASS" in md


@pytest.mark.parametrize("enforce,expected", [(False, 0), (True, 1)])
def test_block_and_exit_are_separate(runner, tmp_path, enforce, expected):
    flags = ["--enforce"] if enforce else []
    code, report, md = invoke(runner, tmp_path, "git push origin main\n", *flags)
    assert code == expected
    assert report["status"] == "BLOCK"
    assert any(f["rule_id"].startswith("GIT-") for f in report["findings"])
    assert "BLOCK" in md


@pytest.mark.parametrize("name", [".env", ".env.shared", ".secrets/key", "auth.json", "tokens.json"])
def test_secret_path_blocked_before_any_read(runner, tmp_path, monkeypatch, name):
    original = Path.read_text
    touched = []

    def observe(path, *args, **kwargs):
        if path == tmp_path / name:
            touched.append(path)
            pytest.fail("secret input was opened")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", observe)
    out = tmp_path / "report.json"
    code = runner.main(["--files", name, "--json", str(out), "--enforce"])
    data = json.loads(original(out, encoding="utf-8"))
    assert code == 1
    assert not touched
    assert any(f["rule_id"] == "SECRET-NO-SECRET-FILES" for f in data["findings"])


def test_missing_input_is_error_not_clean_pass(runner, tmp_path):
    assert runner.main(["--files", "missing.py"]) == 2


def test_outside_input_never_opened(runner, tmp_path, monkeypatch):
    code = runner.main(["--files", "../outside.py", "--enforce"])
    assert code == 1


def test_reports_do_not_serialize_secret_fix_payload(runner, tmp_path, monkeypatch, capsys):
    value = "fixture-private-" + "Z" * 40
    finding = runner.core.Finding("SECRET-TEST", "BLOCK", "scripts/check.ps1", 1,
                                  'api_key="' + value + '"',
                                  runner.core.Fix("replace_line", 1, value, "safe"))
    detectors = runner.core.discover_detectors()
    detectors["det_test"] = lambda c: [finding]
    monkeypatch.setattr(runner.core, "discover_detectors", lambda: detectors)
    code, report, md = invoke(runner, tmp_path, "Write-Output 'safe'\n", "--enforce")
    assert code == 1
    assert value not in json.dumps(report) + md + capsys.readouterr().out
    assert report["findings"][0]["fix"] is None


def test_broken_detector_is_error(runner, tmp_path, monkeypatch):
    def fail(changes):
        raise RuntimeError("fixture private exception text")
    detectors = runner.core.discover_detectors()
    detectors["det_test"] = fail
    monkeypatch.setattr(runner.core, "discover_detectors", lambda: detectors)
    code, report, _ = invoke(runner, tmp_path, "Write-Output 'safe'\n")
    assert code == 2
    assert report["status"] == "ERROR"
    assert "fixture private exception text" not in json.dumps(report)


def test_staged_uses_index_and_handles_deletion(runner, tmp_path, monkeypatch):
    collection = importlib.import_module("collection")
    calls = []
    def git(root, args):
        calls.append(args)
        if args[0] == "diff":
            return "M\0scripts/check.ps1\0D\0main/java/Gate.java\0"
        if args == ["show", "HEAD:scripts/check.ps1"]:
            return "git diff\n"
        if args == ["show", ":scripts/check.ps1"]:
            return "git push origin main\n"
        if args == ["show", "HEAD:main/java/Gate.java"]:
            return "citationGate.check(answer);\n"
        pytest.fail("unexpected Git read: " + repr(args))
    monkeypatch.setattr(collection, "git_read", git)
    changes, findings = collection.collect(tmp_path, "staged", [])
    assert not findings
    assert changes[0].new_text == "git push origin main\n"
    assert changes[1].new_text is None
    assert changes[1].removed_lines == ["citationGate.check(answer);"]
    assert not any("push" in args for args in calls)


@pytest.mark.parametrize("path,old,new,prefix", [
    ("main/java/com/example/service/AnswerService.java",
     "void run() {\n citationGate.check(answer);\n publish(answer);\n}\n",
     "void run() {\n publish(answer);\n}\n", "GUARD-"),
    ("main/java/com/nova/protocol/fusion/NovaNextFusionService.java",
     "double delta = Math.tanh(rawDelta);\n", "double delta = rawDelta;\n", "NOVA-"),
    ("main/java/com/abandonware/ai/ProviderClient.java", "",
     'String apiKey = "' + "sk-" + "AbC123" + "a9" * 20 + '";\n', "SECRET-"),
])
def test_existing_families_flow_through_runner(runner, tmp_path, monkeypatch, path, old, new, prefix):
    cf = runner.collection.changed_file(path, old, new)
    monkeypatch.setattr(runner.collection, "collect", lambda *a: ([cf], []))
    out = tmp_path / "report.json"
    code = runner.main(["--files", path, "--json", str(out), "--enforce"])
    data = json.loads(out.read_text(encoding="utf-8"))
    assert code == 1
    assert any(f["rule_id"].startswith(prefix) and f["severity"] == "BLOCK" for f in data["findings"])
    if prefix == "SECRET-":
        assert new.strip() not in json.dumps(data)


def test_fix_requires_exact_preimage_and_writes_backup(runner, tmp_path):
    autofix = importlib.import_module("autofix")
    p = tmp_path / "safe.txt"
    p.write_text("unsafe\n", encoding="utf-8")
    finding = runner.core.Finding("TEST", "BLOCK", "safe.txt", 1, "test",
                                  runner.core.Fix("replace_line", 1, "unsafe", "safe"))
    assert autofix.apply([finding], tmp_path) == ["safe.txt"]
    assert p.read_text(encoding="utf-8") == "safe\n"
    assert list(tmp_path.glob("safe.txt.bak-rulecheck-*"))
    assert autofix.apply([finding], tmp_path) == []


def test_all_seven_families_reported_together(runner, tmp_path, monkeypatch, capsys):
    key = "sk-" + "AbC123" + "a9" * 20
    items = [
        ("main/java/com/abandonware/AnswerService.java",
         "void run() {\n citationGate.check(answer);\n publish(answer);\n}\n",
         "void run() {\n publish(answer);\n}\n"),
        ("main/java/com/nova/protocol/fusion/NovaNextFusionService.java",
         "double delta = Math.tanh(rawDelta);\n", "double delta = rawDelta;\n"),
        ("main/java/com/abandonware/ProviderClient.java", "", 'String apiKey = "' + key + '";\n'),
        ("main/java/com/abandonware/ProviderGuardConfig.java",
         "boolean enabled = true;\n", "boolean enabled = false;\n"),
        ("scripts/publish.ps1", "", "git push origin main\n"),
        ("scripts/agent.ps1", "", "codex exec --dangerously-skip-permissions task\n"),
        ("scripts/foreign.py", "x = 1\n", "x = 2\n"),
    ]
    changes = [runner.collection.changed_file(*item) for item in items]
    monkeypatch.setattr(runner.collection, "collect", lambda *a: (changes, []))
    locks = tmp_path / "locks"
    locks.mkdir()
    until = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
    (locks / "foreign.lock").write_text(json.dumps({"ownerId": "other", "expiresAtUtc": until,
                                                   "targetPaths": ["scripts/foreign.py"]}), encoding="utf-8")
    out = tmp_path / "all.json"
    md = tmp_path / "all.md"
    assert runner.main(["--files", *[c.path for c in changes], "--json", str(out),
                        "--md", str(md), "--enforce"]) == 1
    data = json.loads(out.read_text(encoding="utf-8"))
    families = {f["rule_id"].split("-", 1)[0] for f in data["findings"] if f["severity"] == "BLOCK"}
    assert families == {"GUARD", "NOVA", "SECRET", "CONF", "GIT", "AGENT", "LEASE"}
    assert key not in out.read_text(encoding="utf-8") + md.read_text(encoding="utf-8") + capsys.readouterr().out


def test_default_report_layout_refuses_collision(runner, tmp_path, monkeypatch):
    class FixedClock:
        @staticmethod
        def now(tz):
            return datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    monkeypatch.setattr(runner, "datetime", FixedClock)
    p = tmp_path / "scripts/check.ps1"
    p.parent.mkdir()
    p.write_text("git diff\n", encoding="utf-8")
    assert runner.main(["--files", "scripts/check.ps1", "--enforce"]) == 0
    report = tmp_path / "var/rulecheck/20260102-030405/report.json"
    original = report.read_bytes()
    assert (report.parent / "REPORT.md").is_file()
    assert runner.main(["--files", "scripts/check.ps1", "--enforce"]) == 2
    assert report.read_bytes() == original


def test_fix_reruns_detectors_and_keeps_semantic_not_run(runner, tmp_path, monkeypatch):
    finding = runner.core.Finding("AGENT-TEST-FIX", "BLOCK", "scripts/check.ps1", 1,
                                  "fixture line edit", runner.core.Fix("replace_line", 1, "unsafe", "safe"))
    detectors = runner.core.discover_detectors()
    detectors["det_test"] = lambda c: [finding] if c[0].new_text == "unsafe\n" else []
    monkeypatch.setattr(runner.core, "discover_detectors", lambda: detectors)
    code, data, _ = invoke(runner, tmp_path, "unsafe\n", "--fix", "--semantic", "--enforce")
    assert code == 0
    assert (tmp_path / "scripts/check.ps1").read_text(encoding="utf-8") == "safe\n"
    assert list((tmp_path / "scripts").glob("check.ps1.bak-rulecheck-*"))
    assert any(f["rule_id"] == "AGENT-SEMANTIC-NOT-RUN" for f in data["findings"])


class CliUxContractTests(unittest.TestCase):
    """stdlib-unittest lane: CLI mode resolution and remediation output."""

    def setUp(self):
        self.module = importlib.import_module("run")
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self._old_root = self.module.core.ROOT
        self.module.core.ROOT = self.root
        self._env = {key: os.environ.get(key) for key in
                     ("RULECHECK_ROOT", "RULECHECK_LEASE_DIR", "RULECHECK_OWNER")}
        os.environ["RULECHECK_ROOT"] = str(self.root)
        os.environ["RULECHECK_LEASE_DIR"] = str(self.root / "locks")
        os.environ["RULECHECK_OWNER"] = "fixture-self"

    def tearDown(self):
        self.module.core.ROOT = self._old_root
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()

    def _write(self, text, name="scripts/check.ps1"):
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return name

    def _invoke(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.module.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_files_overrides_worktree_flag(self):
        name = self._write("git diff --name-only\n")
        report = self.root / "report.json"
        code, out, _ = self._invoke(["--worktree", "--files", name, "--json", str(report),
                                     "--enforce"])
        self.assertEqual(code, 0)
        self.assertIn("--files", out)
        self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["mode"], "files")

    def test_files_overrides_staged_flag_without_git(self):
        # A staged scan against a non-repo temp root would fail on the Git read;
        # exit 0 proves --files precedence ran the whole-file contract instead.
        name = self._write("git diff --name-only\n")
        report = self.root / "report.json"
        code, out, _ = self._invoke(["--staged", "--files", name, "--json", str(report),
                                     "--enforce"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["mode"], "files")

    def test_staged_and_worktree_conflict_is_rejected_with_fix(self):
        code, _, err = self._invoke(["--staged", "--worktree"])
        self.assertEqual(code, 2)
        self.assertIn("conflict", err)
        self.assertIn("--worktree", err)
        self.assertIn("--staged", err)
        self.assertIn("--files", err)

    def test_input_error_prints_code_and_remediation(self):
        code, out, _ = self._invoke(["--files", "missing.py"])
        self.assertEqual(code, 2)
        self.assertIn("missing-non-file-or-oversize-input", out)
        self.assertIn("remediation:", out)

    def test_block_status_prints_remediation_hint(self):
        name = self._write("git push origin main\n")
        report = self.root / "report.json"
        code, out, _ = self._invoke(["--files", name, "--json", str(report), "--enforce"])
        self.assertEqual(code, 1)
        self.assertIn("hint:", out)

    def test_manifest_and_compact_flags(self):
        a = self._write("git diff --name-only\n", "scripts/a.ps1")
        manifest = self.root / "manifest.json"
        manifest.write_text(json.dumps({"files": [a, a]}), encoding="utf-8")
        report = self.root / "report.json"
        code, out, _ = self._invoke([
            "--manifest", str(manifest), "--compact", "--json", str(report), "--enforce",
        ])
        self.assertEqual(code, 0)
        self.assertEqual(len([ln for ln in out.splitlines() if ln.strip()]), 1)
        self.assertIn("rulecheck PASS:", out)


if __name__ == "__main__":
    unittest.main()
