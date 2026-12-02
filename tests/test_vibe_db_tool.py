#!/usr/bin/env python3
"""tests/test_vibe_db_tool.py - vibe_db_tool 단위 테스트 (DB/네트워크 불필요).

select_rows / live_call 은 mock 처리해 lane·JDBC·HTTP 없이 CLI 계약만 검증한다.
"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import vibe_db_tool as v  # noqa: E402


def _ns(**kw):
    import argparse
    base = dict(via=None, db_path=None, base_url=None, timeout=15,
                vibe=False, token=None, json=True, markdown=False,
                ascii=False, pretty=False, limit=5, keyword=None,
                table=None, kind="chat", save_baseline=False,
                compare=False, cmd="context")
    base.update(kw)
    return argparse.Namespace(**base)


def _run(fn, args):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = fn(args)
    return code, buf.getvalue()


class TestHelpers(unittest.TestCase):
    def test_table_name_rejects_injection(self):
        self.assertIsNone(v.TABLE_NAME_RE.match("x;drop table y"))
        self.assertIsNone(v.TABLE_NAME_RE.match('a"b'))
        self.assertIsNone(v.TABLE_NAME_RE.match("1abc"))
        self.assertIsNotNone(v.TABLE_NAME_RE.match("chat_session"))

    def test_like_escape(self):
        self.assertEqual(v._like_escape(r"a%b_c\d"), r"a\%b\_c\\d")

    def test_scrub_text_masks_tokenish(self):
        out = v.scrub_text("key = sk-ABCDEFGHIJKLMNOPQRSTUVWX")
        self.assertIn("...masked", out)
        self.assertNotIn("ABCDEFGHIJKLMNOPQRSTUVWX", out)

    def test_scrub_text_truncates(self):
        out = v.scrub_text("가" * 200, limit=70)
        self.assertTrue(out.endswith("..."))
        self.assertEqual(len(out), 73)

    def test_mask_rows_idempotent(self):
        cols = ["id", "api_key"]
        rows = [[1, "secretvalue123"], [2, "prefix7...masked"]]
        out = v.mask_rows(cols, rows)
        self.assertEqual(out[0][1], "secretv...masked")
        self.assertEqual(out[1][1], "prefix7...masked")

    def test_group_of(self):
        self.assertEqual(v._group_of("chat_message"), "chat")
        self.assertEqual(v._group_of("nova_focus_turn"), "nova")
        self.assertEqual(v._group_of("focus_memory_fact"), "nova")
        self.assertEqual(v._group_of("configuration_settings"), "system")
        self.assertEqual(v._group_of("awx_jobs"), "system")
        self.assertEqual(v._group_of("cfvm_snapshot"), "other")


def _fake_select(mapping):
    """sql 조각 -> (cols, rows) 반환하는 select_rows 대역."""
    def fake(args, sql):
        for frag, (cols, rows) in mapping.items():
            if frag in sql:
                return cols, rows, "test-lane"
        raise AssertionError(f"unstubbed sql: {sql[:80]}")
    return fake


class TestCommands(unittest.TestCase):
    def setUp(self):
        v._LANE["via"] = "test"  # _pick_lane 우회

    def _patch(self, mapping):
        return mock.patch.object(
            v, "select_rows", side_effect=_fake_select(mapping))

    def test_context_json(self):
        mapping = {
            "INFORMATION_SCHEMA.TABLES": (
                ["TABLE_SCHEMA", "TABLE_NAME", "TABLE_TYPE"],
                [["PUBLIC", "chat_session", "BASE TABLE"],
                 ["PUBLIC", "chat_message", "BASE TABLE"]]),
            " AS T, COUNT(*) FROM": (
                ["T", "C"], [["chat_session", 3], ["chat_message", 9]]),
            "FROM chat_session s LEFT JOIN": (
                ["id", "title", "created_at", "MSG_COUNT"],
                [[7, "안녕", "2026-11-09T00:00:00Z", 2]]),
            "FROM nova_focus_profile": (
                ["channel", "C"], [["live", 2], ["test-a", 3], ["test-b", 4]]),
            "configuration_settings": (
                ["setting_key", "v"], [["K1", "V1"]]),
        }
        with self._patch(mapping):
            code, out = _run(v.cmd_context, _ns())
        self.assertEqual(code, 0)
        p = json.loads(out)
        self.assertTrue(p["ok"])
        self.assertEqual(p["tableCount"], 2)
        self.assertEqual(p["groups"]["chat"]["rows"], 12)
        self.assertEqual(p["recentSessions"][0]["title"], "안녕")
        chans = {c["channel"]: c["count"] for c in p["novaProfiles"]}
        self.assertEqual(chans, {"live": 2, "test-*": 7})

    def test_context_markdown(self):
        mapping = {
            "INFORMATION_SCHEMA.TABLES": (
                ["TABLE_SCHEMA", "TABLE_NAME", "TABLE_TYPE"],
                [["PUBLIC", "chat_session", "BASE TABLE"]]),
            " AS T, COUNT(*) FROM": (["T", "C"], [["chat_session", 5]]),
            "FROM chat_session s LEFT JOIN": (
                ["id", "title", "created_at", "MSG_COUNT"], []),
            "FROM nova_focus_profile": (["channel", "C"], []),
            "configuration_settings": (["setting_key", "v"], []),
        }
        with self._patch(mapping):
            code, out = _run(v.cmd_context, _ns(json=False))
        self.assertEqual(code, 0)
        self.assertIn("## DB context", out)
        self.assertIn("chat_session(5)", out)

    def test_tail_messages(self):
        mapping = {"FROM chat_message m": (
            ["id", "session_id", "role", "content_preview", "created_at"],
            [[1, 7, "user", "hello world", "2026-11-09T00:00:00Z"]])}
        with self._patch(mapping):
            code, out = _run(v.cmd_tail, _ns(kind="messages"))
        self.assertEqual(code, 0)
        p = json.loads(out)
        self.assertEqual(p["items"][0]["content_preview"], "hello world")

    def test_tail_nova_union(self):
        mapping = {"UNION ALL": (
            ["kind", "id", "activation_id", "state", "sequence_number",
             "profile_id"],
            [["turn", 1, "act-1", "DONE", 3, 9],
             ["acceptance", 2, "act-1", "ACCEPTED", 4, 9]])}
        with self._patch(mapping):
            code, out = _run(v.cmd_tail, _ns(kind="nova"))
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)["items"]), 2)

    def test_inspect(self):
        mapping = {
            "INFORMATION_SCHEMA.COLUMNS": (
                ["COLUMN_NAME", "DATA_TYPE", "CHARACTER_MAXIMUM_LENGTH",
                 "IS_NULLABLE"],
                [["id", "BIGINT", None, "NO"],
                 ["content", "VARCHAR", 4000, "YES"]]),
            'FROM "chat_message"': (
                ["id", "content"], [[9, "body"]]),
        }
        with self._patch(mapping):
            code, out = _run(v.cmd_inspect, _ns(table="chat_message"))
        self.assertEqual(code, 0)
        p = json.loads(out)
        self.assertEqual(p["orderBy"], "id")
        self.assertEqual(p["samples"][0]["content"], "body")

    def test_inspect_bad_name(self):
        code, out = _run(v.cmd_inspect, _ns(table="x;drop"))
        self.assertEqual(code, 2)
        self.assertIn("bad-table-name", out)

    def test_diff_save_then_compare(self):
        with tempfile.TemporaryDirectory() as td:
            v.BASELINE_FILE = Path(td) / "b.json"
            seq = iter([
                (["TABLE_SCHEMA", "TABLE_NAME", "TABLE_TYPE"],
                 [["PUBLIC", "t1", "BASE TABLE"]]),
                (["T", "C"], [["t1", 10]]),
                (["TABLE_SCHEMA", "TABLE_NAME", "TABLE_TYPE"],
                 [["PUBLIC", "t1", "BASE TABLE"],
                  ["PUBLIC", "t2", "BASE TABLE"]]),
                (["T", "C"], [["t1", 12], ["t2", 1]]),
            ])
            with mock.patch.object(v, "select_rows",
                                   side_effect=lambda a, s: (*next(seq), "t")):
                c1, o1 = _run(v.cmd_diff, _ns(save_baseline=True))
                c2, o2 = _run(v.cmd_diff, _ns(compare=True))
            self.assertEqual((c1, c2), (0, 0))
            self.assertIn("save-baseline", o1)
            p = json.loads(o2)
            deltas = {d["table"]: d["delta"] for d in p["changed"]}
            self.assertEqual(deltas, {"t1": 2, "t2": "new"})
        v.BASELINE_FILE = ROOT / "var" / "vibe-db-tool" / "rowcount-baseline.json"

    def test_search(self):
        mapping = {
            "FROM chat_message m": (
                ["id", "session_id", "role", "content_preview", "created_at"],
                [[1, 7, "user", "found keyword here", "t0"]]),
            "FROM chat_session s": (
                ["id", "title", "created_at"], [[7, "keyword title", "t1"]]),
        }
        with self._patch(mapping):
            code, out = _run(v.cmd_search, _ns(keyword="keyword"))
        self.assertEqual(code, 0)
        p = json.loads(out)
        self.assertEqual(len(p["messages"]), 1)
        self.assertEqual(p["sessions"][0]["title"], "keyword title")

    def test_search_empty_keyword(self):
        code, _ = _run(v.cmd_search, _ns(keyword="  "))
        self.assertEqual(code, 2)

    def test_lane_error_exit(self):
        err = {"reason": "locked", "_exit": 3}
        with mock.patch.object(v, "select_rows",
                               side_effect=v.LaneError(err)):
            code, out = _run(v.cmd_tail, _ns(kind="chat"))
        self.assertEqual(code, 3)
        self.assertFalse(json.loads(out)["ok"])


class TestCli(unittest.TestCase):
    def test_parse_subcommands(self):
        for argv in (["context"], ["tail", "messages", "-n", "3"],
                     ["inspect", "t1"], ["diff", "--compare"],
                     ["search", "kw"]):
            with mock.patch.object(v, "select_rows") as m:
                m.return_value = (["c"], [], "t")
                v._LANE["via"] = "test"
                buf = io.StringIO()
                try:
                    with redirect_stdout(buf):
                        v.main(argv)
                except SystemExit:
                    pass


if __name__ == "__main__":
    unittest.main()
