#!/usr/bin/env python3
"""Tests for codex_plugin_presence.py — fake fixtures only, no real ~/.codex."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_plugin_presence as cp

HERE = Path(__file__).resolve().parent
PRESENCE = HERE / "codex_plugin_presence.py"


def _secretish() -> str:
    return "sk-" + "A" * 24  # built so no literal secret lands in this file


def make_tree(base: Path) -> Path:
    home = base / ".codex"
    (home / "plugins" / "cache" / "openai-curated-remote" / "vercel").mkdir(
        parents=True)
    (home / "plugins" / "cache" / "openai-bundled" / "computer-use").mkdir(
        parents=True)
    (home / "plugins" / "cache" / "created-by-me-remote"
     / "dev-6aa5e6bf1a0881919e7aa85c05fa85f6").mkdir(parents=True)
    # sys.executable is a real file -> stdio `verified`; single-quoted TOML
    # literal strings keep Windows backslashes literal. Quoted keys
    # (`"command" = ...`) mirror the real config the old regex missed.
    exe = sys.executable.replace("'", "")
    cfg = (
        '[plugins."superpowers@openai-curated"]\n'
        "enabled = true\n"
        '[plugins."github@openai-curated"]\n'
        "enabled = false\n"
        '[mcp_servers."glm_agent"]\n'
        f'"command" = \'{exe}\'\n'
        'args = ["-m", "glm"]\n'
        "[mcp_servers.\"glm_agent\".env]\n"
        f"GLM_API_KEY = \"{_secretish()}\"\n"
        '[mcp_servers."awx-shared"]\n'
        f'"command" = \'{exe}\'\n'
        "[mcp_servers.\"awx-shared\".env]\n"
        f"AWX_TOKEN = \"{_secretish()}\"\n"
        '[mcp_servers."awx-control-tower"]\n'
        f"command = '{exe}'\n"
        "enabled = false\n"
        '[mcp_servers.exa]\n'
        'url = "https://mcp.exa.example/sse"\n'
        '[mcp_servers.metaWearables]\n'
        'url = "https://meta.example.test/mcp"\n'
        '[mcp_servers."ghost-stdio"]\n'
        'command = "C:/no-such-dir-zzz/tool-zzz"\n'
        '[mcp_servers."bad-remote"]\n'
        'url = "not a url"\n'
        '[mcp_servers."disabled-remote"]\n'
        "enabled = false\n"
        'url = "https://disabled.example.test/mcp"\n'
        '[mcp_servers."empty-server"]\n'
        "enabled = false\n"
    )
    (home / "config.toml").write_text(cfg, encoding="utf-8")
    sess_dir = home / "sessions" / "2026" / "10" / "03"
    sess_dir.mkdir(parents=True)
    body = ("- `r6` = `C:/Users/x/.codex/plugins/cache/openai-curated-remote`\n"
            "- `r15` = `C:/x/plugins/cache/openai-curated-remote/vercel/0.21.4/skills`\n"
            "- app-69ea4ed2cf7c8191b742ef3622479ddd:Search: (file: r6/app-69ea4ed2cf7c8191b742ef3622479ddd/4.0.1/skills/Search/SKILL.md)\n")
    rollout = (
        json.dumps({"type": "session_meta", "payload": {
            "cwd": str(base),
            "timestamp": "2026-10-03T00:00:00Z"}}) + "\n"
        + json.dumps({"type": "world_state", "payload": {"state": {
            "host_skills": {"body": body}}}}) + "\n"
        + json.dumps({"type": "event_msg", "payload": {
            "type": "item_completed", "item": {
                "server": "codex_apps", "tool": "github.get_repo",
                "appName": "GitHub"}}}) + "\n"
        + json.dumps({"type": "turn_context", "payload": {
            "disabled_plugin_ids": []}}) + "\n"
    )
    (sess_dir / "rollout-2026-10-03T00-00-00-aaaa.jsonl").write_text(
        rollout, encoding="utf-8")
    other = (
        json.dumps({"type": "session_meta", "payload": {
            "cwd": str(base.parent / "other"), "timestamp": "2026-10-03T01:00:00Z"}})
        + "\n")
    (sess_dir / "rollout-2026-10-03T01-00-00-bbbb.jsonl").write_text(
        other, encoding="utf-8")
    os.utime(sess_dir / "rollout-2026-10-03T01-00-00-bbbb.jsonl")
    return home


def record(kind, **payload):
    return json.dumps({"type": kind, "payload": payload}) + "\n"


class PresenceTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="cpp_"))
        self.home = make_tree(self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def report(self):
        sess = (self.home / "sessions" / "2026" / "10" / "03"
                / "rollout-2026-10-03T00-00-00-aaaa.jsonl")
        return cp.build_report(
            self.dir, self.home, self.home / "config.toml",
            self.dir / "no-skill.md", sess)

    def test_config_parse_names_only(self):
        plugins, mcps = cp.parse_config(self.home / "config.toml")
        self.assertTrue(plugins.get("superpowers@openai-curated"))
        self.assertFalse(plugins.get("github@openai-curated"))
        self.assertIn("glm_agent", mcps)

    def test_tomllib_quoted_keys_and_transports(self):
        """Quoted `"command"` keys and remote `url` endpoints parse via
        tomllib — the shapes the old COMMAND_RE regex missed."""
        _, mcps = cp.parse_config(self.home / "config.toml")
        glm = mcps["glm_agent"]
        self.assertEqual(glm["transport"], "stdio")
        self.assertTrue(glm["configured"])
        self.assertTrue(glm["verified"])
        self.assertTrue(glm["enabled"])
        shared = mcps["awx-shared"]
        self.assertEqual(shared["transport"], "stdio")
        self.assertTrue(shared["verified"])
        exa = mcps["exa"]
        self.assertEqual(exa["transport"], "remote")
        self.assertTrue(exa["configured"])
        self.assertTrue(exa["verified"])
        self.assertTrue(exa["enabled"])

    def test_configured_vs_verified(self):
        _, mcps = cp.parse_config(self.home / "config.toml")
        ghost = mcps["ghost-stdio"]
        self.assertEqual(ghost["transport"], "stdio")
        self.assertTrue(ghost["configured"])   # endpoint declared
        self.assertFalse(ghost["verified"])    # ...but binary missing
        bad = mcps["bad-remote"]
        self.assertEqual(bad["transport"], "remote")
        self.assertTrue(bad["configured"])
        self.assertFalse(bad["verified"])      # url not http(s)
        disabled = mcps["disabled-remote"]
        self.assertFalse(disabled["enabled"])
        self.assertTrue(disabled["configured"])
        self.assertTrue(disabled["verified"])  # verified != enabled
        empty = mcps["empty-server"]
        self.assertEqual(empty["transport"], "unknown")
        self.assertFalse(empty["configured"])
        self.assertFalse(empty["verified"])
        self.assertFalse(empty["enabled"])

    def test_mcp_usable_requires_enabled_and_verified(self):
        _, mcps = cp.parse_config(self.home / "config.toml")
        self.assertTrue(cp._mcp_usable(mcps["glm_agent"]))
        self.assertTrue(cp._mcp_usable(mcps["awx-shared"]))
        self.assertFalse(cp._mcp_usable(mcps["ghost-stdio"]))
        self.assertFalse(cp._mcp_usable(mcps["bad-remote"]))
        self.assertFalse(cp._mcp_usable(mcps["disabled-remote"]))
        self.assertFalse(cp._mcp_usable(mcps["empty-server"]))
        self.assertFalse(cp._mcp_usable({}))

    def test_report_mcp_server_details_no_values(self):
        rep = self.report()
        self.assertEqual(rep["mcpServers"], sorted(rep["mcpServers"]))
        details = rep["mcpServerDetails"]
        self.assertEqual(details["exa"]["transport"], "remote")
        self.assertEqual(details["glm_agent"]["transport"], "stdio")
        blob = json.dumps(rep, ensure_ascii=False)
        self.assertNotIn("https://mcp.exa.example", blob)   # url never emitted
        self.assertNotIn("no-such-dir-zzz", blob)          # command never emitted
        self.assertNotIn(sys.executable, blob)

    def test_malformed_toml_fails_soft(self):
        bad = self.home / "bad.toml"
        bad.write_text("[mcp_servers.\ncommand = \"x\"\n", encoding="utf-8")
        plugins, mcps = cp.parse_config(bad)
        self.assertEqual(plugins, {})
        self.assertEqual(mcps, {})
        missing = self.home / "absent.toml"
        plugins, mcps = cp.parse_config(missing)
        self.assertEqual((plugins, mcps), ({}, {}))

    def test_lane_statuses(self):
        rep = self.report()
        by = {r["lane"]: r["status"] for r in rep["lanes"]}
        self.assertEqual(by["Vercel"], "VISIBLE_IN_LAST_SESSION")
        self.assertEqual(by["Exa"], "VISIBLE_IN_LAST_SESSION")
        self.assertEqual(by["GitHub"], "VISIBLE_IN_LAST_SESSION")  # app call
        self.assertEqual(by["Superpowers"], "ENABLED")
        self.assertEqual(by["AWX Control Tower"], "ENABLED")  # local MCP lane
        self.assertEqual(by["GLM assist"], "ENABLED")  # mcp glm_agent
        self.assertEqual(by["Supabase"], "NOT_ENABLED")

    def test_latest_session_picks_demo1_cwd(self):
        found = cp.find_latest_session(self.home, str(self.dir))
        self.assertIsNotNone(found)
        self.assertIn("aaaa", found.name)

    def make_rollout(self, name, cwd, mtime, **meta):
        path = self.home / "sessions" / f"rollout-{name}.jsonl"
        path.write_text(record("session_meta", cwd=str(cwd), **meta), encoding="utf-8")
        os.utime(path, (mtime, mtime))
        return path

    def test_latest_session_requires_path_boundary(self):
        root = self.dir / "src"
        self.make_rollout("sibling-hyphen", self.dir / "src-copy", 104, source="vscode")
        self.make_rollout("sibling-digit", self.dir / "src2", 103, source="cli")
        self.make_rollout("ancestor", self.dir, 102, source="cli")
        self.assertIsNone(cp.find_latest_session(self.home, str(root)))
        child = self.make_rollout("child", root / "docs", 101, source="cli")
        self.assertEqual(cp.find_latest_session(self.home, str(root / ".")), child)

    def test_latest_session_prefers_interactive_and_surfaces_metadata(self):
        root = self.dir / "src"
        desktop = self.make_rollout("desktop", root, 101, source="vscode",
                                    originator="Codex Desktop", cli_version="0.173.0-alpha.4.1")
        self.make_rollout("exec-origin", root, 102, originator="codex_exec")
        self.make_rollout("exec-source", root, 103, source="exec", originator="Codex Desktop")
        subagent = self.make_rollout("subagent", root / "scripts", 104,
                                     source={"subagent": {"thread_spawn": {"nickname": "private fixture"}}})
        config = self.home / "config.toml"
        skill = root / "SKILL.md"
        sess = cp.build_report(root, self.home, config, skill, None)["latestSession"]
        self.assertEqual(sess["file"], desktop.name)
        self.assertEqual(sess["cliVersion"], "0.173.0-alpha.4.1")
        self.assertEqual(sess["originator"], "Codex Desktop")
        self.assertEqual(sess["threadSource"], "vscode")
        self.assertTrue(sess["cwdExact"])
        fallback = cp.build_report(root, self.home, config, skill, subagent)["latestSession"]
        self.assertFalse(fallback["cwdExact"])
        self.assertEqual(fallback["threadSource"], "subagent")
        self.assertNotIn("private fixture", json.dumps(fallback))
        # The shared fixtures are newer files outside this root. Within the
        # newest three matching files there are only non-interactive rollouts.
        self.assertEqual(cp.find_latest_session(self.home, str(root), limit=5), subagent)

    def test_legacy_catalog_and_invocation(self):
        sess = self.report()["latestSession"]
        self.assertTrue(sess["hostSkills"])
        self.assertEqual(sess["roots"], [
            "app-69ea4ed2cf7c8191b742ef3622479ddd@openai-curated-remote",
            "vercel@openai-curated-remote",
        ])
        self.assertEqual(sess["apps"], ["GitHub"])
        self.assertEqual(sess["appsExposed"], [])
        self.assertEqual(sess["mcpToolsExposed"], [])

    def test_structured_catalog_and_tool_deltas(self):
        path = self.dir / "structured.jsonl"
        cached = "C:/fake/plugins/cache/market/"
        removed = json.dumps(["host", "host", cached + "old/1/skills/SKILL.md"])
        kept = json.dumps(["host", "host", (cached + "kept/1/SKILL.md").replace("/", "\\")])
        added = json.dumps(["host", "host", cached + "new/1/SKILL.md"])
        entry = {"fingerprint": "fixture-only", "shown": True}
        full = record("world_state", full=True, state={
            "host_skills": {
                "roots": {"r14": cached + "superpowers/7.0.1/skills", "r15": cached + "former-root"},
                "entries": {removed: entry, kept: entry, "bad-key": entry},
                "usage": {"tokens": 10, "characters": 35},
            },
            "tools": {"mcp__codex_apps__github": {}, "mcp__codex_apps__google_drive": {},
                      "mcp__exa": {}, "mcp__metaWearables__search": {}, "shell": {}},
        })
        delta = record("world_state", full=False, state={
            "host_skills": {"roots": {"r15": cached + "replacement-root"},
                            "entries": {removed: None, added: entry}},
            "tools": {"mcp__codex_apps__github": None, "mcp__exa": None,
                      "mcp__codex_apps__slack": {}},
        })
        invoked = record("event_msg", item={"server": "codex_apps", "appName": "GitHub",
                                            "arguments": "private fixture"})
        path.write_text(full + delta + record("world_state", full=False, state={
            "host_skills": None, "tools": {"mcp__awx-shared": {}}}) + invoked, encoding="utf-8")
        sess = cp.session_plugins(path)
        self.assertTrue(sess["hostSkills"])
        self.assertEqual(sess["roots"], ["kept@market", "new@market", "replacement-root@market",
                                         "superpowers@market"])
        self.assertEqual(sess["apps"], ["GitHub"])
        self.assertEqual(sess["appsExposed"], ["google_drive", "slack"])
        self.assertEqual(sess["mcpToolsExposed"], ["awx-shared", "metaWearables__search"])
        for private in ("private fixture", "fixture-only", cached):
            self.assertNotIn(private, json.dumps(sess))
        with path.open("a", encoding="utf-8") as stream:
            stream.write(record("world_state", full=True, state={
                "host_skills": {"entries": {}}, "tools": {}}))
        sess = cp.session_plugins(path)
        self.assertTrue(sess["hostSkills"])
        self.assertEqual(sess["roots"], [])
        self.assertEqual(sess["apps"], ["GitHub"])
        self.assertEqual(sess["appsExposed"], [])
        self.assertEqual(sess["mcpToolsExposed"], [])

    def test_empty_structured_skill_roots_are_observed(self):
        path = self.dir / "roots-only.jsonl"
        path.write_text(record("world_state", full=True, state={"host_skills": {"roots": {}}}),
                        encoding="utf-8")
        self.assertTrue(cp.session_plugins(path)["hostSkills"])

    def test_mcp_lanes_separate_active_and_unusable_servers(self):
        by = {r["lane"]: r for r in self.report()["lanes"]}
        self.assertIn("mcp:exa", by["Exa"]["cacheHit"])
        self.assertEqual(by["Meta Wearables"]["status"], "ENABLED")
        self.assertEqual(by["Meta Wearables"]["cacheHit"], ["mcp:metaWearables"])
        awx = by["AWX Control Tower"]
        self.assertEqual(awx["status"], "ENABLED")
        self.assertEqual(awx["cacheHit"], [
            "dev-6aa5e6bf1a0881919e7aa85c05fa85f6@created-by-me-remote",
            "mcp:awx-shared",
        ])
        self.assertEqual(awx["mcpUnusable"], ["awx-control-tower"])

    def test_missing_skill_matrix_is_reported(self):
        self.assertTrue(self.report()["skillMatrixMissing"])
        skill = self.dir / "SKILL.md"
        skill.write_text("- **Exa / web research**\n- **Unmapped lane**\n", encoding="utf-8")
        rep = cp.build_report(self.dir, self.home, self.home / "config.toml", skill, None)
        self.assertFalse(rep["skillMatrixMissing"])
        self.assertEqual(rep["skillLanesMissing"], ["Unmapped lane"])

    def test_json_stdout_clean_utf8_no_noise(self):
        """`--json` emits BOM-free UTF-8 JSON on stdout, LF endings, and
        leaves stderr empty (no traceback / warning noise)."""
        sess = (self.home / "sessions" / "2026" / "10" / "03"
                / "rollout-2026-10-03T00-00-00-aaaa.jsonl")
        proc = subprocess.run(
            [sys.executable, "-B", str(PRESENCE),
             "--root", str(self.dir), "--codex-home", str(self.home),
             "--config", str(self.home / "config.toml"),
             "--session-file", str(sess), "--json"],
            capture_output=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, b"")
        self.assertFalse(proc.stdout.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r", proc.stdout)
        payload = json.loads(proc.stdout.decode("utf-8"))
        self.assertEqual(payload["schemaVersion"], cp.SCHEMA)
        self.assertIn("mcpServerDetails", payload)

    def test_no_secret_values_in_output(self):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        argv = ["--root", str(self.dir), "--codex-home", str(self.home),
                "--config", str(self.home / "config.toml"), "--json"]
        with redirect_stdout(buf):
            rc = cp.main(argv)
        self.assertEqual(rc, 0)
        self.assertNotIn(_secretish(), buf.getvalue())
        self.assertNotIn("GLM_API_KEY", buf.getvalue())
        self.assertNotIn("AWX_TOKEN", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
