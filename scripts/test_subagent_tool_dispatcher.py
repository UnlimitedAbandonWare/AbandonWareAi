#!/usr/bin/env python3
"""Offline unit tests for scripts/subagent_tool_dispatcher.py.

100% local fixtures: session-file scans go through a mocked
subprocess.run and diag-dir/patterns cases use temp dirs only.
No live processes, no network, no writes outside temp dirs.

Run: python -B -m unittest scripts.test_subagent_tool_dispatcher -v
     (or: python -B scripts/test_subagent_tool_dispatcher.py)
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import subagent_tool_dispatcher as dispatcher  # noqa: E402


def run_main(argv):
    """In-process CLI call -> (exit_code, stdout_text)."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = dispatcher.main(["dispatch"] + argv)
    return code, buf.getvalue()


def diag_report(patterns, names=None, files_scanned=1):
    """Minimal agent_session_watch report JSON for diag-dir fixtures."""
    findings = [{"pattern": pid,
                 "name": (names or {}).get(pid, "fx-" + pid),
                 "severity": "auto"} for pid in patterns]
    return {"filesScanned": files_scanned,
            "sessions": [{"file": None, "agent": "codex",
                          "findings": findings}]}


LIVE_SKILL_NAMES = (
    "demo1-evidence-debugging",
    "demo1-lease-conflict-autoflow",
    "demo1-staged-method",
    "demo1-meta-display-verification",
    "demo1-session-preflight-cockpit",
)


def install_skill_fixtures(root, names=LIVE_SKILL_NAMES, redirects=None):
    """Create minimal local skill folders under a temp root."""
    redirects = redirects or {}
    for name in names:
        folder = Path(root) / ".agents" / "skills" / name
        folder.mkdir(parents=True, exist_ok=True)
        lines = ["---", "name: %s" % name]
        if redirects.get(name):
            lines.append("redirect: %s" % redirects[name])
        lines.extend(("description: fixture", "---", ""))
        (folder / "SKILL.md").write_text("\n".join(lines), encoding="utf-8")


class GuessAgentTest(unittest.TestCase):
    """_guess_agent: parent session-file path -> watcher agent label."""

    def test_rollout_is_codex(self):
        self.assertEqual(dispatcher._guess_agent(
            Path("sessions/2026/01/rollout-2026-01-01T00-00-00-x.jsonl")),
            "codex")

    def test_grok_names_and_dir_marker(self):
        self.assertEqual(dispatcher._guess_agent(
            Path("chat_history.jsonl")), "grok")
        self.assertEqual(dispatcher._guess_agent(
            Path("events.jsonl")), "grok")
        self.assertEqual(dispatcher._guess_agent(
            Path("home/.grok/sessions/abc/chat_history.jsonl")), "grok")

    def test_devin_paths(self):
        self.assertEqual(dispatcher._guess_agent(
            Path("AppData/Roaming/devin/cli/transcripts/x.jsonl")), "devin")
        self.assertEqual(dispatcher._guess_agent(
            Path("appdata/devin/summaries/x.md")), "devin")

    def test_agy_antigravity_paths(self):
        self.assertEqual(dispatcher._guess_agent(
            Path("home/.gemini/antigravity-cli/conversations/abc.json")),
            "agy")
        self.assertEqual(dispatcher._guess_agent(
            Path("home/.gemini/antigravity-cli/history.jsonl")), "agy")
        self.assertEqual(dispatcher._guess_agent(
            Path("x/antigravity-store/brain/s1/transcript.jsonl")), "agy")

    def test_unknown_defaults_codex(self):
        self.assertEqual(dispatcher._guess_agent(
            Path("data/sessions/misc.jsonl")), "codex")


