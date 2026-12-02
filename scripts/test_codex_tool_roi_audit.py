#!/usr/bin/env python3
"""Offline tests for codex_tool_roi_audit (temp synthetic fixtures only)."""
from pathlib import Path
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_tool_roi_audit as m  # noqa: E402

CONFIG = """
[mcp_servers.exa]
command = "exa-mcp"
enabled = true

[mcp_servers.deepwiki]
url = "https://mcp.deepwiki.com/sse"
enabled = true

[mcp_servers.devin_sub]
enabled = true

[mcp_servers.gemini-agy]
enabled = false

[mcp_servers.notion]
command = "notion-mcp"
enabled = false

[mcp_servers.notion.env]
NOTION_TOKEN = "FAKE_SECRET_MARKER_9f3c"

[plugins."sentry@openai-curated"]
enabled = true

[plugins."browser@openai-bundled"]
enabled = true

[plugins."chrome@openai-bundled"]
enabled = true

[plugins."github@openai-curated"]
enabled = true
"""

ROUTING = """# routing table fixture

## A. work types
| type | skill |
|---|---|
| x | y |

## B. plugin/MCP defaults (call count 0 -> only when needed)
- always OFF treated: sentry, github (user request only).
- per-task ON: duplicate (browser↔chrome) use only one.
- MCP: active `devin_sub` unified single, `gemini-agy` on its rows only.
  `deepwiki` is disabled (rollback: config.bak).

## C. session rules
1. no reread.
"""

SECRET = "FAKE_SECRET_MARKER_9f3c"


def _rec(t, payload):
    return json.dumps({"type": t, "timestamp": "2026-11-26T01:00:00Z",
                       "payload": payload})


def _item(kind, body, status="completed", exit_code=None, ms=10):
    item = {"type": kind, "id": "x", "status": status,
            "duration": {"secs": 0, "nanos": ms * 1_000_000}}
    item.update(body)
    if exit_code is not None:
        item["exit_code"] = exit_code
    return _rec("event_msg", {"type": "item_completed", "item": item,
                              "started_at_ms": 1000, "completed_at_ms": 1000 + ms,
                              "turn_id": "t1"})


