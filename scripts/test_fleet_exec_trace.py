#!/usr/bin/env python3
"""test_fleet_exec_trace.py — Unit tests for the redacted fleet execution trace writer."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import fleet_exec_trace
from scripts.fleet_exec_trace import (
    TRACE_FIELDS,
    append_trace,
    main,
    normalize_record,
    redact_obj,
    redact_text,
    sanitize_fleet_id,
    trace_summary,
    verify_trace,
)


def _record(**over):
    rec = {
        "run_id": "run-1",
        "attempt_id": 1,
        "role": "sol-verifier",
        "requested_model": "gpt-6.2-sol",
        "actual_model": "gpt-6.2-sol",
        "selected_tools": ["codex.exec"],
        "fallback_chain": ["gpt-6.2-sol"],
        "claim_gen": 1,
        "duration_ms": 1200,
        "outcome": "ok",
        "failure_reason": "",
        "evidence_ref": "data/agent-handoff/x",
    }
    rec.update(over)
    return rec


class TestFleetExecTrace(unittest.TestCase):
    def test_sanitize_fleet_id(self):
        self.assertEqual(sanitize_fleet_id("fleet A/b"), "fleet-A-b")
        self.assertEqual(sanitize_fleet_id("  "), "default")
        self.assertEqual(sanitize_fleet_id("ok_fleet-1.x"), "ok_fleet-1.x")

    def test_normalize_record_defaults(self):
        rec = normalize_record({"outcome": "ok"})
        for f in TRACE_FIELDS:
            self.assertIn(f, rec)
        self.assertEqual(rec["outcome"], "ok")
        self.assertTrue(rec["run_id"])
        self.assertTrue(rec["ts"])

    def test_redact_text_secret_shapes(self):
        self.assertEqual(redact_text("key is sk-ABCDEFGHIJKLMNOP"), "key is [REDACTED]")
        self.assertIn("[REDACTED]", redact_text("Authorization: Bearer abcdef1234567890"))
        self.assertIn("[REDACTED]", redact_text("api_key=abcdef123456"))
        self.assertEqual(redact_text("nothing secret here"), "nothing secret here")

    def test_redact_text_preserves_an_existing_mask(self):
        masked = "password=[REDACTED] ERR_01"
        self.assertEqual(redact_text(masked), masked)
        self.assertEqual(redact_text("verify(password=[REDACTED])"), "verify(password=[REDACTED])")
        self.assertEqual(redact_text("password=[REDACTED]leftover ERR_01"), masked)
        self.assertEqual(redact_text(redact_text("password=example-value ERR_01")), masked)

    def test_redact_obj_secret_keys(self):
        obj = {"api_key": "plainvalue", "nested": {"token": "abc"}, "keep": "v"}
        out = redact_obj(obj)
        self.assertEqual(out["api_key"], "[REDACTED]")
        self.assertEqual(out["nested"]["token"], "[REDACTED]")
        self.assertEqual(out["keep"], "v")

    def test_append_trace_writes_json_and_md(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("scripts.fleet_exec_trace.TRACE_ROOT", Path(tmp)):
                rec = append_trace(_record(), fleet_id="f1")
                d = Path(tmp) / "f1"
                lines = (d / "trace.json").read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(lines), 1)
                stored = json.loads(lines[0])
                for f in TRACE_FIELDS:
                    self.assertIn(f, stored)
                self.assertEqual(stored["run_id"], rec["run_id"])
                md = (d / "trace.md").read_text(encoding="utf-8")
                self.assertIn("Fleet Execution Trace", md)
                self.assertIn("run-1", md)

    def test_append_trace_is_append_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("scripts.fleet_exec_trace.TRACE_ROOT", Path(tmp)):
                append_trace(_record(run_id="r1"), fleet_id="f1")
                append_trace(_record(run_id="r2"), fleet_id="f1")
                lines = (Path(tmp) / "f1" / "trace.json").read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(lines), 2)

    def test_append_trace_redacts_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("scripts.fleet_exec_trace.TRACE_ROOT", Path(tmp)):
                append_trace(
                    _record(evidence_ref="log api_key=sk-ABCDEFGHIJKLMNOP tail"),
                    fleet_id="f1",
                )
                content = (Path(tmp) / "f1" / "trace.json").read_text(encoding="utf-8")
                self.assertNotIn("sk-ABCDEFGHIJKLMNOP", content)
                self.assertIn("[REDACTED]", content)

    def test_verify_trace_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("scripts.fleet_exec_trace.TRACE_ROOT", Path(tmp)):
                append_trace(_record(), fleet_id="f1")
                res = verify_trace("f1")
                self.assertTrue(res["ok"])
                self.assertEqual(res["records"], 1)
                self.assertEqual(res["outcomes"], {"ok": 1})

    def test_verify_trace_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("scripts.fleet_exec_trace.TRACE_ROOT", Path(tmp)):
                res = verify_trace("nope")
                self.assertFalse(res["ok"])
                self.assertIn("trace_file_missing", res["errors"])

    def test_verify_trace_detects_corrupt_and_secret(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("scripts.fleet_exec_trace.TRACE_ROOT", Path(tmp)):
                d = Path(tmp) / "f1"
                d.mkdir(parents=True)
                (d / "trace.json").write_text(
                    "{not json}\n"
                    + json.dumps({"run_id": "r", "evidence_ref": "sk-ABCDEFGHIJKLMNOP"})
                    + "\n",
                    encoding="utf-8",
                )
                res = verify_trace("f1")
                self.assertFalse(res["ok"])
                self.assertTrue(any("json_error" in e for e in res["errors"]))
                self.assertTrue(any("residual_secret" in e for e in res["errors"]))
                self.assertTrue(any("missing_fields" in e for e in res["errors"]))

    def test_trace_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("scripts.fleet_exec_trace.TRACE_ROOT", Path(tmp)):
                append_trace(_record(run_id="r1", duration_ms=100), fleet_id="f1")
                append_trace(_record(run_id="r2", outcome="timeout", duration_ms=50), fleet_id="f1")
                res = trace_summary("f1")
                self.assertEqual(res["records"], 2)
                self.assertEqual(res["outcomes"]["timeout"], 1)
                self.assertEqual(res["total_duration_ms"], 150)
                self.assertEqual(res["roles"], {"sol-verifier": 2})

    def test_main_verify_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("scripts.fleet_exec_trace.TRACE_ROOT", Path(tmp)):
                append_trace(_record(), fleet_id="f1")
                self.assertEqual(main(["--fleet-id", "f1", "--verify-trace"]), 0)
                self.assertEqual(main(["--fleet-id", "missing", "--verify-trace"]), 1)

    def test_main_record_json_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("scripts.fleet_exec_trace.TRACE_ROOT", Path(tmp)):
                rc = main(["--fleet-id", "f1", "--record-json", '{"run_id":"cli-1","outcome":"ok"}'])
                self.assertEqual(rc, 0)
                res = verify_trace("f1")
                self.assertTrue(res["ok"])
                self.assertEqual(res["records"], 1)

    def test_trace_preserves_swe21_model_effort_usage_and_billing(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("scripts.fleet_exec_trace.TRACE_ROOT", Path(tmp)):
                rec = append_trace(
                    _record(
                        run_id="r-swe21",
                        agent_id="r-swe21",
                        requested_model="swe-2-1-max",
                        actual_model="SWE-2.1 Max",
                        reasoning_effort="max",
                        usage={
                            "promptTokens": 1000,
                            "completionTokens": 200,
                            "cachedTokens": 500,
                            "totalTokens": 1200,
                            "reasoningOutputTokens": 150,
                            "api_key": "sk-ABCDEFGHIJKLMNOP",
                        },
                        billing={"isFree": True, "costTier": "Free"},
                    ),
                    fleet_id="f-swe21",
                )
                self.assertEqual(rec["requested_model"], "swe-2-1-max")
                self.assertEqual(rec["reasoning_effort"], "max")
                self.assertEqual(rec["usage"]["promptTokens"], 1000)
                self.assertEqual(rec["usage"]["completionTokens"], 200)
                self.assertEqual(rec["usage"]["cachedTokens"], 500)
                self.assertEqual(rec["usage"]["totalTokens"], 1200)
                self.assertEqual(rec["usage"]["reasoningOutputTokens"], 150)
                self.assertEqual(rec["usage"]["api_key"], "[REDACTED]")
                self.assertTrue(rec["billing"]["isFree"])
                self.assertTrue(verify_trace("f-swe21")["ok"])

    def test_redact_obj_still_masks_non_numeric_or_secret_tokens(self):
        out = redact_obj({
            "token": 12345,
            "refresh_token": "abc",
            "totalTokens": "sk-ABCDEFGHIJKLMNOP",
            "usage": {"totalTokens": True},
        })
        self.assertEqual(out["token"], "[REDACTED]")
        self.assertEqual(out["refresh_token"], "[REDACTED]")
        self.assertEqual(out["totalTokens"], "[REDACTED]")
        self.assertEqual(out["usage"]["totalTokens"], "[REDACTED]")


if __name__ == "__main__":
    unittest.main()
