"""Contract and load behavior checks; stdlib only, all writes stay in this lane."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


LANE = Path(__file__).resolve().parents[1]
ROOT = LANE.parents[3]
SPEC = importlib.util.spec_from_file_location("load_probe", LANE / "probe.py")
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)


class LoadProbeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="test-load-", dir=LANE)
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)

    def write(self, name, value):
        path = self.work / name
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def run_cli(self, *args, out=None):
        out = out or self.work / "out"
        completed = subprocess.run(
            [sys.executable, "-B", str(LANE / "probe.py"), *map(str, args),
             "--out", str(out)], capture_output=True, text=True, timeout=5,
        )
        self.assertNotIn("Traceback", completed.stderr)
        return completed, json.loads((out / "probe.json").read_text(encoding="utf-8"))

    def check_envelope(self, doc, source="fixture"):
        self.assertEqual(set(doc), {"probe", "ok", "error_class", "suspects", "evidence", "meta"})
        self.assertEqual(doc["probe"], "load")
        self.assertIs(doc["ok"], True)
        self.assertEqual(set(doc["meta"]), {"elapsed_ms", "source"})
        self.assertEqual(doc["meta"]["source"], source)
        self.assertIs(type(doc["meta"]["elapsed_ms"]), int)
        self.assertTrue(all(isinstance(item, str) for item in doc["evidence"]))
        for item in doc["suspects"]:
            self.assertEqual(set(item), {"pid", "port", "name", "score", "reason"})

    def fixture(self, cpu=20, ram=8, processes=None):
        return self.write("fixture.json", {
            "load": {"cpu_pct": cpu, "ram_free_gb": ram},
            "processes": processes or [],
        })

    def test_timeout_overlay_is_pressure_and_never_sleeps_hang_ms(self):
        start = time.monotonic()
        completed, doc = self.run_cli(
            "--fixture", ROOT / "proc-toolkit/_shared/fixtures/timeout.json",
            "--overlay", ROOT / "proc-toolkit/re-got/_contract/fixtures/timeout.overlay.json",
        )
        self.assertEqual(completed.returncode, 0)
        self.assertLess(time.monotonic() - start, 3)
        self.check_envelope(doc)
        self.assertEqual(doc["error_class"], "timeout")
        self.assertTrue(any(s["score"] == .5 and "pressure" in s["reason"] for s in doc["suspects"]))
        self.assertIn("cpu_pct=95", doc["evidence"])
        self.assertIn("ram_free_gb=4", doc["evidence"])

    def test_threshold_boundaries(self):
        for cpu, ram, expected in [(89.9, 5, None), (90, 5, "timeout"),
                                    (0, 4.99, "timeout"), (100, 0, "timeout")]:
            with self.subTest(cpu=cpu, ram=ram):
                completed, doc = self.run_cli("--fixture", self.fixture(cpu, ram))
                self.assertEqual(completed.returncode, 0)
                self.assertEqual(doc["error_class"], expected)
                self.check_envelope(doc)
                self.assertEqual(len(doc["suspects"]), int(expected is not None))

    def test_schema_overlay_and_malformed_load(self):
        values = [None, "??", [], {}, {"cpu_pct": "95", "ram_free_gb": 4},
                  {"cpu_pct": True, "ram_free_gb": 4},
                  {"cpu_pct": 101, "ram_free_gb": 4},
                  {"cpu_pct": 2, "ram_free_gb": -1},
                  {"cpu_pct": float("nan"), "ram_free_gb": 4}]
        for value in values:
            with self.subTest(load=value):
                completed, doc = self.run_cli("--fixture", self.write("bad.json", {"load": value}))
                self.assertEqual(completed.returncode, 0)
                self.assertEqual(doc["error_class"], "schema")
                self.check_envelope(doc)
        completed, doc = self.run_cli(
            "--fixture", self.fixture(), "--overlay",
            ROOT / "proc-toolkit/re-got/_contract/fixtures/schema.overlay.json",
        )
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(doc["error_class"], "schema")

    def test_invalid_json_and_missing_input_are_handled(self):
        broken = self.work / "broken.json"
        broken.write_text('{"load":', encoding="utf-8")
        for path in [broken, self.work / "absent.json"]:
            completed, doc = self.run_cli("--fixture", path)
            self.assertEqual(completed.returncode, 0)
            self.assertEqual(doc["error_class"], "schema")

    def test_overlay_merge_replaces_load_and_merges_expected(self):
        base = {"load": {"cpu_pct": 20, "ram_free_gb": 9}, "expected": {"a": 1, "b": 2}}
        overlay = {"load": {"cpu_pct": 90, "ram_free_gb": 9}, "expected": {"b": 3}}
        merged = probe.load_fixture(self.write("base.json", base), self.write("overlay.json", overlay))
        self.assertEqual(merged["expected"], {"a": 1, "b": 3})
        self.assertEqual(merged["load"], overlay["load"])
        self.assertEqual(base["expected"], {"a": 1, "b": 2})

    def test_independent_top_ten_rankings_with_identity(self):
        processes = [{"pid": i, "ppid": 0, "name": f"p{i}",
                      "cpu_pct": i, "ram_gb": 21-i} for i in range(1, 21)]
        completed, doc = self.run_cli("--fixture", self.fixture(processes=processes))
        self.assertEqual(completed.returncode, 0)
        metrics = dict(item.split("=", 1) for item in doc["evidence"] if "=" in item)
        top_cpu, top_ram = json.loads(metrics["top_cpu"]), json.loads(metrics["top_ram"])
        self.assertEqual([p["pid"] for p in top_cpu], list(range(20, 10, -1)))
        self.assertEqual([p["pid"] for p in top_ram], list(range(1, 11)))
        self.assertEqual(set(top_cpu[0]), {"pid", "ppid", "name", "cpu_pct", "ram_gb"})

    def test_bad_process_records_are_schema(self):
        for processes in ["bad", [None], [{"pid": "1", "name": "x", "ppid": 0}],
                          [{"pid": 1, "name": "x", "ppid": 0, "ram_gb": -1}]]:
            completed, doc = self.run_cli("--fixture", self.write("bad-process.json", {
                "load": {"cpu_pct": 20, "ram_free_gb": 8}, "processes": processes}))
            self.assertEqual(completed.returncode, 0)
            self.assertEqual(doc["error_class"], "schema")

    def test_watch_writes_exact_count_and_last_probe(self):
        completed, doc = self.run_cli("--fixture", self.fixture(), "--watch", 3, "--every", .001)
        self.assertEqual(completed.returncode, 0)
        rows = [json.loads(row) for row in (self.work / "out/load.jsonl").read_text().splitlines()]
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[-1], doc)
        for row in rows:
            self.check_envelope(row)

    def test_invalid_watch_and_timeout_arguments_are_handled_schema(self):
        for args in [("--watch", 0), ("--watch", 121), ("--watch", "bad"),
                     ("--every", 0), ("--every", "nan"), ("--timeout-ms", -1)]:
            completed, doc = self.run_cli("--fixture", self.fixture(), *args)
            self.assertEqual(completed.returncode, 0)
            self.assertEqual(doc["error_class"], "schema")

    def fake_psutil(self):
        class Gone(Exception):
            pass
        class Denied(Exception):
            pass
        process = SimpleNamespace(
            pid=7, ppid=lambda: 1, name=lambda: "worker.exe",
            cpu_percent=lambda interval=None: 75,
            memory_info=lambda: SimpleNamespace(rss=2 * 1024**3),
        )
        module = SimpleNamespace(
            process_iter=lambda: iter([process]),
            cpu_percent=lambda interval: 91,
            virtual_memory=lambda: SimpleNamespace(available=4 * 1024**3),
            NoSuchProcess=Gone, ZombieProcess=Gone, AccessDenied=Denied,
        )
        return module, process

    def test_live_uses_half_second_sampling_and_available_ram(self):
        module, process = self.fake_psutil()
        with patch.object(probe.importlib, "import_module", return_value=module), \
                patch.object(module, "cpu_percent", return_value=91) as cpu:
            with patch.object(process, "cpu_percent", return_value=75) as process_cpu:
                doc = probe.collect("live", None, None, 800)
        self.check_envelope(doc, "live")
        cpu.assert_called_once_with(interval=.5)
        self.assertEqual(process_cpu.call_count, 2)
        self.assertEqual(doc["error_class"], "timeout")
        self.assertIn("ram_free_gb=4", doc["evidence"])
        self.assertTrue(any('"ppid":1' in item for item in doc["evidence"]))

    def test_live_short_budget_does_not_sample(self):
        module, _ = self.fake_psutil()
        with patch.object(probe.importlib, "import_module", return_value=module), \
                patch.object(module, "cpu_percent") as cpu:
            doc = probe.collect("live", None, None, 100)
        cpu.assert_not_called()
        self.assertEqual(doc["error_class"], "timeout")

    def test_missing_psutil_is_handled_without_installing(self):
        with patch.object(probe.importlib, "import_module", side_effect=ImportError):
            doc = probe.collect("live", None, None, 800)
        self.assertEqual(doc["error_class"], "schema")
        self.assertTrue(doc["ok"])

    def test_live_budget_exhaustion_preserves_metrics_and_marks_partial_rankings(self):
        load = {"cpu_pct": 20, "ram_free_gb": 8, "processes": [
            {"pid": 7, "ppid": None, "name": None, "cpu_pct": 30, "ram_gb": 2}]}
        with patch.object(probe, "live_load", return_value=(load, 0, True)):
            doc = probe.collect("live", None, None, 800)
        self.assertEqual(doc["error_class"], "timeout")
        self.assertIn("cpu_pct=20", doc["evidence"])
        self.assertIn("process_coverage=partial", doc["evidence"])
        self.assertTrue(any('"pid":7' in item for item in doc["evidence"]))

    def test_watch_accepts_upper_bound_without_extra_sleep_after_last(self):
        fixture = self.fixture()
        with patch.object(probe, "collect", return_value=probe.envelope("fixture", time.monotonic())), \
                patch.object(probe.time, "sleep") as sleep:
            code = probe.main(["--fixture", str(fixture), "--out", str(self.work / "max"),
                               "--watch", "120", "--every", "0.01"])
        self.assertEqual(code, 0)
        self.assertEqual(sleep.call_count, 119)
        self.assertEqual(len((self.work / "max/load.jsonl").read_text().splitlines()), 120)

    def test_live_permission_and_disappeared_process(self):
        module, process = self.fake_psutil()
        with patch.object(probe.importlib, "import_module", return_value=module), \
                patch.object(process, "memory_info", side_effect=module.AccessDenied):
            doc = probe.collect("live", None, None, 800)
        self.assertEqual(doc["error_class"], "permission")
        with patch.object(probe.importlib, "import_module", return_value=module), \
                patch.object(process, "memory_info", side_effect=module.NoSuchProcess):
            doc = probe.collect("live", None, None, 800)
        self.assertEqual(doc["error_class"], "timeout")  # Host pressure remains visible.

    def test_internal_crash_is_exit_one_with_contract_document(self):
        fixture = self.fixture()
        out = self.work / "crashed"
        with patch.object(probe, "collect", side_effect=RuntimeError("private detail")):
            code = probe.main(["--fixture", str(fixture), "--out", str(out)])
        doc = json.loads((out / "probe.json").read_text())
        self.assertEqual(code, 1)
        self.assertFalse(doc["ok"])
        self.assertEqual(doc["error_class"], "crash")
        self.assertNotIn("private detail", json.dumps(doc))

    def test_watch_output_close_failure_is_exit_one_without_traceback(self):
        fixture = self.fixture()
        stream = SimpleNamespace(write=lambda value: None, flush=lambda: None,
                                 close=lambda: (_ for _ in ()).throw(OSError()))
        with patch.object(Path, "open", return_value=stream), \
                patch.object(probe, "write_probe") as write, \
                patch.object(probe, "collect", return_value=probe.envelope("fixture", time.monotonic())):
            code = probe.main(["--fixture", str(fixture), "--out", str(self.work / "close-error"),
                               "--watch", "1"])
        self.assertEqual(code, 1)
        self.assertEqual(write.call_args.args[1]["error_class"], "crash")
        self.assertFalse(write.call_args.args[1]["ok"])


if __name__ == "__main__":
    unittest.main()
