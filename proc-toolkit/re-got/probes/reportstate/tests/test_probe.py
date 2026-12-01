"""Contract tests; all generated files stay inside the reportstate lane."""
import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

LANE = Path(__file__).resolve().parents[1]
ROOT = LANE.parents[3]
SPEC = importlib.util.spec_from_file_location("reportstate_probe", LANE / "probe.py")
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)
NOW = datetime(2026, 11, 9, 15, 0, tzinfo=timezone(timedelta(hours=9)))


def session(**changes):
    row = {"id": "synthetic-agent", "pid": 123, "alive": True,
           "report": None, "started": (NOW - timedelta(minutes=26)).isoformat()}
    row.update(changes)
    return row


class ClassificationTests(unittest.TestCase):
    def classify(self, rows, **extra):
        return probe.analyze({"agent_sessions": rows, **extra}, now=NOW)

    def test_all_shared_overlays(self):
        for case in ("crash", "zombie", "timeout", "permission", "schema"):
            with self.subTest(case=case):
                doc = probe.load_fixture(
                    ROOT / "proc-toolkit/_shared/fixtures" / (case + ".json"),
                    ROOT / "proc-toolkit/re-got/_contract/fixtures" / (case + ".overlay.json"))
                result = probe.analyze(doc, now=NOW)
                self.assertEqual(case, result["error_class"])
                self.assertTrue(result["ok"])
                self.assertEqual("fixture", result["meta"]["source"])
                if case == "zombie":
                    self.assertEqual((9999, 8080),
                                     (result["suspects"][0]["pid"], result["suspects"][0]["port"]))

    def test_empty_sessions_and_missing_sessions_are_handled(self):
        for doc in ({}, {"agent_sessions": []}):
            self.assertIsNone(probe.analyze(doc, now=NOW)["error_class"])

    def test_report_wins_over_dead_or_overdue_session(self):
        for alive in (True, False):
            result = self.classify([session(alive=alive, report="DONE", exit_code=17)])
            self.assertIsNone(result["error_class"])
            self.assertIn("agent_sessions[0]: report_present", result["evidence"])

    def test_permission_codes_are_redacted_and_not_retried(self):
        for code in (401, 403, 429):
            private = "synthetic-private-report HTTP " + str(code)
            result = self.classify([session(report=private)])
            self.assertEqual("permission", result["error_class"])
            self.assertNotIn("synthetic-private-report", json.dumps(result))

    def test_larger_numbers_are_not_http_permission_codes(self):
        self.assertIsNone(self.classify([session(report="completed 1403 records, 4290 bytes")])["error_class"])

    def test_dead_without_report_is_crash_even_when_exit_code_zero(self):
        for report in (None, "", " \n"):
            result = self.classify([session(alive=False, report=report, exit_code=0)])
            self.assertEqual("crash", result["error_class"])

    def test_dead_holder_is_zombie_and_unrelated_connection_is_ignored(self):
        rows = [session(alive=False)]
        for pid, expected in ((123, "zombie"), (456, "crash")):
            result = self.classify(rows, connections=[{"pid": pid, "local_port": 18180}])
            self.assertEqual(expected, result["error_class"])

    def test_timeout_default_custom_and_exact_boundary(self):
        for minutes, bound, expected in ((26, None, "timeout"), (25, None, None),
                                         (24, None, None), (26, 30, None), (26, 20, "timeout")):
            row = session(started=(NOW - timedelta(minutes=minutes)).isoformat())
            if bound is not None:
                row["bound_min"] = bound
            with self.subTest(minutes=minutes, bound=bound):
                self.assertEqual(expected, self.classify([row])["error_class"])

    def test_utc_z_and_future_start(self):
        row = session(started="2026-11-09T05:00:00Z")
        self.assertEqual("timeout", self.classify([row])["error_class"])
        self.assertIsNone(self.classify([session(started=(NOW + timedelta(hours=1)).isoformat())])["error_class"])

    def test_malformed_session_container(self):
        for rows in (None, "not-a-list", {}, 123):
            with self.subTest(rows=rows):
                self.assertEqual("schema", self.classify(rows)["error_class"])

    def test_malformed_session_records(self):
        bad = [None, "bad", 42, {}, session(pid="123"), session(pid=True),
               session(alive="false"), session(report={}), session(started="bad"),
               session(started="2026-11-09T05:00:00"), session(bound_min=-1),
               session(bound_min=True), session(bound_min=float("nan")),
               session(bound_min=float("inf")), session(name=3)]
        for row in bad:
            with self.subTest(row=row):
                self.assertEqual("schema", self.classify([row])["error_class"])

    def test_null_pid_is_allowed(self):
        self.assertEqual("crash", self.classify([session(pid=None, alive=False)])["error_class"])

    def test_bad_record_does_not_hide_other_sessions(self):
        result = self.classify(["bad", session(alive=False), session(report="HTTP 403")])
        self.assertEqual("permission", result["error_class"])
        self.assertEqual(3, len(result["evidence"]))

    def test_contract_priority_and_each_session_evidence(self):
        rows = [session(alive=False), session(pid=456, alive=False), session(),
                session(report="HTTP 429"), session(report="ok")]
        result = self.classify(rows, connections=[{"pid": 456, "local_port": 9000}])
        self.assertEqual("permission", result["error_class"])
        self.assertEqual(4, len(result["suspects"]))
        self.assertEqual(5, len(result["evidence"]))
        rows.pop(3)
        self.assertEqual("crash", self.classify(rows)["error_class"])

    def test_hang_budget_does_not_sleep(self):
        started = time.monotonic()
        result = self.classify([], hang_ms=30000)
        self.assertEqual("timeout", result["error_class"])
        self.assertLess(time.monotonic() - started, 0.25)

    def test_simulated_hang_is_timeout_even_with_dead_sessions(self):
        self.assertEqual("timeout", self.classify([session(alive=False)], hang_ms=30000)["error_class"])

    def test_large_integer_bound_is_handled_without_overflow(self):
        self.assertIsNone(self.classify([session(bound_min=10 ** 1000)])["error_class"])

    def test_bad_root_and_hang_are_schema(self):
        for doc in (None, [], "bad", {"hang_ms": "30000"}, {"hang_ms": -1}):
            self.assertEqual("schema", probe.analyze(doc, now=NOW)["error_class"])


class FileAndCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix=".test-", dir=LANE)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, name, value):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def invoke(self, *args, out_name="out"):
        out = self.root / out_name
        process = subprocess.run([sys.executable, "-B", str(LANE / "probe.py"),
                                  *map(str, args), "--out", str(out)],
                                 capture_output=True, text=True, timeout=5)
        self.assertNotIn("Traceback", process.stderr)
        return process, json.loads((out / "probe.json").read_text(encoding="utf-8"))

    def assert_contract(self, result):
        self.assertEqual({"probe", "ok", "error_class", "suspects", "evidence", "meta"}, set(result))
        self.assertEqual("reportstate", result["probe"])
        self.assertIsInstance(result["ok"], bool)
        self.assertIn(result["error_class"], (None, "crash", "zombie", "timeout", "permission", "schema"))
        self.assertEqual({"elapsed_ms", "source"}, set(result["meta"]))
        self.assertIs(type(result["meta"]["elapsed_ms"]), int)
        self.assertGreaterEqual(result["meta"]["elapsed_ms"], 0)
        for item in result["suspects"]:
            self.assertEqual({"pid", "port", "name", "score", "reason"}, set(item))
            for key in ("pid", "port"):
                self.assertTrue(item[key] is None or type(item[key]) is int)
            self.assertTrue(item["name"] is None or isinstance(item["name"], str))
            self.assertIsInstance(item["reason"], str)
            self.assertTrue(0 <= item["score"] <= 1)
        self.assertTrue(all(isinstance(s, str) for s in result["evidence"]))

    def test_cli_every_overlay_exits_zero_with_exact_json_keys(self):
        for case in ("crash", "zombie", "timeout", "permission", "schema"):
            with self.subTest(case=case):
                child, result = self.invoke(
                    "--fixture", ROOT / "proc-toolkit/_shared/fixtures" / (case + ".json"),
                    "--overlay", ROOT / "proc-toolkit/re-got/_contract/fixtures" / (case + ".overlay.json"),
                    out_name=case)
                self.assertEqual(0, child.returncode)
                self.assertEqual(case, result["error_class"])
                self.assertEqual("fixture", result["meta"]["source"])
                self.assert_contract(result)

    def test_overlay_wins_and_expected_dictionaries_merge(self):
        base = self.write("base.json", {"agent_sessions": [session(alive=False)],
                                        "expected": {"left": 1, "same": 0}})
        overlay = self.write("overlay.json", {"agent_sessions": [],
                                              "expected": {"right": 2, "same": 3}})
        merged = probe.load_fixture(base, overlay)
        self.assertEqual([], merged["agent_sessions"])
        self.assertEqual({"left": 1, "same": 3, "right": 2}, merged["expected"])

    def test_bad_json_bad_shape_and_missing_input_are_handled(self):
        bad = self.root / "bad.json"
        bad.write_text("{bad", encoding="utf-8")
        for index, path in enumerate((bad, self.write("list.json", []), self.root / "missing.json")):
            child, result = self.invoke("--fixture", path, out_name=str(index))
            self.assertEqual(0, child.returncode)
            self.assertEqual("schema", result["error_class"])
            self.assert_contract(result)

    def test_malformed_overlay_is_handled(self):
        child, result = self.invoke("--fixture", self.write("base.json", {}),
                                    "--overlay", self.write("bad-overlay.json", []))
        self.assertEqual((0, "schema"), (child.returncode, result["error_class"]))

    def test_utf8_bom_inputs(self):
        path = self.root / "bom.json"
        path.write_text('{"agent_sessions": []}', encoding="utf-8-sig")
        child, result = self.invoke("--fixture", path)
        self.assertEqual(0, child.returncode)
        self.assertIsNone(result["error_class"])

    def test_timeout_flag_is_honored(self):
        path = self.write("hang.json", {"hang_ms": 100})
        for budget, expected in ((50, "timeout"), (200, None)):
            child, result = self.invoke("--fixture", path, "--timeout-ms", budget,
                                        out_name=str(budget))
            self.assertEqual(0, child.returncode)
            self.assertEqual(expected, result["error_class"])

    def test_invalid_arguments_with_out_emit_schema(self):
        for index, args in enumerate(([], ["--live", "--overlay", "unused.json"],
                                      ["--fixture", "unused", "--timeout-ms", "0"],
                                      ["--live", "--fixture", "unused"], ["--unknown"])):
            child, result = self.invoke(*args, out_name=str(index))
            self.assertEqual((0, "schema"), (child.returncode, result["error_class"]))

    def test_sensitive_paths_are_rejected_without_open(self):
        for path in (".env", ".env.shared", ".secrets/file.json", "nested/auth.json"):
            with patch.object(Path, "open", side_effect=AssertionError("must not open")):
                with self.assertRaises(probe.InputError):
                    probe.load_fixture(self.root / path)

    def test_internal_failure_is_exit_one_and_ok_false(self):
        path = self.write("base.json", {})
        with patch.object(probe, "load_fixture", side_effect=RuntimeError("private detail")):
            self.assertEqual(1, probe.main(["--fixture", str(path), "--out", str(self.root / "out")]))
        result = json.loads((self.root / "out/probe.json").read_text(encoding="utf-8"))
        self.assertFalse(result["ok"])
        self.assertNotIn("private detail", json.dumps(result))

    def test_output_failure_returns_one_without_traceback(self):
        fixture = self.write("base.json", {})
        target = self.root / "existing-file"
        target.write_text("occupied", encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(1, probe.main(["--fixture", str(fixture), "--out", str(target)]))
        self.assertNotIn("Traceback", stderr.getvalue())

    def test_live_sources_are_read_only_and_exit_zero_is_not_a_report(self):
        pool = self.write("pool-state.json", {"agent_sessions": [session(alive=False, report="DONE")]})
        runs = self.root / "runs"
        run = runs / "run-a"
        run.mkdir(parents=True)
        (run / "exit_code.txt").write_text("0", encoding="utf-8")
        (run / "pid.txt").write_text("9999", encoding="utf-8")
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        with patch.object(probe, "live_snapshot", return_value=({123: False, 9999: False},
                                                               [{"pid": 9999, "local_port": 8080}])):
            doc = probe.collect_live(pool, runs)
        self.assertEqual("zombie", probe.analyze(doc, now=NOW, source="live")["error_class"])
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def test_live_config_only_pool_does_not_invent_sessions(self):
        pool = self.write("pool-state.json", {"desired": 20, "lastStarts": []})
        with patch.object(probe, "live_snapshot", return_value=({}, [])):
            doc = probe.collect_live(pool, self.root / "runs")
        self.assertEqual([], doc["agent_sessions"])

    def test_live_active_run_uses_observed_meta_pid_and_started_at(self):
        pool = self.write("pool-state.json", {"lastStarts": []})
        self.write("runs/active/meta.json", {"pid": 123, "startedAt": session()["started"],
                                             "brief": "synthetic-private-brief-path"})
        with patch.object(probe, "live_snapshot", return_value=({123: True}, [])):
            doc = probe.collect_live(pool, self.root / "runs")
        self.assertEqual(1, len(doc["agent_sessions"]))
        result = probe.analyze(doc, now=NOW, source="live")
        self.assertEqual("timeout", result["error_class"])
        self.assertNotIn("synthetic-private-brief-path", json.dumps(result))

    def test_unavailable_live_inspection_is_not_a_clean_result(self):
        pool = self.write("pool-state.json", {"lastStarts": []})
        for error_class in ("schema", "permission"):
            with patch.object(probe, "live_snapshot", side_effect=probe.InputError("inspection_unavailable", error_class)):
                doc = probe.collect_live(pool, self.root / "runs")
            self.assertEqual(error_class, probe.analyze(doc, now=NOW, source="live")["error_class"])

    def test_fixture_access_denied_is_handled_permission(self):
        with patch.object(Path, "open", side_effect=PermissionError("private file path")):
            with self.assertRaises(probe.InputError) as caught:
                probe.load_fixture(self.root / "fixture.json")
        self.assertEqual("permission", caught.exception.error_class)
        self.assertNotIn("private file path", str(caught.exception))

    def test_live_reports_detect_permission_and_bom_exit_is_supported(self):
        pool = self.write("pool-state.json", {"agent_sessions": []})
        run = self.root / "runs/a"
        run.mkdir(parents=True)
        (run / "exit_code.txt").write_text("1\n", encoding="utf-8-sig")
        (run / "last_message.txt").write_text("private synthetic 401 failure", encoding="utf-8")
        with patch.object(probe, "live_snapshot", return_value=({}, [])):
            doc = probe.collect_live(pool, run.parent)
        result = probe.analyze(doc, now=NOW, source="live")
        self.assertEqual("permission", result["error_class"])
        self.assertNotIn("private synthetic", json.dumps(result))

    def test_live_missing_pool_and_bad_exit_are_explicit(self):
        with self.assertRaises(probe.InputError):
            probe.collect_live(self.root / "missing", self.root / "runs")
        pool = self.write("pool-state.json", {})
        run = self.root / "runs/a"
        run.mkdir(parents=True)
        (run / "exit_code.txt").write_text("not a code", encoding="utf-8")
        with patch.object(probe, "live_snapshot", return_value=({}, [])):
            doc = probe.collect_live(pool, run.parent)
        self.assertEqual("schema", probe.analyze(doc, now=NOW)["error_class"])

    def test_live_deadline_returns_timeout_without_waiting_for_worker(self):
        def slow_read(*args):
            time.sleep(0.15)
            return {"agent_sessions": []}
        started = time.monotonic()
        with patch.object(probe, "collect_live", side_effect=slow_read):
            child = probe.main(["--live", "--timeout-ms", "20", "--out", str(self.root / "out")])
        self.assertEqual(0, child)
        result = json.loads((self.root / "out/probe.json").read_text(encoding="utf-8"))
        self.assertEqual("timeout", result["error_class"])
        self.assertEqual("live", result["meta"]["source"])
        self.assertLess(time.monotonic() - started, 0.12)


if __name__ == "__main__":
    unittest.main()
