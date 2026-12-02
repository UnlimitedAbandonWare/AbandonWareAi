#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for scripts/g2_fast_agent_latency_harness.py (Devin3 latency harness).

Run: python -B scripts/test_g2_fast_agent_latency_harness.py
Exit 0 = all green. Stdlib only; completes in a few seconds.
"""

import importlib.util
import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HARNESS_PATH = ROOT / "scripts" / "g2_fast_agent_latency_harness.py"


def load_harness():
    spec = importlib.util.spec_from_file_location("g2_fast_agent_latency_harness", HARNESS_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _StubHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b'{"ok":true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        body = b'{"error":"unauthorized"}'
        self.send_response(401)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class TestHarness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.h = load_harness()

    def test_01_module_surface(self):
        h = self.h
        self.assertEqual(h.SCHEMA_VERSION, "awx.g2.latency-harness.v1")
        for name in ("MockG2FastAgent", "probe_http", "run_mock_suite",
                     "run_live_suite", "aggregate", "evaluate_targets",
                     "detect_environment", "build_summary", "write_summary", "main"):
            self.assertTrue(hasattr(h, name), name)

    def test_02_mock_cache_path(self):
        agent = self.h.MockG2FastAgent(profile=self.h.MockProfile.instant())
        agent.handle("status please")  # warm-up fills precomputed cache path
        s = self.h.measure_call(lambda: agent.handle("status please"), path_hint="cache")
        self.assertEqual(s["path"], "cache")
        self.assertEqual(s["status"], "ok")
        self.assertIsNotNone(s["total_ms"])
        self.assertLess(s["total_ms"], 100.0)

    def test_03_mock_normal_path_streaming(self):
        agent = self.h.MockG2FastAgent(profile=self.h.MockProfile.instant())
        s = self.h.measure_call(lambda: agent.handle("tell me a longer answer about the build"), path_hint="normal")
        self.assertEqual(s["path"], "normal")
        self.assertEqual(s["status"], "ok")
        self.assertIsNotNone(s["first_token_ms"])
        self.assertIsNotNone(s["total_ms"])
        self.assertLessEqual(s["first_token_ms"], s["total_ms"])
        self.assertGreater(s.get("token_count", 0), 0)

    def test_04_mock_fallback_path(self):
        agent = self.h.MockG2FastAgent(profile=self.h.MockProfile.instant())
        s = self.h.measure_call(lambda: agent.handle("[force-fallback] deep question"), path_hint="normal")
        self.assertEqual(s["path"], "fallback")
        self.assertEqual(s["status"], "ok")
        self.assertTrue(s.get("fallback_used"))
        self.assertIn("fast_ms", s.get("stages", {}))
        self.assertIn("fallback_ms", s.get("stages", {}))

    def test_05_aggregate_stats(self):
        h = self.h
        samples = [
            {"group": "g", "total_ms": 10.0, "first_token_ms": 5.0},
            {"group": "g", "total_ms": 20.0, "first_token_ms": 8.0},
            {"group": "g", "total_ms": 30.0, "first_token_ms": None},
            {"group": "g", "total_ms": 40.0, "first_token_ms": None},
        ]
        agg = h.aggregate(samples)["g"]
        self.assertEqual(agg["count"], 4)
        self.assertAlmostEqual(agg["total_ms"]["min"], 10.0)
        self.assertAlmostEqual(agg["total_ms"]["max"], 40.0)
        self.assertAlmostEqual(agg["total_ms"]["mean"], 25.0)
        self.assertAlmostEqual(agg["total_ms"]["p50"], 25.0)
        self.assertEqual(agg["first_token_ms"]["count"], 2)

    def test_06_evaluate_targets(self):
        h = self.h
        self.assertEqual(h.evaluate_targets("cache", 80.0)["verdict"], "within")
        self.assertEqual(h.evaluate_targets("cache", 500.0)["verdict"], "above")
        self.assertEqual(h.evaluate_targets("normal", 2500.0)["verdict"], "within")
        self.assertEqual(h.evaluate_targets("normal", 700.0)["verdict"], "below")
        self.assertEqual(h.evaluate_targets("normal", 8000.0)["verdict"], "above")
        self.assertEqual(h.evaluate_targets("fallback", 99999.0)["verdict"], "recorded")
        self.assertEqual(h.evaluate_targets("http", 5.0)["verdict"], "informational")

    def test_07_run_mock_suite(self):
        h = self.h
        samples = h.run_mock_suite(runs=2, profile=h.MockProfile.instant())
        paths = {s["path"] for s in samples}
        self.assertIn("cache", paths)
        self.assertIn("normal", paths)
        self.assertIn("fallback", paths)
        for s in samples:
            self.assertIn("total_ms", s)
            self.assertIn("target", s)

    def test_08_http_probe_local_stub(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _StubHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            url = "http://127.0.0.1:%d/probe" % srv.server_address[1]
            s = self.h.probe_http(url, method="GET", timeout=5.0)
            self.assertEqual(s["status"], "http_200")
            self.assertIsNotNone(s["first_token_ms"])
            self.assertIsNotNone(s["total_ms"])
            self.assertGreaterEqual(s["total_ms"], s["first_token_ms"])
            s2 = self.h.probe_http(url, method="POST", body=b"{}", timeout=5.0)
            self.assertEqual(s2["status"], "http_401")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_09_live_suite_unreachable_fails_soft(self):
        h = self.h
        samples = h.run_live_suite(base_url="http://127.0.0.1:9", runs=1, timeout=1.0)
        self.assertGreater(len(samples), 0)
        for s in samples:
            self.assertNotEqual(s["status"], "ok")

    def test_10_build_and_write_summary(self):
        h = self.h
        samples = h.run_mock_suite(runs=1, profile=h.MockProfile.instant())
        env = {"port18180": "unknown", "g2FastAgentSourcePresent": False}
        payload = h.build_summary(samples=samples, env=env, mode="mock", generated_at="2026-11-15T00:00:00+09:00")
        self.assertEqual(payload["schemaVersion"], "awx.g2.latency-harness.v1")
        for key in ("generatedAt", "environment", "targets", "groups", "samples", "notes"):
            self.assertIn(key, payload)
        json.dumps(payload, ensure_ascii=False)  # must serialize
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "summary.json"
            h.write_summary(payload, out)
            loaded = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(loaded["schemaVersion"], "awx.g2.latency-harness.v1")
            self.assertEqual(len(loaded["samples"]), len(samples))

    def test_summary_requires_evaluated_samples_for_overall_ok(self):
        groups = {
            "empty": [],
            "transport_error": [{"status": "error", "verdict": "informational"}],
            "informational": [{"status": "http_200", "verdict": "informational", "total_ms": 1.0}],
            "recorded_fallback": [{"status": "ok", "verdict": "recorded", "total_ms": 1.0}],
        }
        for name, samples in groups.items():
            with self.subTest(group=name):
                summary = self.h.build_summary(samples, {}, "mock", "fixture")
                self.assertEqual(summary["overall"], "no_evaluated_samples")
                self.assertEqual(summary["samples"], samples)

        for verdict, expected in (("within", "ok"), ("above", "target_misses:1")):
            with self.subTest(verdict=verdict):
                summary = self.h.build_summary(
                    [{"status": "ok", "verdict": verdict, "total_ms": 1.0}],
                    {}, "mock", "fixture")
                self.assertEqual(summary["overall"], expected)

    def test_11_detect_environment(self):
        h = self.h
        env = h.detect_environment(root=ROOT)
        self.assertIn("port18180", env)
        self.assertIn("g2FastAgentSourcePresent", env)
        self.assertIn(env["g2FastAgentSourcePresent"], (True, False))

    def test_12_jvm_route_mapping_and_eval(self):
        h = self.h
        for route in ("CACHE", "PRECOMPUTED", "LOCAL_MODEL", "FALLBACK_LLM", "DEGRADED"):
            self.assertIn(route, h.ROUTE_TO_PATH)
        self.assertEqual(h.ROUTE_TO_PATH["CACHE"], "cache")
        self.assertEqual(h.ROUTE_TO_PATH["LOCAL_MODEL"], "local")
        self.assertEqual(h.evaluate_targets("local", 1500.0)["verdict"], "within")
        self.assertEqual(h.evaluate_targets("local", 2500.0)["verdict"], "above")
        self.assertEqual(h.evaluate_targets("degraded", 5.0)["verdict"], "recorded")
        self.assertIn("G2FastLatencyProbe", h.JVM_PROBE_SOURCE)

    def test_13_jvm_suite_executes_or_fails_soft(self):
        h = self.h
        samples = h.run_jvm_suite(runs=1)
        self.assertGreater(len(samples), 0)
        prereqs = (h._fast_classes_dir() is not None and h._release_cp_dirs()
                   and h.shutil.which("java") and h.shutil.which("javac"))
        if prereqs:
            ok = [s for s in samples if s["status"] == "ok"]
            self.assertGreater(len(ok), 0, samples[:2])
            for s in ok:
                self.assertIn(s["route"], h.ROUTE_TO_PATH)
                self.assertIsNotNone(s["total_ms"])
                self.assertTrue(s["group"].startswith("jvm"))
        else:
            for s in samples:
                self.assertEqual(s["status"], "error")


if __name__ == "__main__":
    unittest.main(verbosity=2)
