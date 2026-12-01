#!/usr/bin/env python
"""Unit tests for scripts/devin_sol_evidence_packet.py (stdlib only)."""

import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent / "devin_sol_evidence_packet.py"
spec = importlib.util.spec_from_file_location("devin_sol_evidence_packet", SCRIPT)
pkt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pkt)

FILE_BODY = """line one
line two has ANCHOR_TEXT here
line three
line four
line five
"""

ATIF_FIXTURE = {
    "schema_version": "ATIF-v1.7",
    "session_id": "sess-private-id-123",
    "agent": {"name": "devin", "version": "3000.10.48", "model_name": "SWE-2 Max"},
    "steps": [
        {"step_id": 1, "source": "system", "message": "system prompt MARK"},
        {"step_id": 2, "source": "agent",
         "message": "reading files ROLLOUT_MARK",
         "reasoning_content": "private reasoning ROLLOUT_MARK",
         "tool_calls": [{"function_name": "read",
                         "arguments": {"file_path": "src/foo.py"},
                         "result": "ok"}],
         "metrics": {"prompt_tokens": 1000, "completion_tokens": 100,
                     "cached_tokens": 900}},
        {"step_id": 3, "source": "agent",
         "tool_calls": [{"function_name": "exec",
                         "arguments": {"command": "pytest -q ROLLOUT_MARK"}}],
         "metrics": {"prompt_tokens": 1200, "completion_tokens": 150,
                     "cached_tokens": 1000}},
    ],
    "final_metrics": {"total_prompt_tokens": 2200,
                      "total_completion_tokens": 250,
                      "total_cached_tokens": 1900,
                      "total_steps": 3},
}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def write_export(run, obj):
    text = obj if isinstance(obj, str) else json.dumps(obj)
    (Path(run) / "conversation.export").write_text(text, encoding="utf-8")


def make_run(root, changed, status="DONE", anchor="ANCHOR_TEXT", line=2,
             evidence=None, acceptance=None, summary="did the thing"):
    run = Path(root) / "run-1"
    run.mkdir(parents=True, exist_ok=True)
    fpath = Path(root) / changed
    fpath.parent.mkdir(parents=True, exist_ok=True)
    fpath.write_bytes(FILE_BODY.encode("utf-8"))
    result = {
        "status": status,
        "summary": summary,
        "sha256": sha(FILE_BODY.encode("utf-8")),
        "line": line,
        "anchor": anchor,
        "source": changed,
        "evidence": evidence or [
            "python -B -m unittest scripts/test_x.py -> exit 0",
            changed + ":2 \"line two has ANCHOR_TEXT here\"",
        ],
        "acceptance": acceptance or [
            {"check": "test passes", "result": "PASS",
             "evidence": "cmd -> exit 0"}
        ],
        "changedFiles": [changed],
    }
    (run / "result.json").write_text(json.dumps(result), encoding="utf-8")
    return run, result


class PacketBuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_packet_under_cap_and_sha(self):
        run, result = make_run(self.root, "src/foo.py")
        p = pkt.build_packet(run, self.root)
        self.assertLessEqual(pkt.packet_bytes(p), 3072)
        f = p["changedFiles"][0]
        self.assertEqual(f["sha256"], result["sha256"])
        self.assertFalse(f.get("missing"))
        self.assertEqual(f["lineCount"], 5)

    def test_anchor_verified(self):
        run, _ = make_run(self.root, "src/foo.py")
        p = pkt.build_packet(run, self.root)
        self.assertTrue(p["changedFiles"][0]["anchorVerified"])
        self.assertTrue(p["verification"]["anchorsOk"])
        ex = p["changedFiles"][0]["excerpt"]
        self.assertEqual(ex["start"], 1)
        self.assertTrue(any("ANCHOR_TEXT" in ln["t"] for ln in ex["lines"]))

    def test_anchor_mismatch(self):
        run, _ = make_run(self.root, "src/foo.py", anchor="NOTPRESENT", line=9)
        p = pkt.build_packet(run, self.root)
        self.assertFalse(p["changedFiles"][0]["anchorVerified"])
        self.assertFalse(p["verification"]["anchorsOk"])

    def test_missing_file_flagged(self):
        run, _ = make_run(self.root, "src/foo.py")
        result = json.loads((run / "result.json").read_text(encoding="utf-8"))
        result["changedFiles"] = ["src/gone.py"]
        (run / "result.json").write_text(json.dumps(result), encoding="utf-8")
        p = pkt.build_packet(run, self.root)
        self.assertTrue(p["changedFiles"][0]["missing"])
        self.assertFalse(p["verification"]["filesOk"])
        self.assertIn("src/gone.py", p["verification"]["missingFiles"])

    def test_receipts_extracted(self):
        run, _ = make_run(self.root, "src/foo.py")
        p = pkt.build_packet(run, self.root)
        kinds = {r["kind"] for r in p["receipts"]}
        self.assertIn("acceptance", kinds)
        self.assertIn("cmd", kinds)
        acc = [r for r in p["receipts"] if r["kind"] == "acceptance"][0]
        self.assertEqual(acc["result"], "PASS")

    def test_big_run_shrinks_under_cap(self):
        ev = ["x:1 \"{}\"".format("y" * 300) for _ in range(40)]
        acc = [{"check": "c" * 200, "result": "PASS", "evidence": "e" * 300}
               for _ in range(10)]
        run, _ = make_run(self.root, "src/foo.py", evidence=ev, acceptance=acc,
                          summary="s" * 400)
        p = pkt.build_packet(run, self.root)
        self.assertLessEqual(pkt.packet_bytes(p), 3072)
        self.assertFalse(p.get("overCap"))

    def test_missing_result_json(self):
        run = Path(self.root) / "empty-run"
        run.mkdir()
        p = pkt.build_packet(run, self.root)
        self.assertEqual(p["status"], "UNKNOWN")
        self.assertFalse(p["verification"]["filesOk"])

    def test_sha_match_declared(self):
        run, _ = make_run(self.root, "src/foo.py")
        p = pkt.build_packet(run, self.root)
        self.assertTrue(p["verification"]["declaredSha256Match"])

    def test_emit_writes_json_and_md(self):
        run, _ = make_run(self.root, "src/foo.py")
        p = pkt.build_packet(run, self.root)
        base = pkt.emit(p, Path(self.root) / "out")
        jp = base.with_suffix(".packet.json")
        mp = base.with_suffix(".packet.md")
        self.assertTrue(jp.is_file())
        self.assertTrue(mp.is_file())
        self.assertEqual(json.loads(jp.read_text(encoding="utf-8"))["runId"],
                         "run-1")
        self.assertIn("sol-packet run-1", mp.read_text(encoding="utf-8"))

    def test_secret_line_redacted(self):
        run, _ = make_run(self.root, "src/foo.py")
        fpath = Path(self.root) / "src/foo.py"
        fpath.write_text("a\napi_key = \"abcdefghijklmnop\"\nb\n", encoding="utf-8")
        p = pkt.build_packet(run, self.root)
        ex = p["changedFiles"][0]["excerpt"]
        self.assertTrue(any(ln["t"] == "[redacted-line]" for ln in ex["lines"]))

    def test_atif_summary_metrics_count_only(self):
        run, _ = make_run(self.root, "src/foo.py")
        write_export(run, ATIF_FIXTURE)
        p = pkt.build_packet(run, self.root)
        tel = p.get("atif")
        self.assertIsNotNone(tel)
        self.assertLessEqual(set(tel), {
            "schema", "steps", "agentSteps", "toolCalls", "promptTokens",
            "completionTokens", "cachedTokens", "cacheHitPct", "idleSec",
            "toolRepeatStreak", "errorStreak", "scopeDrift",
            "unreadTokenBurn", "dupReads", "hotLoop", "stalled", "terminal",
        })
        self.assertEqual(tel["schema"], "ATIF-v1.7")
        self.assertEqual(tel["steps"], 3)
        self.assertEqual(tel["agentSteps"], 2)
        self.assertEqual(tel["toolCalls"], 2)
        self.assertEqual(tel["promptTokens"], 2200)
        self.assertEqual(tel["completionTokens"], 250)
        self.assertEqual(tel["cachedTokens"], 1900)
        self.assertAlmostEqual(tel["cacheHitPct"], 46.3, delta=0.5)
        self.assertTrue(tel["terminal"])
        self.assertFalse(tel["hotLoop"])
        for key, val in tel.items():
            if key == "schema":
                self.assertIsInstance(val, str)
            else:
                self.assertIsInstance(val, (int, float, bool))

    def test_atif_summary_no_rollout_leak(self):
        run, _ = make_run(self.root, "src/foo.py")
        write_export(run, ATIF_FIXTURE)
        p = pkt.build_packet(run, self.root)
        blob = json.dumps(p)
        for marker in ("sess-private-id-123", "ROLLOUT_MARK",
                       "conversation.export", "export_path", "session_id",
                       "recent_tools", "file_path", "system prompt",
                       "tool_distribution"):
            self.assertNotIn(marker, blob)

    def test_atif_summary_uses_separate_native_directory_and_omits_arbitrary_schema(self):
        run, _ = make_run(self.root, "src/foo.py")
        native = run.parent / "native"
        native.mkdir()
        marker = "SYNTHETIC_PRIVATE_MARK"
        write_export(native, {**ATIF_FIXTURE, "schema_version": marker})
        packet = pkt.build_packet(run, self.root, telemetry_dir=native, run_id="bound-run")
        self.assertEqual(packet["runId"], "bound-run")
        self.assertEqual(packet["atif"]["steps"], 3)
        self.assertNotIn("schema", packet["atif"])
        self.assertNotIn(marker, json.dumps(packet))

    def test_atif_missing_export_omits_summary(self):
        run, _ = make_run(self.root, "src/foo.py")
        p = pkt.build_packet(run, self.root)
        self.assertNotIn("atif", p)

    def test_atif_malformed_export_omits_summary(self):
        run, _ = make_run(self.root, "src/foo.py")
        write_export(run, "{not valid json!!")
        p = pkt.build_packet(run, self.root)
        self.assertNotIn("atif", p)

    def test_atif_empty_export_omits_summary(self):
        run, _ = make_run(self.root, "src/foo.py")
        write_export(run, "")
        p = pkt.build_packet(run, self.root)
        self.assertNotIn("atif", p)

    def test_atif_oversized_export_skipped(self):
        run, _ = make_run(self.root, "src/foo.py")
        write_export(run, ATIF_FIXTURE)
        with mock.patch.object(pkt, "ATIF_EXPORT_MAX_BYTES", 16):
            p = pkt.build_packet(run, self.root)
        self.assertNotIn("atif", p)

    def test_atif_packet_stays_under_cap(self):
        run, _ = make_run(self.root, "src/foo.py")
        write_export(run, ATIF_FIXTURE)
        p = pkt.build_packet(run, self.root)
        self.assertIn("atif", p)
        self.assertLessEqual(pkt.packet_bytes(p), 3072)

    def test_fingerprint_key_order_and_exact_emit_budget(self):
        base = {"status": "DONE", "summary": "한글" * 300, "changed_files": []}
        run = Path(self.root) / "run-1"
        run.mkdir()
        result = run / "result.json"
        result.write_text(json.dumps(base), encoding="utf-8")
        first = pkt.build_packet(run, self.root, cap=450)
        result.write_text(json.dumps(dict(reversed(list(base.items())))), encoding="utf-8")
        second = pkt.build_packet(run, self.root, cap=450)
        self.assertEqual(first, second)
        path = pkt.emit(first, run).with_suffix(".packet.json")
        before = path.stat().st_mtime_ns
        pkt.emit(second, run)
        self.assertEqual(before, path.stat().st_mtime_ns)
        self.assertLessEqual(path.stat().st_size, 450)
        base["summary"] += "a"
        result.write_text(json.dumps(base), encoding="utf-8")
        changed = pkt.build_packet(run, self.root, cap=450)
        self.assertNotEqual(first["fingerprintSha256"], changed["fingerprintSha256"])
        with self.assertRaisesRegex(ValueError, "cap too small"):
            pkt.build_packet(run, self.root, cap=8)

    def test_cli_exit_zero(self):
        run, _ = make_run(self.root, "src/foo.py")
        out = Path(self.root) / "cliout"
        cp = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--run-dir", str(run),
             "--repo-root", self.root, "--out", str(out)],
            capture_output=True, text=True)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn("packet run-1", cp.stdout)
        self.assertTrue((out / "run-1.packet.json").is_file())


if __name__ == "__main__":
    unittest.main()
