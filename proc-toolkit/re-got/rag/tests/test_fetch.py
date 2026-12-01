"""Offline retrieval contracts; every temporary file stays in the rag lane."""
from __future__ import annotations

import importlib.util
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


LANE = Path(__file__).resolve().parents[1]
FETCH = LANE / "fetch.py"
spec = importlib.util.spec_from_file_location("re_got_rag_fetch", FETCH)
fetch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fetch)


class FetchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="test-corpus-", dir=LANE)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def cli(self, *args, cwd=None):
        return subprocess.run(
            [sys.executable, "-B", str(FETCH), *map(str, args)],
            cwd=cwd or self.root, capture_output=True, text=True,
            encoding="utf-8", timeout=20,
        )

    def test_ranking_and_one_based_line_snippet(self):
        strong = self.write("strong.md", "preface\nrestart port restart port\n")
        weak = self.write("weak.md", "restart " + "unrelated " * 80)
        self.write("other.md", "unrelated documentation")
        hits = fetch.search("RESTART, port!", 2, [self.root])
        self.assertEqual([Path(h["path"]) for h in hits], [strong, weak])
        self.assertEqual(hits[0]["line"], 2)
        self.assertEqual(hits[0]["snippet"], "restart port restart port")
        self.assertGreater(hits[0]["score"], hits[1]["score"])
        self.assertTrue(all(math.isfinite(h["score"]) and h["score"] > 0 for h in hits))

    def test_korean_query_matches_inflected_word_with_syllable_bigrams(self):
        target = self.write("korean.md", "설명\n프로세스가 종료되었습니다.\n")
        self.write("other.md", "네트워크와 저장소 안내")
        hits = fetch.search("프로세스 종료", 5, [self.root])
        self.assertEqual(len(hits), 1)
        self.assertEqual(Path(hits[0]["path"]), target)
        self.assertEqual(hits[0]["line"], 2)
        self.assertIn("종료", hits[0]["snippet"])

    def test_tokenization_splits_nonword_and_keeps_korean_bigrams(self):
        tokens = fetch.tokenize("Restart/PORT, 프로세스가!")
        self.assertIn("restart", tokens)
        self.assertIn("port", tokens)
        self.assertIn("프로세스가", tokens)
        self.assertTrue({"프로", "로세", "세스", "스가"}.issubset(tokens))
        self.assertNotIn("restart/port", tokens)
        self.assertEqual(fetch.tokenize("가나"), ["가나"])

    def test_denied_files_and_directories_are_never_opened(self):
        allowed = self.write("allowed.md", "needle")
        names = [
            ".env", ".env.shared", ".ENV.local", "auth.json", "AUTH.JSON",
            "private.key", "private.PEM", ".secrets/inside.txt",
            ".env-folder/inside.txt", "nested/.secrets/deep.txt",
        ]
        for name in names:
            self.write(name, "needle")
        real_open = Path.open
        opened = []

        def record_open(path, *args, **kwargs):
            opened.append(path)
            return real_open(path, *args, **kwargs)

        with mock.patch.object(Path, "open", record_open):
            hits = fetch.search("needle", 50, [self.root])
        self.assertEqual([Path(h["path"]) for h in hits], [allowed])
        self.assertEqual(opened, [allowed])
        for name in names:
            self.assertEqual(fetch.search("needle", 5, [self.root / name]), [])

    def test_file_size_limit_is_inclusive_and_oversize_is_not_opened(self):
        exact = self.write("exact.md", "needle" + " " * (fetch.MAX_FILE_BYTES - 6))
        oversized = self.write("oversize.md", "needle" + " " * fetch.MAX_FILE_BYTES)
        real_open = Path.open
        opened = []

        def record_open(path, *args, **kwargs):
            opened.append(path)
            return real_open(path, *args, **kwargs)

        with mock.patch.object(Path, "open", record_open):
            hits = fetch.search("needle", 5, [self.root])
        self.assertEqual([Path(h["path"]) for h in hits], [exact])
        self.assertNotIn(oversized, opened)

    def test_global_file_cap_across_roots_and_duplicates(self):
        one = self.write("one/a.md", "needle")
        two = self.write("two/b.md", "needle")
        self.write("two/c.md", "needle")
        with mock.patch.object(fetch, "MAX_FILES", 2):
            hits = fetch.search("needle", 10, [self.root / "one", one, self.root / "two"])
        self.assertEqual({Path(h["path"]) for h in hits}, {one, two})
        self.assertEqual(fetch.MAX_FILES, 2000)
        self.assertEqual(fetch.MAX_FILE_BYTES, 512 * 1024)

    def test_binary_bad_encoding_and_missing_roots_fail_soft(self):
        self.write("binary.bin", "needle\x00binary")
        (self.root / "invalid.txt").write_bytes(b"needle\xff\xfe")
        self.assertEqual(fetch.search("needle", 5, [self.root, self.root / "missing"]), [])

    def test_permission_denied_file_fails_soft_without_retry(self):
        target = self.write("locked.md", "needle")
        with mock.patch.object(Path, "open", side_effect=PermissionError) as opening:
            self.assertEqual(fetch.search("needle", 5, [target]), [])
        self.assertEqual(opening.call_count, 1)

    def test_symlink_files_and_directories_are_not_read(self):
        target = self.write("source/target.md", "needle")
        links = self.root / "links"
        links.mkdir()
        try:
            (links / "file.md").symlink_to(target)
            (links / "directory").symlink_to(target.parent, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation unavailable on this host")
        self.assertEqual(fetch.search("needle", 5, [links]), [])
        self.assertEqual(fetch.search("needle", 5, [links / "directory"]), [])
        self.assertEqual(fetch.search("needle", 5, [links / "directory" / "target.md"]), [])

    def test_no_match_blank_query_and_zero_k_are_empty(self):
        self.write("text.md", "restart")
        for query, k in [("absent", 5), ("  !!!  ", 5), ("restart", 0)]:
            self.assertEqual(fetch.search(query, k, [self.root]), [])

    def test_overlapping_roots_do_not_duplicate_hits_and_ties_are_stable(self):
        first = self.write("a.md", "needle")
        second = self.write("b.md", "needle")
        hits = fetch.search("needle", 20, [self.root, first])
        self.assertEqual([Path(h["path"]) for h in hits], [first, second])

    def test_snippet_window_includes_match_on_long_line(self):
        self.write("long.md", "irrelevant " * 100 + "needle" + " tail" * 100)
        hit = fetch.search("needle", 1, [self.root])[0]
        self.assertIn("needle", hit["snippet"])
        self.assertLessEqual(len(hit["snippet"]), fetch.MAX_SNIPPET_CHARS)
        self.assertEqual(hit["line"], 1)

    def test_reuses_existing_bm25_functions(self):
        self.write("text.md", "needle")
        with mock.patch.object(fetch, "bm25_index", wraps=fetch.bm25_index) as index:
            with mock.patch.object(fetch, "bm25_scores", wraps=fetch.bm25_scores) as scores:
                self.assertEqual(len(fetch.search("needle", 1, [self.root])), 1)
        index.assert_called_once()
        scores.assert_called_once()
        self.assertEqual(Path(fetch.bm25_index.__code__.co_filename).name, "hard_negative_mine.py")

    def test_default_roots_are_repo_anchored_in_contract_order(self):
        repo = LANE.parents[2]
        self.assertEqual(fetch.DEFAULT_ROOTS, tuple(repo / name for name in (
            "docs/agents-rules", "proc-toolkit/scores", "proc-toolkit/_shared", "var/re-store",
        )))

    def test_cli_contract_multiroot_unicode_and_exact_json_keys(self):
        self.write("one/a.md", "종료되었습니다")
        self.write("two/b.md", "종료 안내")
        output = self.root / "output" / "rag.json"
        result = self.cli("--query", "종료", "--k", 2, "--roots", "one;two", "--out", output)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout, "")
        payload = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(set(payload), {"query", "hits"})
        self.assertEqual(payload["query"], "종료")
        self.assertEqual(len(payload["hits"]), 2)
        for hit in payload["hits"]:
            self.assertEqual(set(hit), {"path", "line", "snippet", "score"})
            self.assertIsInstance(hit["line"], int)
            self.assertIsInstance(hit["snippet"], str)
            self.assertIsInstance(hit["score"], float)

    def test_cli_no_matches_is_success(self):
        output = self.root / "rag.json"
        result = self.cli("--query", "absent", "--roots", self.root / "missing", "--out", output)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(output.read_text(encoding="utf-8")), {"query": "absent", "hits": []})

    def test_cli_usage_errors_exit_two(self):
        output = self.root / "rag.json"
        for args in [[], ["--query", "needle", "--k", "-1", "--out", output],
                     ["--query", "needle", "--out", output, "--unknown"],
                     ["--query", "needle", "--roots", ";", "--out", output]]:
            with self.subTest(args=args):
                result = self.cli(*args)
                self.assertEqual(result.returncode, 2)
                self.assertNotIn("Traceback", result.stderr)
                self.assertFalse(output.exists())

    def test_cli_output_failure_exit_one_without_traceback(self):
        result = self.cli("--query", "needle", "--roots", self.root / "missing", "--out", self.root)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("Traceback", result.stderr)
        self.assertTrue(result.stderr.startswith("fetch:"))


if __name__ == "__main__":
    unittest.main()