def _session_lines():
    return [
        _rec("response_item", {"type": "function_call", "name": "exec",
                               "call_id": "c1", "status": "completed"}),
        _rec("response_item", {"type": "function_call", "name": "wait",
                               "call_id": "c2", "status": "completed"}),
        _item("CommandExecution", {"command": ["a"], "exit_code": 0}),
        _item("CommandExecution", {"command": ["b"], "exit_code": 1},
              status="failed", exit_code=1),
        _item("CollabAgentToolCall", {"tool": "wait"}),
        _item("CollabAgentToolCall", {"tool": "send_message"}),
        _item("McpToolCall", {"server": "exa", "tool": "web_search_exa"}),
        _item("McpToolCall", {"server": "devin_sub",
                              "tool": "delegate_to_devin"}),
        _item("McpToolCall", {"server": "deepwiki", "tool": "read_wiki"},
              status="failed"),
    ]


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.home = root / "codex_home"
        now = datetime.now(timezone.utc)
        sdir = (self.home / "sessions" / ("%04d" % now.year)
                / ("%02d" % now.month) / ("%02d" % now.day))
        sdir.mkdir(parents=True)
        (sdir / ("rollout-%sT01-00-00-aaa.jsonl"
                 % now.strftime("%Y-%m-%d"))).write_text(
            "\n".join(_session_lines()) + "\n", encoding="utf-8")
        old = sdir / "rollout-2001-01-01T01-00-00-old.jsonl"
        old.write_text("\n".join(_session_lines()) + "\n", encoding="utf-8")
        self.home.mkdir(exist_ok=True)
        (self.home / "config.toml").write_text(CONFIG, encoding="utf-8")
        self.routing = root / "ROUTING.md"
        self.routing.write_text(ROUTING, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def args(self, **kw):
        base = {"days": 7, "max_files": 40, "json": True,
                "codex_home": str(self.home), "sessions_dir": "",
                "config": str(self.home / "config.toml"),
                "routing_table": str(self.routing)}
        base.update(kw)
        return type("A", (), base)


class TestLoadConfig(Fixture):
    def test_structure_only(self):
        cfg = m.load_config(self.home / "config.toml")
        names = {e["name"] for e in cfg["plugins"]}
        self.assertIn("sentry", names)
        self.assertIn("browser", names)
        mcp = {e["name"]: e for e in cfg["mcp"]}
        self.assertTrue(mcp["exa"]["enabled"])
        self.assertFalse(mcp["gemini-agy"]["enabled"])
        self.assertFalse(mcp["notion"]["enabled"])

    def test_no_secret_leak(self):
        rep = m.build_report(self.args())
        self.assertNotIn(SECRET, json.dumps(rep))
        self.assertNotIn(SECRET, m.render_text(rep))


class TestPolicy(Fixture):
    def test_flags(self):
        known = {"sentry", "github", "browser", "chrome", "devin_sub",
                 "gemini-agy", "deepwiki", "exa"}
        pol = m.parse_routing_policy(self.routing, known)
        f = pol["flags"]
        self.assertIn("off_default", f["sentry"])
        self.assertIn("duplicate", f["browser"])
        self.assertIn("duplicate", f["chrome"])
        self.assertIn(("browser", "chrome"), pol["pairs"])
        self.assertIn("mcp_disabled", f["deepwiki"])
        self.assertIn("designated", f["devin_sub"])
        self.assertIn("on_demand", f["gemini-agy"])
        self.assertFalse(f["exa"])

    def test_missing_file(self):
        pol = m.parse_routing_policy(Path(self.tmp.name) / "none.md", {"x"})
        self.assertFalse(pol["found"])


class TestScan(Fixture):
    def test_counts(self):
        files = m.iter_rollout_files(self.home / "sessions", 7, 40)
        stats = m.scan_sessions(files)
        t = stats["tools"]
        self.assertEqual(stats["filesScanned"], 1)
        self.assertEqual(t["exec"]["itemCalls"], 2)
        self.assertEqual(t["exec"]["failures"], 1)
        self.assertEqual(max(t["wait"]["itemCalls"], t["wait"]["respCalls"]), 1)
        self.assertEqual(t["mcp:exa"]["itemCalls"], 1)
        self.assertEqual(t["mcp:exa"]["mcpTools"]["web_search_exa"], 1)
        self.assertEqual(t["send_message"]["itemCalls"], 1)

    def test_window_and_cap(self):
        sdir = self.home / "sessions"
        self.assertEqual(len(m.iter_rollout_files(sdir, 7, 40)), 1)
        self.assertEqual(len(m.iter_rollout_files(sdir, 370000, 40)), 2)
        self.assertEqual(len(m.iter_rollout_files(sdir, 370000, 1)), 1)


class TestActions(Fixture):
    def _rows(self):
        return {r["name"]: r for r in m.build_report(self.args())["rankings"]}

    def test_decisions(self):
        r = self._rows()
        self.assertEqual(r["sentry"]["action"], "DISABLE_UNUSED")
        self.assertIn("off_default", r["sentry"]["policyFlags"])
        self.assertEqual(r["deepwiki"]["action"], "DISABLE_UNUSED")
        self.assertEqual(r["browser"]["action"], "BATCH_CONSOLIDATE")
        self.assertEqual(r["chrome"]["action"], "BATCH_CONSOLIDATE")
        self.assertEqual(r["devin_sub"]["action"], "KEEP_CORE")
        self.assertEqual(r["exa"]["action"], "OFFLOAD_DEVIN")
        self.assertEqual(r["github"]["action"], "DISABLE_UNUSED")
        self.assertEqual(r["wait"]["action"], "BATCH_CONSOLIDATE")
        self.assertEqual(r["send_message"]["action"], "OFFLOAD_DEVIN")
        self.assertEqual(r["exec"]["action"], "KEEP_CORE")
        self.assertEqual(r["exec"]["failures"], 1)
        self.assertEqual(r["wait"]["waitCalls"], 1)

    def test_ranked_nonempty(self):
        rep = m.build_report(self.args())
        self.assertTrue(rep["rankings"])
        ranks = [r["rank"] for r in rep["rankings"]]
        self.assertEqual(ranks, sorted(ranks))
        self.assertIn("actions", rep["summary"])

    def test_score_uses_failure_and_wait_share_without_volume_reward(self):
        small = {"calls": 10, "failures": 2, "waitCalls": 10, "enabled": True}
        large = {"calls": 100, "failures": 20, "waitCalls": 100, "enabled": True}
        self.assertEqual(m.score(small, "BATCH_CONSOLIDATE"), m.score(large, "BATCH_CONSOLIDATE"))


class TestCli(Fixture):
    def test_main_json(self):
        buf = io.StringIO()
        argv = ["--days", "7", "--max-files", "40", "--json",
                "--codex-home", str(self.home),
                "--config", str(self.home / "config.toml"),
                "--routing-table", str(self.routing)]
        with redirect_stdout(buf):
            code = m.main(argv)
        self.assertEqual(code, 0)
        rep = json.loads(buf.getvalue())
        self.assertTrue(rep["rankings"])
        self.assertNotIn(SECRET, buf.getvalue())

    def test_main_text(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = m.main(["--days", "7", "--codex-home", str(self.home),
                           "--config", str(self.home / "config.toml"),
                           "--routing-table", str(self.routing)])
        self.assertEqual(code, 0)
        self.assertIn("ROI", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
