"""Fixture-only contract checks; every temporary write stays in this lane."""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock


LANE = Path(__file__).resolve().parents[1]
RE_GOT = LANE.parents[1]
FIXTURES = RE_GOT.parent / "_shared" / "fixtures"
OVERLAYS = RE_GOT / "_contract" / "fixtures"
SPEC = importlib.util.spec_from_file_location("portscan_probe", LANE / "probe.py")
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)


def process(pid, alive=True, name="worker.exe"):
    return {"pid": pid, "alive": alive, "name": name}


def connection(port, pid, state="Listen"):
    return {"local_port": port, "pid": pid, "state": state}


class PortscanContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="test-run-", dir=LANE / "tests")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def assert_contract(self, doc):
        self.assertEqual(set(doc), {"probe", "ok", "error_class", "suspects", "evidence", "meta"})
        self.assertEqual(doc["probe"], "portscan")
        self.assertIs(doc["ok"], True)
        self.assertIn(doc["error_class"], (None, "crash", "zombie", "timeout", "permission", "schema"))
        self.assertIsInstance(doc["evidence"], list)
        self.assertTrue(all(isinstance(item, str) for item in doc["evidence"]))
        self.assertEqual(set(doc["meta"]), {"elapsed_ms", "source"})
        self.assertIs(type(doc["meta"]["elapsed_ms"]), int)
        self.assertGreaterEqual(doc["meta"]["elapsed_ms"], 0)
        self.assertEqual(doc["meta"]["source"], "fixture")
        for item in doc["suspects"]:
            self.assertEqual(set(item), {"pid", "port", "name", "score", "reason"})
            self.assertTrue(item["pid"] is None or type(item["pid"]) is int)
            self.assertTrue(item["port"] is None or type(item["port"]) is int)
            self.assertTrue(item["name"] is None or isinstance(item["name"], str))
            self.assertGreaterEqual(item["score"], 0)
            self.assertLessEqual(item["score"], 1)
            self.assertIsInstance(item["reason"], str)

    def run_cli(self, *args):
        result = subprocess.run(
            [sys.executable, "-B", str(LANE / "probe.py"), *map(str, args)],
            capture_output=True, text=True, timeout=5,
        )
        self.assertNotIn("Traceback", result.stderr)
        return result

    def run_document(self, doc, overlay=None, timeout_ms=800):
        fixture = self.root / "fixture.json"
        fixture.write_text(json.dumps(doc), encoding="utf-8")
        args = ["--fixture", str(fixture), "--out", str(self.root / "out"),
                "--timeout-ms", str(timeout_ms)]
        if overlay is not None:
            path = self.root / "overlay.json"
            path.write_text(json.dumps(overlay), encoding="utf-8")
            args.extend(["--overlay", str(path)])
        self.assertEqual(probe.main(args), 0)
        doc = json.loads((self.root / "out" / "probe.json").read_text(encoding="utf-8"))
        self.assert_contract(doc)
        return doc

    def test_all_five_base_fixtures_with_and_without_overlays(self):
        for case in ("crash", "zombie", "timeout", "permission", "schema"):
            for with_overlay in (False, True):
                with self.subTest(case=case, overlay=with_overlay):
                    out = self.root / (case + ("-overlay" if with_overlay else "-base"))
                    args = ["--fixture", FIXTURES / (case + ".json"), "--out", out]
                    if with_overlay:
                        args += ["--overlay", OVERLAYS / (case + ".overlay.json")]
                    result = self.run_cli(*args)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    doc = json.loads((out / "probe.json").read_text(encoding="utf-8"))
                    self.assert_contract(doc)
                    self.assertEqual(doc["error_class"], case)
                    if case == "zombie":
                        self.assertEqual([(s["pid"], s["port"], s["name"]) for s in doc["suspects"]],
                                         [(9999, 8080, "dead-holder.exe")])
                    if case == "schema":
                        self.assertEqual(doc["suspects"], [])

    def test_sort_and_flag_connections_but_only_suspect_dead_listeners(self):
        doc = self.run_document({
            "processes": [process(9, False, "dead.exe"), process(2)],
            "connections": [connection(9000, 8, "Established"), connection(8080, 9),
                            connection(8080, 2), connection(7000, 3, "LISTENING")],
        })
        self.assertEqual(doc["error_class"], "zombie")
        self.assertEqual([(s["port"], s["pid"]) for s in doc["suspects"]], [(7000, 3), (8080, 9)])
        rows = [row for row in doc["evidence"] if row.startswith("connection ")]
        self.assertEqual([row.split(" state=")[0] for row in rows], [
            "connection local_port=7000 pid=3", "connection local_port=8080 pid=2",
            "connection local_port=8080 pid=9", "connection local_port=9000 pid=8",
        ])
        self.assertIn("listening=true", rows[0])
        self.assertIn("listening=false", rows[-1])

    def test_alive_listener_and_non_listener_missing_owner_are_not_suspects(self):
        doc = self.run_document({"processes": [process(1)],
                                 "connections": [connection(80, 1), connection(81, 99, "Established")]})
        self.assertIsNone(doc["error_class"])
        self.assertEqual(doc["suspects"], [])

    def test_orphans_override_alive_process_records(self):
        doc = self.run_document({"processes": [process(7)], "orphans": [process(7, True, "orphan.exe")],
                                 "connections": [connection(1234, 7)]})
        self.assertEqual(doc["error_class"], "zombie")
        self.assertEqual(doc["suspects"][0]["reason"], "listener_owner_not_alive")
        self.assertEqual(doc["suspects"][0]["name"], "orphan.exe")

    def test_overlay_replaces_collections_and_merges_expected_keys(self):
        base = {"processes": [process(1)], "connections": [connection(80, 1)],
                "expected": {"keep": True, "overwrite": "old"}}
        overlay = {"connections": [connection(81, 2)], "expected": {"overwrite": "new"}}
        doc = self.run_document(base, overlay)
        self.assertEqual(doc["suspects"][0]["port"], 81)
        merged = probe.load_fixture(self.root / "fixture.json", self.root / "overlay.json")
        self.assertEqual(merged["expected"], {"keep": True, "overwrite": "new"})

    def test_timeout_is_immediate_and_never_sleeps(self):
        fixture = json.loads((FIXTURES / "timeout.json").read_text(encoding="utf-8"))
        started = time.monotonic()
        with mock.patch("time.sleep", side_effect=AssertionError("must never sleep")):
            doc = self.run_document(fixture, timeout_ms=25)
        self.assertEqual(doc["error_class"], "timeout")
        self.assertLess(time.monotonic() - started, 1)

    def test_permission_keeps_allowed_connections_and_never_retries(self):
        fixture = json.loads((FIXTURES / "permission.json").read_text(encoding="utf-8"))
        doc = self.run_document(fixture)
        self.assertEqual(doc["error_class"], "permission")
        self.assertEqual(doc["suspects"], [])
        self.assertTrue(any("local_port=18080" in row for row in doc["evidence"]))
        self.assertEqual(doc["evidence"].count("access_denied pid=4"), 1)

    def test_malformed_json_missing_files_and_invalid_overlay_are_handled(self):
        path = self.root / "bad.json"
        path.write_text("{bad-json", encoding="utf-8")
        for fixture, overlay in [(path, None), (self.root / "missing.json", None),
                                 (FIXTURES / "zombie.json", path)]:
            with self.subTest(fixture=fixture, overlay=overlay):
                out = self.root / "invalid-out"
                args = ["--fixture", fixture, "--out", out]
                if overlay is not None:
                    args += ["--overlay", overlay]
                result = self.run_cli(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                doc = json.loads((out / "probe.json").read_text(encoding="utf-8"))
                self.assert_contract(doc)
                self.assertEqual(doc["error_class"], "schema")
                self.assertNotIn("bad-json", " ".join(doc["evidence"]))

    def test_invalid_shapes_and_scalar_types_do_not_create_findings(self):
        baseline = {"processes": [process(1)], "connections": [connection(80, 1)]}
        invalid = [[], {"connections": "wrong"}, {"processes": {}}, {"orphans": None},
                   {"access_denied_pids": [True]}, {"hang_ms": -1}, {"hang_ms": "slow"},
                   {"connections": [connection(True, 1)]},
                   {"connections": [connection(70000, 1)]},
                   {"connections": [connection(80, "1")]},
                   {"connections": [connection(80, 1, None)]},
                   {"processes": [process(1, "false")]},
                   {"processes": [process(1, name=123)]}]
        for patch in invalid:
            with self.subTest(patch=patch):
                doc = self.run_document({**copy.deepcopy(baseline), **patch} if isinstance(patch, dict) else patch)
                self.assertEqual(doc["error_class"], "schema")
                self.assertEqual(doc["suspects"], [])

    def test_null_pid_is_crash_and_preserves_other_connections(self):
        doc = self.run_document({"processes": [process(1), process(None)],
                                 "connections": [connection(80, 1), connection(81, None)]})
        self.assertEqual(doc["error_class"], "crash")
        self.assertEqual([(s["pid"], s["port"]) for s in doc["suspects"]], [(None, 81)])

    def test_cli_errors_with_output_are_schema_and_missing_output_is_internal_exit(self):
        for args in [[], ["--fixture", FIXTURES / "zombie.json", "--timeout-ms", "bad"],
                     ["--live", "--fixture", FIXTURES / "zombie.json"],
                     ["--fixture", FIXTURES / "zombie.json", "--unknown"]]:
            with self.subTest(args=args):
                out = self.root / "cli-out"
                result = self.run_cli(*args, "--out", out)
                self.assertEqual(result.returncode, 0, result.stderr)
                doc = json.loads((out / "probe.json").read_text(encoding="utf-8"))
                self.assertEqual(doc["error_class"], "schema")
        result = self.run_cli("--fixture", FIXTURES / "zombie.json")
        self.assertEqual(result.returncode, 1)

    def test_unwritable_output_is_internal_failure_without_traceback(self):
        out = self.root / "not-a-directory"
        out.write_text("occupied", encoding="utf-8")
        result = self.run_cli("--fixture", FIXTURES / "zombie.json", "--out", out)
        self.assertEqual(result.returncode, 1)

    def test_unexpected_probe_failure_is_exit_one(self):
        with mock.patch.object(probe, "load_fixture", side_effect=RuntimeError("private detail")):
            code = probe.main(["--fixture", str(FIXTURES / "zombie.json"), "--out", str(self.root / "bug")])
        self.assertEqual(code, 1)
        doc = json.loads((self.root / "bug" / "probe.json").read_text(encoding="utf-8"))
        self.assertIs(doc["ok"], False)
        self.assertEqual(doc["error_class"], "crash")
        self.assertNotIn("private detail", json.dumps(doc))

    def test_excessively_nested_json_is_schema_not_internal_failure(self):
        fixture = self.root / "nested.json"
        fixture.write_text('[' * 2000 + '0' + ']' * 2000, encoding="utf-8")
        out = self.root / "nested-out"
        self.assertEqual(probe.main(["--fixture", str(fixture), "--out", str(out)]), 0)
        doc = json.loads((out / "probe.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["error_class"], "schema")

    def test_live_mode_uses_a_synthetic_snapshot_only(self):
        snapshot = {"processes": [], "connections": [connection(18180, 1234)]}
        out = self.root / "synthetic-live"
        with mock.patch.object(probe, "collect_live", return_value=snapshot) as collect:
            self.assertEqual(probe.main(["--live", "--out", str(out)]), 0)
        collect.assert_called_once()
        doc = json.loads((out / "probe.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["meta"]["source"], "live")
        self.assertEqual(doc["error_class"], "zombie")
        self.assertEqual(doc["suspects"][0]["pid"], 1234)

    def test_blocked_synthetic_live_reader_returns_timeout_without_kill(self):
        release = threading.Event()
        finished = threading.Event()

        def blocked_reader(deadline):
            try:
                release.wait(2)
                return {"processes": [], "connections": []}
            finally:
                finished.set()

        out = self.root / "synthetic-live-timeout"
        try:
            with mock.patch.object(probe, "collect_live", side_effect=blocked_reader):
                self.assertEqual(probe.main(["--live", "--out", str(out), "--timeout-ms", "50"]), 0)
                doc = json.loads((out / "probe.json").read_text(encoding="utf-8"))
                self.assertEqual(doc["error_class"], "timeout")
                self.assertEqual(doc["meta"]["source"], "live")
        finally:
            release.set()
            self.assertTrue(finished.wait(2))


if __name__ == "__main__":
    unittest.main()
