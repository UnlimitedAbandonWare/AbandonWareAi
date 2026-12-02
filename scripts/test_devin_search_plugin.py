#!/usr/bin/env python3
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import devin_search_plugin as sp  # noqa: E402


TOML_FIXTURE = """
[mcp_servers.exa]
url = "https://mcp.exa.ai/mcp"

[mcp_servers.openaiDeveloperDocs]
enabled = true
url = "https://developers.openai.com/mcp"

[mcp_servers.deepwiki]
enabled = true
url = "https://mcp.deepwiki.com/mcp"
"""


class DevinSearchPluginTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = Path(self.tmp.name) / "config.toml"
        self.cfg.write_text(TOML_FIXTURE, encoding="utf-8")

    def test_exa_mcp_eligible_without_exa_api_key_and_official_doc_routing(self):
        with mock.patch.object(sp, "CODEX_CONFIG", self.cfg), \
             mock.patch.dict(os.environ, {"EXA_API_KEY": "", "GEMINI_API_KEY": ""}, clear=False):
            st = sp.check_status()
            self.assertFalse(st["providers"]["exa_api"]["available"])
            self.assertTrue(st["providers"]["exa_mcp"]["configured"])
            self.assertEqual(st["providers"]["exa_mcp"]["probe_status"], "not_probed")
            self.assertTrue(st["providers"]["openaiDeveloperDocs"]["configured"])
            self.assertTrue(st["providers"]["deepwiki"]["configured"])

            plan_docs = sp.route_search_plan("OpenAI Codex Hooks PreToolUse spec", status_info=st)
            self.assertEqual(plan_docs["route_class"], "official_docs")
            self.assertEqual(plan_docs["ordered_candidates"][0], "openaiDeveloperDocs")
            self.assertEqual(plan_docs["recommended_mcp_route"], "openaiDeveloperDocs")

            plan_repo = sp.route_search_plan("playwright console pageerror github repo", status_info=st)
            self.assertEqual(plan_repo["recommended_mcp_route"], "deepwiki")

            plan_local = sp.route_search_plan("repo local file verify", plate="W4_LOCAL", status_info=st)
            self.assertEqual(plan_local["route_class"], "local_codebase")
            self.assertEqual(plan_local["ordered_candidates"], ["codex_safe_search", "codex_git_inspect"])

    def test_auth_and_rate_limit_stop_fallback_without_retry(self):
        with tempfile.TemporaryDirectory() as hdir, \
             mock.patch.object(sp, "CODEX_CONFIG", self.cfg), \
             mock.patch.object(sp, "HANDOFF_DIR", Path(hdir)), \
             mock.patch.dict(os.environ, {"EXA_API_KEY": "fake", "GEMINI_API_KEY": "fake"}, clear=False):
            for err_code in ("auth_failed", "rate_limited"):
                with mock.patch.object(sp, "query_exa_api", return_value=(None, err_code)), \
                     mock.patch.object(sp, "query_gemini_search_worker") as mock_gem:
                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        sp.execute_search("latest codex hooks", json_output=True, use_cache=False)
                    doc = json.loads(buf.getvalue())
                    self.assertEqual(doc["status"], "HOLD_NO_RETRY")
                    self.assertEqual(doc["providerErrors"]["exa_api"], err_code)
                    mock_gem.assert_not_called()

    def test_timeout_and_empty_fall_through_distinctly(self):
        with tempfile.TemporaryDirectory() as hdir, \
             mock.patch.object(sp, "CODEX_CONFIG", self.cfg), \
             mock.patch.object(sp, "HANDOFF_DIR", Path(hdir)), \
             mock.patch.dict(os.environ, {"EXA_API_KEY": "fake", "GEMINI_API_KEY": "fake"}, clear=False):
            with mock.patch.object(sp, "query_exa_api", return_value=(None, "timeout")), \
                 mock.patch.object(sp, "query_gemini_search_worker", return_value=(None, "empty")):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    sp.execute_search("playwright docs", json_output=True, use_cache=False)
                doc = json.loads(buf.getvalue())
                self.assertEqual(doc["providerErrors"]["exa_api"], "timeout")
                self.assertEqual(doc["providerErrors"]["gemini_google_search"], "empty")


if __name__ == "__main__":
    unittest.main()
