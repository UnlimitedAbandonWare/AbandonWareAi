"""Contract and synthetic filesystem checks; all writes stay in this lane."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock


LANE = Path(__file__).resolve().parents[1]
RE_GOT = LANE.parents[1]
TOOLKIT = RE_GOT.parent
SPEC = importlib.util.spec_from_file_location("logfail_probe_under_test", LANE / "probe.py")
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="test-logfail-", dir=LANE)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def analyze(self, data, timeout_ms=800):
        with mock.patch.object(probe, "_load_normalizer", return_value=None):
            return probe.analyze(data, timeout_ms=timeout_ms)

    def assert_contract(self, result, source="fixture"):
        self.assertEqual(set(result), {"probe", "ok", "error_class", "suspects", "evidence", "meta"})
        self.assertEqual(result["probe"], "logfail")
        self.assertIsInstance(result["ok"], bool)
        self.assertIn(result["error_class"], (None, "crash", "zombie", "timeout", "permission", "schema"))
        self.assertEqual(set(result["meta"]), {"elapsed_ms", "source"})
        self.assertEqual(result["meta"]["source"], source)
        self.assertIs(type(result["meta"]["elapsed_ms"]), int)
        self.assertGreaterEqual(result["meta"]["elapsed_ms"], 0)
        self.assertIsInstance(result["evidence"], list)
        self.assertTrue(all(isinstance(item, str) for item in result["evidence"]))
        self.assertIsInstance(result["suspects"], list)
        for suspect in result["suspects"]:
            self.assertEqual(set(suspect), {"pid", "port", "name", "score", "reason"})
            for key in ("pid", "port"):
                self.assertTrue(suspect[key] is None or type(suspect[key]) is int)
            self.assertTrue(suspect["name"] is None or isinstance(suspect["name"], str))
            self.assertGreaterEqual(suspect["score"], 0)
            self.assertLessEqual(suspect["score"], 1)
            self.assertIsInstance(suspect["reason"], str)

    def test_classifications(self):
        cases = {
            "crash": ["OOM pid=110 port=7001", "java.lang.OutOfMemoryError: Java heap space", "process 5100 exited with code -1073741819", "exit code: 1", "Unhandled RuntimeException pid: 55"],
            "timeout": ["request timed out", "operation exceeded deadline querying pid 300", "TimeoutException", "TimeoutError"],
            "permission": ["HTTP 401 Unauthorized", "HTTP/1.1 403 Forbidden", "429", "status code=429", "upstream failed with 401", "received 429 from upstream", "Access is denied (pid 4)", "PermissionError: access denied"],
            "zombie": ["bind 127.0.0.1:8080 failed: address already in use", "pid 9999 is not running", "EADDRINUSE"],
            "schema": ["parse error", "invalid JSON", "JSONDecodeError exception", "schema validation failed", "ParseException", "SchemaError", "ParseError"],
        }
        for expected, lines in cases.items():
            for line in lines:
                with self.subTest(expected=expected, line=line):
                    result = self.analyze({"logs": [line]})
                    self.assertEqual(result["error_class"], expected)
                    self.assert_contract(result)

    def test_non_string_logs_are_schema_even_when_they_contain_error_text(self):
        for value in (None, 12345, True, [], {"text": "OOM"}, {"exception": "RuntimeError"}):
            with self.subTest(value=value):
                result = self.analyze({"logs": [value]})
                self.assertEqual(result["error_class"], "schema")
                self.assertTrue(result["ok"])

    def test_schema_for_malformed_containers_and_raw_records(self):
        for data in ([], None, {"logs": "OOM"}, {"raw_errors": {}}, {"raw_errors": [None]}, {"raw_errors": [{"text": 42}]}, {"raw_errors": [{"unexpected": True}]}, {"hang_ms": "bad"}):
            with self.subTest(data=data):
                self.assertEqual(self.analyze(data)["error_class"], "schema")

    def test_raw_errors_keep_structured_ids(self):
        result = self.analyze({"raw_errors": [{"text": "Unhandled exception", "pid": 14, "port": 18180}]})
        self.assertEqual(result["error_class"], "crash")
        self.assertEqual((result["suspects"][0]["pid"], result["suspects"][0]["port"]), (14, 18180))

    def test_bad_structured_identifiers_are_schema(self):
        for values in ({"pid": "oops"}, {"pid": True}, {"port": 65536}, {"port": -1}):
            with self.subTest(values=values):
                result = self.analyze({"raw_errors": [{"text": "unrecognized", **values}]})
                self.assertEqual(result["error_class"], "schema")

    def test_extract_pid_and_labeled_url_or_bind_port(self):
        for text, pid, port in (("pid=1122 port: 18180 OOM", 1122, 18180), ("process 5100 exited with code 7", 5100, None), ("http://127.0.0.1:18180/api timed out", None, 18180), ("bind [::1]:8080 address already in use", None, 8080)):
            with self.subTest(text=text):
                suspect = self.analyze({"logs": [text]})["suspects"][0]
                self.assertEqual((suspect["pid"], suspect["port"]), (pid, port))

    def test_pattern_counts_and_class_priority(self):
        result = self.analyze({"logs": ["OOM pid=12", "OOM pid=12", "request timed out", "HTTP 403 Forbidden"]})
        self.assertEqual(result["error_class"], "permission")
        patterns = [item for item in result["evidence"] if item.startswith("pattern=")]
        self.assertEqual(patterns[0], "pattern=oom class=crash count=2")
        oom = next(item for item in result["suspects"] if item["pid"] == 12)
        self.assertIn("count=2", oom["reason"])

    def test_healthy_or_zero_exit_logs_have_no_suspects(self):
        result = self.analyze({"logs": ["server started pid 401", "process 20 exited with code 0", "JSON document accepted", "normal log line"]})
        self.assertIsNone(result["error_class"])
        self.assertEqual(result["suspects"], [])

    def test_output_never_echoes_log_text_or_credentials(self):
        marker = "SYNTHETIC_PRIVATE_MARKER_8472"
        result = self.analyze({"logs": ["HTTP 403 Forbidden Authorization: Bearer " + marker], "raw_errors": [{"text": "RuntimeException " + marker}]})
        self.assertNotIn(marker, json.dumps(result))
        self.assertNotIn("Authorization", json.dumps(result))

    def test_fixture_merge_overlay_wins_and_expected_merges(self):
        base = self.root / "base.json"
        overlay = self.root / "overlay.json"
        base.write_text(json.dumps({"logs": ["OOM"], "raw_errors": [{"text": "HTTP 403 Forbidden"}], "expected": {"a": 1}}), encoding="utf-8")
        overlay.write_text(json.dumps({"logs": ["request timed out"], "expected": {"b": 2}}), encoding="utf-8")
        merged = probe.load_fixture(base, overlay)
        self.assertEqual(merged["logs"], ["request timed out"])
        self.assertEqual(merged["expected"], {"a": 1, "b": 2})
        result = self.analyze(merged)
        self.assertEqual(result["error_class"], "permission")
        self.assertTrue(any("class=timeout" in item for item in result["evidence"]))

    def test_hang_is_timeout_without_sleeping(self):
        with mock.patch.object(time, "sleep", side_effect=AssertionError("must not sleep")):
            started = time.monotonic()
            result = self.analyze({"hang_ms": 30000, "logs": ["healthy"]}, timeout_ms=20)
        self.assertEqual(result["error_class"], "timeout")
        self.assertLess(time.monotonic() - started, 0.2)

    def test_expired_deadline_is_handled_timeout(self):
        result = probe.analyze({"logs": ["healthy"]}, deadline=time.monotonic() - 1)
        self.assertEqual(result["error_class"], "timeout")

    def test_optional_normalizer_is_used_and_its_output_is_not_echoed(self):
        normalize = mock.Mock(return_value={"error_class": "zombie", "message": "SYNTHETIC_PRIVATE"})
        with mock.patch.object(probe, "_load_normalizer", return_value=normalize):
            result = probe.analyze({"logs": ["custom leftover failure"]})
        normalize.assert_called_once_with("custom leftover failure")
        self.assertEqual(result["error_class"], "zombie")
        self.assertNotIn("SYNTHETIC_PRIVATE", json.dumps(result))

    def test_broken_normalizer_falls_back(self):
        with mock.patch.object(probe, "_load_normalizer", return_value=mock.Mock(side_effect=ValueError("private"))):
            result = probe.analyze({"logs": ["OOM"]})
        self.assertEqual(result["error_class"], "crash")

    def test_normalizer_default_schema_does_not_mark_healthy_logs(self):
        with mock.patch.object(probe, "_load_normalizer", return_value=lambda text: {"error_class": "schema"}):
            result = probe.analyze({"logs": ["server ready", "JSON accepted", "process 401 exited with code 0"]})
        self.assertIsNone(result["error_class"])

    def test_normalizer_specific_permission_wins_over_generic_exception(self):
        with mock.patch.object(probe, "_load_normalizer", return_value=lambda text: {"error_class": "permission"}):
            result = probe.analyze({"logs": ["AccessDeniedException"]})
        self.assertEqual(result["error_class"], "permission")

    def test_numeric_http_codes_do_not_confuse_pid_port_and_exit_code(self):
        for text, expected in (("pid 401 port 403 OOM", "crash"), ("process 429 exited with code 403", "crash"), ("http://localhost:403 timed out", "timeout")):
            with self.subTest(text=text):
                self.assertEqual(self.analyze({"logs": [text]})["error_class"], expected)

    def test_normalizer_loader_uses_neighbor_without_writing_there(self):
        module = types.SimpleNamespace(normalize_error=lambda text: {"error_class": "crash"})
        fake_spec = types.SimpleNamespace(loader=types.SimpleNamespace(exec_module=lambda target: None))
        with mock.patch.object(Path, "is_file", return_value=True), mock.patch.object(probe.importlib.util, "spec_from_file_location", return_value=fake_spec), mock.patch.object(probe.importlib.util, "module_from_spec", return_value=module):
            self.assertIs(probe._load_normalizer(), module.normalize_error)

    def test_synthetic_live_newest_files_tail_and_size_caps(self):
        logs = self.root / "logs"
        runs = self.root / "var/grokbot-codex-runs"
        logs.mkdir()
        (runs / "old").mkdir(parents=True)
        (runs / "new").mkdir()
        old = logs / "old.log"
        old.write_text("HTTP 403 Forbidden", encoding="utf-8")
        latest = logs / "new.log"
        latest.write_text("HTTP 403 Forbidden\n" + "healthy\n" * 220 + "OOM pid=88 port=8088\n", encoding="utf-8")
        old_stderr = runs / "old/stderr.txt"
        old_stderr.write_text("HTTP 401 Unauthorized", encoding="utf-8")
        new_stderr = runs / "new/stderr.txt"
        new_stderr.write_bytes(b"HTTP 429\n" + b"x" * (probe.MAX_TAIL_BYTES + 100) + b"\nrequest timed out\n")
        for p in (old, old_stderr):
            os.utime(p, ns=(1, 1))
        data, notes = probe.read_live(self.root, time.monotonic() + 2)
        self.assertLessEqual(len(data["logs"]), 400)
        result = self.analyze(data)
        self.assertEqual(result["error_class"], "crash")
        self.assertFalse(any("class=permission" in item for item in result["evidence"]))
        self.assertTrue(any("class=timeout" in item for item in result["evidence"]))
        self.assertIn("live_files=2", notes)
        self.assertTrue(any(item["pid"] == 88 and item["port"] == 8088 for item in result["suspects"]))

    def test_empty_live_tree(self):
        data, notes = probe.read_live(self.root, time.monotonic() + 1)
        self.assertEqual(data, {"logs": []})
        self.assertIn("live_files=0", notes)

    def run_cli(self, *args):
        out = self.root / "out"
        completed = subprocess.run([sys.executable, "-B", str(LANE / "probe.py"), *map(str, args), "--out", str(out)], capture_output=True, text=True, timeout=4)
        self.assertNotIn("Traceback", completed.stderr)
        return completed, json.loads((out / "probe.json").read_text(encoding="utf-8"))

    def test_cli_all_five_contract_fixtures(self):
        for case in ("crash", "zombie", "timeout", "permission", "schema"):
            with self.subTest(case=case):
                completed, result = self.run_cli("--fixture", TOOLKIT / "_shared/fixtures" / (case + ".json"), "--overlay", RE_GOT / "_contract/fixtures" / (case + ".overlay.json"))
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertEqual(result["error_class"], case)
                self.assertTrue(result["ok"])
                self.assert_contract(result)

    def test_cli_healthy_logs_with_actual_optional_normalizer(self):
        fixture = self.root / "healthy.json"
        fixture.write_text(json.dumps({"logs": ["server started pid 401", "process 20 exited with code 0", "JSON accepted"]}), encoding="utf-8")
        completed, result = self.run_cli("--fixture", fixture)
        self.assertEqual(completed.returncode, 0)
        self.assertIsNone(result["error_class"])

    def test_cli_bad_json_missing_file_or_wrong_shape_is_schema(self):
        path = self.root / "bad.json"
        for text in ("{bad JSON", "[]", '{"hang_ms": NaN}'):
            path.write_text(text, encoding="utf-8")
            completed, result = self.run_cli("--fixture", path)
            self.assertEqual(completed.returncode, 0)
            self.assertEqual(result["error_class"], "schema")
        completed, result = self.run_cli("--fixture", self.root / "missing.json")
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(result["error_class"], "schema")

    def test_cli_refuses_secret_input_before_reading_it(self):
        forbidden = self.root / ".env.shared"
        with mock.patch.object(Path, "open", side_effect=AssertionError("must not open")):
            with self.assertRaises(probe.InputSchemaError):
                probe.load_fixture(forbidden)

    def test_cli_rejects_oversized_input(self):
        path = self.root / "large.json"
        path.write_bytes(b" " * (probe.MAX_INPUT_BYTES + 1))
        completed, result = self.run_cli("--fixture", path)
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(result["error_class"], "schema")

    def test_cli_invalid_mode_overlay_and_timeout_are_handled(self):
        fixture = self.root / "ok.json"
        fixture.write_text("{}", encoding="utf-8")
        for args in (("--fixture", fixture, "--live"), ("--live", "--overlay", fixture), ("--fixture", fixture, "--timeout-ms", "-1"), ("--fixture", fixture, "--timeout-ms", "oops"), ("--fix", fixture)):
            completed, result = self.run_cli(*args)
            self.assertEqual(completed.returncode, 0)
            self.assertEqual(result["error_class"], "schema")

    def test_live_main_uses_project_root_and_contract_source(self):
        out = self.root / "live-out"
        with mock.patch.object(probe, "read_live", return_value=({"logs": ["OOM"]}, ["live_files=1"])) as reader:
            self.assertEqual(probe.main(["--live", "--out", str(out)]), 0)
        self.assertEqual(reader.call_args.args[0], LANE.parents[3])
        result = json.loads((out / "probe.json").read_text(encoding="utf-8"))
        self.assert_contract(result, "live")

    def test_internal_failure_and_output_failure_exit_one(self):
        fixture = self.root / "ok.json"
        fixture.write_text("{}", encoding="utf-8")
        out = self.root / "internal"
        with mock.patch.object(probe, "load_fixture", side_effect=RuntimeError("private")), contextlib.redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(probe.main(["--fixture", str(fixture), "--out", str(out)]), 1)
        self.assertNotIn("private", stderr.getvalue())
        self.assertFalse(json.loads((out / "probe.json").read_text(encoding="utf-8"))["ok"])
        bad_out = self.root / "not-a-directory"
        bad_out.write_text("occupied", encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(probe.main(["--fixture", str(fixture), "--out", str(bad_out)]), 1)
        self.assertNotIn("Traceback", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
