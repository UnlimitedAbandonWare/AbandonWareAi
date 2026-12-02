"""Fixture-only contract checks; every temporary artifact stays in this lane."""
import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock


OWNED = Path(__file__).resolve().parents[1]
PROBE = OWNED / "probe.py"
SHARED = OWNED.parents[2] / "_shared" / "fixtures"
OVERLAYS = OWNED.parents[1] / "_contract" / "fixtures"


class DeadPidProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("deadpid_probe", PROBE)
        cls.probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.probe)

    def assert_contract(self, result, source="fixture"):
        self.assertEqual(set(result), {"probe", "ok", "error_class", "suspects", "evidence", "meta"})
        self.assertEqual(result["probe"], "deadpid")
        self.assertIs(type(result["ok"]), bool)
        self.assertIn(result["error_class"], (None, "crash", "zombie", "timeout", "permission", "schema"))
        self.assertEqual(set(result["meta"]), {"elapsed_ms", "source"})
        self.assertIs(type(result["meta"]["elapsed_ms"]), int)
        self.assertGreaterEqual(result["meta"]["elapsed_ms"], 0)
        self.assertEqual(result["meta"]["source"], source)
        self.assertTrue(all(isinstance(item, str) for item in result["evidence"]))
        for suspect in result["suspects"]:
            self.assertEqual(set(suspect), {"pid", "port", "name", "score", "reason"})
            for key in ("pid", "port"):
                self.assertTrue(suspect[key] is None or type(suspect[key]) is int)
            self.assertTrue(suspect["name"] is None or isinstance(suspect["name"], str))
            self.assertGreaterEqual(suspect["score"], 0)
            self.assertLessEqual(suspect["score"], 1)
            self.assertIsInstance(suspect["reason"], str)

    def cli(self, fixture, overlay=None, timeout_ms=800):
        with tempfile.TemporaryDirectory(prefix="test-", dir=OWNED) as temp:
            out = Path(temp) / "out"
            command = [sys.executable, "-B", str(PROBE), "--fixture", str(fixture), "--out", str(out),
                       "--timeout-ms", str(timeout_ms)]
            if overlay is not None:
                command += ["--overlay", str(overlay)]
            child = subprocess.run(command, capture_output=True, text=True, timeout=5)
            self.assertEqual(child.returncode, 0, child.stderr)
            self.assertEqual(child.stderr, "")
            self.assertEqual(child.stdout, "")
            result = json.loads((out / "probe.json").read_text(encoding="utf-8"))
            self.assert_contract(result)
            self.assertTrue(result["ok"])
            return result

    def test_shared_cases_and_overlays(self):
        for case in ("crash", "zombie", "timeout", "permission", "schema"):
            with self.subTest(case=case):
                result = self.cli(SHARED / (case + ".json"), OVERLAYS / (case + ".overlay.json"))
                self.assertEqual(result["error_class"], case)
                if case == "zombie":
                    suspects = [s for s in result["suspects"] if s["pid"] == 9999 and s["port"] == 8080]
                    self.assertEqual(len(suspects), 1)
                    self.assertGreaterEqual(suspects[0]["score"], 0.8)
                    self.assertEqual(suspects[0]["name"], "dead-holder.exe")

    def test_missing_dead_and_orphan_owners(self):
        cases = [([], [], "missing"), ([{"pid": 42, "alive": False}], [], "dead"),
                 ([{"pid": 42, "alive": True}], [{"pid": 42, "name": "old.exe"}], "orphan")]
        for processes, orphans, label in cases:
            with self.subTest(reason=label):
                result = self.probe.analyze({"processes": processes, "orphans": orphans,
                                             "connections": [{"pid": 42, "local_port": 8123}]})
                self.assertEqual(result["error_class"], "zombie")
                self.assertEqual(len(result["suspects"]), 1)
                self.assertEqual((result["suspects"][0]["pid"], result["suspects"][0]["port"]), (42, 8123))
                self.assertGreaterEqual(result["suspects"][0]["score"], 0.8)

    def test_orphan_without_connection_is_visible(self):
        result = self.probe.analyze({"processes": [], "connections": [], "orphans": [{"pid": 99}]})
        self.assertEqual(result["error_class"], "zombie")
        self.assertEqual(result["suspects"][0]["pid"], 99)
        self.assertIsNone(result["suspects"][0]["port"])

    def test_live_owners_are_not_suspects(self):
        result = self.probe.analyze({"processes": [{"pid": 4, "alive": True}, {"pid": 9}],
                                    "connections": [{"pid": 4, "local_port": 135}, {"pid": 9, "local_port": 8080}]})
        self.assertIsNone(result["error_class"])
        self.assertEqual(result["suspects"], [])
        self.assert_contract(result)

    def test_permission_is_not_misreported_as_missing_owner(self):
        result = self.probe.analyze({"processes": [], "connections": [{"pid": 4, "local_port": 135}],
                                    "access_denied_pids": [4]})
        self.assertEqual(result["error_class"], "permission")
        self.assertEqual(len(result["suspects"]), 1)
        self.assertIn("permission", result["suspects"][0]["reason"])

    def test_permission_preserves_other_zombies(self):
        result = self.probe.analyze({"processes": [], "connections": [{"pid": 99, "local_port": 8080}],
                                    "access_denied_pids": [4]})
        self.assertEqual(result["error_class"], "permission")
        self.assertEqual({s["pid"] for s in result["suspects"]}, {4, 99})

    def test_invalid_shapes_do_not_become_zombies(self):
        valid = {"processes": [], "connections": []}
        invalid = [None, [], {}, {"processes": "bad", "connections": []}]
        for key, value in [("connections", ["bad"]), ("connections", [{"pid": True, "local_port": 8080}]),
                           ("connections", [{"pid": 8, "local_port": "8080"}]),
                           ("connections", [{"pid": 8, "local_port": 65536}]),
                           ("processes", [{"pid": "8"}]), ("processes", [{"pid": 8, "alive": "false"}]),
                           ("processes", [{"pid": 8, "name": 123}]),
                           ("orphans", ["8"]), ("access_denied_pids", [False]), ("hang_ms", "800")]:
            invalid.append(dict(valid, **{key: value}))
        for snapshot in invalid:
            with self.subTest(snapshot=snapshot):
                result = self.probe.analyze(snapshot)
                self.assertEqual(result["error_class"], "schema")
                self.assertEqual(result["suspects"], [])
                self.assert_contract(result)

    def test_duplicate_connections_are_deduplicated_without_losing_ports(self):
        result = self.probe.analyze({"processes": [], "connections": [
            {"pid": 99, "local_port": 8080}, {"pid": 99, "local_port": 8080}, {"pid": 99, "local_port": 8081}]})
        self.assertEqual([(s["pid"], s["port"]) for s in result["suspects"]], [(99, 8080), (99, 8081)])

    def test_timeout_never_sleeps_fixture_hang(self):
        started = time.monotonic()
        with mock.patch.object(self.probe.time, "sleep", side_effect=AssertionError("must not sleep")):
            result = self.probe.analyze({"processes": [], "connections": [], "hang_ms": 30000}, timeout_ms=10)
        self.assertEqual(result["error_class"], "timeout")
        self.assertLess(time.monotonic() - started, 0.5)

    def test_analysis_does_not_mutate_snapshot(self):
        original = {"processes": [], "connections": [{"pid": 9, "local_port": 8080}]}
        before = copy.deepcopy(original)
        self.probe.analyze(original)
        self.assertEqual(original, before)

    def test_overlay_overrides_and_expected_merges(self):
        with tempfile.TemporaryDirectory(prefix="test-", dir=OWNED) as temp:
            base = Path(temp) / "base.json"
            overlay = Path(temp) / "overlay.json"
            base.write_text(json.dumps({"processes": [], "connections": [], "expected": {"base": 1}}), encoding="utf-8")
            overlay.write_text(json.dumps({"connections": [{"pid": 9, "local_port": 8080}],
                                           "expected": {"overlay": 2}}), encoding="utf-8")
            merged = self.probe.load_snapshot(base, overlay)
            self.assertEqual(merged["expected"], {"base": 1, "overlay": 2})
            self.assertEqual(self.cli(base, overlay)["error_class"], "zombie")

    def test_malformed_missing_and_non_object_json_are_handled(self):
        with tempfile.TemporaryDirectory(prefix="test-", dir=OWNED) as temp:
            fixture = Path(temp) / "broken.json"
            for content in ("{broken", "[]", "null", '{"hang_ms": NaN}', '{"hang_ms": Infinity}'):
                with self.subTest(content=content):
                    fixture.write_text(content, encoding="utf-8")
                    self.assertEqual(self.cli(fixture)["error_class"], "schema")
            self.assertEqual(self.cli(Path(temp) / "missing.json")["error_class"], "schema")

    def test_malformed_overlay_is_handled(self):
        with tempfile.TemporaryDirectory(prefix="test-", dir=OWNED) as temp:
            overlay = Path(temp) / "bad-overlay.json"
            overlay.write_text("[]", encoding="utf-8")
            self.assertEqual(self.cli(SHARED / "zombie.json", overlay)["error_class"], "schema")

    def test_secret_paths_are_rejected_before_read(self):
        for name in (".env", ".env.shared", "auth.json", ".secrets/fixture.json"):
            with self.subTest(name=name), mock.patch.object(Path, "read_text", side_effect=AssertionError("secret read")):
                with self.assertRaises(self.probe.SchemaError):
                    self.probe.load_snapshot(OWNED / name)

    def test_invalid_cli_options_are_handled_schema(self):
        with tempfile.TemporaryDirectory(prefix="test-", dir=OWNED) as temp:
            out = Path(temp) / "out"
            for args in (["--fixture", str(SHARED / "zombie.json"), "--timeout-ms", "bad"],
                         ["--fixture", str(SHARED / "zombie.json"), "--live"],
                         ["--fixture", str(SHARED / "zombie.json"), "--timeout-ms", "0"],
                         ["--overlay", str(OVERLAYS / "zombie.overlay.json")],
                         ["--live", "--overlay", str(OVERLAYS / "zombie.overlay.json")]):
                with self.subTest(args=args):
                    child = subprocess.run([sys.executable, "-B", str(PROBE), "--out", str(out)] + args,
                                           capture_output=True, text=True, timeout=5)
                    self.assertEqual(child.returncode, 0, child.stderr)
                    result = json.loads((out / "probe.json").read_text(encoding="utf-8"))
                    self.assertEqual(result["error_class"], "schema")
                    self.assertNotIn("Traceback", child.stderr)

    def test_internal_failure_is_exit_one_with_redacted_json(self):
        with tempfile.TemporaryDirectory(prefix="test-", dir=OWNED) as temp:
            with mock.patch.object(self.probe, "load_snapshot", side_effect=RuntimeError("PRIVATE_VALUE")):
                code = self.probe.main(["--fixture", str(SHARED / "zombie.json"), "--out", temp])
            result = json.loads((Path(temp) / "probe.json").read_text(encoding="utf-8"))
            self.assertEqual(code, 1)
            self.assertFalse(result["ok"])
            self.assertEqual(result["error_class"], "crash")
            self.assertNotIn("PRIVATE_VALUE", json.dumps(result))

    def test_unwritable_output_is_exit_one_without_traceback(self):
        with tempfile.TemporaryDirectory(prefix="test-", dir=OWNED) as temp:
            out = Path(temp) / "file-not-directory"
            out.write_text("occupied", encoding="utf-8")
            with contextlib.redirect_stderr(io.StringIO()) as errors:
                code = self.probe.main(["--fixture", str(SHARED / "zombie.json"), "--out", str(out)])
            self.assertEqual(code, 1)
            self.assertNotIn("Traceback", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
