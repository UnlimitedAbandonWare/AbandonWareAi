"""Offline fixtures for the G2 CLI backend health report.

Run: python -B -m unittest scripts.test_g2_cli_health_report -v
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
SPEC = importlib.util.find_spec("g2_cli_health_report")
if SPEC is not None:
    import g2_cli_health_report as health
else:
    health = None


def _ev(backend: str, event: str, elapsed: int, kind: str | None = None,
        session: str = "s1", ts: str = "2026-11-12T00:00:00Z") -> dict:
    return {"ts": ts, "sessionHash": session, "backend": backend, "event": event,
            "kind": kind, "exitCode": None, "elapsedMs": elapsed}


def _write_log(directory: str, records: list[dict], extra_lines: list[str] | None = None) -> Path:
    path = Path(directory) / "failover.ndjson"
    lines = [json.dumps(rec) for rec in records] + list(extra_lines or [])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class HealthReportTests(unittest.TestCase):
    """Assert counts, latency pairing and robustness on synthetic records only."""

    def setUp(self) -> None:
        self.assertIsNotNone(health, "g2_cli_health_report implementation is missing")

    def test_counts_per_backend_event(self) -> None:
        records = [
            _ev("codex", "PROBE", 0), _ev("codex", "ATTEMPT", 200), _ev("codex", "OK", 7000),
            _ev("codex", "PROBE", 0), _ev("codex", "FAIL", 16000, "TIMEOUT"),
            _ev("api", "PROBE", 16000), _ev("api", "ATTEMPT", 16001), _ev("api", "FALLBACK", 17500),
            _ev("agy", "SKIP_OPEN", 0), _ev("devin", "SKIP_OPEN", 0),
            _ev("codex", "BREAKER_OPEN", 0, "TIMEOUT"),
            _ev("api", "HALF_OPEN", 0),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_log(tmp, records)
            events, malformed = health.parse_events(path)
        self.assertEqual(malformed, 0)
        report = health.analyze(events)
        codex, api, agy = (report["backends"][b] for b in ("codex", "api", "agy"))
        self.assertEqual(codex["events"]["PROBE"], 2)
        self.assertEqual(codex["events"]["ATTEMPT"], 1)
        self.assertEqual(codex["events"]["OK"], 1)
        self.assertEqual(codex["events"]["FAIL"], 1)
        self.assertEqual(codex["events"]["BREAKER_OPEN"], 1)
        self.assertEqual(codex["fail_kinds"], {"TIMEOUT": 1})
        self.assertEqual(api["events"]["FALLBACK"], 1)
        self.assertEqual(api["events"]["HALF_OPEN"], 1)
        self.assertEqual(agy["events"]["SKIP_OPEN"], 1)

    def test_latency_pairs_first_probe_to_terminal(self) -> None:
        records = [
            _ev("codex", "PROBE", 0), _ev("codex", "ATTEMPT", 200), _ev("codex", "OK", 7556),
            _ev("codex", "PROBE", 0), _ev("codex", "ATTEMPT", 220), _ev("codex", "FAIL", 16013, "TIMEOUT"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_log(tmp, records)
            events, _ = health.parse_events(path)
        codex = health.analyze(events)["backends"]["codex"]
        self.assertEqual(codex["ok_ms"], [7556])
        self.assertEqual(codex["fail_ms"], [16013])
        self.assertEqual(codex["timeout_ms"], [16013])

    def test_attempt_start_used_when_probe_missing(self) -> None:
        records = [_ev("api", "ATTEMPT", 5), _ev("api", "FALLBACK", 1000)]
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_log(tmp, records)
            events, _ = health.parse_events(path)
        self.assertEqual(health.analyze(events)["backends"]["api"]["fallback_ms"], [995])

    def test_turn_split_on_elapsed_reset_and_terminal(self) -> None:
        records = [
            _ev("codex", "PROBE", 0), _ev("codex", "ATTEMPT", 200), _ev("codex", "OK", 8000),
            _ev("codex", "PROBE", 0), _ev("codex", "ATTEMPT", 150), _ev("codex", "OK", 6000),
        ]
        report = health.analyze(records)
        self.assertEqual(report["turns"], 2)
        self.assertEqual(report["backends"]["codex"]["turns"], 2)
        self.assertEqual(report["backends"]["codex"]["ok_ms"], [8000, 6000])

    def test_sessions_split_before_turns(self) -> None:
        records = [
            _ev("codex", "PROBE", 0, session="a"), _ev("api", "PROBE", 0, session="b"),
            _ev("codex", "OK", 5000, session="a"), _ev("api", "FALLBACK", 3000, session="b"),
        ]
        report = health.analyze(records)
        self.assertEqual(report["sessions"], 2)
        self.assertEqual(report["turns"], 2)
        self.assertEqual(report["backends"]["codex"]["ok_ms"], [5000])
        self.assertEqual(report["backends"]["api"]["fallback_ms"], [3000])

    def test_malformed_lines_counted_and_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_log(tmp, [_ev("codex", "PROBE", 0), _ev("codex", "OK", 100)],
                              extra_lines=["{not json", json.dumps({"backend": "codex"})])
            events, malformed = health.parse_events(path)
        self.assertEqual(malformed, 2)
        self.assertEqual(len(events), 2)

    def test_unknown_event_bucketed_as_fail(self) -> None:
        report = health.analyze([_ev("codex", "PROBE", 0), _ev("codex", "WEIRD", 5)])
        self.assertEqual(report["backends"]["codex"]["events"]["FAIL"], 1)

    def test_api_breaker_open_at_turn_start(self) -> None:
        records = [
            _ev("api", "BREAKER_OPEN", 0), _ev("api", "PROBE", 0),
            _ev("api", "ATTEMPT", 0), _ev("api", "BREAKER_OPEN", 14000),
            _ev("api", "FALLBACK", 14000),
        ]
        api = health.analyze(records)["backends"]["api"]
        self.assertEqual(api["events"]["BREAKER_OPEN"], 2)
        self.assertEqual(api["fallback_ms"], [14000])

    def test_percentile_nearest_rank(self) -> None:
        self.assertIsNone(health.percentile([], 50))
        self.assertEqual(health.percentile([10], 95), 10)
        values = [100, 200, 300, 400, 500, 600, 700, 800, 900, 1000]
        self.assertEqual(health.percentile(values, 50), 500)
        self.assertEqual(health.percentile(values, 95), 1000)

    def test_main_missing_log_returns_2(self) -> None:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = health.main(["--log", "definitely/missing/failover.ndjson"])
        self.assertEqual(code, 2)
        self.assertIn("log not found", stderr.getvalue())

    def test_main_empty_log_returns_1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_log(tmp, [], extra_lines=["{broken"])
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = health.main(["--log", str(path)])
        self.assertEqual(code, 1)

    def test_main_table_and_json(self) -> None:
        records = [
            _ev("codex", "PROBE", 0), _ev("codex", "ATTEMPT", 200), _ev("codex", "OK", 7000),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_log(tmp, records)
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = health.main(["--log", str(path)])
            self.assertEqual(code, 0)
            self.assertIn("| codex |", stdout.getvalue())
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = health.main(["--log", str(path), "--json"])
            self.assertEqual(code, 0)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["backends"]["codex"]["events"]["OK"], 1)


if __name__ == "__main__":
    unittest.main()
