#!/usr/bin/env python3
"""Unit tests for scripts/chat_trace_ndjson_analyzer.py."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import chat_trace_ndjson_analyzer as cta


def write_ndjson(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def trace_row(phase, duration_ms, **over):
    row = {
        "schemaVersion": "awx.chat-refresh-trace.v1",
        "at": "2026-11-28T00:00:00+00:00",
        "traceId": "trace-" + phase,
        "buildId": "build-1",
        "target": "dev",
        "phase": phase,
        "exitCode": 0,
        "errorMessage": None,
        "durationMs": duration_ms,
    }
    row.update(over)
    return row


class TestChatTraceNdjsonAnalyzer(unittest.TestCase):
    def test_percentile_interpolates(self):
        self.assertEqual(cta.percentile([100, 200, 300, 400], 0.50), 250.0)
        self.assertEqual(cta.percentile([100, 200, 300, 400], 0.95), 385.0)
        self.assertIsNone(cta.percentile([], 0.95))

    def test_build_apply_summary_and_bottleneck(self):
        rows = [
            trace_row("build", 100),
            trace_row("build", 200),
            trace_row("build", 300),
            trace_row("build", 400),
            trace_row("apply", 50),
            trace_row("apply", 100),
            trace_row("launch", 5, spawned=True),
        ]
        report = cta.analyze_records(rows)
        build = report["buildApply"]["build"]
        apply_ = report["buildApply"]["apply"]
        self.assertEqual(build["count"], 4)
        self.assertEqual(build["p50Ms"], 250.0)
        self.assertEqual(build["p95Ms"], 385.0)
        self.assertEqual(apply_["count"], 2)
        self.assertEqual(apply_["p50Ms"], 75.0)
        self.assertEqual(apply_["p95Ms"], 97.5)
        self.assertEqual(report["bottlenecks"][0]["phase"], "build")
        self.assertEqual(report["status"], "ok")

    def test_explicit_phase_wins_over_event_text(self):
        row = trace_row("apply", 20, event="build.completed")
        self.assertEqual(cta.normalize_phase(row), "apply")
        row = {"stage": "execution", "event": "build.completed", "duration_ms": 20}
        self.assertEqual(cta.normalize_phase(row), "build")

    def test_failure_classification_counts(self):
        rows = [
            trace_row("apply", 10, errorMessage="deadline exceeded while waiting"),
            trace_row("apply", 10, errorMessage="HTTP 401 unauthorized"),
            trace_row("build", 10, errorMessage="rate limit 429 quota exceeded"),
            trace_row("launch", 10, errorMessage="OSError: no such file", spawned=False),
            trace_row("apply", 10, exitCode=2),
            trace_row("build", 10, outcome="timeout"),
        ]
        report = cta.analyze_records(rows)
        classes = report["failureClasses"]
        self.assertEqual(classes["timeout"], 2)
        self.assertEqual(classes["auth"], 1)
        self.assertEqual(classes["rate-limit"], 1)
        self.assertEqual(classes["os-io"], 1)
        self.assertEqual(classes["exit-nonzero"], 1)
        self.assertEqual(report["failureCount"], 6)

    def test_missing_file_is_graceful_no_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.ndjson"
            report = cta.analyze_file(missing)
            self.assertEqual(report["status"], "no_data")
            self.assertFalse(report["input"]["exists"])
            self.assertEqual(report["input"]["records"], 0)
            self.assertEqual(report["buildApply"]["build"]["count"], 0)

    def test_missing_file_cli_returns_no_data_without_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.ndjson"
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                rc = cta.main(["--input", str(missing), "--format", "json"])
            self.assertEqual(rc, 3)
            payload = json.loads(stream.getvalue())
            self.assertEqual(payload["status"], "no_data")
            self.assertFalse(payload["input"]["exists"])

    def test_parse_errors_are_counted_and_valid_rows_still_analyzed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mixed.ndjson"
            path.write_text(
                "{not json}\n"
                + json.dumps(trace_row("apply", 42)) + "\n"
                + json.dumps(["not", "an", "object"]) + "\n",
                encoding="utf-8",
            )
            report = cta.analyze_file(path)
            self.assertEqual(report["status"], "ok")
            self.assertEqual(report["input"]["parseErrors"], 1)
            self.assertEqual(report["input"]["nonObjectRows"], 1)
            self.assertEqual(report["buildApply"]["apply"]["p50Ms"], 42.0)

    def test_accidental_tokens_and_user_query_are_redacted(self):
        secret = "sk-" + ("A" * 16)
        bearer_tail = "abcdef" + "1234567890"
        raw_query = "private user query text"
        rows = [
            trace_row(
                "apply",
                10,
                errorMessage="Bearer " + bearer_tail + " api_key=" + secret,
                userQuery=raw_query,
            )
        ]
        report = cta.analyze_records(rows)
        encoded = json.dumps(report, ensure_ascii=False)
        self.assertNotIn(secret, encoded)
        self.assertNotIn(bearer_tail, encoded)
        self.assertNotIn(raw_query, encoded)
        self.assertIn("***REDACTED***", encoded)
        self.assertGreater(report["input"]["redactions"]["total"], 0)

    def test_cli_json_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "launch.ndjson"
            write_ndjson(path, [trace_row("apply", 42)])
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                rc = cta.main(["--input", str(path), "--format", "json"])
            self.assertEqual(rc, 0)
            payload = json.loads(stream.getvalue())
            self.assertEqual(payload["schemaVersion"], cta.SCHEMA)
            self.assertEqual(payload["buildApply"]["apply"]["p50Ms"], 42.0)


if __name__ == "__main__":
    unittest.main()