class ReportPatternsTest(unittest.TestCase):
    """_report_patterns: watch-report JSON -> finding list or None."""

    def test_valid_report_maps_fields(self):
        report = {"sessions": [{"findings": [
            {"pattern": "P11", "name": "n1", "severity": "auto"},
            {"pattern": "P15", "name": "n2", "severity": "warn"}]}]}
        self.assertEqual(dispatcher._report_patterns(report), [
            {"id": "P11", "name": "n1", "severity": "auto"},
            {"id": "P15", "name": "n2", "severity": "warn"}])

    def test_invalid_reports_are_unobserved(self):
        bad_reports = (
            None, [], "x", {}, {"sessions": "x"}, {"sessions": [None]},
            {"sessions": [{"findings": None}]},
            {"sessions": [{"findings": [{"pattern": ""}]}]},
            {"sessions": [{"findings": [{"pattern": "E0"}]}]},
            {"sessions": [{"findings": [{"pattern": 3}]}]},
        )
        for bad in bad_reports:
            with self.subTest(bad=bad):
                self.assertIsNone(dispatcher._report_patterns(bad))

    def test_empty_sessions_is_valid_clean(self):
        self.assertEqual(dispatcher._report_patterns({"sessions": []}), [])


class SkillResolutionTest(unittest.TestCase):
    """resolve_skill_target: present/alias/fallback/missing + path safety."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_present_status_for_live_skill_name_and_repo_paths(self):
        install_skill_fixtures(self.root, ("demo1-evidence-debugging",))
        absolute = self.root / ".agents" / "skills" / "demo1-evidence-debugging" / "SKILL.md"
        for target in ("@demo1-evidence-debugging",
                       "demo1-evidence-debugging",
                       ".agents/skills/demo1-evidence-debugging",
                       ".agents/skills/demo1-evidence-debugging/SKILL.md",
                       str(absolute)):
            with self.subTest(target=target):
                r = dispatcher.resolve_skill_target(self.root, target)
                self.assertEqual(r["status"], "present")
                self.assertEqual(r["skill"], "@demo1-evidence-debugging")
                self.assertEqual(r["path"],
                                 ".agents/skills/demo1-evidence-debugging/SKILL.md")
                self.assertIsNone(r["reason"])

    def test_alias_status_follows_frontmatter_redirect(self):
        install_skill_fixtures(
            self.root,
            ("demo1-lease-conflict-autoflow", "demo1-parallel-auto-resume"),
            redirects={"demo1-parallel-auto-resume": "demo1-lease-conflict-autoflow"})
        r = dispatcher.resolve_skill_target(self.root, "@demo1-parallel-auto-resume")
        self.assertEqual(r["status"], "alias")
        self.assertEqual(r["skill"], "@demo1-lease-conflict-autoflow")
        self.assertEqual(r["aliasChain"], [{
            "from": "demo1-parallel-auto-resume",
            "to": "demo1-lease-conflict-autoflow"}])

    def test_optional_fallback_status_when_primary_missing(self):
        install_skill_fixtures(self.root, ("demo1-evidence-debugging",))
        for fallbacks in (["@demo1-evidence-debugging"], "@demo1-evidence-debugging"):
            with self.subTest(fallbacks=fallbacks):
                r = dispatcher.resolve_skill_target(
                    self.root, "@missing-primary", fallbacks=fallbacks)
                self.assertEqual(r["status"], "optional_fallback")
                self.assertEqual(r["skill"], "@demo1-evidence-debugging")
                self.assertEqual(len(r["attempts"]), 2)
                self.assertEqual(r["attempts"][0]["reason"], "skill-target-missing")

    def test_required_missing_status_for_unresolved_mandatory(self):
        r = dispatcher.resolve_skill_target(self.root, "@missing-mandatory")
        self.assertEqual(r["status"], "required_missing")
        self.assertIsNone(r["skill"])
        self.assertEqual(r["reason"], "skill-target-missing")

    def test_alias_target_missing_is_required_missing(self):
        install_skill_fixtures(
            self.root, ("demo1-broken-alias",),
            redirects={"demo1-broken-alias": "absent-target"})
        r = dispatcher.resolve_skill_target(self.root, "@demo1-broken-alias")
        self.assertEqual(r["status"], "required_missing")
        self.assertEqual(r["reason"], "alias-target-missing")
        self.assertIsNone(r["skill"])

    def test_outside_repo_paths_are_rejected(self):
        outside = self.root.parent / (self.root.name + "-outside") / "x"
        for target in (str(outside), r"..\outside\x", "/etc/passwd"):
            with self.subTest(target=target):
                r = dispatcher.resolve_skill_target(self.root, target)
                self.assertEqual(r["status"], "required_missing")
                self.assertEqual(r["reason"], "skill-path-outside-root")
                self.assertIsNone(r["skill"])

    def test_dispatch_rejects_unresolved_mandatory_skill(self):
        empty = self.root / "empty-root"
        empty.mkdir()
        with self.assertRaises(ValueError) as ctx:
            dispatcher.dispatch(empty, diag_dir=str(empty / "no-diag"))
        self.assertIn("required-missing-skill", str(ctx.exception))
        code, out = run_main(["--root", str(empty)])
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual(data["status"], "error")
        self.assertIn("required-missing-skill", data["reason"])

    def test_dispatch_embeds_structured_skill_resolution(self):
        install_skill_fixtures(self.root)
        r = dispatcher.dispatch(self.root, patterns_override=["P11"],
                                diag_dir=str(self.root / "no-diag"))
        self.assertEqual(r["skill"], "@demo1-evidence-debugging")
        self.assertEqual(r["skillResolution"]["schemaVersion"],
                         "awx.skill-target-resolution.v1")
        self.assertEqual(r["skillResolution"]["status"], "present")
        self.assertEqual(r["skillResolution"]["skill"], r["skill"])


class PatternFingerprintTest(unittest.TestCase):
    """P-rule failure fingerprint -> skill + pre-debug command mapping."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        install_skill_fixtures(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def _dispatch_patterns(self, ids, targets=None):
        return dispatcher.dispatch(
            self.root, patterns_override=ids, target_files=targets,
            diag_dir=str(self.root / "no-such-diag"))

    def test_p11_maps_to_evidence_debugging_recovery_guide(self):
        r = self._dispatch_patterns(["P11"])
        self.assertEqual(r["skill"], "@demo1-evidence-debugging")
        self.assertIn("agent_recovery_status.py guide", r["preDebugCommand"])
        self.assertIn("in-output-command-failure", r["preDebugCommand"])
        self.assertEqual(r["matchedRule"], "pattern:P11")
        self.assertEqual(r["evidenceOrigin"], "explicit-patterns")
        self.assertEqual(r["observationState"], "observed-findings")

    def test_p1_maps_to_apply_patch_context_miss(self):
        r = self._dispatch_patterns(["P1"])
        self.assertEqual(r["skill"], "@demo1-evidence-debugging")
        self.assertIn("apply-patch-context-miss", r["preDebugCommand"])
        self.assertEqual(r["matchedRule"], "pattern:P1")

    def test_p15_maps_to_scope_lease_who(self):
        r = self._dispatch_patterns(["P15"])
        self.assertEqual(r["skill"], "@demo1-lease-conflict-autoflow")
        self.assertIn("agent_scope_lease.py who", r["preDebugCommand"])
        self.assertEqual(r["matchedRule"], "pattern:P15")

    def test_unknown_id_with_lock_name_hint_maps_p15(self):
        # The name hint only fires on report findings, so use a diag fixture.
        diag = self.root / "diag-hint"
        diag.mkdir()
        (diag / "watch.json").write_text(json.dumps(diag_report(
            ["P99"], names={"P99": "lock wait timeout"})),
            encoding="utf-8")
        r = dispatcher.dispatch(self.root, diag_dir=str(diag))
        self.assertEqual(r["skill"], "@demo1-lease-conflict-autoflow")
        self.assertEqual(r["matchedRule"], "pattern:P99(name-hint)")

    def test_unknown_id_without_hint_falls_through_to_target(self):
        diag = self.root / "diag-nohint"
        diag.mkdir()
        (diag / "watch.json").write_text(json.dumps(diag_report(
            ["P99"], names={"P99": "something unrelated"})),
            encoding="utf-8")
        r = dispatcher.dispatch(self.root, diag_dir=str(diag),
                                target_files=["main/java/x/Y.java"])
        self.assertEqual(r["matchedRule"], "target:java")

    def test_patterns_sorted_deduped_and_beat_targets(self):
        r = self._dispatch_patterns(["P15", "P11", "P11", "  "],
                                    targets=["main/java/x/Y.java"])
        # equal severity (None -> rank 3) sorts by id; duplicate P11 dropped
        self.assertEqual([p["id"] for p in r["patterns"]], ["P11", "P15"])
        self.assertEqual(r["matchedRule"], "pattern:P11")
        self.assertEqual(r["skill"], "@demo1-evidence-debugging")


