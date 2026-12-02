"""Offline CLI contracts. All wiki/source mutations use temporary repositories."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


TOOLS = Path(__file__).resolve().parent


class WikiToolsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="demo1-wiki-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "docs/wiki").mkdir(parents=True)
        self.source = self.root / "main/java/Example.java"
        self.source.parent.mkdir(parents=True)
        self.source.write_text("class Example {\n}\n", encoding="utf-8")

    def page(self, name="example", facts=None, body=None, source_path=None):
        path = source_path or "main/java/Example.java"
        meta = {
            "sources": [{"path": path, "sha12": hashlib.sha256(self.source.read_bytes()).hexdigest()[:12]}],
            "verified_at": "2026-10-11T12:00:00+09:00",
            "owner_session": "fixture", "verified_commit": "untracked-fixture",
            "facts": facts or {},
        }
        target = self.root / f"docs/wiki/{name}.md"
        target.write_text("---\n" + json.dumps(meta, ensure_ascii=False, indent=2) + "\n---\n"
                          + (body if body is not None else f"Owner: `{path}:1`.\n"), encoding="utf-8")
        return target

    def run_tool(self, tool="wiki_lint.py", *args):
        return subprocess.run([sys.executable, "-B", str(TOOLS / tool), "--root", str(self.root), *args],
                              capture_output=True, text=True, encoding="utf-8", timeout=15)

    def result(self, proc):
        self.assertTrue(proc.stdout.strip(), proc.stderr)
        return json.loads(proc.stdout.splitlines()[0])

    def test_tool_entrypoints_exist(self):
        for tool in ("wiki_lint.py", "wiki_refresh.py"):
            with self.subTest(tool=tool):
                self.assertTrue((TOOLS / tool).is_file(), f"Missing offline wiki entrypoint: {tool}")

    def test_valid_page_passes(self):
        self.page()
        proc = self.run_tool()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.result(proc)["status"], "PASS")

    def test_stale_hash_is_failure(self):
        self.page()
        self.source.write_text("class Changed {}\n", encoding="utf-8")
        proc = self.run_tool()
        self.assertEqual(proc.returncode, 1)
        self.assertIn("STALE", {i["code"] for i in self.result(proc)["issues"]})

    def test_out_of_range_citation_is_broken(self):
        self.page(body="`main/java/Example.java:3`\n")
        proc = self.run_tool()
        self.assertEqual(proc.returncode, 1)
        self.assertIn("BROKEN", {i["code"] for i in self.result(proc)["issues"]})

    def test_zero_line_citation_is_broken(self):
        self.page(body="`main/java/Example.java:0`\n")
        self.assertEqual(self.run_tool().returncode, 1)

    def test_malformed_line_suffix_is_not_accepted(self):
        self.page(body="`main/java/Example.java:1` and `main/java/Example.java:1abc`\n")
        self.assertEqual(self.run_tool().returncode, 1)

    def test_malformed_slash_suffix_is_not_accepted(self):
        self.page(body="`main/java/Example.java:1` and `main/java/Example.java:1/garbage`\n")
        self.assertEqual(self.run_tool().returncode, 1)

    def test_sentence_period_is_not_part_of_line_number(self):
        self.page(body="Owner is main/java/Example.java:1.\n")
        self.assertEqual(self.run_tool().returncode, 0)

    def test_dot_directory_citation_is_validated_not_ignored(self):
        dot = self.root / ".agents/skills/example/SKILL.md"
        dot.parent.mkdir(parents=True)
        dot.write_bytes(self.source.read_bytes())
        page = self.page(body="`main/java/Example.java:1` and `.agents/skills/example/SKILL.md:99`.\n")
        header, body = page.read_text(encoding="utf-8").split("\n---\n", 1)
        meta = json.loads(header[4:])
        meta["sources"].append({"path": ".agents/skills/example/SKILL.md",
                               "sha12": hashlib.sha256(dot.read_bytes()).hexdigest()[:12]})
        page.write_text("---\n" + json.dumps(meta) + "\n---\n" + body, encoding="utf-8")
        proc = self.run_tool()
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertTrue(any(i.get("line") == 99 for i in self.result(proc)["issues"]))

    def test_missing_source_is_broken(self):
        self.page()
        self.source.unlink()
        proc = self.run_tool()
        self.assertEqual(proc.returncode, 1)
        self.assertIn("BROKEN", {i["code"] for i in self.result(proc)["issues"]})

    def test_conflicting_explicit_facts_fail(self):
        self.page("one", facts={"runtime.port": 18180})
        self.page("two", facts={"runtime.port": 18181})
        proc = self.run_tool()
        self.assertEqual(proc.returncode, 1)
        self.assertIn("CONFLICT", {i["code"] for i in self.result(proc)["issues"]})

    def test_equal_explicit_facts_pass(self):
        self.page("one", facts={"runtime.port": 18180})
        self.page("two", facts={"runtime.port": 18180})
        self.assertEqual(self.run_tool().returncode, 0)

    def test_undeclared_citation_fails(self):
        self.page(body="`scripts/other.py:1`\n")
        proc = self.run_tool()
        self.assertEqual(proc.returncode, 1)
        self.assertIn("UNDECLARED", {i["code"] for i in self.result(proc)["issues"]})

    def test_invalid_metadata_is_exit_two(self):
        (self.root / "docs/wiki/bad.md").write_text("---\n{bad}\n---\n", encoding="utf-8")
        proc = self.run_tool()
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(self.result(proc)["status"], "ERROR")

    def test_empty_wiki_is_not_pass(self):
        self.assertEqual(self.run_tool().returncode, 2)

    def test_path_escape_is_rejected(self):
        self.page(source_path="../outside.java")
        self.assertEqual(self.run_tool().returncode, 2)

    def test_secret_source_is_rejected_before_read(self):
        self.page(source_path=".secrets/providers.json")
        proc = self.run_tool()
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("providers.json", proc.stdout)

    def test_refresh_hash_detects_only_affected_pages_without_git(self):
        self.page("affected")
        self.page("also-affected")
        other = self.root / "scripts/other.py"
        other.parent.mkdir()
        other.write_text("print('fixture')\n", encoding="utf-8")
        self.source.write_text("class Changed {}\n", encoding="utf-8")
        proc = self.run_tool("wiki_refresh.py")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.result(proc)["pages"], ["docs/wiki/affected.md", "docs/wiki/also-affected.md"])

    def test_refresh_unchanged_is_empty_and_does_not_write(self):
        page = self.page()
        before = page.read_bytes()
        proc = self.run_tool("wiki_refresh.py")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(self.result(proc)["pages"], [])
        self.assertEqual(page.read_bytes(), before)

    def test_refresh_changed_path_selects_dependents_only(self):
        self.page()
        proc = self.run_tool("wiki_refresh.py", "--changed", "scripts/unrelated.py")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(self.result(proc)["pages"], [])
        proc = self.run_tool("wiki_refresh.py", "--changed", "main/java/Example.java")
        self.assertEqual(self.result(proc)["pages"], ["docs/wiki/example.md"])

    def test_since_rejects_git_options_without_writing(self):
        self.page()
        init = subprocess.run(["git", "init", "-q", str(self.root)], capture_output=True)
        self.assertEqual(init.returncode, 0)
        output = self.root / "diff-output.txt"
        proc = self.run_tool("wiki_refresh.py", f"--since=--output={output}")
        self.assertEqual(proc.returncode, 2, proc.stdout)
        self.assertFalse(output.exists(), "Read-only refresh must never enable git diff --output")

    def test_help_for_both_tools(self):
        for tool in ("wiki_lint.py", "wiki_refresh.py"):
            with self.subTest(tool=tool):
                proc = self.run_tool(tool, "--help")
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn("usage:", proc.stdout)


if __name__ == "__main__":
    unittest.main()
