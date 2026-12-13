#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for scripts/codex_safe_search.py."""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_safe_search as css  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = css.main(argv)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 2
    return code, out.getvalue(), err.getvalue()


class GlobTests(unittest.TestCase):
    def test_spec_exclusion_globs_verbatim(self):
        for g in ("!build/**", "!.gradle/**", "!node_modules/**", "!var/**",
                  "!__patch_drop__/**", "!data/agent-handoff/**/scratch/**",
                  "!.pytest_cache/**"):
            self.assertIn(g, css.SPEC_EXCLUDE_GLOBS)

    def test_exclusion_globs_include_nested_and_secrets(self):
        globs = css.exclusion_globs(ROOT)
        for g in ("!**/build/**", "!**/node_modules/**", "!**/.env*",
                  "!**/*.pem", "!**/*.key"):
            self.assertIn(g, globs)

    def test_is_secret_path(self):
        for bad in (".env", "config/.env.local", "auth.json", "x/.secrets/y",
                    "a/b.pem", "a/b.key", "a/id_rsa", "a/credentials.json"):
            self.assertTrue(css.is_secret_path(bad), bad)
        for ok in ("scripts/codex_safe_search.py", "docs/keys-guide.md",
                   "a/monkey.txt", "a/envelope.txt"):
            self.assertFalse(css.is_secret_path(ok), ok)

    def test_clamp(self):
        self.assertEqual(css._clamp(99999, 1, 2000), 2000)
        self.assertEqual(css._clamp(-5, 1, 2000), 1)