class TargetRoutingTest(unittest.TestCase):
    """--target-files -> skill/pre-debug when no P-rule matched."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        install_skill_fixtures(self.root)
        self.empty_diag = self.root / "empty-diag"
        self.empty_diag.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def _route(self, *targets):
        return dispatcher.dispatch(
            self.root, target_files=list(targets),
            diag_dir=str(self.empty_diag))

    def test_python_and_agy_scripts_route_to_py_compile(self):
        for t in ("scripts/subagent_tool_dispatcher.py",
                  "scripts/agy_devin.py",
                  "scripts/AGY_FLEET_MCP.PY",
                  "tools/lens_visual_check/helper.pyi"):
            with self.subTest(target=t):
                r = self._route(t)
                self.assertEqual(r["matchedRule"], "target:python-script")
                self.assertEqual(r["skill"], "@demo1-staged-method")
                self.assertIn("py_compile", r["preDebugCommand"])
                self.assertIn(t, r["preDebugCommand"])

    def test_java_gradle_targets(self):
        r = self._route("main/java/com/x/FooService.java")
        self.assertEqual(r["matchedRule"], "target:java")
        self.assertEqual(r["skill"], "@demo1-staged-method")
        # gradlew.bat is a raw interactive BAT -> re-emitted headless via
        # dot_bat_run.py with the gradle args passed verbatim after `--`.
        self.assertIn("dot_bat_run.py", r["preDebugCommand"])
        self.assertIn('gradlew.bat --timeout 900 -- test --tests "*FooService*"',
                      r["preDebugCommand"])
        self.assertTrue(r["headlessExec"]["wrapped"])
        self.assertEqual(r["headlessExec"]["rawPreDebugCommand"],
                         '.\\gradlew.bat test --tests "*FooService*"')

        r = self._route("app/src/main/kotlin/com/x/Bar.kt")
        self.assertIn('"*Bar*"', r["preDebugCommand"])

        # JAVA_FILES names without a java-ish extension use the Fqcn form
        r = self._route("gradlew.bat")
        self.assertEqual(r["matchedRule"], "target:java")
        self.assertIn("--tests <Fqcn>", r["preDebugCommand"])
        r = self._route("settings.gradle.kts")
        self.assertIn('"*settings.gradle*"', r["preDebugCommand"])

    def test_frontend_display_targets(self):
        for t in ("main/resources/static/js/chat.js",
                  "main/resources/static/assets/display/meta/receiver.js",
                  "static/index.html",
                  "frontend/app.tsx",
                  "src/styles/app.css"):
            with self.subTest(target=t):
                r = self._route(t)
                self.assertEqual(r["matchedRule"], "target:web-display")
                self.assertEqual(r["skill"], "@demo1-meta-display-verification")
                self.assertIn("Debug-Meta-Display.bat",
                              r["preDebugCommand"])

    def test_orchestra_markers_beat_python_extension(self):
        for t in ("scripts/orchestra_signal.py",
                  "scripts/agent_signal_digest.py",
                  "data/agent-handoff/x/inbox.json",
                  "docs/handoff-notes.md"):
            with self.subTest(target=t):
                r = self._route(t)
                self.assertEqual(r["matchedRule"], "target:orchestration")
                self.assertEqual(r["skill"], "@demo1-session-preflight-cockpit")
                self.assertIn("agent_quick_signal.py", r["preDebugCommand"])

    def test_unmapped_target_uses_ask_once_default(self):
        r = self._route("docs/README.txt")
        self.assertEqual(r["matchedRule"], "default:unmapped")
        self.assertEqual(r["skill"], "@demo1-session-preflight-cockpit")
        self.assertIn("agent_signal_digest.py", r["preDebugCommand"])
        self.assertEqual(self._route("")["matchedRule"], "default:unmapped")

    def test_first_rule_producing_target_wins(self):
        r = self._route("docs/notes.txt", "main/java/x/Y.java",
                        "scripts/foo.py")
        self.assertEqual(r["matchedRule"], "target:java")
        r = self._route("main/java/x/Y.java", "docs/notes.txt")
        self.assertEqual(r["matchedRule"], "target:java")

    def test_no_targets_is_default(self):
        r = dispatcher.dispatch(self.root, diag_dir=str(self.empty_diag))
        self.assertEqual(r["matchedRule"], "default:unmapped")
        self.assertEqual(r["targets"], [])


class DispatchFlowTest(unittest.TestCase):
    """dispatch()/main() orchestration — all subprocess use is mocked."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        install_skill_fixtures(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def _session_file(self, rel):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{}\n", encoding="utf-8")
        return p

    def test_patterns_flag_emits_three_line_block(self):
        code, out = run_main(["--root", str(self.root), "--patterns", "P15",
                              "--target-files", "main/java/x/Y.java"])
        self.assertEqual(code, 0)
        lines = out.strip().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0], "@demo1-lease-conflict-autoflow")
        self.assertTrue(lines[1].startswith("Project Root:"))
        self.assertIn("agent_scope_lease.py who", lines[2])

    def test_json_output_schema_and_block(self):
        code, out = run_main(["--root", str(self.root), "--patterns", "P11",
                              "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["schemaVersion"],
                         "awx.subagent-tool-dispatch.v1")
        self.assertEqual(data["action"], "dispatch")
        self.assertEqual(data["skill"], "@demo1-evidence-debugging")
        self.assertEqual(data["evidenceOrigin"], "explicit-patterns")
        self.assertEqual(data["observationState"], "observed-findings")
        self.assertEqual(data["injectText"], "\n".join(data["block"]))
        self.assertEqual(len(data["block"]), 3)

    def test_agy_session_file_scanned_with_agy_agent(self):
        sf = self._session_file(
            Path(".gemini") / "antigravity-cli" / "conversations" / "a.json")
        seen = {}

        def fake_run(cmd, **kwargs):
            seen["cmd"] = list(cmd)
            return subprocess.CompletedProcess(cmd, 0, json.dumps({
                "filesScanned": 1,
                "sessions": [{"file": str(sf), "agent": "agy",
                              "findings": [{"pattern": "P11", "name": "fx",
                                            "severity": "auto"}]}]}), "")

        with patch.object(dispatcher.subprocess, "run",
                          side_effect=fake_run):
            result = dispatcher.dispatch(self.root, session_file=str(sf))
        self.assertEqual(
            seen["cmd"][seen["cmd"].index("--agent") + 1], "agy")
        self.assertEqual(result["matchedRule"], "pattern:P11")
        self.assertEqual(result["evidenceOrigin"], "parent-session")
        self.assertEqual(result["parentObservationState"], "observed")

    def test_scan_failure_falls_back_to_diag_report(self):
        sf = self._session_file("rollout-2099-fx.jsonl")
        diag = self.root / "diag"
        diag.mkdir()
        (diag / "w.json").write_text(
            json.dumps(diag_report(["P1"])), encoding="utf-8")
        proc = subprocess.CompletedProcess([], 1, "not-json", "")
        with patch.object(dispatcher.subprocess, "run", return_value=proc):
            result = dispatcher.dispatch(self.root, session_file=str(sf),
                                         diag_dir=str(diag))
        self.assertEqual(result["evidenceOrigin"], "diagnostic-fallback")
        self.assertEqual(result["matchedRule"], "pattern:P1")
        self.assertTrue(any(n.startswith("watch-scan-")
                            for n in result["evidenceSource"]))

    def test_missing_session_file_marks_parent_missing(self):
        diag = self.root / "diag"
        diag.mkdir()
        result = dispatcher.dispatch(
            self.root, session_file=str(self.root / "gone.jsonl"),
            diag_dir=str(diag))
        self.assertEqual(result["parentObservationState"], "missing")
        self.assertTrue(any(n.startswith("session-file-missing:")
                            for n in result["evidenceSource"]))
        self.assertEqual(result["observationState"], "unobserved")

    def test_bare_dispatch_uses_default_diag_and_rule(self):
        code, out = run_main(["--root", str(self.root)])
        self.assertEqual(code, 0)
        lines = out.strip().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0], "@demo1-session-preflight-cockpit")
        self.assertIn("agent_signal_digest.py", lines[2])

    def test_no_action_is_usage_error(self):
        with self.assertRaises(SystemExit) as ctx:
            dispatcher.main([])
        self.assertEqual(ctx.exception.code, 2)


