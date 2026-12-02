#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for scripts/device_twin_verdict.py — stdlib only."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import device_twin_verdict as dv  # noqa: E402


def ev(stage=None, session="hash:abc123def456", ts=1000.0, **data):
    d = {"sessionHash": session}
    if stage:
        d["stage"] = stage
    d.update(data)
    return {"probe": "ORCHESTRATION", "where": "NovaFocusService.x",
            "message": stage or "m", "ts": ts, "data": d}


class HashTests(unittest.TestCase):
    def test_hash12_shape(self):
        h = dv.hash12("e46ed3af-9e75-4639-bd03-4f2e419e6201")
        self.assertRegex(h, r"^hash:[0-9a-f]{12}$")
        self.assertEqual(h, dv.hash12("  e46ed3af-9e75-4639-bd03-4f2e419e6201 "))


class FilterTests(unittest.TestCase):
    def test_only_own_session_counts(self):
        events = [
            ("f", 1, ev("focus_started", session="hash:other000000")),
            ("f", 2, ev("focus_started")),
        ]
        out = dv.filter_run_events(events, "hash:abc123def456", None)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0][1], 2)

    def test_run_start_excludes_old_events(self):
        events = [
            ("f", 1, ev("focus_started", ts=50.0)),
            ("f", 2, ev("focus_terminal", ts=150.0, outcome="success")),
        ]
        out = dv.filter_run_events(events, "hash:abc123def456", 100.0)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0][3]["data"]["stage"], "focus_terminal")

    def test_iso_ts_excluded_by_run_start(self):
        """Log-mirror events carry ISO ts — they must still be time-filtered."""
        e = ev("focus_terminal")
        e["ts"] = "2026-10-10T23:40:51.607Z"   # ISO string, not epoch
        out = dv.filter_run_events([("f", 1, e)], "hash:abc123def456", 1e12)
        self.assertEqual(len(out), 0)

    def test_observed_at_ms_drives_filtering(self):
        """data.observedAtMs (epoch ms) is the authoritative emit time."""
        e = ev("focus_terminal")
        e["ts"] = "2026-10-10T23:40:51.607Z"
        e["data"]["observedAtMs"] = 1791675651607  # epoch ms
        out = dv.filter_run_events([("f", 1, e)], "hash:abc123def456",
                                   1791675600.0)
        self.assertEqual(len(out), 1)
        out = dv.filter_run_events([("f", 1, e)], "hash:abc123def456",
                                   1791675700.0)
        self.assertEqual(len(out), 0)

    def test_event_ts_iso_parsing(self):
        self.assertAlmostEqual(
            dv.event_ts({"ts": "2026-10-10T23:40:51.607Z"}),
            1791675651.607, places=2)


class SequenceTests(unittest.TestCase):
    def _spec(self, **kw):
        s = {"id": "t", "sessionHash": "hash:abc123def456",
             "expect": kw.get("expect"), "forbid": kw.get("forbid"),
             "dom": kw.get("dom"), "runStartTs": kw.get("runStartTs"),
             "hardwareClaim": kw.get("hardwareClaim")}
        return {k: v for k, v in s.items() if v is not None}

    def test_happy_path_pass(self):
        events = [
            ("f", 1, ev("focus_started", ts=10.0)),
            ("f", 2, ev("focus_terminal", ts=20.0, outcome="success")),
        ]
        spec = self._spec(expect=[{"stage": "focus_started"},
                                  {"stage": "focus_terminal",
                                   "outcome": "success", "withinMs": 30000}],
                          runStartTs=5.0)
        v, rep = dv.verdict_for(spec, {"dom": []}, events)
        self.assertEqual(v, "PASS")
        self.assertEqual(rep["runEventCount"], 2)

    def test_missing_stage_fails(self):
        spec = self._spec(expect=[{"stage": "focus_started"},
                                  {"stage": "focus_terminal"}])
        v, rep = dv.verdict_for(spec, {}, [("f", 1, ev("focus_started"))])
        self.assertEqual(v, "FAIL")
        self.assertEqual(rep["checks"][1]["reason"], "stage_not_observed")

    def test_within_ms_gap_fails(self):
        events = [
            ("f", 1, ev("focus_started", ts=10.0)),
            ("f", 2, ev("focus_terminal", ts=70.0)),
        ]
        spec = self._spec(expect=[{"stage": "focus_started"},
                                  {"stage": "focus_terminal", "withinMs": 5000}],
                          runStartTs=5.0)
        v, rep = dv.verdict_for(spec, {}, events)
        self.assertEqual(v, "FAIL")
        self.assertIn("withinMs", rep["checks"][1]["reason"])

    def test_forbidden_event_fails(self):
        events = [("f", 9,
                   ev("x", ts=10.0, reasonCode="capture_not_active"))]
        spec = self._spec(forbid=[{"reasonCode": "capture_not_active"}])
        v, rep = dv.verdict_for(spec, {}, events)
        self.assertEqual(v, "FAIL")
        self.assertEqual(rep["checks"][0]["evidence"], "f:9")

    def test_dom_checks(self):
        spec = self._spec(dom=[{"name": "answer", "nonEmpty": True},
                               {"name": "picker", "empty": True}])
        result = {"dom": [{"name": "answer", "text": "답변"},
                          {"name": "picker", "text": "  "}]}
        v, rep = dv.verdict_for(spec, result, [])
        self.assertEqual(v, "PASS")

    def test_blocked_propagates(self):
        spec = self._spec(expect=[{"stage": "focus_started"}])
        result = {"blocked": ["asr_unavailable"]}
        events = [("f", 1, ev("focus_started", ts=1.0))]
        v, rep = dv.verdict_for(spec, result, events)
        self.assertEqual(v, "BLOCKED")

    def test_hardware_claim_never_passes(self):
        events = [("f", 1, ev("focus_presentation_done", ts=1.0))]
        spec = self._spec(expect=[{"stage": "focus_presentation_done"}],
                          hardwareClaim=True)
        v, rep = dv.verdict_for(spec, {}, events)
        self.assertEqual(v, "BLOCKED")
        self.assertIn("no_optics", rep["checks"][-1]["reason"])


class EndToEndTests(unittest.TestCase):
    def test_cli_writes_verdict_json(self):
        with tempfile.TemporaryDirectory() as td:
            run = Path(td)
            (run / "spec.json").write_text(json.dumps({
                "id": "s1", "sessionHash": dv.hash12("assist-1"),
                "expect": [{"stage": "focus_started"}],
            }), encoding="utf-8")
            (run / "result.json").write_text(json.dumps({"dom": []}),
                                             encoding="utf-8")
            events_file = run / "events.ndjson"
            events_file.write_text(json.dumps(ev(
                "focus_started", session=dv.hash12("assist-1"))) + "\n",
                encoding="utf-8")
            rc = dv.main(["--run-dir", str(run),
                          "--events", str(events_file)])
            self.assertEqual(rc, 0)
            rep = json.loads((run / "verdict.json").read_text(
                encoding="utf-8"))
            self.assertEqual(rep["verdict"], "PASS")


if __name__ == "__main__":
    unittest.main()