class SearchFilesTests(unittest.TestCase):
    def test_recovery_exclusions_win_over_user_globs(self):
        root = Path(self.tmp.name)
        for name in ("RECOVERY/event.txt", "sessions/rollout.jsonl", "backup/AUTH.JSON.old",
                     "src/Credentials.JSON", "src/id_ed25519", "src/store.p12", "src/.env.demo"):
            path = root / name
            path.parent.mkdir(exist_ok=True)
            path.write_text("EXCLUDED_FIXTURE", encoding="utf-8")
        for command in (["search", "--pattern", "EXCLUDED_FIXTURE"],
                        ["search", "--pattern", "EXCLUDED_FIXTURE", "--summary"],
                        ["files"]):
            code, out, _ = run_cli(command + ["--path", str(root), "--glob", "**/*"])
            self.assertEqual(0, code)
            for name in ("event.txt", "rollout.jsonl", "AUTH.JSON.old", "Credentials.JSON",
                         "id_ed25519", "store.p12", ".env.demo"):
                self.assertNotIn(name, out)
            if command == ["files"]:
                self.assertIn("a.txt", out)

    def test_recovery_root_and_sensitive_slice_rejected(self):
        for folder in ("recovery", "sessions", ".secrets", "backups"):
            d = Path(self.tmp.name) / folder
            d.mkdir()
            self.assertIsNone(css.resolve_search_dir(str(d))[0])
        for name in ("src/AUTH.JSON.bak", "src/credentials.csv", "sessions/rollout.jsonl"):
            self.assertIsNone(css.resolve_repo_file(name)[0])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        (d / "src").mkdir()
        (d / "build").mkdir()
        (d / "src" / "a.txt").write_text(
            "\n".join(f"hit line {i}" for i in range(10)), encoding="utf-8")
        (d / "build" / "hidden.txt").write_text(
            "hit inside build dir\n", encoding="utf-8")
        (d / ".env.test").write_text("hit SECRET=x\n", encoding="utf-8")
        for i in range(5):
            (d / "src" / f"f{i}.dat").write_text("x\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_zero_match_maps_to_exit0(self):
        code, out, _ = run_cli(
            ["search", "--pattern", "NO_MATCH_ZZZ", "--path", self.tmp.name])
        self.assertEqual(code, 0)
        self.assertNotIn("TRUNCATED", out)

    def test_search_finds_and_excludes(self):
        code, out, _ = run_cli(
            ["search", "--pattern", "hit", "--path", self.tmp.name])
        self.assertEqual(code, 0)
        self.assertIn("a.txt", out)
        self.assertNotIn("hidden.txt", out)
        self.assertNotIn(".env", out)

    def test_search_max_lines_cap(self):
        code, out, _ = run_cli(
            ["search", "--pattern", "hit line", "--path", self.tmp.name,
             "--max-lines", "3"])
        self.assertEqual(code, 0)
        lines = [l for l in out.splitlines() if l.strip()]
        self.assertEqual(len(lines), 4)
        self.assertIn("TRUNCATED", lines[-1])

    def test_search_max_bytes_cap(self):
        code, out, _ = run_cli(
            ["search", "--pattern", "hit line", "--path", self.tmp.name,
             "--max-bytes", "80"])
        self.assertEqual(code, 0)
        self.assertIn("TRUNCATED", out)
        self.assertLess(len(out.encode("utf-8")), 400)

    def test_search_json_mode(self):
        code, out, _ = run_cli(
            ["search", "--pattern", "hit line", "--path", self.tmp.name,
             "--json", "--max-lines", "2"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["count"], 2)
        self.assertEqual(payload["truncated"], "max-lines")

    def test_search_bad_regex_exit2(self):
        code, _, _ = run_cli(
            ["search", "--pattern", "([", "--path", self.tmp.name])
        self.assertEqual(code, 2)

    def test_search_bad_path_exit2(self):
        code, _, _ = run_cli(
            ["search", "--pattern", "x", "--path", "no-such-dir-zzz-qqq"])
        self.assertEqual(code, 2)

    def test_files_lists_and_excludes(self):
        code, out, _ = run_cli(["files", "--path", self.tmp.name])
        self.assertEqual(code, 0)
        self.assertIn("a.txt", out)
        self.assertNotIn("hidden.txt", out)
        self.assertNotIn(".env", out)

    def test_files_max_lines_cap(self):
        code, out, _ = run_cli(
            ["files", "--path", self.tmp.name, "--max-lines", "2"])
        self.assertEqual(code, 0)
        lines = [l for l in out.splitlines() if l.strip()]
        self.assertEqual(len(lines), 3)
        self.assertIn("TRUNCATED", lines[-1])


class BatchSummaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        (d / "keep").mkdir()
        (d / "pytest-red-x9").mkdir()
        (d / "gsw-test-aa").mkdir()
        (d / "keep" / "a.txt").write_text("alpha hit\nbeta hit\n", encoding="utf-8")
        (d / "keep" / "b.txt").write_text("beta hit\n", encoding="utf-8")
        (d / "pytest-red-x9" / "c.txt").write_text("alpha hit\n", encoding="utf-8")
        (d / "gsw-test-aa" / "d.txt").write_text("alpha hit\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_patterns_union_single_pass(self):
        code, out, _ = run_cli(
            ["search", "--patterns", "alpha", "beta", "--path", self.tmp.name])
        self.assertEqual(code, 0)
        self.assertIn("a.txt", out)
        self.assertIn("b.txt", out)

    def test_summary_counts(self):
        code, out, _ = run_cli(
            ["search", "--patterns", "alpha", "beta", "--summary",
             "--path", self.tmp.name])
        self.assertEqual(code, 0)
        self.assertIn("1\talpha", out)
        self.assertIn("2\tbeta", out)
        self.assertIn("total\t3", out)

    def test_summary_json(self):
        code, out, _ = run_cli(
            ["search", "--pattern", "beta", "--summary", "--json",
             "--path", self.tmp.name])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["kind"], "search-summary")
        self.assertEqual(payload["results"], [
            {"pattern": "beta", "count": 2, "rgExit": 0}])
        self.assertEqual(payload["total"], 2)

    def test_summary_reuses_complete_matches_and_misses_only_within_request(self):
        argv = ["search", "--patterns", "alpha", "beta", "alpha", "absent", "absent",
                "--summary", "--reuse-summary-counts", "--json", "--path", self.tmp.name]
        with patch.object(css, "run_rg", wraps=css.run_rg) as rg:
            code, out, _ = run_cli(argv)
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual([(r["pattern"], r["count"], r["rgExit"]) for r in payload["results"]],
                         [("alpha", 1, 0), ("beta", 2, 0), ("alpha", 1, 0),
                          ("absent", 0, 1), ("absent", 0, 1)])
        self.assertEqual(payload["total"], 4)
        self.assertEqual(rg.call_count, 3)

        (Path(self.tmp.name) / "keep" / "c.txt").write_text("absent\n", encoding="utf-8")
        code, out, _ = run_cli(argv)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["total"], 6)

    def test_summary_default_reads_changes_between_repeated_patterns(self):
        for change in ("addition", "deletion", "ignore"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as work:
                root = Path(work)
                nested = root / "nested"
                nested.mkdir()
                target = nested / "page.txt"
                if change != "addition":
                    target.write_text("alpha\n", encoding="utf-8")
                argv = ["search", "--summary", "--json", "--path", work,
                        "--patterns", "alpha", "beta", "alpha"]
                execute = css.run_rg

                def search_and_edit(command, *bounds):
                    result = execute(command, *bounds)
                    if command[-2] == "beta":
                        if change == "addition":
                            target.write_text("alpha\n", encoding="utf-8")
                        elif change == "deletion":
                            target.unlink()
                        else:
                            (root / ".rgignore").write_text("nested/\n", encoding="utf-8")
                    return result

                with patch.object(css, "run_rg", side_effect=search_and_edit) as rg:
                    code, out, _ = run_cli(argv)
                self.assertEqual(code, 0)
                expected = [0, 0, 1] if change == "addition" else [1, 0, 0]
                self.assertEqual([row["count"] for row in json.loads(out)["results"]], expected)
                self.assertEqual(rg.call_count, 3)

    def test_summary_retries_incomplete_or_failed_searches(self):
        argv = ["search", "--patterns", "alpha", "alpha",
                "--summary", "--reuse-summary-counts", "--json", "--path", self.tmp.name]
        complete = {"code": 0, "lines": ["file:3"], "truncated": None, "timeout": False}
        for change in ({"code": 2}, {"timeout": True}, {"truncated": "max-lines"}):
            with self.subTest(change=change):
                with patch.object(css, "run_rg", side_effect=[{**complete, **change}, complete]) as rg:
                    code, _, _ = run_cli(argv)
                self.assertEqual(code, 0)
                self.assertEqual(rg.call_count, 2)

    def test_count_reuse_requires_summary(self):
        code, out, _ = run_cli(["search", "--pattern", "alpha", "--reuse-summary-counts",
                                 "--json", "--path", self.tmp.name])
        self.assertEqual(code, 2)
        self.assertIn("requires --summary", json.loads(out)["error"])

    def test_no_pattern_exit2(self):
        code, _, _ = run_cli(["search", "--path", self.tmp.name])
        self.assertEqual(code, 2)

    def test_positional_search_and_files_pattern_alias(self):
        code, out, _ = run_cli(["search", "alpha", self.tmp.name, "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)["lines"]), 1)

        # Counterexample 1: --pattern alpha <dir> must search <dir> rather than '.'
        sub = Path(self.tmp.name) / "only_sub"
        sub.mkdir(exist_ok=True)
        (sub / "hit.py").write_text("unique_sub_token_91\n", encoding="utf-8")
        code_p, out_p, _ = run_cli(["search", "--pattern", "unique_sub_token_91", str(sub), "--json"])
        self.assertEqual(code_p, 0)
        self.assertEqual(len(json.loads(out_p)["lines"]), 1)

        # Counterexample 2: explicit --path wins over second positional path
        empty_sub = Path(self.tmp.name) / "empty_sub"
        empty_sub.mkdir(exist_ok=True)
        code_ov, out_ov, _ = run_cli(["search", "unique_sub_token_91", str(empty_sub), "--path", str(sub), "--json"])
        self.assertEqual(code_ov, 0)
        self.assertEqual(len(json.loads(out_ov)["lines"]), 1)

        code_f, out_f, _ = run_cli(["files", "--path", self.tmp.name, "--pattern", "*a.txt", "--json"])
        self.assertEqual(code_f, 0)
        self.assertTrue(any("a.txt" in ln for ln in json.loads(out_f)["lines"]))

        # Counterexample 3: negated --pattern '!*.txt' rewrites to '!**/*.txt' rather than '**/!*.txt'
        code_neg, out_neg, _ = run_cli(["files", "--path", self.tmp.name, "--pattern", "!*.txt", "--json"])
        self.assertEqual(code_neg, 0)
        neg_lines = json.loads(out_neg)["lines"]
        self.assertTrue(any("hit.py" in ln for ln in neg_lines))
        self.assertFalse(any(ln.endswith(".txt") for ln in neg_lines))

    def test_acl_dirs_excluded(self):
        for argv in (["search", "--pattern", "alpha",
                      "--path", self.tmp.name],
                     ["files", "--path", self.tmp.name]):
            code, out, _ = run_cli(argv)
            self.assertEqual(code, 0, argv)
            self.assertNotIn("pytest-red-x9", out, argv)
            self.assertNotIn("gsw-test-aa", out, argv)
            self.assertIn("a.txt", out, argv)

    def test_acl_globs_registered(self):
        globs = css.exclusion_globs(ROOT)
        for g in ("!**/pytest-red-*", "!**/gsw-test-*",
                  "!**/readset-*-fixtures/**"):
            self.assertIn(g, globs)


class SliceTests(unittest.TestCase):
    TARGET = "scripts/codex_safe_search.py"

    def test_slice_numbered_lines(self):
        code, out, _ = run_cli(
            ["slice", "--file", self.TARGET, "--start", "1", "--end", "5"])
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(len(lines), 5)
        self.assertTrue(lines[0].startswith("     1|"))
        self.assertTrue(lines[4].startswith("     5|"))

    def test_slice_byte_budget(self):
        code, out, _ = run_cli(
            ["slice", "--file", self.TARGET, "--start", "1", "--end", "50",
             "--max-bytes", "120"])
        self.assertEqual(code, 0)
        self.assertIn("TRUNCATED", out)
        self.assertLess(len(out.encode("utf-8")), 400)

    def test_slice_max_lines_cap(self):
        code, out, _ = run_cli(
            ["slice", "--file", self.TARGET, "--start", "1", "--end", "50",
             "--max-lines", "3"])
        self.assertEqual(code, 0)
        lines = [l for l in out.splitlines() if l.strip()]
        self.assertEqual(len(lines), 4)
        self.assertIn("TRUNCATED", lines[-1])

    def test_slice_json_mode(self):
        code, out, _ = run_cli(
            ["slice", "--file", self.TARGET, "--start", "1", "--end", "3",
             "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["count"], 3)
        self.assertIsNone(payload["truncated"])

    def test_slice_secret_blocked(self):
        for f in (".env", ".env.local", "auth.json", "x/key.pem",
                  "a/.secrets/b.txt", "conf/id_rsa"):
            code, out, err = run_cli(["slice", "--file", f])
            self.assertEqual(code, 2, f)
            self.assertIn("blocked", (err + out).lower())
            self.assertNotIn("|", out)

    def test_slice_escape_blocked(self):
        for f in ("../outside.txt", "..\\up.txt", str(ROOT)):
            code, _, _ = run_cli(["slice", "--file", f])
            self.assertEqual(code, 2, f)

    def test_slice_bad_range(self):
        code, _, _ = run_cli(
            ["slice", "--file", self.TARGET, "--start", "50", "--end", "10"])
        self.assertEqual(code, 2)

    def test_slice_start_beyond_eof(self):
        code, out, _ = run_cli(
            ["slice", "--file", self.TARGET, "--start", "999999"])
        self.assertEqual(code, 0)
        self.assertIn("start-beyond-eof", out)


if __name__ == "__main__":
    unittest.main()