class HeadlessExecTest(unittest.TestCase):
    """uaw:codex-bg-exec-reuse — headless pre-debug rewrites + hidden spawns."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        install_skill_fixtures(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def _route(self, *targets):
        return dispatcher.dispatch(
            self.root, target_files=list(targets),
            diag_dir=str(self.root / "no-such-diag"))

    def test_web_bat_predebug_wrapped_via_dot_bat_run(self):
        r = self._route("main/resources/static/js/chat.js")
        self.assertEqual(r["matchedRule"], "target:web-display")
        self.assertIn("dot_bat_run.py", r["preDebugCommand"])
        self.assertIn("Debug-Meta-Display.bat", r["preDebugCommand"])
        self.assertTrue(r["preDebugCommand"].startswith(
            "python -B scripts/dot_bat_run.py Debug-Meta-Display.bat -- "))
        self.assertTrue(r["headlessExec"]["wrapped"])
        self.assertEqual(r["headlessExec"]["rawPreDebugCommand"],
                         "Debug-Meta-Display.bat -Action status")

    def test_wrap_cmd_helper_forms(self):
        wrapped, did = dispatcher._headless_wrap_cmd(
            "Debug-Meta-Display.bat -Action status")
        self.assertTrue(did)
        self.assertEqual(
            wrapped,
            "python -B scripts/dot_bat_run.py Debug-Meta-Display.bat "
            "-- -Action status")

        wrapped, did = dispatcher._headless_wrap_cmd("Run.bat")
        self.assertTrue(did)
        self.assertEqual(wrapped,
                         "python -B scripts/dot_bat_run.py Run.bat")

        wrapped, did = dispatcher._headless_wrap_cmd("scripts/x.ps1 -Force")
        self.assertTrue(did)
        self.assertIn("-WindowStyle Hidden -File scripts/x.ps1 -Force",
                      wrapped)

        cmd = "python -B scripts/agent_scope_lease.py who"
        wrapped, did = dispatcher._headless_wrap_cmd(cmd)
        self.assertFalse(did)
        self.assertEqual(wrapped, cmd)

    def test_python_cmds_not_wrapped(self):
        r = self._route("scripts/foo.py")
        self.assertNotIn("dot_bat_run.py", r["preDebugCommand"])
        self.assertFalse(r["headlessExec"]["wrapped"])
        self.assertIsNone(r["headlessExec"]["rawPreDebugCommand"])

    def test_headless_exec_advice_present(self):
        r = dispatcher.dispatch(self.root,
                                diag_dir=str(self.root / "no-such-diag"))
        hx = r["headlessExec"]
        self.assertIn("dot_bat_run.py", hx["batRunner"])
        self.assertIn("codex_batch_exec.py", hx["fileInspector"])
        self.assertIn("headless", hx["policy"])

    def test_session_scan_uses_hidden_spawn_kwargs(self):
        sf = self.root / "rollout-headless-x.jsonl"
        sf.write_text("{}\n", encoding="utf-8")
        seen = {}

        def fake_run(cmd, **kwargs):
            seen.update(kwargs)
            return subprocess.CompletedProcess(cmd, 0, json.dumps({
                "filesScanned": 1,
                "sessions": [{"file": str(sf), "agent": "codex",
                              "findings": []}]}), "")

        with patch.object(dispatcher.subprocess, "run",
                          side_effect=fake_run):
            dispatcher.dispatch(self.root, session_file=str(sf),
                                diag_dir=str(self.root / "no-such-diag"))
        if os.name == "nt":
            self.assertIn("creationflags", seen)

    def test_hidden_spawn_kwargs_shape(self):
        kw = dispatcher._hidden_spawn_kwargs()
        self.assertIsInstance(kw, dict)
        if os.name == "nt":
            self.assertIn("creationflags", kw)


if __name__ == "__main__":
    unittest.main(verbosity=2)
