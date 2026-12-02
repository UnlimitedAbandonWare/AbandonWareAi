"""Exercise pytk with synthetic tools and validate the installed catalog.

Run: python -B scripts/test_pytk.py. No product tools or external APIs run.
"""

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
DISPATCHER = ROOT / "scripts/pytk.py"


class DispatcherTests(unittest.TestCase):
    """Check the CLI contract against disposable local Python scripts."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="pytk-fixture-")
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.tool = self.folder / "fake tool.py"
        self.tool.write_text(
            "import json, os, sys\n"
            "print(json.dumps({'pid': os.getpid(), 'args': sys.argv[1:]}))\n"
            "if '--fail' in sys.argv: raise SystemExit(7)\n"
            "if '--message' in sys.argv: raise SystemExit('synthetic failure')\n"
            "if '--crash' in sys.argv: raise RuntimeError('synthetic crash')\n"
            "if '--mutate' in sys.argv:\n"
            " os.chdir(os.path.dirname(__file__))\n"
            " os.environ['PYTK_FIXTURE_CHANGE'] = 'changed'\n"
            " sys.path.append('fixture-path')\n",
            encoding="utf-8",
        )
        self.catalog = self.folder / "toolkits.json"
        self.entries = [self.entry("reader", True), self.entry("writer", False)]
        self.save_catalog()

    def entry(self, tool_id: str, read_only: bool) -> dict:
        """Build one fully specified fixture catalog entry."""
        return {
            "id": tool_id, "path": str(self.tool), "category": "verify",
            "purpose": "validate fixture evidence", "example": "--help",
            "read_only": read_only, "owner_lane": "fixture",
            "measured": {"import_ms": 1, "help_ms": 2},
        }

    def save_catalog(self) -> None:
        """Publish fixture metadata without touching the real manifest."""
        self.catalog.write_text(json.dumps(self.entries), encoding="utf-8")

    def cli(self, *args: str, input_text: str | None = None) -> subprocess.CompletedProcess:
        """Run only the dispatcher and fixture tools in a fresh process."""
        return subprocess.run(
            [sys.executable, "-B", str(DISPATCHER), "--manifest", str(self.catalog), *args],
            input=input_text, capture_output=True, text=True, encoding="utf-8",
            cwd=self.folder, timeout=20,
        )

    def test_list_json_and_category(self) -> None:
        result = self.cli("list", "--category", "verify", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual([x["id"] for x in data["tools"]], ["reader", "writer"])
        self.assertIn("elapsed_ms", data)
        self.assertEqual(json.loads(self.cli("list", "--category", "hash", "--json").stdout)["tools"], [])

    def test_which_ranks_matches_and_no_match(self) -> None:
        result = self.cli("--json", "which", "verify", "evidence")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["tools"][0]["id"], "reader")
        self.assertEqual(json.loads(self.cli("which", "unrelatedzz", "--json").stdout)["tools"], [])

    def test_text_lists_measurements(self) -> None:
        result = self.cli("list")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("import", result.stdout)
        self.assertIn("reader", result.stdout)

    def test_run_forwards_arguments_and_exit(self) -> None:
        result = self.cli("run", "reader", "--", "two words", "--json", "--fail")
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertEqual(json.loads(result.stdout)["args"], ["two words", "--json", "--fail"])

    def test_run_json_captures_child_output(self) -> None:
        result = self.cli("run", "reader", "--json", "--", "--fail")
        self.assertEqual(result.returncode, 7, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["results"][0]["exit_code"], 7)
        self.assertEqual(json.loads(data["results"][0]["stdout"])["args"], ["--fail"])

    def test_batch_reuses_process_but_isolates_writers(self) -> None:
        result = self.cli("batch", "-", "--json", input_text='# comment\nreader "two words"\nreader --fail\nwriter --help\nreader --message\nreader\n')
        self.assertEqual(result.returncode, 7, result.stderr)
        rows = json.loads(result.stdout)["results"]
        self.assertEqual([r["exit_code"] for r in rows], [0, 7, 0, 1, 0])
        pids = [json.loads(r["stdout"])["pid"] for r in rows]
        self.assertEqual(pids[0], pids[1])
        self.assertEqual(pids[0], pids[4])
        self.assertNotEqual(pids[0], pids[2])
        self.assertEqual(json.loads(rows[0]["stdout"])["args"], ["two words"])

    def test_batch_file_and_windows_path(self) -> None:
        batch = self.folder / "batch.txt"
        batch.write_text('reader "C:\\some folder\\input.txt"\n', encoding="utf-8")
        result = self.cli("batch", str(batch), "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        row = json.loads(result.stdout)["results"][0]
        self.assertEqual(json.loads(row["stdout"])["args"], [r"C:\some folder\input.txt"])

    def test_invalid_batch_is_validated_before_any_execution(self) -> None:
        result = self.cli("batch", "-", "--json", input_text="reader\nunknown\n")
        self.assertEqual(result.returncode, 2)
        self.assertIn("error", json.loads(result.stdout))
        self.assertNotIn('"pid"', result.stdout)

    def test_unknown_tool_and_missing_manifest(self) -> None:
        result = self.cli("run", "unknown", "--json")
        self.assertEqual(result.returncode, 2)
        self.assertIn("error", json.loads(result.stdout))
        self.catalog.unlink()
        result = self.cli("list", "--json")
        self.assertEqual(result.returncode, 2)
        json.loads(result.stdout)

    def test_duplicate_ids_and_invalid_read_only_rejected(self) -> None:
        self.entries.append(self.entries[0])
        self.save_catalog()
        self.assertEqual(self.cli("list", "--json").returncode, 2)
        self.entries.pop()
        self.entries[0]["read_only"] = "false"
        self.save_catalog()
        self.assertEqual(self.cli("list", "--json").returncode, 2)

    def test_batch_restores_parent_state_even_after_exception(self) -> None:
        spec = importlib.util.spec_from_file_location("pytk_fixture_dispatch", DISPATCHER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        argv, path, cwd, env = list(sys.argv), list(sys.path), os.getcwd(), dict(os.environ)
        output = io.StringIO()
        with patch("sys.stdin", io.StringIO("reader --mutate\nreader --crash\nreader\n")):
            with contextlib.redirect_stdout(output):
                code = module.main(["--manifest", str(self.catalog), "batch", "-", "--json"])
        self.assertEqual(code, 1)
        self.assertEqual([r["exit_code"] for r in json.loads(output.getvalue())["results"]], [0, 1, 0])
        self.assertEqual(sys.argv, argv)
        self.assertEqual(sys.path, path)
        self.assertEqual(os.getcwd(), cwd)
        self.assertEqual(dict(os.environ), env)

    def test_bench_routes_to_existing_helper(self) -> None:
        spec = importlib.util.spec_from_file_location("pytk_fixture_bench", DISPATCHER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        completed = subprocess.CompletedProcess([], 0, b'{"import_ms": 1}\n', b'')
        with patch("subprocess.run", return_value=completed) as run:
            with contextlib.redirect_stdout(io.StringIO()):
                code = module.main(["--manifest", str(self.catalog), "bench", "reader", "--json"])
        self.assertEqual(code, 0)
        command = run.call_args.args[0]
        self.assertIn(str(ROOT / "data/pytk/work/pytk_bench.py"), command)
        self.assertIn(str(self.tool), command)
        self.assertIn("--json", command)

    def test_bench_text_displays_measurements(self) -> None:
        spec = importlib.util.spec_from_file_location("pytk_fixture_bench_text", DISPATCHER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        completed = subprocess.CompletedProcess([], 0, b'{"import_ms": 1}\n', b'')
        output = io.StringIO()
        with patch("subprocess.run", return_value=completed):
            with contextlib.redirect_stdout(output):
                code = module.main(["--manifest", str(self.catalog), "bench", "reader"])
        self.assertEqual(code, 0)
        self.assertIn("import_ms", output.getvalue())


class InstalledCatalogTests(unittest.TestCase):
    """Check catalog paths without importing or running any real toolkit."""

    def test_catalog_contract_and_paths(self) -> None:
        rows = json.loads((ROOT / "data/pytk/toolkits.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(rows), 20)
        self.assertLessEqual(len(rows), 27)
        self.assertEqual(len({r["id"] for r in rows}), len(rows))
        for row in rows:
            with self.subTest(tool=row["id"]):
                self.assertTrue((ROOT / row["path"]).is_file())
                self.assertIsInstance(row["read_only"], bool)
                self.assertIn(row["category"], {"verify", "diagram", "hash", "memory_prompt", "context_scan", "ops"})
                self.assertTrue(row["purpose"] and row["example"] and row["owner_lane"])
                self.assertEqual(set(row["measured"]), {"import_ms", "help_ms"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
