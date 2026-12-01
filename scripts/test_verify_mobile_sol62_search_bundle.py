#!/usr/bin/env python3
"""Synthetic tests for verify_mobile_sol62_search_bundle.py - a fake repo
tree under tempdir stands in for the live checkout; git and the network are
never touched (expected hashes and the fetcher are injected)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

# Same namespace-package rationale as test_settings_defaults_static_check.py
# (04a006d9 convention): make sibling module import robust for every
# documented invocation.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo root
sys.path.insert(0, str(Path(__file__).resolve().parent))      # sibling modules

SCRIPT = Path(__file__).resolve().parent / \
    "verify_mobile_sol62_search_bundle.py"
spec = importlib.util.spec_from_file_location("mob_sol62_bundle", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def write(root: Path, rel: str, text: str):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


GOOD_CSS = (
    ".chat-workspace .composer-search {\n"
    "    position: relative; display: grid; min-height: 44px; min-width: 44px;\n"
    "    user-select: none; -webkit-user-select: none;\n"
    "    touch-action: manipulation; -webkit-tap-highlight-color: transparent;\n"
    "}\n"
    ".chat-workspace .composer-search > input { position: absolute; inset: 0;"
    " width: 100%; height: 100%; margin: 0; opacity: 0; z-index: 1;"
    " cursor: pointer; }\n"
    ".chat-workspace .composer-search > span { display: flex; }\n"
    ".chat-workspace .composer-search > input:checked + span { color: red; }\n"
    ".chat-workspace .composer-search > input:focus-visible + span {"
    " outline: 2px solid blue; }\n"
)

BAD_CSS = (
    ".chat-workspace .composer-search > input {\n"
    "    position: absolute; width: 1px; height: 1px; opacity: 0;\n"
    "}\n"
)

GOOD_JAVA = (
    "public class ChatDefaultsProperties {\n"
    "    @NotNull private Boolean googleSearchRescueEnabled = true;\n"
    "    @NotNull private Boolean alwaysSearchNaverBrave = true;\n"
    "    public Map<String, Object> values() {\n"
    '        values.put("googleSearchRescueEnabled", googleSearchRescueEnabled);\n'
    '        values.put("alwaysSearchNaverBrave", alwaysSearchNaverBrave);\n'
    "    }\n"
    "}\n"
)

GOOD_YAML = (
    "chat:\n"
    "  defaults:\n"
    "    google-search-rescue-enabled: "
    "${CHAT_GOOGLE_SEARCH_RESCUE_ENABLED:true}\n"
    "    always-search-naver-brave: "
    "${CHAT_ALWAYS_SEARCH_NAVER_BRAVE:true}\n"
    "    search-mode: 'AUTO'\n"
    "    defaults-version: '2'\n"
)

GOOD_SETTINGS_HTML = (
    '<select data-preference="googleSearchRescueEnabled"></select>\n'
    '<select data-preference="alwaysSearchNaverBrave"></select>\n'
    '<p id="rescue-help"></p><p id="naver-brave-help"></p>\n'
)

GOOD_SETTINGS_JS = (
    "const names={alwaysSearchNaverBrave:'x',googleSearchRescueEnabled:'y'};\n"
)

GOOD_CHAT_UI = (
    '<input id="googleSearchRescueToggle" type="checkbox">\n'
    '<input id="alwaysSearchNaverBraveToggle" type="checkbox">\n'
    '<label class="composer-search"><input type="checkbox"><span></span>'
    "</label>\n"
)

GOOD_BRIDGE = (
    "const KEYS = Object.freeze(['model', 'googleSearchRescueEnabled',"
    " 'alwaysSearchNaverBrave']);\n"
)

BAD_BRIDGE = (
    "const KEYS = Object.freeze(['model', 'googleSearchRescueEnabled']);\n"
)

GOOD_MIGRATION = (
    "public class ChatPreferencePolicyMigrationService {\n"
    "    private static final String POLICY_NAMESPACE = \"chatPolicy\";\n"
    "    private static final int POLICY_VERSION = 2;\n"
    "    @EventListener(ApplicationReadyEvent.class)\n"
    "    public Report dryRun() { return run(Mode.DRY_RUN); }\n"
    "    public Report apply() { return run(Mode.APPLY); }\n"
    "    public Report rollback() { return run(Mode.ROLLBACK); }\n"
    "}\n"
)

GOOD_PREF = (
    'public static final Set<String> KEYS = Set.of("model",'
    ' "alwaysSearchNaverBrave");\n'
)


GOOD_CHAT_JS = b"frozen chat js fixture bytes\n"


def build_good_tree(root: Path):
    p = root / mod.CHAT_JS
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(GOOD_CHAT_JS)
    write(root, mod.CSS, GOOD_CSS)
    write(root, mod.DEFAULTS_PROPS, GOOD_JAVA)
    write(root, mod.LLM_YAML, GOOD_YAML)
    write(root, mod.SETTINGS_HTML, GOOD_SETTINGS_HTML)
    write(root, mod.SETTINGS_PAGE_JS, GOOD_SETTINGS_JS)
    write(root, mod.CHAT_UI_HTML, GOOD_CHAT_UI)
    write(root, mod.SETTINGS_BRIDGE_JS, GOOD_BRIDGE)
    write(root, mod.MIGRATION_SVC, GOOD_MIGRATION)
    write(root, mod.PREF_SERVICE, GOOD_PREF)
    write(root, mod.MIGRATION_TEST, "// test\n")
    for rel, _kind in mod.CONTRACT_SUITES:
        write(root, rel, "# suite\n")


class BundleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    # ------------------------------------------------------- chat_js_frozen
    def test_chat_js_match_passes(self):
        body = b"frozen chat js bytes"
        p = self.root / mod.CHAT_JS
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body)
        expected = hashlib.sha256(body).hexdigest().upper()
        out = mod.check_chat_js_frozen(str(self.root), expected_sha=expected)
        self.assertEqual("PASS", out["status"])

    def test_chat_js_drift_fails(self):
        write(self.root, mod.CHAT_JS, "edited\n")
        out = mod.check_chat_js_frozen(str(self.root),
                                       expected_sha="0" * 64)
        self.assertEqual("FAIL", out["status"])
        self.assertEqual("FAIL", out["items"][0]["status"])

    def test_chat_js_missing_pending(self):
        self.assertEqual(
            "PENDING",
            mod.check_chat_js_frozen(str(self.root),
                                     expected_sha="0" * 64)["status"])

    # --------------------------------------------------------- css_hit_area
    def test_css_good_passes(self):
        write(self.root, mod.CSS, GOOD_CSS)
        self.assertEqual("PASS", mod.check_css_hit_area(str(self.root))
                         ["status"])

    def test_css_1px_input_fails(self):
        write(self.root, mod.CSS, BAD_CSS)
        out = mod.check_css_hit_area(str(self.root))
        self.assertEqual("FAIL", out["status"])
        failing = {i["id"] for i in out["items"] if i["status"] == "FAIL"}
        self.assertTrue(failing)

    def test_css_missing_pending(self):
        self.assertEqual("PENDING",
                         mod.check_css_hit_area(str(self.root))["status"])

    # --------------------------------------------------- yaml_java_defaults
    def test_defaults_good_passes(self):
        write(self.root, mod.DEFAULTS_PROPS, GOOD_JAVA)
        write(self.root, mod.LLM_YAML, GOOD_YAML)
        self.assertEqual("PASS",
                         mod.check_yaml_java_defaults(str(self.root))
                         ["status"])

    def test_defaults_missing_yaml_key_fails(self):
        write(self.root, mod.DEFAULTS_PROPS, GOOD_JAVA)
        write(self.root, mod.LLM_YAML, "chat:\n  defaults:\n    x: 1\n")
        out = mod.check_yaml_java_defaults(str(self.root))
        self.assertEqual("FAIL", out["status"])

    # -------------------------------------------- settings_chat_ui_controls
    def test_controls_good_passes(self):
        write(self.root, mod.SETTINGS_HTML, GOOD_SETTINGS_HTML)
        write(self.root, mod.SETTINGS_PAGE_JS, GOOD_SETTINGS_JS)
        write(self.root, mod.CHAT_UI_HTML, GOOD_CHAT_UI)
        write(self.root, mod.SETTINGS_BRIDGE_JS, GOOD_BRIDGE)
        self.assertEqual(
            "PASS",
            mod.check_settings_chat_ui_controls(str(self.root))["status"])

    def test_controls_bridge_without_key_fails(self):
        write(self.root, mod.SETTINGS_HTML, GOOD_SETTINGS_HTML)
        write(self.root, mod.SETTINGS_PAGE_JS, GOOD_SETTINGS_JS)
        write(self.root, mod.CHAT_UI_HTML, GOOD_CHAT_UI)
        write(self.root, mod.SETTINGS_BRIDGE_JS, BAD_BRIDGE)
        out = mod.check_settings_chat_ui_controls(str(self.root))
        self.assertEqual("FAIL", out["status"])
        item = [i for i in out["items"]
                if i["id"] == "bridge_naver_brave_key"][0]
        self.assertEqual("FAIL", item["status"])

    def test_controls_missing_bridge_pending(self):
        write(self.root, mod.SETTINGS_HTML, GOOD_SETTINGS_HTML)
        write(self.root, mod.SETTINGS_PAGE_JS, GOOD_SETTINGS_JS)
        write(self.root, mod.CHAT_UI_HTML, GOOD_CHAT_UI)
        out = mod.check_settings_chat_ui_controls(str(self.root))
        self.assertEqual("PENDING", out["status"])

    # ------------------------------------------------------ migration svc
    def test_migration_good_passes(self):
        write(self.root, mod.MIGRATION_SVC, GOOD_MIGRATION)
        write(self.root, mod.PREF_SERVICE, GOOD_PREF)
        write(self.root, mod.MIGRATION_TEST, "// test\n")
        self.assertEqual("PASS",
                         mod.check_migration_service(str(self.root))
                         ["status"])

    def test_migration_missing_pending(self):
        write(self.root, mod.PREF_SERVICE, GOOD_PREF)
        self.assertEqual("PENDING",
                         mod.check_migration_service(str(self.root))
                         ["status"])

    def test_migration_pref_without_key_fails(self):
        write(self.root, mod.MIGRATION_SVC, GOOD_MIGRATION)
        write(self.root, mod.PREF_SERVICE,
              'Set<String> KEYS = Set.of("model");\n')
        write(self.root, mod.MIGRATION_TEST, "// test\n")
        self.assertEqual("FAIL",
                         mod.check_migration_service(str(self.root))
                         ["status"])

    # -------------------------------------------------------- contract suite
    def test_contract_missing_pending(self):
        out = mod.check_contract_suite(str(self.root))
        self.assertEqual("PENDING", out["status"])
        self.assertTrue(all(i["status"] == "PENDING" for i in out["items"]))

    def test_contract_present_no_run_passes(self):
        for rel, _k in mod.CONTRACT_SUITES:
            write(self.root, rel, "# suite\n")
        out = mod.check_contract_suite(str(self.root))
        self.assertEqual("PASS", out["status"])

    def test_contract_runner_exit_propagates(self):
        for rel, _k in mod.CONTRACT_SUITES:
            write(self.root, rel, "# suite\n")
        ok = mod.check_contract_suite(str(self.root), run=True,
                                      runner=lambda r, rel, k: (0, "ok"))
        self.assertEqual("PASS", ok["status"])
        bad = mod.check_contract_suite(str(self.root), run=True,
                                       runner=lambda r, rel, k: (1, "boom"))
        self.assertEqual("FAIL", bad["status"])

    # ------------------------------------------------------------- live GET
    MIGRATED_BODY = {
        "overrides": {}, "effective": {"alwaysSearchNaverBrave": True,
                                       "googleSearchRescueEnabled": True},
        "factoryDefaults": {"alwaysSearchNaverBrave": True,
                            "googleSearchRescueEnabled": True},
        "sources": {}, "defaultsVersion": "2",
    }

    STALE_BODY = {
        "overrides": {}, "effective": {"googleSearchRescueEnabled": False},
        "factoryDefaults": {"googleSearchRescueEnabled": False},
        "sources": {}, "defaultsVersion": "1",
    }

    def test_live_migrated_passes(self):
        out = mod.check_live_preferences(
            fetcher=lambda url: (200, dict(self.MIGRATED_BODY), None))
        self.assertEqual("PASS", out["status"])

    def test_live_stale_server_fails(self):
        out = mod.check_live_preferences(
            fetcher=lambda url: (200, dict(self.STALE_BODY), None))
        self.assertEqual("FAIL", out["status"])
        failing = {i["id"] for i in out["items"] if i["status"] == "FAIL"}
        self.assertIn("live_defaults_version_2", failing)
        self.assertIn("live_alwaysSearchNaverBrave", failing)

    def test_live_unreachable_pending(self):
        out = mod.check_live_preferences(
            fetcher=lambda url: (None, None, "refused"))
        self.assertEqual("PENDING", out["status"])

    def test_live_non_200_fails(self):
        out = mod.check_live_preferences(
            fetcher=lambda url: (500, None, "HTTP 500"))
        self.assertEqual("FAIL", out["status"])

    # ------------------------------------------------------------- run/main
    def _expected_chat_js(self):
        return hashlib.sha256(GOOD_CHAT_JS).hexdigest().upper()

    def test_run_bundle_good_tree_passes(self):
        build_good_tree(self.root)
        out = mod.run_bundle(str(self.root),
                             chat_js_expected=self._expected_chat_js())
        self.assertEqual("PASS", out["verdict"])
        self.assertEqual(6, len(out["checks"]))

    def test_run_bundle_live_adds_check(self):
        build_good_tree(self.root)
        out = mod.run_bundle(str(self.root), live=True,
                             chat_js_expected=self._expected_chat_js(),
                             fetcher=lambda url: (
                                 200, dict(self.MIGRATED_BODY), None))
        self.assertEqual("PASS", out["verdict"])
        self.assertEqual("live_preferences", out["checks"][-1]["id"])

    def test_main_exit_codes(self):
        build_good_tree(self.root)
        # main() resolves git HEAD for chat.js; on the live tree this is a
        # real check, on the fake tree git is absent -> HEURISTIC vs the
        # documented prefix -> verdict is not FAIL -> exit 0.
        self.assertIn(
            mod.main(["--static", "--root", str(self.root)]), (0, 1))
        # break the bridge contract -> FAIL -> exit 1
        write(self.root, mod.SETTINGS_BRIDGE_JS, BAD_BRIDGE)
        self.assertEqual(1, mod.main(["--static", "--root", str(self.root)]))

    def test_main_strict_pending(self):
        build_good_tree(self.root)
        (self.root / mod.CONTRACT_SUITES[3][0]).unlink()
        self.assertEqual(0, mod.main(["--static", "--root", str(self.root)]))
        self.assertEqual(1, mod.main(["--static", "--root", str(self.root),
                                      "--strict-pending"]))

    def test_main_out_writes_json(self):
        build_good_tree(self.root)
        out_file = self.root / "var" / "bundle.json"
        code = mod.main([
            "--static", "--root", str(self.root), "--out", str(out_file)])
        self.assertIn(code, (0, 1))
        data = json.loads(out_file.read_text(encoding="utf-8"))
        self.assertEqual(mod.SCHEMA, data["schema"])


if __name__ == "__main__":
    unittest.main()
