"""Restart-loop contract checks; every scratch file stays in this lane."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


OWN = Path(__file__).resolve().parents[1]
ROOT = OWN.parents[2]
BASE = ROOT / "_shared" / "fixtures"
OVERLAYS = ROOT / "re-got" / "_contract" / "fixtures"
SPEC = importlib.util.spec_from_file_location("restartloop_probe", OWN / "probe.py")
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="test-run-", dir=OWN)
        self.addCleanup(self.scratch.cleanup)
        self.work = Path(self.scratch.name)

    def cli(self, doc=None, *, fixture=None, overlay=None, extra=()):
        if fixture is None:
            fixture = self.work / "input.json"
            fixture.write_text(json.dumps(doc), encoding="utf-8")
        out = self.work / "out"
        command = [sys.executable, "-B", str(OWN / "probe.py"),
                   "--fixture", str(fixture), "--out", str(out)]
        if overlay is not None:
            command += ["--overlay", str(overlay)]
        completed = subprocess.run(command + list(extra), capture_output=True,
                                   text=True, timeout=4)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertNotIn("Traceback", completed.stderr)
        result = json.loads((out / "probe.json").read_text(encoding="utf-8"))
        self.assert_contract(result)
        return result

    def assert_contract(self, result):
        self.assertEqual(set(result), {"probe", "ok", "error_class", "suspects",
                                       "evidence", "meta"})
        self.assertEqual(result["probe"], "restartloop")
        self.assertIs(result["ok"], True)
        self.assertIn(result["error_class"],
                      (None, "crash", "zombie", "timeout", "permission", "schema"))
        self.assertEqual(set(result["meta"]), {"elapsed_ms", "source"})
        self.assertIs(type(result["meta"]["elapsed_ms"]), int)
        self.assertGreaterEqual(result["meta"]["elapsed_ms"], 0)
        self.assertEqual(result["meta"]["source"], "fixture")
        self.assertTrue(all(isinstance(item, str) for item in result["evidence"]))
        for item in result["suspects"]:
            self.assertEqual(set(item), {"pid", "port", "name", "score", "reason"})
            self.assertTrue(item["pid"] is None or type(item["pid"]) is int)
            self.assertIsNone(item["port"])
            self.assertTrue(item["name"] is None or isinstance(item["name"], str))
            self.assertGreaterEqual(item["score"], 0)
            self.assertLessEqual(item["score"], 1)
            self.assertIsInstance(item["reason"], str)

    def test_zombie_fixture_reports_cycle_10_11(self):
        result = self.cli(fixture=BASE / "zombie.json",
                          overlay=OVERLAYS / "zombie.overlay.json")
        self.assertEqual(result["error_class"], "zombie")
        self.assertEqual({s["pid"] for s in result["suspects"]}, {10, 11})
        self.assertTrue(all("cycle" in s["reason"] for s in result["suspects"]))

    def test_crash_overlay_implicates_parent_5000(self):
        result = self.cli(fixture=BASE / "crash.json",
                          overlay=OVERLAYS / "crash.overlay.json")
        self.assertEqual(result["error_class"], "crash")
        parents = [s for s in result["suspects"] if s["pid"] == 5000]
        self.assertTrue(parents)
        self.assertEqual(parents[0]["name"], "supervisor.exe")
        self.assertIn("60", parents[0]["reason"])

    def test_threshold_counts_distinct_children(self):
        row = {"parent_pid": 5, "parent_name": "boss", "child_name": "worker",
               "child_pids": [8, 8, 9], "window_s": 20}
        self.assertIsNone(self.cli({"restarts": [row]})["error_class"])
        row["child_pids"].append(10)
        result = self.cli({"restarts": [row]})
        self.assertEqual(result["error_class"], "crash")
        self.assertEqual(result["suspects"][0]["pid"], 5)

    def test_separate_parents_and_names_are_not_combined(self):
        rows = [{"parent_pid": parent, "child_name": name,
                 "child_pids": children, "window_s": 60}
                for parent, name, children in [(5, "a", [1, 2]),
                                               (5, "b", [3, 4]),
                                               (6, "a", [7, 8])]]
        self.assertIsNone(self.cli({"restarts": rows})["error_class"])

    def test_only_cycle_members_are_suspects(self):
        rows = [{"pid": pid, "ppid": parent, "name": "worker"}
                for pid, parent in [(1, 2), (2, 3), (3, 2), (4, 1), (5, 0)]]
        result = self.cli({"processes": rows})
        self.assertEqual({s["pid"] for s in result["suspects"]}, {2, 3})

    def test_self_cycle_and_acyclic_tree(self):
        result = self.cli({"processes": [{"pid": 7, "ppid": 7}]})
        self.assertEqual(result["error_class"], "zombie")
        result = self.cli({"processes": [{"pid": 7, "ppid": 0},
                                         {"pid": 8, "ppid": 7}]})
        self.assertIsNone(result["error_class"])

    def test_deep_tree_does_not_recurse(self):
        rows = [{"pid": pid, "ppid": pid - 1} for pid in range(1, 3001)]
        self.assertIsNone(self.cli({"processes": rows})["error_class"])

    def test_restart_log_is_evidence_without_echoing_raw_text(self):
        result = self.cli({"logs": ["supervisor restarting child 77 PRIVATE_SENTINEL"]})
        self.assertEqual(result["error_class"], "crash")
        self.assertIn(77, [s["pid"] for s in result["suspects"]])
        self.assertNotIn("PRIVATE_SENTINEL", json.dumps(result))

    def test_session_exit_codes(self):
        for code in [-1073741819, 1, 4294967295]:
            with self.subTest(code=code):
                result = self.cli({"agent_sessions": [{"pid": 42, "exit_code": code}]})
                self.assertEqual(result["error_class"], "crash")
                self.assertEqual(result["suspects"][0]["pid"], 42)
        for code in [0, None]:
            self.assertIsNone(self.cli({"agent_sessions": [{"pid": 42,
                                                          "exit_code": code}]})["error_class"])

    def test_exit_codes_in_logs_and_successful_exit(self):
        for line in ["process 51 exited with code -1073741819", "pid=51 exit_code=1",
                     "process 51 exit code 0xC0000005"]:
            with self.subTest(line=line):
                result = self.cli({"logs": [line]})
                self.assertEqual(result["error_class"], "crash")
                self.assertEqual(result["suspects"][0]["pid"], 51)
        self.assertIsNone(self.cli({"logs": ["process 51 exited with code 0"]})["error_class"])

    def test_timeout_fixture_never_sleeps(self):
        result = self.cli(fixture=BASE / "timeout.json",
                          extra=("--timeout-ms", "20"))
        self.assertEqual(result["error_class"], "timeout")
        self.assertLess(result["meta"]["elapsed_ms"], 1000)

    def test_permission_and_schema_fixtures(self):
        for case in ["permission", "schema"]:
            with self.subTest(case=case):
                result = self.cli(fixture=BASE / (case + ".json"),
                                  overlay=OVERLAYS / (case + ".overlay.json"))
                self.assertEqual(result["error_class"], case)

    def test_malformed_input_is_handled_schema(self):
        cases = [[], {"processes": "bad"}, {"processes": ["bad"]},
                 {"processes": [{"pid": True, "ppid": 0}]},
                 {"agent_sessions": "bad"}, {"agent_sessions": [{"exit_code": "1"}]},
                 {"logs": [None]}, {"restarts": [{"parent_pid": "abc"}]},
                 {"restarts": [{"parent_pid": 1, "child_name": "x",
                                "child_pids": [2, 3, 4], "window_s": 0}]},
                 {"hang_ms": "bad"}]
        for doc in cases:
            with self.subTest(doc=doc):
                self.assertEqual(self.cli(doc)["error_class"], "schema")

    def test_missing_and_invalid_json(self):
        self.assertEqual(self.cli(fixture=self.work / "absent.json")["error_class"], "schema")
        broken = self.work / "broken.json"
        broken.write_text("{bad", encoding="utf-8")
        self.assertEqual(self.cli(fixture=broken)["error_class"], "schema")

    def test_overlay_replaces_rows_and_merges_expected(self):
        merged = probe.merge_fixture({"logs": ["old"], "expected": {"a": 1}},
                                     {"logs": ["new"], "expected": {"b": 2}})
        self.assertEqual(merged, {"logs": ["new"], "expected": {"a": 1, "b": 2}})
        overlay = self.work / "overlay.json"
        overlay.write_text('{"processes": []}', encoding="utf-8")
        self.assertIsNone(self.cli({"processes": [{"pid": 1, "ppid": 1}]},
                                   overlay=overlay)["error_class"])

    def test_internal_failure_is_exit_one_with_no_traceback(self):
        fixture = self.work / "valid.json"
        fixture.write_text("{}", encoding="utf-8")
        with mock.patch.object(probe, "analyze", side_effect=RuntimeError("PRIVATE_SENTINEL")):
            code = probe.main(["--fixture", str(fixture), "--out", str(self.work / "out")])
        self.assertEqual(code, 1)
        result = json.loads((self.work / "out" / "probe.json").read_text(encoding="utf-8"))
        self.assertIs(result["ok"], False)
        self.assertNotIn("PRIVATE_SENTINEL", json.dumps(result))

    def test_forbidden_fixture_is_not_opened(self):
        with mock.patch.object(Path, "read_text", side_effect=AssertionError("must not read")):
            for name in [".env", ".env.shared", "auth.json", ".secrets/input.json"]:
                with self.subTest(name=name), self.assertRaises(PermissionError):
                    probe.read_fixture(self.work / name)

    def test_invalid_numeric_values_are_schema(self):
        for value in [True, float("nan"), float("inf"), 10 ** 400]:
            with self.subTest(value=type(value).__name__):
                self.assertEqual(self.cli({"hang_ms": value})["error_class"], "schema")

    def test_duplicate_pids_and_bad_overlay_are_schema(self):
        result = self.cli({"processes": [{"pid": 1, "ppid": 0},
                                         {"pid": 1, "ppid": 2}]})
        self.assertEqual(result["error_class"], "schema")
        overlay = self.work / "bad-overlay.json"
        overlay.write_text("[]", encoding="utf-8")
        self.assertEqual(self.cli({}, overlay=overlay)["error_class"], "schema")

    def test_class_priority_preserves_crash_and_cycle_evidence(self):
        result = self.cli({"access_denied_pids": [4],
                           "processes": [{"pid": 10, "ppid": 10}],
                           "agent_sessions": [{"pid": 5, "exit_code": 1}]})
        self.assertEqual(result["error_class"], "permission")
        self.assertEqual({s["pid"] for s in result["suspects"]}, {4, 5, 10})

    def test_deadline_is_checked_without_sleeping(self):
        with mock.patch.object(probe.time, "perf_counter", side_effect=[0, 0.002]):
            with self.assertRaises(TimeoutError):
                probe.analyze({}, timeout_ms=1)

    def test_invalid_cli_arguments_are_handled(self):
        for extra in [("--timeout-ms", "0"), ("--unknown",), ("--live",)]:
            with self.subTest(extra=extra):
                self.assertEqual(self.cli({}, extra=extra)["error_class"], "schema")

    def test_live_overlay_is_rejected_without_collecting(self):
        with mock.patch.object(probe, "collect_live", side_effect=AssertionError("no live read")):
            out = self.work / "out"
            code = probe.main(["--live", "--overlay", "unused.json", "--out", str(out)])
        self.assertEqual(code, 0)
        result = json.loads((out / "probe.json").read_text(encoding="utf-8"))
        self.assertEqual(result["error_class"], "schema")
        self.assertEqual(result["meta"]["source"], "live")

    def test_output_failure_returns_one(self):
        fixture = self.work / "valid.json"
        fixture.write_text("{}", encoding="utf-8")
        blocked = self.work / "out-file"
        blocked.write_text("occupied", encoding="utf-8")
        completed = subprocess.run([sys.executable, "-B", str(OWN / "probe.py"),
                                    "--fixture", str(fixture), "--out", str(blocked)],
                                   capture_output=True, text=True, timeout=4)
        self.assertEqual(completed.returncode, 1)
        self.assertNotIn("Traceback", completed.stderr)


if __name__ == "__main__":
    unittest.main()
