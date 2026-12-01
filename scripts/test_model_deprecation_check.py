"""Unit tests for scripts/model_deprecation_check.py — fixture-based, no repo
or network access. Run: python -B scripts/test_model_deprecation_check.py"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
