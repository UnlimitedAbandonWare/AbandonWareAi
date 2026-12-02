#!/usr/bin/env python3
"""Offline unit tests for scripts/orch/session_telemetry_extract.py."""
from __future__ import annotations

from datetime import datetime, timezone
import inspect
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.orch import session_telemetry_extract as ste  # noqa: E402

FAKE_SECRET = "sk-" + "FAKE1234567890"
FAKE_GH = "ghp_" + "SecretToken9999999"
RAW_PROMPT = "DO NOT EXPORT THIS USER PROMPT"


def write_jsonl(path: Path, rows: list[dict | str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(json.dumps(row, ensure_ascii=False) if isinstance(row, dict) else row for row in rows)
    path.write_text(text + "\n", encoding="utf-8")


def codex_rows() -> list[dict]:
    return [
        {"timestamp": "2026-11-28T00:10:00Z", "type": "session_meta", "payload": {"id": "c1", "model": "gpt-6.2-sol", "source": "exec"}},
        {"timestamp": "2026-11-28T00:10:01Z", "type": "turn_context", "payload": {"model": "gpt-6.2-sol", "sandbox_policy": {"type": "workspace-write"}}},
        {"timestamp": "2026-11-28T00:10:02Z", "type": "response_item", "payload": {"type": "message", "role": "user", "content": RAW_PROMPT}},
        {"timestamp": "2026-11-28T00:10:03Z", "type": "event_msg", "payload": {"type": "task_started"}},
        {"timestamp": "2026-11-28T00:10:04Z", "type": "response_item", "payload": {"type": "function_call", "name": "exec", "arguments": FAKE_SECRET}},
        {"timestamp": "2026-11-28T00:10:05Z", "type": "response_item", "payload": {"type": "custom_tool_call", "name": "wait", "input": FAKE_SECRET}},
        {"timestamp": "2026-11-28T00:10:06Z", "type": "response_item", "payload": {"type": "function_call", "name": "sleep"}},
        {"timestamp": "2026-11-28T00:10:07Z", "type": "response_item", "payload": {"type": "function_call", "name": "spawn_agent"}},
        {"timestamp": "2026-11-28T00:10:08Z", "type": "response_item", "payload": {"type": "function_call", "name": "read_file"}},
        {"timestamp": "2026-11-28T00:10:09Z", "type": "compacted", "payload": {"retained_context": FAKE_SECRET, "replacement_history": []}},
        {"timestamp": "2026-11-28T00:10:10Z", "type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {"input_tokens": 2000, "cached_input_tokens": 1500, "output_tokens": 500, "total_tokens": 2500}}}},
        {"timestamp": "2026-11-28T00:11:03Z", "type": "event_msg", "payload": {"type": "task_complete", "duration_ms": 60000, "last_agent_message": FAKE_SECRET}},
    ]


def agy_rows() -> list[dict]:
    return [
        {"type": "SYSTEM_MESSAGE", "created_at": "2026-11-28T00:12:00Z", "content": FAKE_GH, "status": "DONE"},
        {"type": "PLANNER_RESPONSE", "created_at": "2026-11-28T00:13:00Z", "model": "gemini-4-hydrogen-xhigh", "input_tokens": 4000, "output_tokens": 400, "cache_read_tokens": 2000, "status": "DONE", "tool_calls": [
            {"name": "read_file", "arguments": {"path": "x.py"}},
            {"name": "run_command", "arguments": {"command": FAKE_SECRET}},
            {"name": "invoke_subagent", "arguments": {"prompt": RAW_PROMPT}},
            {"name": "schedule", "arguments": {"text": RAW_PROMPT}},
            {"name": "edit_file", "arguments": {"content": FAKE_GH}},
        ]},
        {"type": "CHECKPOINT", "created_at": "2026-11-28T00:14:00Z", "content": FAKE_GH + " checkpoint summary", "status": "DONE"},
    ]


def write_codex(root: Path, name: str = "rollout-2026-11-28T09-10-00-test.jsonl", rows: list[dict | str] | None = None) -> Path:
    path = root / "2026" / "11" / name
    write_jsonl(path, rows if rows is not None else codex_rows())
    return path


def write_agy(root: Path, conv: str = "conv-1", rows: list[dict | str] | None = None) -> Path:
    path = root / conv / ".system_generated" / "logs" / "transcript.jsonl"
    write_jsonl(path, rows if rows is not None else agy_rows())
    return path


class SessionTelemetryExtractTests(unittest.TestCase):
    def test_source_budgets_and_stdlib_surface(self) -> None:
        source_path = ROOT / "scripts" / "orch" / "session_telemetry_extract.py"
        self.assertLessEqual(len(source_path.read_text(encoding="utf-8").splitlines()), 400)
        too_long = []
        for name, obj in inspect.getmembers(ste, inspect.isfunction):
            if obj.__module__ == ste.__name__:
                length = len(inspect.getsourcelines(obj)[0])
                if length > 55:
                    too_long.append((name, length))
        self.assertEqual(too_long, [])

    def test_timestamp_parser_iso_kst_and_epoch(self) -> None:
        self.assertEqual(ste.parse_timestamp_utc("2026-11-28 09:13:47 KST"), datetime(2026, 11, 28, 0, 13, 47, tzinfo=timezone.utc))
        self.assertEqual(ste.parse_timestamp_utc("2026-11-28T00:16:07.9083276+00:00").minute, 16)
        self.assertEqual(ste.parse_timestamp_utc("2026-11-28T00:02:23.129Z").second, 23)
        self.assertIsNone(ste.parse_timestamp_utc("not-a-timestamp"))

    def test_codex_rollout_observation_compactions_ratios_and_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            codex_dir = root / "codex"
            write_codex(codex_dir)
            data = ste.extract_session_telemetry(codex_dir=codex_dir, agy_dir=root / "missing", max_files=5, max_lines_per_file=100)
            self.assertEqual(len(data["observations"]), 1)
            obs = data["observations"][0]
            self.assertEqual(obs["model"], "gpt-6.2-sol")
            self.assertEqual(obs["access"], "edit")
            self.assertEqual(obs["state"], "DONE")
            self.assertTrue(obs["accepted"])
            self.assertEqual(obs["steps"], 5)
            self.assertEqual(obs["total_tokens"], 2500)
            self.assertEqual(obs["cache_hit_pct"], 75.0)
            self.assertEqual(obs["exec_sec"], 60.0)
            row = data["files"][0]
            self.assertEqual(row["compactions"], 1)
            self.assertEqual(row["toolCounts"], {"exec": 1, "read_file": 1, "sleep": 1, "spawn_agent": 1, "wait": 1})
            self.assertEqual(row["toolRatios"]["controlCount"], 4)
            self.assertEqual(row["toolRatios"]["directCount"], 1)
            self.assertEqual(row["toolRatios"]["controlToDirect"], 4.0)
            self.assertEqual(data["summary"]["compactions"], 1)
            serialized = json.dumps(data, ensure_ascii=False)
            for leak in (FAKE_SECRET, FAKE_GH, RAW_PROMPT):
                self.assertNotIn(leak, serialized)

    def test_agy_transcript_observation_checkpoint_ratios_and_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            agy_dir = root / "agy"
            write_agy(agy_dir)
            data = ste.extract_session_telemetry(codex_dir=root / "missing", agy_dir=agy_dir, max_files=5, max_lines_per_file=100)
            self.assertEqual(len(data["observations"]), 1)
            obs = data["observations"][0]
            self.assertEqual(obs["source_kind"], "agy")
            self.assertEqual(obs["model"], "gemini-4-hydrogen-xhigh")
            self.assertEqual(obs["access"], "edit")
            self.assertEqual(obs["state"], "DONE")
            self.assertTrue(obs["accepted"])
            self.assertEqual(obs["steps"], 1)
            self.assertEqual(obs["total_tokens"], 6400)
            self.assertEqual(obs["cache_hit_pct"], 33.3)
            self.assertEqual(obs["exec_sec"], 120.0)
            row = data["files"][0]
            self.assertEqual(row["compactions"], 1)
            self.assertEqual(row["checkpoints"], 1)
            self.assertEqual(row["compactionEvents"], 1)
            self.assertEqual(row["toolRatios"]["controlCount"], 0)
            self.assertEqual(row["toolRatios"]["directCount"], 4)
            self.assertEqual(row["toolRatios"]["controlToDirect"], 0.0)
            self.assertEqual(row["toolRatios"]["directShareOfTracked"], 1.0)
            serialized = json.dumps(data, ensure_ascii=False)
            for leak in (FAKE_SECRET, FAKE_GH, RAW_PROMPT):
                self.assertNotIn(leak, serialized)

    def test_max_files_is_total_and_line_cap_marks_malformed_bounded_rows(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            codex_dir = root / "codex"
            agy_dir = root / "agy"
            capped_rows: list[dict | str] = [
                {"timestamp": "2026-11-28T00:00:00Z", "type": "session_meta", "payload": {"model": "m1"}},
                "not json",
                {"timestamp": "2026-11-28T00:00:01Z", "type": "event_msg", "payload": {"type": "task_started"}},
                {"timestamp": "2026-11-28T00:00:02Z", "type": "event_msg", "payload": {"type": "task_complete"}},
            ]
            c1 = write_codex(codex_dir, "rollout-2026-11-28T00-00-00-c1.jsonl", capped_rows)
            c2 = write_codex(codex_dir, "rollout-2026-11-28T00-01-00-c2.jsonl")
            c3 = write_codex(codex_dir, "rollout-2026-11-28T00-02-00-c3.jsonl")
            for path, offset in ((c1, 30.0), (c2, 20.0), (c3, 10.0)):
                os.utime(path, (1700000000.0 + offset, 1700000000.0 + offset))
            write_agy(agy_dir, "conv-1")
            write_agy(agy_dir, "conv-2")
            data = ste.extract_session_telemetry(codex_dir=codex_dir, agy_dir=agy_dir, max_files=3, max_lines_per_file=2)
            self.assertEqual(len(data["files"]), 3)
            self.assertEqual(data["bounds"]["selectedFiles"], 3)
            self.assertEqual(data["bounds"]["candidateFiles"], {"codex": 3, "agy": 2})
            self.assertEqual([row["sourceKind"] for row in data["files"]], ["codex", "agy", "codex"])
            capped = next(row for row in data["files"] if "c1" in row["file"])
            self.assertTrue(capped["lineCapped"])
            self.assertEqual(capped["linesRead"], 2)
            self.assertEqual(capped["malformedLines"], 1)
            self.assertLessEqual(len(data["files"]), data["bounds"]["maxFiles"])

    def test_empty_missing_roots_are_valid_empty_extraction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data = ste.extract_session_telemetry(codex_dir=root / "no-codex", agy_dir=root / "no-agy", max_files=4, max_lines_per_file=10)
            self.assertEqual(data["observations"], [])
            self.assertEqual(data["files"], [])
            self.assertEqual(data["summary"]["files"], 0)
            self.assertEqual(data["summary"]["compactions"], 0)

    def test_cli_writes_utf8_json_and_stdout_status(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            codex_dir = root / "codex"
            agy_dir = root / "agy"
            write_codex(codex_dir)
            write_agy(agy_dir)
            out = root / "telemetry.json"
            cmd = [
                sys.executable, "-B", str(ROOT / "scripts" / "orch" / "session_telemetry_extract.py"),
                "--codex-dir", str(codex_dir), "--agy-dir", str(agy_dir), "--max-files", "2",
                "--max-lines-per-file", "100", "--out", str(out),
            ]
            proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            status = json.loads(proc.stdout.strip())
            self.assertEqual(status["status"], "ok")
            self.assertEqual(status["files"], 2)
            written = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(written["schemaVersion"], ste.SCHEMA_VERSION)
            self.assertEqual(written["summary"]["compactions"], 2)
            self.assertNotIn(RAW_PROMPT, json.dumps(written, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
