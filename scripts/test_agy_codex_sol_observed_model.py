#!/usr/bin/env python3
"""Unit tests for observedModel extraction and fleet trace separation in scripts/agy_codex_sol.py."""
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.agy_codex_sol import _extract_observed_model, execute_codex_sol


def _fake_proc(stdout_bytes: bytes = b"", stderr_bytes: bytes = b"", returncode: int = 0):
    proc = MagicMock()
    proc.stdin = MagicMock()
    proc.stdout = io.BytesIO(stdout_bytes)
    proc.stderr = io.BytesIO(stderr_bytes)
    proc.wait.return_value = returncode
    proc.returncode = returncode
    return proc


class TestAgyCodexSolObservedModel(unittest.TestCase):
    def test_receiving_turn_cannot_inherit_previous_served_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.jsonl"
            path.write_text(
                '{"type":"response.completed","turn_id":"old","response":{"model":"stale"}}\n'
                '{"type":"turn.completed","turn_id":"receiving"}\n', encoding="utf-8",
            )
            self.assertEqual(_extract_observed_model(path, "receiving"), "")

    def test_extract_observed_model_returns_empty_when_absent(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            ev = Path(tmp_dir) / "events.jsonl"
            ev.write_text('{"type":"thread.started","thread_id":"t-1"}\n{"type":"turn.completed"}\n', encoding="utf-8")
            self.assertEqual(_extract_observed_model(ev), "")

    def test_extract_observed_model_ignores_turn_context_and_prefers_later_response_model(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            ev_cfg_only = Path(tmp_dir) / "cfg_only.jsonl"
            ev_cfg_only.write_text(
                '{"type":"turn_context","turn_context":{"model":"gpt-6.2-sol-cfg"}}\n',
                encoding="utf-8",
            )
            with ev_cfg_only.open("a", encoding="utf-8") as events:
                events.write('{"type":"request.started","response":{"model":"requested"}}\n')
                events.write('{"type":"message","role":"user","model":"requested"}\n')
            self.assertEqual(_extract_observed_model(ev_cfg_only), "")

            ev_served = Path(tmp_dir) / "events.jsonl"
            ev_served.write_text(
                '{"type":"turn_context","turn_context":{"model":"gpt-6.2-sol-cfg"}}\n'
                '{"type":"response.completed","response":{"model":"gpt-6.2-sol-served"}}\n'
                '{"type":"config.updated","payload":{"model":"configured-model"}}\n',
                encoding="utf-8",
            )
            self.assertEqual(_extract_observed_model(ev_served), "gpt-6.2-sol-served")

    @patch("scripts.agy_codex_sol._emit_fleet_trace")
    @patch("subprocess.Popen")
    @patch("scripts.agy_codex_sol.get_active_codex_count")
    @patch("scripts.agy_codex_sol.resolve_codex_exe")
    def test_execute_codex_sol_passes_observed_model_and_never_copies_requested(
        self, mock_resolve, mock_count, mock_popen, mock_emit
    ):
        mock_resolve.return_value = Path(r"C:\bin\codex.exe")
        mock_count.return_value = 0

        # Case 1: events.jsonl has NO model field -> actual_model must stay "" (not requested model)
        mock_popen.return_value = _fake_proc(stdout_bytes=b'{"thread_id":"thr-none"}\n')
        with tempfile.TemporaryDirectory() as tmp_dir:
            with patch("scripts.agy_codex_sol.HANDOFF_ROOT", Path(tmp_dir)):
                res = execute_codex_sol("prompt", action="obs1", model="gpt-6.2-sol")
                self.assertEqual(res["observedModel"], "")
                meta = json.loads((Path(res["sessionDir"]) / "meta.json").read_text(encoding="utf-8"))
                self.assertEqual(meta["observedModel"], "")
                self.assertEqual(mock_emit.call_args.kwargs["actual_model"], "")

        # Case 2: events.jsonl reports observed model -> recorded in meta/result/trace
        mock_popen.return_value = _fake_proc(
            stdout_bytes=b'{"type":"response.completed","thread_id":"thr-obs","response":{"model":"gpt-6.2-sol-verified"}}\n'
        )
        with tempfile.TemporaryDirectory() as tmp_dir:
            with patch("scripts.agy_codex_sol.HANDOFF_ROOT", Path(tmp_dir)):
                res = execute_codex_sol("prompt", action="obs2", model="gpt-6.2-sol")
                self.assertEqual(res["observedModel"], "gpt-6.2-sol-verified")
                meta = json.loads((Path(res["sessionDir"]) / "meta.json").read_text(encoding="utf-8"))
                self.assertEqual(meta["observedModel"], "gpt-6.2-sol-verified")
                self.assertEqual(mock_emit.call_args.kwargs["actual_model"], "gpt-6.2-sol-verified")


if __name__ == "__main__":
    unittest.main()
