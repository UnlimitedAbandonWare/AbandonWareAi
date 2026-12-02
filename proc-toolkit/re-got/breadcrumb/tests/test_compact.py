"""Dry-run breadcrumb contract checks; all writes stay inside this lane."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor


LANE = Path(__file__).resolve().parents[1]
SCRIPT = LANE / "compact.py"


class CompactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("breadcrumb_compact", SCRIPT)
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="compact-test-", dir=LANE)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = self.root / "store"
        self.out = self.root / "out"

    def compact(self, text, budget=100, run="run-1"):
        return self.module.maybe_compact(run, text, budget, self.store, self.out)

    def cli(self, context, budget, *extra):
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--run", "cli-run",
             "--context", str(context), "--budget-chars", str(budget),
             "--store-root", str(self.store), "--out", str(self.out), *extra],
            cwd=self.root, capture_output=True, text=True, encoding="utf-8",
            timeout=10,
        )

    def test_79_percent_is_noop_without_artifacts(self):
        self.assertEqual(self.compact("x" * 79), {"compacted": False})
        self.assertFalse(self.store.exists())
        self.assertFalse(self.out.exists())

    def test_80_percent_compacts_with_exact_json_keys(self):
        self.assertEqual(self.compact("x" * 80), {"compacted": True, "usage": 0.8})
        self.assertEqual((self.store / "run-1/raw/1.txt").read_bytes(), b"x" * 80)
        self.assertTrue((self.out / "breadcrumb.md").is_file())

    def test_above_budget_uses_character_count(self):
        text = "\ud55c\uae00" * 80
        self.assertEqual(self.compact(text), {"compacted": True, "usage": 1.6})
        self.assertEqual((self.store / "run-1/raw/1.txt").read_bytes(), text.encode("utf-8"))

    def test_repeated_compaction_increments_without_overwrite(self):
        self.compact("first", 1)
        self.compact("second", 1)
        raw = self.store / "run-1/raw"
        self.assertEqual((raw / "1.txt").read_bytes(), b"first")
        self.assertEqual((raw / "2.txt").read_bytes(), b"second")
        self.assertIn(str(raw / "2.txt"), (self.out / "breadcrumb.md").read_text(encoding="utf-8"))

    def test_existing_number_gaps_are_not_reused(self):
        raw = self.store / "run-1/raw"
        raw.mkdir(parents=True)
        (raw / "3.txt").write_bytes(b"existing")
        self.compact("new", 1)
        self.assertEqual((raw / "3.txt").read_bytes(), b"existing")
        self.assertEqual((raw / "4.txt").read_bytes(), b"new")

    def test_breadcrumb_is_bounded_and_keeps_tail_and_heuristics(self):
        evidence = ["Goal: recover the fixture", "decision: inspect the fixture",
                    "verdict: RETRY", "PASS: fixture parsed", "FAIL: stale pid",
                    "ERROR: timeout", "pid=123", "port=18180", "NEXT: verify"]
        tail = [f"tail {i}" for i in range(10)]
        text = "\n".join(evidence + [f"noise {i}" for i in range(100)] + tail)
        self.compact(text, 1)
        lines = (self.out / "breadcrumb.md").read_text(encoding="utf-8").splitlines()
        self.assertLessEqual(len(lines), 40)
        summary = "\n".join(lines)
        for line in evidence:
            self.assertIn(line, summary)
        self.assertEqual(lines[-10:], tail)
        self.assertIn(str(self.store / "run-1/raw/1.txt"), summary)

    def test_many_matching_lines_still_keep_last_ten(self):
        source = [f"ERROR pid={i} port={18000+i}" for i in range(200)]
        self.compact("\n".join(source), 1)
        lines = (self.out / "breadcrumb.md").read_text(encoding="utf-8").splitlines()
        self.assertLessEqual(len(lines), 40)
        self.assertEqual(lines[-10:], source[-10:])

    def test_empty_context_is_noop(self):
        self.assertEqual(self.compact(""), {"compacted": False})

    def test_invalid_budget_has_no_side_effects(self):
        for budget in (0, -1, True, 1.5, "100"):
            with self.subTest(budget=budget), self.assertRaises(ValueError):
                self.compact("context", budget)
        self.assertFalse(self.store.exists())

    def test_invalid_run_cannot_escape_store(self):
        for run in ("", ".", "..", "../escape", "a/b", "a\\b", "C:escape", "bad\nrun"):
            with self.subTest(run=run), self.assertRaises(ValueError):
                self.compact("context", 1, run)
        self.assertFalse(self.store.exists())

    def test_parallel_raw_reservations_do_not_overwrite(self):
        texts = [f"unique raw {i}" for i in range(6)]

        def save(item):
            i, text = item
            return self.module.maybe_compact("parallel", text, 1, self.store, self.root / f"out-{i}")

        with ThreadPoolExecutor(max_workers=6) as executor:
            results = list(executor.map(save, enumerate(texts)))
        raw_files = list((self.store / "parallel/raw").glob("*.txt"))
        self.assertTrue(all(result["compacted"] for result in results))
        self.assertEqual({p.name for p in raw_files}, {f"{i}.txt" for i in range(1, 7)})
        self.assertEqual({p.read_text(encoding="utf-8") for p in raw_files}, set(texts))

    def test_cli_79_percent_noop(self):
        context = self.root / "context.txt"
        context.write_bytes(b"x" * 79)
        result = self.cli(context, 100)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"compacted": False})
        self.assertEqual(result.stderr, "")
        self.assertFalse(self.store.exists())

    def test_cli_80_percent_preserves_original_bytes(self):
        context = self.root / "context.txt"
        content = "\ufeffGoal: fixture\r\nPASS pid=12 port=18180\r\n\ud55c\uae00\r\n".encode("utf-8")
        context.write_bytes(content)
        result = self.cli(context, 1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"compacted": True, "usage": len(content.decode("utf-8"))})
        self.assertEqual(result.stderr, "")
        self.assertEqual((self.store / "cli-run/raw/1.txt").read_bytes(), content)

    def test_cli_missing_input_exits_one_without_traceback(self):
        result = self.cli(self.root / "missing.txt", 1)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("Traceback", result.stderr)

    def test_cli_invalid_budget_exits_two(self):
        context = self.root / "context.txt"
        context.write_text("context", encoding="utf-8")
        result = self.cli(context, 0)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(self.store.exists())

    def test_cli_denies_secret_context_without_reading_or_echoing(self):
        for name in (".env", ".env.shared", "auth.json", ".secrets/context.txt"):
            with self.subTest(name=name):
                result = self.cli(self.root / name, 1)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertNotIn(name, result.stderr)
        self.assertFalse(self.store.exists())

    def test_default_store_is_anchored_to_src(self):
        expected = LANE.parents[2] / "var/re-store"
        self.assertEqual(self.module.DEFAULT_STORE_ROOT, expected)


if __name__ == "__main__":
    unittest.main()
