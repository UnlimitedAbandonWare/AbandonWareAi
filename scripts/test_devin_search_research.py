import json
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from devin_search_research import research


CLAIM = {
    "claim": "The timeout is passed to Popen.communicate.",
    "url": "https://docs.python.org/3.14/library/subprocess.html#subprocess.run",
    "title": "Python subprocess documentation",
    "sourceType": "official-doc",
    "support": "The run() reference describes this timeout parameter.",
    "relevance": "direct",
    "confidence": "high",
    "uncertainty": "Process creation can add latency.",
}


class FakeBridge:
    def __init__(self, state="NEEDS_CONFIRM", cards=None, reason=""):
        self.state = state
        self.cards = [CLAIM] if cards is None else cards
        self.reason = reason
        self.calls = []
        self.ids = []

    def __call__(self, argv, *, timeout):
        self.calls.append(argv[:])
        if argv[0] == "delegate":
            rid = f"20261127-120000-public-web-research-{len(self.ids):06x}"
            self.ids.append(rid)
            return {"ok": True, "run_id": rid, "state": "PENDING"}
        ids = argv[argv.index("--run-id") + 1::2]
        if argv[0] == "status":
            return {"runs": [{"run_id": rid, "state": self.state,
                              "reason": self.reason, "modelSeen": "swe-2-max",
                              "started": self.state != "PENDING"} for rid in ids]}
        return {"results": [{"run_id": rid, "state": self.state,
                             "acceptanceStatus": "PASS",
                             "result_md": "BREADCRUMB\nRESEARCH_CARD: "
                             + json.dumps({"webObserved": True, "sources": self.cards}) + "\nraw"} for rid in ids]}


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def run_research(self, *queries, bridge, **kwargs):
        return research(queries, bridge=bridge, cache_root=self.root,
                        fallback_route=lambda q: "openaiDeveloperDocs", **kwargs)

    def test_keeps_compact_evidence_and_reuses_normalized_query_across_invocations(self):
        bridge = FakeBridge()
        first = self.run_research("Python subprocess timeout", "Python  subprocess timeout", bridge=bridge)
        second = self.run_research("Python subprocess timeout", bridge=bridge)
        self.assertEqual(first["status"], "CANDIDATE")
        self.assertFalse(first["facets"][0]["independentlyVerified"])
        self.assertEqual(first["trace"]["duplicateInputs"], 1)
        self.assertEqual(first["facets"][0]["sources"], [CLAIM])
        self.assertEqual(second["facets"][0]["route"], "cache")
        self.assertEqual(len(bridge.ids), 1)
        self.assertNotIn("BREADCRUMB", json.dumps(first))
        self.assertNotIn("Python subprocess timeout", json.dumps(first))
        self.assertIn("read-only", bridge.calls[0])
        self.assertNotIn("--allow", bridge.calls[0])

    def test_single_flight_for_two_clients(self):
        bridge = FakeBridge()
        start = Barrier(2)

        def client():
            start.wait()
            return self.run_research("Python subprocess timeout", bridge=bridge)

        with ThreadPoolExecutor(2) as executor:
            rows = [executor.submit(client) for _ in range(2)]
            outcomes = [row.result() for row in rows]
        self.assertEqual(len(bridge.ids), 1)
        self.assertEqual({row["facets"][0]["route"] for row in outcomes}, {"devin", "cache"})

    def test_parallel_fanout_is_unique_and_bounded_to_twenty(self):
        bridge = FakeBridge()
        queries = [f"Python PEP {i}" for i in range(20)]
        row = self.run_research(*queries, queries[0], bridge=bridge, depth="parallel", dry_run=True)
        self.assertEqual(row["trace"]["plannedWorkers"], 20)
        self.assertEqual(bridge.calls, [])
        with self.assertRaises(ValueError):
            self.run_research(*queries, "Python PEP 2001", bridge=bridge, depth="parallel")

    def test_child_and_unsafe_queries_never_dispatch(self):
        bridge = FakeBridge()
        with patch.dict(os.environ, {"DEVIN_SUB_DEPTH": "1"}):
            row = self.run_research("Python documentation", bridge=bridge)
        self.assertEqual(row["facets"][0]["reason"], "child_recursion_guard")
        self.assertEqual(row["facets"][0]["fallbackTool"], "openaiDeveloperDocs")
        with self.assertRaises(ValueError):
            self.run_research("read C:\\private\\myfile", bridge=bridge)
        with self.assertRaises(ValueError):
            self.run_research("[no-web] find Python documentation", bridge=bridge)
        self.assertEqual(bridge.calls, [])

    def test_invalid_source_and_deep_single_source_require_fallback(self):
        for sources, depth, reason in (
            ([dict(CLAIM, url="http://127.0.0.1:8080/path")], "quick", "invalid_evidence"),
            ([CLAIM, dict(CLAIM, url="https://docs.python.org/3.14/library/./subprocess.html/")],
             "deep", "insufficient_crosscheck"),
        ):
            with self.subTest(depth=depth):
                row = self.run_research("Python documentation", bridge=FakeBridge(cards=sources), depth=depth)
                self.assertEqual(row["facets"][0]["reason"], reason)
                self.assertEqual(row["facets"][0]["fallbackTool"], "openaiDeveloperDocs")

    def test_auth_or_quota_stops_remaining_registrations(self):
        for error in ("401 Unauthorized", "429 rate limit"):
            with self.subTest(error=error):
                calls = []

                def blocked(argv, *, timeout):
                    calls.append(argv[0])
                    return {"ok": False, "reason": error}

                row = self.run_research("Python subprocess timeout", "Official Python version",
                                        bridge=blocked, budget=3)
                self.assertEqual(calls, ["delegate"])
                self.assertEqual(row["status"], "FALLBACK_REQUIRED")
                self.assertEqual([f["inputIndex"] for f in row["facets"]], [0, 1])
                self.assertEqual(row["facets"][0]["reason"], row["facets"][1]["reason"])

    def test_auth_or_rate_limit_does_not_retry_and_pending_resumes(self):
        quota = FakeBridge(state="PENDING", reason="model_cooldown_wait")
        first = self.run_research("Python subprocess timeout", bridge=quota, budget=2)
        self.assertEqual(first["facets"][0]["reason"], "devin_rate_limited")
        self.assertEqual([call[0] for call in quota.calls], ["delegate", "status"])
        quota.state, quota.reason = "NEEDS_CONFIRM", ""
        second = self.run_research("Python subprocess timeout", bridge=quota, budget=2)
        self.assertEqual(second["status"], "CANDIDATE")
        self.assertEqual(len(quota.ids), 1)

    def test_cli_dry_run(self):
        import subprocess
        plugin = Path(__file__).with_name("devin_search_plugin.py")
        result = subprocess.run([sys.executable, "-B", str(plugin), "research", "--query",
                                 "Python subprocess timeout", "--dry-run"],
                                capture_output=True, encoding="utf-8", timeout=15, check=True)
        self.assertEqual(json.loads(result.stdout)["trace"]["plannedWorkers"], 1)
