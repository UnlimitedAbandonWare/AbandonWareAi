# -*- coding: utf-8 -*-
"""Tests for scripts/codex_thread_rotate_advisor.py (RED-first fixtures).

Builds four fake rollout-*.jsonl sessions in a temp dir:
  - small      : recent, low tokens                    -> must NOT be flagged
  - big        : recent, input > 20M                   -> flagged (input_tokens)
  - old        : started+idle > 3d, no recent activity -> dormant (not flagged)
  - old_active : started > 3d ago but active now       -> flagged (age_days)
Runs the advisor CLI on the temp sessions dir and asserts flags,
dormant counting, HANDOFF_<id8>.md artifacts, REPORT.md, --json output.
"""
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ADVISOR = ROOT / "scripts" / "codex_thread_rotate_advisor.py"

SID_SMALL = "11111111-1111-4111-8111-aaaaaaaa0001"
SID_BIG = "22222222-2222-4222-8222-bbbbbbbb0002"
SID_OLD = "33333333-3333-4333-8333-cccccccc0003"
SID_OLD_ACTIVE = "44444444-4444-4444-8444-dddddddd0004"


def _line(ts, typ, payload):
    return json.dumps({"timestamp": ts, "type": typ, "payload": payload})


def _meta(ts, sid):
    return _line(ts, "session_meta", {
        "session_id": sid, "id": sid, "timestamp": ts, "cwd": str(ROOT)})


def _token_count(ts, inp, cached):
    return _line(ts, "event_msg", {"type": "token_count", "info": {
        "total_token_usage": {"input_tokens": inp,
                              "cached_input_tokens": cached,
                              "output_tokens": 10,
                              "total_tokens": inp + 10},
        "model_context_window": 475000}})


def _tool_call(ts, cmd):
    return _line(ts, "response_item", {"type": "custom_tool_call",
                                       "name": "exec", "input": cmd})


def _done(ts, text):
    return _line(ts, "event_msg", {"type": "task_complete",
                                   "last_agent_message": text})


def _write_rollout(sess_root, sid, lines):
    p = Path(sess_root) / "2026" / "11" / "01" / (
        f"rollout-2026-11-01T00-00-00-{sid}.jsonl")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")


class TestRotateAdvisor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sess = Path(self.tmp.name) / "sessions"
        self.out = Path(self.tmp.name) / "out"
        self.out_wide = Path(self.tmp.name) / "out_wide"
        now = datetime.now(timezone.utc)
        t_now = _iso(now)
        t_old = _iso(now - timedelta(days=4))
        t_veryold = _iso(now - timedelta(days=10))

        _write_rollout(self.sess, SID_SMALL, [
            _meta(t_now, SID_SMALL),
            _token_count(t_now, 5000, 1000),
            _tool_call(t_now, "Get-Content AGENTS.md"),
            _done(t_now, "small thread done"),
        ])
        _write_rollout(self.sess, SID_BIG, [
            _meta(t_now, SID_BIG),
            _token_count(t_now, 5_000_000, 1_000_000),
            _token_count(t_now, 25_000_000, 20_000_000),
            _tool_call(t_now, "Get-Content .agents/skills/x/SKILL.md"),
            _tool_call(t_now, "Get-Content AGENTS.md"),
            _done(t_now, "big thread still working on rotation"),
        ])
        _write_rollout(self.sess, SID_OLD, [
            _meta(t_old, SID_OLD),
            _token_count(t_old, 100_000, 50_000),
            _done(t_old, "old thread last note"),
        ])
        _write_rollout(self.sess, SID_OLD_ACTIVE, [
            _meta(t_veryold, SID_OLD_ACTIVE),
            _token_count(t_veryold, 100_000, 50_000),
            _token_count(t_now, 120_000, 60_000),
            _done(t_now, "old thread still active today"),
        ])

        proc = subprocess.run(
            [sys.executable, "-B", str(ADVISOR),
             "--sessions-dir", str(self.sess),
             "--out-dir", str(self.out), "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.stdout, self.stderr = proc.stdout, proc.stderr
        self.assertEqual(proc.returncode, 0,
                         f"advisor exit {proc.returncode}: {proc.stderr[:500]}")
        self.report = json.loads(proc.stdout)

    def _flagged_ids(self):
        return {r["session_id"] for r in self.report["flagged"]}

    def test_flagged_threads(self):
        self.assertEqual(self._flagged_ids(), {SID_BIG, SID_OLD_ACTIVE})

    def test_flag_reasons(self):
        reasons = {r["session_id"]: r["reasons"] for r in self.report["flagged"]}
        self.assertIn("input_tokens", reasons[SID_BIG])
        self.assertEqual(reasons[SID_OLD_ACTIVE], ["age_days"])

    def test_dormant_not_flagged(self):
        dormant = {r["session_id"]: r for r in self.report["dormant"]}
        self.assertIn(SID_OLD, dormant)
        self.assertNotIn(SID_OLD, self._flagged_ids())
        self.assertIn("age_days", dormant[SID_OLD]["reasons"])
        self.assertGreater(dormant[SID_OLD]["idle_days"], 3.9)

    def test_active_days_override(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(ADVISOR),
             "--sessions-dir", str(self.sess),
             "--out-dir", str(self.out_wide),
             "--active-days", "30", "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0,
                         f"advisor exit {proc.returncode}: {proc.stderr[:500]}")
        rep = json.loads(proc.stdout)
        self.assertIn(SID_OLD, {r["session_id"] for r in rep["flagged"]})
        self.assertEqual(rep["dormant"], [])

    def test_metrics(self):
        rows = {r["session_id"]: r for r in self.report["threads"]}
        self.assertEqual(rows[SID_BIG]["last_input_tokens"], 25_000_000)
        self.assertAlmostEqual(rows[SID_BIG]["cached_ratio"], 0.8, places=2)
        self.assertEqual(rows[SID_BIG]["skill_md_reads"], 1)
        self.assertEqual(rows[SID_BIG]["agents_md_reads"], 1)
        self.assertGreater(rows[SID_OLD]["age_days"], 3.9)
        self.assertTrue(rows[SID_OLD]["dormant"])
        self.assertFalse(rows[SID_OLD_ACTIVE]["dormant"])

    def test_handoff_files(self):
        handoffs = sorted(self.out.glob("HANDOFF_*.md"))
        self.assertEqual(len(handoffs), 2)
        names = {h.name for h in handoffs}
        dormant_id8 = SID_OLD.replace("-", "")[-8:]
        self.assertNotIn(f"HANDOFF_{dormant_id8}.md", names)
        body = "\n".join(h.read_text(encoding="utf-8") for h in handoffs)
        self.assertIn("CONTEXT_PACK", body)
        self.assertIn("agent-digest", body)
        self.assertIn("still active today", body)  # last assistant summary

    def test_report_md(self):
        rep = self.out / "REPORT.md"
        self.assertTrue(rep.is_file())
        text = rep.read_text(encoding="utf-8")
        self.assertIn("flagged", text.lower())
        self.assertIn("dormant", text.lower())
        self.assertIn(SID_BIG[-8:], text)


if __name__ == "__main__":
    unittest.main()
