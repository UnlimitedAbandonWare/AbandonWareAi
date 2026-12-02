"""Real offline build/show CLI contracts; synthetic metadata and no target execution."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = next(parent for parent in Path(__file__).resolve().parents
            if (parent / "scripts/task_context.py").is_file() and (parent / "main").is_dir())
SOURCE = Path(os.environ.get("HANDOFF_TEST_SOURCE", str(ROOT / "scripts/task_context.py")))


class HandoffMetadataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.directory = self.root / "journals/taskA"
        self.directory.mkdir(parents=True)
        (self.root / "configs").mkdir()
        (self.root / "configs/agent-paths.yaml").write_text(
            "paths:\n  handoff.root:\n    path: handoff\n    env: AWX_PATH_HANDOFF_ROOT\n"
            "  journal.base:\n    path: journals\n    env: AWX_PATH_JOURNAL_BASE\n", encoding="utf-8")
        self.write(self.directory / "journal.json", {
            "schemaVersion": "awx.work_journal.v1", "taskId": "taskA",
            "purpose": "review candidate", "status": "in_progress", "events": []})
        self.input_path = self.directory / "handoff-input.json"
        self.input = {
            "schemaVersion": "awx.task-handoff-input.v1", "taskId": "taskA",
            "request": {"sourceRef": "user-request-003", "revision": "r3",
                        "summary": "Review and report candidate changes", "targets": ["candidate/a.py"],
                        "allowedActions": ["read-candidate", "test-offline", "write-report"],
                        "excludedActions": ["write-canonical", "deploy", "authenticate"],
                        "role": "reviewer", "prerequisites": ["confirm current candidate bytes"]},
            "denials": [{"action": "read", "target": "restricted/notes.md", "reasonCode": "ACCESS_DENIED",
                         "state": "DENIED", "executionState": "NOT_RUN", "completed": ["fixture review"],
                         "independentWork": ["write owned report"], "resumeEvidence": ["new relevant evidence required"],
                         "httpStatus": None}]}

    def write(self, path, value):
        path.write_text(json.dumps(value), encoding="utf-8")

    def cli(self, *args):
        env = {"USERPROFILE": str(self.root), "PYTHONPATH": str(ROOT / "scripts"),
               "SYSTEMROOT": os.environ.get("SYSTEMROOT", "C:\\Windows"),
               "TEMP": str(self.root), "TMP": str(self.root), "PYTHONIOENCODING": "utf-8"}
        bootstrap = ("import os,runpy,sys\n"
                     "blocked=" + repr(str(self.root / "restricted/notes.md")) + "\n"
                     "def audit(event,args):\n"
                     " if event=='open' and isinstance(args[0],(str,bytes)) and os.path.normcase(os.path.abspath(args[0]))==os.path.normcase(blocked): raise RuntimeError('denied target must not be opened')\n"
                     " if event in ('socket.connect','subprocess.Popen'): raise RuntimeError('metadata must not execute requests or children')\n"
                     "sys.addaudithook(audit)\n"
                     "sys.argv=sys.argv[1:]\n"
                     "runpy.run_path(sys.argv[0],run_name='__main__')\n")
        return subprocess.run([sys.executable, "-B", "-c", bootstrap, str(SOURCE), "--root", str(self.root), *args],
                              capture_output=True, text=True, encoding="utf-8", env=env, timeout=20)

    def build(self):
        self.write(self.input_path, self.input)
        result = self.cli("build", "--task", "taskA", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_request_scope_roundtrips_to_five_receivers(self):
        built = self.build()
        self.assertEqual(built.get("handoff", {}).get("request"), self.input["request"])
        for _ in range(5):
            receiver = self.cli("show", "--task", "taskA", "--json")
            self.assertEqual(receiver.returncode, 0, receiver.stderr)
            self.assertEqual(json.loads(receiver.stdout).get("handoff", {}).get("request"), self.input["request"])

    def test_denial_facts_survive_without_opening_denied_target(self):
        denied = self.root / "restricted/notes.md"
        denied.parent.mkdir()
        denied.write_bytes(b"synthetic-do-not-open-or-change")
        before = hashlib.sha256(denied.read_bytes()).hexdigest()
        built = self.build()
        self.assertEqual(built.get("handoff", {}).get("denials"), self.input["denials"])
        self.assertEqual(hashlib.sha256(denied.read_bytes()).hexdigest(), before)
        text = self.cli("show", "--task", "taskA")
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertIn("ACCESS_DENIED", text.stdout)
        self.assertIn("NO_AUTOMATIC_RETRY", text.stdout)

    def test_unknown_pending_and_denied_are_not_collapsed(self):
        self.input["denials"] = [dict(self.input["denials"][0], state=state, executionState=execution)
            for state, execution in [("DENIED", "NOT_RUN"), ("PENDING", "NOT_RUN"), ("OUTCOME_UNKNOWN", "UNKNOWN")]]
        built = self.build()
        self.assertEqual(built.get("handoff", {}).get("denials"), self.input["denials"])

    def test_http_stops_remain_facts_not_retry_instructions(self):
        self.input["denials"] = [dict(self.input["denials"][0], reasonCode="HTTP_STOP", httpStatus=status)
                                  for status in (401, 403, 429)]
        built = self.build()
        handoff = built.get("handoff", {})
        self.assertEqual(handoff.get("denials"), self.input["denials"])
        self.assertEqual(handoff.get("retryPolicy"), "NO_AUTOMATIC_RETRY")
        self.assertEqual(handoff.get("authority"), "DECLARATIVE_ONLY")

    def test_latest_explicit_scope_replaces_historical_scope(self):
        self.build()
        self.input["request"].update(revision="r4", allowedActions=["read-candidate"], excludedActions=["all-writes"])
        updated = self.build()
        self.assertEqual(updated.get("handoff", {}).get("request"), self.input["request"])
        self.assertEqual(updated.get("handoff", {}).get("denials"), self.input["denials"])

    def test_missing_input_is_not_an_implied_grant(self):
        result = self.cli("build", "--task", "taskA", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        handoff = json.loads(result.stdout).get("handoff", {})
        self.assertEqual(handoff.get("status"), "NOT_PROVIDED")
        self.assertEqual(handoff.get("authority"), "DECLARATIVE_ONLY")

    def test_accept_pass_or_unknown_fields_cannot_become_authority(self):
        self.build()
        pointer = self.directory / "context/current.json"
        before = pointer.read_bytes()
        self.input["approved"] = True
        self.input["reviewResult"] = "ACCEPT"
        self.write(self.input_path, self.input)
        result = self.cli("build", "--task", "taskA", "--json")
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(pointer.read_bytes(), before)

    def test_wrong_task_or_invalid_execution_state_reject_before_publish(self):
        self.build()
        pointer = self.directory / "context/current.json"
        before = pointer.read_bytes()
        for change in ("task", "execution"):
            value = json.loads(json.dumps(self.input))
            if change == "task": value["taskId"] = "another-task"
            else: value["denials"][0]["executionState"] = "ASSUME_NOT_RUN"
            self.write(self.input_path, value)
            result = self.cli("build", "--task", "taskA", "--json")
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertEqual(pointer.read_bytes(), before)

    def test_explicit_input_is_connected_to_build_and_show(self):
        alternative = self.root / "handoff-input.json"
        self.write(alternative, self.input)
        result = self.cli("build", "--task", "taskA", "--handoff-input", "handoff-input.json", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        receiver = self.cli("show", "--task", "taskA", "--json")
        self.assertEqual(receiver.returncode, 0, receiver.stderr)
        self.assertEqual(json.loads(receiver.stdout).get("handoff", {}).get("request"), self.input["request"])

    def test_sensitive_metadata_is_redacted_without_touching_target(self):
        self.input["request"]["summary"] = "review sk-canary-SECRET"
        self.input["denials"][0]["target"] = "C:/Users/example/private.txt"
        built = self.build()
        serialized = json.dumps(built)
        self.assertNotIn("sk-canary-SECRET", serialized)
        self.assertNotIn("example/private.txt", serialized)
        self.assertEqual(built.get("handoff", {}).get("denials", [{}])[0].get("target"), "[PATH]")

    def test_oversized_handoff_never_discards_scope_or_denials_silently(self):
        self.build()
        pointer = self.directory / "context/current.json"
        before = pointer.read_bytes()
        row = self.input["denials"][0]
        row.update(completed=["c" * 230] * 20, independentWork=["i" * 230] * 20,
                   resumeEvidence=["e" * 230] * 20)
        self.write(self.input_path, self.input)
        result = self.cli("build", "--task", "taskA", "--json")
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(pointer.read_bytes(), before)

    def test_invalid_metadata_stays_visible_and_keeps_previous_revision(self):
        self.build()
        pointer = self.directory / "context/current.json"
        before = pointer.read_bytes()
        cases = [b'{"taskId":', b'{"schemaVersion":NaN}',
                 b'{"taskId":"taskA","taskId":"taskA"}']
        for raw in cases:
            self.input_path.write_bytes(raw)
            result = self.cli("build", "--task", "taskA", "--json")
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertEqual(pointer.read_bytes(), before)

    def test_boolean_status_is_not_http_observation(self):
        self.input["denials"][0]["httpStatus"] = True
        self.write(self.input_path, self.input)
        result = self.cli("build", "--task", "taskA", "--json")
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertFalse((self.directory / "context/current.json").exists())

    def test_explicit_arbitrary_source_name_is_not_opened_as_metadata(self):
        result = self.cli("build", "--task", "taskA", "--handoff-input", "auth.json", "--json")
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("handoff-input-filename-required", result.stderr)

    def test_same_named_link_input_is_not_followed(self):
        real = self.root / "other/handoff-input.json"
        real.parent.mkdir()
        self.write(real, self.input)
        try:
            self.input_path.symlink_to(real)
        except OSError as exc:
            self.skipTest("symlink fixture unavailable: " + type(exc).__name__)
        result = self.cli("build", "--task", "taskA", "--json")
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertFalse((self.directory / "context/current.json").exists())

    def test_reparse_observation_stops_before_publishing_context(self):
        self.write(self.input_path, self.input)
        sys.path.insert(0, str(ROOT / "scripts"))
        self.addCleanup(sys.path.remove, str(ROOT / "scripts"))
        spec = importlib.util.spec_from_file_location("handoff_candidate", SOURCE)
        api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(api)
        with mock.patch.object(Path, "is_symlink", lambda path: path.name == "handoff-input.json"):
            with self.assertRaises(api.ContextError):
                api.build(self.root, "taskA")
        self.assertFalse((self.directory / "context/current.json").exists())

    def test_previous_denial_survives_omission_without_restoring_old_permission(self):
        self.build()
        self.input["request"].update(revision="r5", allowedActions=["read-candidate"], excludedActions=["all-writes"])
        original_denials = self.input["denials"]
        self.input["denials"] = []
        updated = self.build()
        self.assertEqual(updated.get("handoff", {}).get("denials"), original_denials)
        self.assertEqual(updated.get("handoff", {}).get("request"), self.input["request"])
        self.input_path.unlink()
        rebuilt = self.cli("build", "--task", "taskA", "--json")
        self.assertEqual(rebuilt.returncode, 0, rebuilt.stderr)
        facts = json.loads(rebuilt.stdout).get("handoff", {})
        self.assertEqual(facts.get("denials"), original_denials)
        self.assertIsNone(facts.get("request"))

    def test_revision_sequence_is_numeric_and_rejects_unordered_labels(self):
        self.input["request"]["revision"] = "r9"
        self.build()
        self.input["request"]["revision"] = "r10"
        self.build()
        pointer = self.directory / "context/current.json"
        before = pointer.read_bytes()
        for revision in ("r9", "latest", "r010", "2026-11-03"):
            self.input["request"]["revision"] = revision
            self.write(self.input_path, self.input)
            result = self.cli("build", "--task", "taskA", "--json")
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertEqual(pointer.read_bytes(), before)

    def test_request_high_water_survives_missing_input_without_reusing_permission(self):
        self.input["request"]["revision"] = "r4"
        self.build()
        self.input_path.unlink()
        result = self.cli("build", "--task", "taskA", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(json.loads(result.stdout)["handoff"]["request"])
        self.input["request"].update(revision="r3", allowedActions=["write-canonical"])
        self.write(self.input_path, self.input)
        pointer = self.directory / "context/current.json"
        before = pointer.read_bytes()
        result = self.cli("build", "--task", "taskA", "--json")
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(pointer.read_bytes(), before)

    def test_same_request_revision_can_add_denial_facts_without_changing_request(self):
        self.build()
        self.input["denials"].append(dict(self.input["denials"][0], target="restricted/second.md"))
        updated = self.build()
        self.assertEqual(updated["handoff"]["request"], self.input["request"])
        self.assertEqual(len(updated["handoff"]["denials"]), 2)

    def test_explicit_input_freshness_uses_exact_origin_not_default_basename(self):
        alternative = self.root / "handoff-input.json"
        self.write(alternative, self.input)
        built = self.cli("build", "--task", "taskA", "--handoff-input", "handoff-input.json", "--json")
        self.assertEqual(built.returncode, 0, built.stderr)
        self.input["request"]["revision"] = "r4"
        self.write(self.input_path, self.input)
        unchanged = self.cli("verify", "--task", "taskA", "--json")
        self.assertEqual(unchanged.returncode, 0, unchanged.stderr)
        self.write(alternative, self.input)
        changed = self.cli("verify", "--task", "taskA", "--json")
        self.assertEqual(changed.returncode, 10, changed.stdout + changed.stderr)
        result = json.loads(changed.stdout)
        self.assertEqual(result.get("targetState"), "FRESH")
        self.assertEqual(result.get("handoffFreshness", {}).get("state"), "STALE")

    def test_appearing_input_invalidates_recorded_absence_and_show_marks_snapshot(self):
        built = self.cli("build", "--task", "taskA", "--json")
        self.assertEqual(built.returncode, 0, built.stderr)
        self.write(self.input_path, self.input)
        verified = self.cli("verify", "--task", "taskA", "--json")
        self.assertEqual(verified.returncode, 10, verified.stdout + verified.stderr)
        shown = self.cli("show", "--task", "taskA", "--json")
        self.assertEqual(shown.returncode, 0, shown.stderr)
        result = json.loads(shown.stdout)
        self.assertEqual(result.get("handoffFreshness", {}).get("state"), "STALE")
        self.assertIsNone(result["handoff"]["request"])

    def test_owner_applicability_is_unknown_at_task_declaration_scope(self):
        built = self.build()
        self.assertEqual(built["handoff"].get("ownerApplicability"), "UNKNOWN")
        self.assertEqual(built["handoff"].get("scope"), "TASK_DECLARATION")
        text = self.cli("show", "--task", "taskA")
        self.assertIn("ownerApplicability=UNKNOWN", text.stdout)


if __name__ == "__main__":
    unittest.main()
