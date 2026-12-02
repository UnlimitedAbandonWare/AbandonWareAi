"""Unit tests for scripts/model_deprecation_check.py — fixture-based, no repo
or network access. Run: python -B scripts/test_model_deprecation_check.py"""
from __future__ import annotations

import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path

SCRIPT = Path(__file__).resolve().with_name("model_deprecation_check.py")
spec = importlib.util.spec_from_file_location("model_deprecation_check", SCRIPT)
mdc = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mdc
spec.loader.exec_module(mdc)

REGISTRY = """version: 1
updated: "2026-10-13"
deprecations:
  - id: gpt-4
    provider: openai
    status: retired
    replacement: gpt-5.6-sol
  - id: gemini-2.0-flash-lite
    provider: gemini
    status: shutdown
    eol: "2026-06-01"
    replacement: gemini-3.1-flash-lite
watch:
  - id: gemini-2.5-flash
    provider: gemini
    status: deprecated
    eol: "2026-11-01"
    replacement: gemini-3.8-flash
allowlist:
  - configs/agent-api-spend-guard.yaml
  - "**/*.bak-*"
scanRoots:
  - main
  - configs
"""


def write(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


class MiniYamlTest(unittest.TestCase):
    def test_registry_parses(self):
        reg = mdc.load_registry.__self__ if False else None  # no-op guard
        parsed = mdc._mini_yaml(REGISTRY)
        self.assertEqual(len(parsed["deprecations"]), 2)
        self.assertEqual(parsed["deprecations"][0]["id"], "gpt-4")
        self.assertEqual(parsed["deprecations"][0]["replacement"], "gpt-5.6-sol")
        self.assertEqual(parsed["deprecations"][1]["eol"], "2026-06-01")
        self.assertEqual(len(parsed["watch"]), 1)
        self.assertIn("configs/agent-api-spend-guard.yaml", parsed["allowlist"])
        self.assertIn("**/*.bak-*", parsed["allowlist"])
        self.assertEqual(parsed["scanRoots"], ["main", "configs"])


class ScanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.reg = mdc._mini_yaml(REGISTRY)

    def tearDown(self):
        self.tmp.cleanup()

    def scan(self, **kw):
        return mdc.scan(root=self.root, registry=self.reg,
                        today=date(2026, 10, 13), **kw)

    def test_clean_tree_no_hits(self):
        write(self.root, "configs/a.yml", "chat-model: gpt-5.6-sol\n")
        res = self.scan()
        self.assertEqual(res["hits"], [])

    def test_live_yaml_hit(self):
        write(self.root, "configs/a.yml", "chat-model: gpt-4\n")
        res = self.scan()
        self.assertEqual(len(res["hits"]), 1)
        self.assertEqual(res["hits"][0]["line"], 1)
        self.assertEqual(res["hits"][0]["replacement"], "gpt-5.6-sol")

    def test_full_line_comment_ignored(self):
        write(self.root, "configs/a.yml", "# chat-model: gpt-4\nchat-model: gpt-5.6-sol\n")
        self.assertEqual(self.scan()["hits"], [])

    def test_java_line_and_block_comments_ignored(self):
        write(self.root, "main/x/A.java",
              "// default was gpt-4\n"
              "/*\n * javadoc gpt-4 mention\n */\n"
              "String m = \"gpt-5.6-sol\";\n")
        self.assertEqual(self.scan()["hits"], [])

    def test_java_live_hit(self):
        write(self.root, "main/x/A.java", 'String m = "gpt-4";\n')
        res = self.scan()
        self.assertEqual(len(res["hits"]), 1)

    def test_gpt4o_mini_not_flagged_as_gpt4(self):
        write(self.root, "configs/a.yml", "model: gpt-4o-mini\n")
        self.assertEqual(self.scan()["hits"], [])

    def test_allowlist_path_skipped(self):
        write(self.root, "configs/agent-api-spend-guard.yaml", "deny: gpt-4\n")
        write(self.root, "configs/old.bak-x", "model: gpt-4\n")
        self.assertEqual(self.scan()["hits"], [])

    def test_watch_is_warning_not_hit(self):
        write(self.root, "configs/a.yml", "vision-model: gemini-2.5-flash\n")
        res = self.scan()
        self.assertEqual(res["hits"], [])
        self.assertEqual(len(res["warnings"]), 1)
        self.assertEqual(res["warnings"][0]["id"], "gemini-2.5-flash")

    def test_past_eol_watch_becomes_hit(self):
        # 2026-11-15 is past the watch entry's 2026-11-01 eol.
        write(self.root, "configs/a.yml", "vision-model: gemini-2.5-flash\n")
        res = mdc.scan(root=self.root, registry=self.reg, today=date(2026, 11, 15))
        self.assertEqual(len(res["hits"]), 1)
        self.assertEqual(res["hits"][0]["status"], "shutdown")

    def test_multiline_block_comment_with_dead_id(self):
        write(self.root, "main/x/A.java",
              "/*\n * retired gpt-4 default\n */\nString m = \"x\";\n")
        self.assertEqual(self.scan()["hits"], [])


class MainExitTest(unittest.TestCase):
    def test_exit_codes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            write(root, "configs/dep.yaml", "m: 1\n")
            reg_path = root / "reg.yaml"
            reg_path.write_text(REGISTRY, encoding="utf-8")
            code = mdc.main(["scan", "--root", str(root), "--config", str(reg_path)])
            self.assertEqual(code, 0)
            write(root, "main/a.properties", "openai.model=gpt-4\n")
            code = mdc.main(["scan", "--root", str(root), "--config", str(reg_path),
                             "--format", "json"])
            self.assertEqual(code, 1)

    def test_missing_registry_exit_2(self):
        code = mdc.main(["scan", "--config", "nonexistent-dir/none.yaml"])
        self.assertEqual(code, 2)


class ImpactTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.pricing = dict(confirmed=True, provider="gemini", kind="pricing",
                            subject="gemini-2.5-flash", source="https://ai.google.dev/gemini-api/docs/pricing",
                            effective="2026-12-01", replacement="gemini-3.5-flash-lite")
        self.structure = dict(confirmed=True, provider="openai", kind="structure",
                              subject="/v1/chat/completions", source="https://developers.openai.com/api/docs/deprecations/")

    def test_runtime_matches_only_and_duplicate_signal_is_collapsed(self):
        write(self.root, "main/resources/application.yml", "model: ${MODEL:gemini-2.5-flash}\n"
              "# model: gemini-2.5-flash\npreview: gemini-2.5-flash-preview\n")
        write(self.root, "main/resources/application-secrets.yml", "model: gemini-2.5-flash\n")
        write(self.root, "docs/history.yml", "model: gemini-2.5-flash\n")
        unused = dict(self.structure, kind="retirement", subject="gpt-3.5-turbo")
        records = mdc.source_impact(self.root, [self.pricing, self.pricing, unused])
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["locations"], [{"file": "main/resources/application.yml", "line": 1}])
        self.assertEqual(records[0]["effective"], "2026-12-01")
        self.assertEqual(records[0]["replacement"], "gemini-3.5-flash-lite")
        self.assertIn("budget", records[0]["action"])

    def test_endpoint_urls_match_in_java_and_python_but_not_in_comments(self):
        write(self.root, "main/java/Client.java", '// "/v1/chat/completions"\n'
              'String endpoint = "https://api.openai.com/v1/chat/completions";\n')
        write(self.root, "scripts/apikit/providers/openai.py", '# path = "/v1/chat/completions"\n'
              'url = "https://api.openai.com/v1/chat/completions"\n')
        self.assertEqual(mdc.source_impact(self.root, [self.structure])[0]["locations"], [
            {"file": "main/java/Client.java", "line": 2},
            {"file": "scripts/apikit/providers/openai.py", "line": 2},
        ])

    def test_openai_api_policy_ignores_oauth_without_hiding_direct_or_retirement(self):
        path = "main/resources/agents/products.yml"
        write(self.root, path, "oauth: chatgpt-oauth:gpt-6.1-sol\n"
              "mixed: [chatgpt-oauth:gpt-6.1-sol, gpt-6.1-sol]\n"
              "other: gpt-6.1-sol-preview\n")
        change = dict(self.structure, subject="gpt-6.1-sol")
        for kind, lines in (("pricing", [2]), ("limits", [2]), ("retirement", [1, 2])):
            with self.subTest(kind=kind):
                impacts = mdc.source_impact(self.root, [dict(change, kind=kind)])
                self.assertEqual(impacts[0]["locations"], [
                    {"file": path, "line": line} for line in lines
                ])

    def test_unconfirmed_changes_do_not_scan(self):
        self.assertEqual(mdc.source_impact(self.root, [dict(self.pricing, confirmed=False)]), [])

    def test_wrong_domain_invalid_date_and_non_boolean_confirmation_fail_closed(self):
        for change in (dict(self.pricing, source="https://ai.google.dev.invalid/pricing"),
                       dict(self.pricing, effective="2026-02-30"), dict(self.pricing, confirmed="true")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                mdc.source_impact(self.root, [change])

    def test_command_operates_independently_of_legacy_registry(self):
        data = write(self.root, "changes.json", json.dumps([dict(self.pricing, confirmed=False)]))
        args = ["impact", "--root", str(self.root), "--input", str(data)]
        with redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(mdc.main(args), 0)
        self.assertEqual(json.loads(stdout.getvalue()), {"impacts": []})
        data.write_text("not json", encoding="utf-8")
        with redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(mdc.main(args), 2)
        self.assertEqual(json.loads(stderr.getvalue())["error"], "provider_impact_input_or_scan_failed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
