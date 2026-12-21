#!/usr/bin/env python3
"""Offline unit tests for scripts/tool_capability_registry.py.

Every test injects fake deps (which/environ/runner/fetch/home/root/clock), so
no real subprocess, environment variable value, or user file is ever touched.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

try:
    from scripts import tool_capability_registry as tcr
except ImportError:  # direct file execution: python -B scripts/test_tool_capability_registry.py
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import tool_capability_registry as tcr

EXPECTED_KEYS = {
    "id", "transport", "operations", "allowed_scope", "configured",
    "probe_status", "observed_at", "expires_at", "reason_code",
    "evidence_ref", "est_latency_ms", "est_token_overhead",
}


def _fake_runner(rc=0):
    def run(argv, **kwargs):
        return types.SimpleNamespace(returncode=rc, stdout="", stderr="")
    return run


def make_deps(binaries=(), env_names=(), rc=0, fetch=(200, None),
              home=None, root=None, localappdata=None, platform="win32",
              clock=None):
    now = [1000000.0]

    def which(name):
        return "C:/bin/%s.exe" % name if name in binaries else None

    environ = {name: "DUMMY" for name in env_names}
    environ["PATH"] = "C:/bin"
    return {
        "which": which,
        "environ": environ,
        "root": Path(root) if root else Path("/nonexistent-root"),
        "home": Path(home) if home else Path("/nonexistent-home"),
        "runner": _fake_runner(rc),
        "fetch": lambda url, timeout: fetch,
        "localappdata": localappdata,
        "platform": platform,
        "clock": clock or (lambda: now[0]),
        "_now": now,
    }


def row_for(rows, cid):
    for r in rows:
        if r["id"] == cid:
            return r
    return None


class ShapeTest(unittest.TestCase):
    def setUp(self):
        tcr.clear_cache()

    def test_every_candidate_has_exact_keys_and_valid_status(self):
        rows = tcr.probe_all(live=False, deps=make_deps())
        self.assertTrue(rows)
        for r in rows:
            self.assertEqual(set(r), EXPECTED_KEYS, r["id"])
            self.assertIn(r["probe_status"], tcr.PROBE_STATUSES)
            self.assertIsInstance(r["operations"], list)
            self.assertIsInstance(r["allowed_scope"], list)
            self.assertIsInstance(r["configured"], bool)
            self.assertIsInstance(r["est_latency_ms"], int)
            self.assertIsInstance(r["est_token_overhead"], int)

    def test_static_mode_never_probes(self):
        rows = tcr.probe_all(live=False, deps=make_deps(
            binaries=("git", "rg"), env_names=("EXA_API_KEY",)))
        for r in rows:
            self.assertEqual(r["probe_status"], "not_probed", r["id"])
            self.assertEqual(r["reason_code"], "static_only", r["id"])
        self.assertTrue(row_for(rows, "git")["configured"])
        self.assertTrue(row_for(rows, "exa_api")["configured"])
        self.assertFalse(row_for(rows, "gh")["configured"])


class CliProbeTest(unittest.TestCase):
    def setUp(self):
        tcr.clear_cache()

    def test_binary_present_and_runs_is_available(self):
        rows = tcr.probe_all(live=True, deps=make_deps(binaries=("rg",)))
        rg = row_for(rows, "rg")
        self.assertEqual(rg["probe_status"], "available")
        self.assertEqual(rg["reason_code"], "version_ok")
        self.assertTrue(rg["configured"])

    def test_binary_missing_is_not_configured(self):
        rows = tcr.probe_all(live=True, deps=make_deps(binaries=()))
        rg = row_for(rows, "rg")
        self.assertEqual(rg["probe_status"], "not_configured")
        self.assertEqual(rg["reason_code"], "binary_missing")

    def test_binary_failing_is_unavailable(self):
        rows = tcr.probe_all(live=True, deps=make_deps(binaries=("git",), rc=3))
        git = row_for(rows, "git")
        self.assertEqual(git["probe_status"], "unavailable")
        self.assertEqual(git["reason_code"], "exit_3")

    def test_gh_auth_status_nonzero_is_auth_failed(self):
        rows = tcr.probe_all(live=True, deps=make_deps(binaries=("gh",), rc=1))
        gh = row_for(rows, "gh")
        self.assertEqual(gh["probe_status"], "auth_failed")
        self.assertEqual(gh["reason_code"], "gh_auth_status_exit_1")

    def test_gh_auth_status_zero_is_available(self):
        rows = tcr.probe_all(live=True, deps=make_deps(binaries=("gh",), rc=0))
        self.assertEqual(row_for(rows, "gh")["probe_status"], "available")


class EnvPresenceTest(unittest.TestCase):
    def setUp(self):
        tcr.clear_cache()

    def test_env_present_is_presence_only_never_available(self):
        deps = make_deps(env_names=("EXA_API_KEY", "GEMINI_API_KEY"))
        rows = tcr.probe_all(live=True, deps=deps)
        exa = row_for(rows, "exa_api")
        gem = row_for(rows, "gemini_google_search")
        self.assertTrue(exa["configured"])
        self.assertEqual(exa["probe_status"], "not_probed")
        self.assertEqual(exa["reason_code"], "presence_only_no_billable_probe")
        self.assertEqual(gem["probe_status"], "not_probed")

    def test_env_absent_is_not_configured(self):
        rows = tcr.probe_all(live=True, deps=make_deps(env_names=()))
        exa = row_for(rows, "exa_api")
        self.assertFalse(exa["configured"])
        self.assertEqual(exa["probe_status"], "not_configured")
        self.assertEqual(exa["reason_code"], "env_absent")

    def test_no_secret_value_leaks_into_output(self):
        deps = make_deps(env_names=("EXA_API_KEY", "GEMINI_API_KEY"))
        deps["environ"]["EXA_API_KEY"] = "SECRET-VALUE-9f3d"
        deps["environ"]["GEMINI_API_KEY"] = "SECRET-VALUE-aa11"
        rows = tcr.probe_all(live=True, deps=deps)
        blob = json.dumps(rows)
        self.assertNotIn("SECRET-VALUE-9f3d", blob)
        self.assertNotIn("SECRET-VALUE-aa11", blob)
        self.assertNotIn("DUMMY", blob)


class FileProbesTest(unittest.TestCase):
    def setUp(self):
        tcr.clear_cache()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def test_codex_config_toml_lists_mcp_server(self):
        home = self.base / "home"
        (home / ".codex").mkdir(parents=True)
        (home / ".codex" / "config.toml").write_text(
            '[mcp_servers.exa]\ncommand = "exa-mcp"\n'
            '[mcp_servers.deepwiki]\nurl = "https://deepwiki.example"\n',
            encoding="utf-8")
        deps = make_deps(home=home)
        rows = tcr.probe_all(live=True, deps=deps)
        self.assertEqual(row_for(rows, "exa_mcp")["probe_status"], "not_probed")
        self.assertEqual(row_for(rows, "exa_mcp")["reason_code"],
                         "mcp_session_not_proven")
        self.assertTrue(row_for(rows, "exa_mcp")["configured"])
        self.assertFalse(row_for(rows, "openaiDeveloperDocs")["configured"])
        self.assertEqual(row_for(rows, "openaiDeveloperDocs")["probe_status"],
                         "not_configured")

    def test_codex_config_missing_is_not_configured(self):
        deps = make_deps(home=self.base / "nohome")
        rows = tcr.probe_all(live=True, deps=deps)
        self.assertEqual(row_for(rows, "exa_mcp")["probe_status"],
                         "not_configured")
        self.assertEqual(row_for(rows, "exa_mcp")["reason_code"],
                         "config_toml_missing")

    def test_script_candidates_probe_files_under_root(self):
        root = self.base / "root"
        (root / "scripts").mkdir(parents=True)
        (root / "scripts" / "codex_safe_search.py").write_text("x", encoding="utf-8")
        deps = make_deps(root=root)
        rows = tcr.probe_all(live=True, deps=deps)
        self.assertEqual(row_for(rows, "codex_safe_search")["probe_status"],
                         "available")
        self.assertEqual(row_for(rows, "codex_git_inspect")["probe_status"],
                         "not_configured")

    def test_playwright_needs_module_and_chromium_cache(self):
        root = self.base / "root"
        (root / "var" / "input-verify" / "node_modules" / "playwright-core").mkdir(
            parents=True)
        lad = self.base / "lad"
        chrome = (lad / "ms-playwright" / "chromium-1187" / "chrome-win" / "chrome.exe")
        chrome.parent.mkdir(parents=True)
        chrome.write_text("x", encoding="utf-8")
        rows = tcr.probe_all(live=True, deps=make_deps(root=root, localappdata=str(lad)))
        pw = row_for(rows, "playwright")
        self.assertEqual(pw["probe_status"], "available")
        self.assertEqual(pw["reason_code"], "chromium_present")

    def test_playwright_module_without_browser_is_unavailable(self):
        root = self.base / "root"
        (root / "var" / "input-verify" / "node_modules" / "playwright-core").mkdir(
            parents=True)
        lad = self.base / "lad"
        (lad / "ms-playwright").mkdir(parents=True)
        rows = tcr.probe_all(live=True, deps=make_deps(root=root, localappdata=str(lad)))
        pw = row_for(rows, "playwright")
        self.assertTrue(pw["configured"])
        self.assertEqual(pw["probe_status"], "unavailable")
        self.assertEqual(pw["reason_code"], "chromium_cache_missing")

    def test_allowlist_localhost_vs_public_scope(self):
        home = self.base / "home"
        d = home / ".gemini" / "antigravity"
        d.mkdir(parents=True)
        (d / "browserAllowlist.txt").write_text(
            "http://localhost\nhttp://127.0.0.1\n", encoding="utf-8")
        rows = tcr.probe_all(live=True, deps=make_deps(home=home))
        agy = row_for(rows, "antigravity_browser")
        self.assertEqual(agy["probe_status"], "available")
        self.assertIn("localhost", agy["allowed_scope"])
        self.assertNotIn("public-domain", agy["allowed_scope"])

        (d / "browserAllowlist.txt").write_text(
            "http://localhost\nhttps://abandonwareai.kro.kr\n", encoding="utf-8")
        tcr.clear_cache()
        rows = tcr.probe_all(live=True, deps=make_deps(home=home))
        agy = row_for(rows, "antigravity_browser")
        self.assertIn("public-domain", agy["allowed_scope"])

    def test_allowlist_missing_and_empty(self):
        home = self.base / "home"
        rows = tcr.probe_all(live=True, deps=make_deps(home=home))
        self.assertEqual(row_for(rows, "antigravity_browser")["probe_status"],
                         "not_configured")
        d = home / ".gemini" / "antigravity"
        d.mkdir(parents=True)
        (d / "browserAllowlist.txt").write_text("# only comments\n", encoding="utf-8")
        tcr.clear_cache()
        rows = tcr.probe_all(live=True, deps=make_deps(home=home))
        self.assertEqual(row_for(rows, "antigravity_browser")["probe_status"],
                         "unavailable")
        self.assertEqual(row_for(rows, "antigravity_browser")["reason_code"],
                         "allowlist_empty")


class HttpHealthTest(unittest.TestCase):
    def setUp(self):
        tcr.clear_cache()

    def _health(self, fetch):
        rows = tcr.probe_all(live=True, deps=make_deps(fetch=fetch))
        return row_for(rows, "local_actuator_health")

    def test_health_200_available(self):
        r = self._health((200, None))
        self.assertEqual(r["probe_status"], "available")
        self.assertEqual(r["reason_code"], "http_200")

    def test_health_down_unavailable(self):
        r = self._health((None, "connection_failed"))
        self.assertEqual(r["probe_status"], "unavailable")
        self.assertEqual(r["reason_code"], "connection_failed")

    def test_health_401_auth_failed_and_429_rate_limited(self):
        self.assertEqual(self._health((401, None))["probe_status"], "auth_failed")
        tcr.clear_cache()
        self.assertEqual(self._health((429, None))["probe_status"], "rate_limited")


class FallbackCliAndScopeTest(unittest.TestCase):
    def setUp(self):
        tcr.clear_cache()

    def test_grok_cli_probe_and_explicit_dual_scope(self):
        rows = tcr.probe_all(live=True, deps=make_deps(binaries=("grok",)))
        grok = row_for(rows, "grok")
        self.assertEqual(grok["probe_status"], "available")
        self.assertEqual(grok["reason_code"], "version_ok")
        self.assertEqual(grok["allowed_scope"], ["read-only", "edit"])
        deps = make_deps()
        self.assertEqual([r["id"] for r in tcr.resolve(
            "grok", scope="read-only", live=False, deps=deps)], ["grok"])
        self.assertEqual([r["id"] for r in tcr.resolve(
            "grok", scope="edit", live=False, deps=deps)], ["grok"])
        self.assertEqual([r["id"] for r in tcr.resolve(
            "grok_cli", scope="edit", live=False, deps=deps)], ["grok"])

    def test_scope_boundaries_separate_read_only_from_edit(self):
        deps = make_deps()
        arch_edit = {r["id"] for r in tcr.resolve(
            "architecture_judge", scope="edit", live=False, deps=deps)}
        arch_ro = {r["id"] for r in tcr.resolve(
            "architecture_judge", scope="read-only", live=False, deps=deps)}
        self.assertIn("codex_sol", arch_edit)
        self.assertIn("codex_sol", arch_ro)
        self.assertNotIn("glm_agent", arch_edit)
        self.assertIn("glm_agent", arch_ro)

        code_edit = {r["id"] for r in tcr.resolve(
            "code_edit", scope="edit", live=False, deps=deps)}
        self.assertIn("grok", code_edit)
        self.assertIn("codex_sol", code_edit)
        self.assertEqual(tcr.resolve("local_llm", scope="edit", live=False, deps=deps), [])
        self.assertEqual([r["id"] for r in tcr.resolve(
            "local_llm", scope="read-only", live=False, deps=deps)], ["ollama"])
        self.assertEqual([r["id"] for r in tcr.resolve(
            "ollama_local", scope="read-only", live=False, deps=deps)], ["ollama"])


class CodexSolMcpProbeTest(unittest.TestCase):
    def setUp(self):
        tcr.clear_cache()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def seed(self, config_text=None, bridge=True, status_script=True):
        home = self.base / "home"
        root = self.base / "root"
        if config_text is not None:
            (home / ".codex").mkdir(parents=True, exist_ok=True)
            (home / ".codex" / "config.toml").write_text(config_text, encoding="utf-8")
        if bridge:
            bridge_path = home / "grokbot-tools" / "codex-sol" / "codex_sol_mcp.py"
            bridge_path.parent.mkdir(parents=True, exist_ok=True)
            bridge_path.write_text("# test bridge\n", encoding="utf-8")
        if status_script:
            script = root / "scripts" / "agy_codex_sol.py"
            script.parent.mkdir(parents=True, exist_ok=True)
            script.write_text("# test status\n", encoding="utf-8")
        return home, root

    def test_codex_sol_status_probe_available_and_dual_scope(self):
        home, root = self.seed('[mcp_servers.codex_sol]\ncommand = "python"\n')
        rows = tcr.probe_all(live=True, deps=make_deps(home=home, root=root, rc=0))
        row = row_for(rows, "codex_sol")
        self.assertTrue(row["configured"])
        self.assertEqual(row["probe_status"], "available")
        self.assertEqual(row["reason_code"], "status_ok")
        self.assertEqual(row["allowed_scope"], ["read-only", "edit"])
        self.assertIn("sol_review", row["operations"])
        self.assertIn("sol_fix", row["operations"])

    def test_codex_sol_bridge_can_configure_without_codex_mcp_table(self):
        home, root = self.seed(config_text=None, bridge=True, status_script=True)
        rows = tcr.probe_all(live=False, deps=make_deps(home=home, root=root))
        row = row_for(rows, "codex_sol")
        self.assertTrue(row["configured"])

    def test_codex_sol_absent_or_disabled_never_runs_status_probe(self):
        home, root = self.seed('[mcp_servers.exa]\nurl = "https://example.invalid"\n',
                               bridge=False, status_script=True)
        rows = tcr.probe_all(live=True, deps=make_deps(home=home, root=root, rc=0))
        self.assertEqual(row_for(rows, "codex_sol")["probe_status"], "not_configured")
        self.assertEqual(row_for(rows, "codex_sol")["reason_code"], "mcp_server_absent")

        home, root = self.seed('[mcp_servers.codex_sol]\ncommand = "python"\n')
        calls = []

        def runner(argv, **kwargs):
            calls.append(argv)
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")

        deps = make_deps(home=home, root=root,
                         env_names=("CODEX_SOL_DISABLE",))
        deps["environ"]["CODEX_SOL_DISABLE"] = "SECRET-VALUE-disable"
        deps["runner"] = runner
        tcr.clear_cache()
        rows = tcr.probe_all(live=True, deps=deps)
        row = row_for(rows, "codex_sol")
        self.assertEqual(row["probe_status"], "unavailable")
        self.assertEqual(row["reason_code"], "disabled_env_present")
        self.assertEqual(calls, [])
        self.assertNotIn("SECRET-VALUE-disable", json.dumps(rows))


class GlmAgentMcpProbeTest(unittest.TestCase):
    def setUp(self):
        tcr.clear_cache()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def seed_config(self, readiness_flags=True, enabled=True):
        home = self.base / "home"
        (home / ".codex").mkdir(parents=True, exist_ok=True)
        enabled_text = "true" if enabled else "false"
        text = ('[mcp_servers.glm_agent]\n'
                'command = "java"\n'
                'enabled = %s\n' % enabled_text)
        if readiness_flags:
            text += ('\n[mcp_servers.glm_agent.env]\n'
                     'AGENT_SUBAGENT_GLM_ENABLED = "true"\n'
                     'GLM_EXTERNAL_READY = "true"\n')
        (home / ".codex" / "config.toml").write_text(text, encoding="utf-8")
        return home

    def test_glm_ready_is_presence_only_not_probed_and_read_only(self):
        home = self.seed_config(readiness_flags=True)
        deps = make_deps(home=home, env_names=(tcr.GLM_KEY_ENV,))
        deps["environ"][tcr.GLM_KEY_ENV] = "SECRET-VALUE-glm-key"
        rows = tcr.probe_all(live=True, deps=deps)
        row = row_for(rows, "glm_agent")
        self.assertTrue(row["configured"])
        self.assertEqual(row["probe_status"], "not_probed")
        self.assertEqual(row["reason_code"], "readiness_present_no_provider_call")
        self.assertEqual(row["allowed_scope"], ["read-only"])
        self.assertNotIn("SECRET-VALUE-glm-key", json.dumps(rows))
        self.assertNotIn("DUMMY", json.dumps(rows))

    def test_glm_key_missing_is_not_configured_without_provider_call(self):
        home = self.seed_config(readiness_flags=True)
        rows = tcr.probe_all(live=True, deps=make_deps(home=home, env_names=()))
        row = row_for(rows, "glm_agent")
        self.assertTrue(row["configured"])
        self.assertEqual(row["probe_status"], "not_configured")
        self.assertEqual(row["reason_code"], "key_missing")

    def test_glm_missing_readiness_flags_is_unavailable(self):
        home = self.seed_config(readiness_flags=False)
        rows = tcr.probe_all(live=True, deps=make_deps(
            home=home, env_names=(tcr.GLM_KEY_ENV,)))
        row = row_for(rows, "glm_agent")
        self.assertEqual(row["probe_status"], "unavailable")
        self.assertEqual(row["reason_code"], "readiness_flags_missing")

    def test_glm_disabled_or_absent_is_not_configured(self):
        home = self.seed_config(readiness_flags=True, enabled=False)
        rows = tcr.probe_all(live=True, deps=make_deps(
            home=home, env_names=(tcr.GLM_KEY_ENV,)))
        row = row_for(rows, "glm_agent")
        self.assertEqual(row["probe_status"], "not_configured")
        self.assertEqual(row["reason_code"], "mcp_server_disabled")


class OllamaLocalProbeTest(unittest.TestCase):
    def setUp(self):
        tcr.clear_cache()

    def test_ollama_binary_and_loopback_version_available_read_only(self):
        rows = tcr.probe_all(live=True, deps=make_deps(
            binaries=("ollama",), rc=0, fetch=(200, None)))
        row = row_for(rows, "ollama")
        self.assertTrue(row["configured"])
        self.assertEqual(row["probe_status"], "available")
        self.assertEqual(row["reason_code"], "http_200")
        self.assertEqual(row["allowed_scope"], ["read-only"])
        self.assertEqual(tcr.resolve("ollama", scope="edit", live=False,
                                     deps=make_deps()), [])

    def test_ollama_service_down_and_auth_rate_classification(self):
        rows = tcr.probe_all(live=True, deps=make_deps(
            binaries=("ollama",), fetch=(None, "connection_failed")))
        self.assertEqual(row_for(rows, "ollama")["probe_status"], "unavailable")
        self.assertEqual(row_for(rows, "ollama")["reason_code"], "connection_failed")

        tcr.clear_cache()
        rows = tcr.probe_all(live=True, deps=make_deps(
            binaries=("ollama",), fetch=(429, None)))
        self.assertEqual(row_for(rows, "ollama")["probe_status"], "rate_limited")

        tcr.clear_cache()
        rows = tcr.probe_all(live=True, deps=make_deps(
            binaries=("ollama",), fetch=(401, None)))
        self.assertEqual(row_for(rows, "ollama")["probe_status"], "auth_failed")

    def test_ollama_secondary_loopback_fallback(self):
        seen = []

        def fetch(url, timeout):
            seen.append(url)
            if "11434" in url:
                return None, "connection_failed"
            return 200, None

        deps = make_deps(binaries=("ollama",))
        deps["fetch"] = fetch
        row = tcr.resolve("ollama", live=True, deps=deps)[0]
        self.assertEqual(row["probe_status"], "available")
        self.assertIn("11435", row["evidence_ref"])
        self.assertEqual(len(seen), 2)

    def test_ollama_negative_probe_cooldown_outlives_short_ttl(self):
        now = [1000.0]
        cli_calls = []
        fetch_calls = []

        def runner(argv, **kwargs):
            cli_calls.append(argv)
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")

        def fetch(url, timeout):
            fetch_calls.append(url)
            return 429, None

        deps = make_deps(binaries=("ollama",))
        deps["runner"] = runner
        deps["fetch"] = fetch
        deps["clock"] = lambda: now[0]
        first = tcr.resolve("ollama", live=True, ttl_seconds=1, deps=deps)[0]
        self.assertEqual(first["probe_status"], "rate_limited")
        self.assertEqual(len(cli_calls), 1)
        self.assertEqual(len(fetch_calls), 1)

        now[0] += 2
        tcr.resolve("ollama", live=True, ttl_seconds=1, deps=deps)
        self.assertEqual(len(cli_calls), 1, "cooldown must prevent immediate reprobe")
        self.assertEqual(len(fetch_calls), 1)

        now[0] += 121
        tcr.resolve("ollama", live=True, ttl_seconds=1, deps=deps)
        self.assertEqual(len(cli_calls), 2, "expired cooldown must reprobe")
        self.assertEqual(len(fetch_calls), 2)


class CacheAndRoutingTest(unittest.TestCase):
    def setUp(self):
        tcr.clear_cache()

    def test_cache_distinguishes_workspaces_and_refreshes_only_selected_candidates(self):
        calls = []
        a = make_deps(binaries=("rg", "git"), root="C:/workspace-a")
        b = make_deps(root="C:/workspace-b")

        def run(argv, **kwargs):
            calls.append(Path(argv[0]).stem)
            return _fake_runner()(argv, **kwargs)

        a["runner"] = b["runner"] = run
        first = tcr.resolve("rg", deps=a)
        self.assertEqual(first[0]["probe_status"], "available")
        self.assertEqual(tcr.resolve("rg", deps=b)[0]["probe_status"], "not_configured")
        tcr.resolve("git", refresh=True, deps=a)
        self.assertEqual(tcr.resolve("rg", deps=a), first)
        self.assertEqual(calls, ["rg", "git"])
        tcr.probe_all(live=False, refresh=True, deps=a)
        self.assertEqual(tcr.resolve("rg", deps=a), first)
        self.assertEqual(calls, ["rg", "git"])
        a["session_generation"] = 1
        tcr.resolve("rg", deps=a)
        a["session_generation"] = 0
        self.assertEqual(tcr.resolve("rg", deps=a), first)
        self.assertEqual(calls, ["rg", "git", "rg"])
        specs = [spec for spec in tcr._SPECS if spec["id"] in ("git", "rg")]
        with patch.object(tcr, "_SPECS", specs):
            tcr.probe_all(live=True, refresh=True, deps=a)
        self.assertEqual(calls, ["rg", "git", "rg", "git", "rg"])

    def test_cache_tracks_config_and_executable_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            config = home / ".codex" / "config.toml"
            config.parent.mkdir()
            config.write_text("[mcp_servers.exa]\nenabled=true\n", encoding="utf-8")
            deps = make_deps(binaries=("rg",), home=home)
            self.assertTrue(tcr.resolve("exa_mcp", deps=deps)[0]["configured"])
            self.assertEqual(tcr.resolve("rg", deps=deps)[0]["probe_status"], "available")
            config.write_text("[mcp_servers.other]\nenabled=false\n", encoding="utf-8")
            deps["which"] = lambda binary: None
            self.assertFalse(tcr.resolve("exa_mcp", deps=deps)[0]["configured"])
            self.assertEqual(tcr.resolve("rg", deps=deps)[0]["probe_status"], "not_configured")

    def test_refresh_retains_cooldown_until_expiry(self):
        calls = []
        deps = make_deps(binaries=("ollama",))
        deps["fetch"] = lambda url, timeout: (calls.append(url) or 429, None)
        first = tcr.resolve("ollama", ttl_seconds=1, deps=deps)
        self.assertEqual(first[0]["probe_status"], "rate_limited")
        self.assertEqual(tcr.resolve("ollama", refresh=True, ttl_seconds=1, deps=deps), first)
        self.assertEqual(len(calls), 1)
        deps["_now"][0] += 121
        tcr.resolve("ollama", refresh=True, ttl_seconds=1, deps=deps)
        self.assertEqual(len(calls), 2)

    def test_ttl_cache_hit_and_expiry(self):
        now = [5000.0]
        calls = []

        def runner(argv, **kwargs):
            calls.append(argv)
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")

        deps = make_deps(binaries=("rg",))
        deps["runner"] = runner
        deps["clock"] = lambda: now[0]
        tcr.probe_all(live=True, ttl_seconds=60, deps=deps)
        n1 = len(calls)
        tcr.probe_all(live=True, ttl_seconds=60, deps=deps)
        self.assertEqual(len(calls), n1, "second call must hit the TTL cache")
        now[0] += 61
        tcr.probe_all(live=True, ttl_seconds=60, deps=deps)
        self.assertGreater(len(calls), n1, "expired entry must re-probe")

    def test_resolve_filters_capability_and_scope(self):
        deps = make_deps(binaries=("rg", "python", "node"))
        rows = tcr.resolve("search_local", deps=deps)
        ids = {r["id"] for r in rows}
        self.assertIn("rg", ids)
        self.assertIn("python", ids)
        self.assertNotIn("node", ids)
        # edit scope excludes read-only candidates; read-only allows edit tools
        edit_rows = tcr.resolve("search_local", scope="edit", deps=deps)
        self.assertNotIn("rg", {r["id"] for r in edit_rows})
        self.assertIn("python", {r["id"] for r in edit_rows})
        ro_rows = tcr.resolve("script_exec", scope="read-only", deps=deps)
        self.assertIn("python", {r["id"] for r in ro_rows})

    def test_resolve_unknown_capability_empty_and_best_none(self):
        self.assertEqual(tcr.resolve("nope", deps=make_deps()), [])
        self.assertIsNone(tcr.select_best("nope", deps=make_deps()))

    def test_select_best_prefers_available(self):
        deps = make_deps(binaries=("rg",), rc=0)
        best = tcr.select_best("search_local", deps=deps)
        self.assertIsNotNone(best)
        self.assertEqual(best["probe_status"], "available")
        self.assertEqual(best["id"], "rg")

    def test_router_shape_contract(self):
        """devin_orch_router consumes resolve(capability, scope=...)."""
        deps = make_deps(binaries=("rg", "python"))
        rows = tcr.resolve("search_local", scope="read-only", deps=deps)
        self.assertTrue(rows)
        for r in rows:
            self.assertEqual(set(r), EXPECTED_KEYS)


if __name__ == "__main__":
    unittest.main()
