"""Isolated contract tests; all generated files stay in this lane."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


SOURCE = Path(__file__).resolve().parents[1] / "select.py"
SPEC = importlib.util.spec_from_file_location("re_got_winners_select", SOURCE)
selector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(selector)

TABLE = "| rank | tool | impl | score | tests | ms | MB | LOC |\n" \
        "|---:|---|---|---:|---:|---:|---:|---:|\n"

FAKE_RUNNER = '''import argparse
import json
from pathlib import Path
import sys
import time

p = argparse.ArgumentParser()
p.add_argument("--case", required=True)
p.add_argument("--fixture", required=True)
p.add_argument("--out", required=True)
p.add_argument("--timeout-ms", type=int, required=True)
a = p.parse_args()
fixture = json.loads(Path(a.fixture).read_text(encoding="utf-8"))
mode = fixture.get("mode", "ok")
out = Path(a.out)
out.mkdir(parents=True, exist_ok=True)
if mode == "timeout":
    time.sleep(5)
if mode == "exit":
    raise SystemExit(7)
if mode == "missing":
    raise SystemExit(0)
result = {"tool": "portscan", "impl": "impl-2", "case": a.case,
          "ok": True, "error_class": "permission" if a.case == "permission" else None,
          "message": "fixture handled", "findings": [], "errors": [],
          "meta": {"timeout_ms": a.timeout_ms, "fixture": str(Path(a.fixture).resolve()),
                   "out": str(out), "cwd": str(Path.cwd())}}
text = "[1]" if mode == "array" else "{" if mode == "malformed" else json.dumps(result)
(out / "result.json").write_text(text, encoding="utf-8")
if mode == "result_and_exit":
    raise SystemExit(8)
print("ignored runner diagnostics")
'''


class WinnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="winner test ", dir=SOURCE.parent / "tests")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.toolkit = self.root / "proc-toolkit"
        self.scores = self.toolkit / "scores"
        self.toolkit.mkdir()
        self.patch = mock.patch.object(selector, "TOOLKIT", self.toolkit)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def markdown(self, text):
        self.scores.mkdir(exist_ok=True)
        (self.scores / "SCOREBOARD.md").write_text(text, encoding="utf-8")

    def report(self, payload, name="scores.json"):
        self.scores.mkdir(exist_ok=True)
        (self.scores / name).write_text(json.dumps(payload), encoding="utf-8")

    def fake_runner(self, mode="ok"):
        self.markdown(TABLE + "| 1 | portscan | impl-2 | 125 | 5/5 | 12 | 1 | 20 |\n")
        runner = self.toolkit / "portscan" / "impl-2" / "run.py"
        runner.parent.mkdir(parents=True)
        runner.write_text(FAKE_RUNNER, encoding="utf-8")
        fixture = self.root / "fixture with spaces.json"
        fixture.write_text(json.dumps({"mode": mode}), encoding="utf-8")
        return fixture, self.root / "output with spaces"

    def cli(self, *args):
        script = self.toolkit / "re-got" / "winners" / "select.py"
        script.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SOURCE, script)
        return subprocess.run(
            [sys.executable, "-B", str(script), *args], cwd=self.root,
            capture_output=True, text=True, timeout=5, check=False,
        )

    def test_absent_scores_cli_empty_json_exit_zero(self):
        completed = self.cli()
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(completed.stdout, "{}\n")
        self.assertEqual(completed.stderr, "")
        self.assertEqual(selector.select_winners(), {})

    def test_empty_scores_directory(self):
        self.scores.mkdir()
        self.assertEqual(selector.select_winners(), {})

    def test_absent_tool_cli_empty_line(self):
        completed = self.cli("--tool", "portscan")
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(completed.stdout, "\n")

    def test_markdown_all_tools_exact_output_keys(self):
        rows = TABLE
        for number, tool in enumerate(selector.TOOLS, 1):
            rows += f"| {number} | {tool} | impl-{number} | {100 + number} | 5/5 | 9 | 1 | 20 |\n"
        self.markdown(rows)
        result = selector.select_winners()
        self.assertEqual(set(result), set(selector.TOOLS))
        for number, tool in enumerate(selector.TOOLS, 1):
            self.assertEqual(result[tool], {
                "impl": f"impl-{number}", "score": 100 + number,
                "run_py": str(self.toolkit / tool / f"impl-{number}" / "run.py"),
            })

    def test_rank_by_score_then_scorer_elapsed_tie_break(self):
        self.markdown(TABLE +
                      "| 1 | portscan | impl-1 | 100 | 5/5 | 50 | 1 | 20 |\n"
                      "| 2 | portscan | impl-2 | 100 | 5/5 | 10 | 1 | 20 |\n"
                      "| 3 | portscan | impl-3 | 99 | 5/5 | 1 | 1 | 20 |\n")
        self.assertEqual(selector.select_winners()["portscan"]["impl"], "impl-2")

    def test_markdown_winner_summary(self):
        self.markdown("## Winners by tool\n- textparse: impl-3 score=123 tests=5/5\n")
        self.assertEqual(selector.select_winners()["textparse"]["score"], 123)

    def test_json_scorer_payload_without_markdown(self):
        self.report({"at": "test", "rows": [
            {"tool": "errnorm", "impl": "impl-1", "score": 98, "elapsed_ms": 10},
            {"tool": "errnorm", "impl": "impl-4", "score": 123, "elapsed_ms": 20},
        ], "winners": {"errnorm": "impl-4 (123)"}})
        self.assertEqual(selector.select_winners()["errnorm"]["impl"], "impl-4")

    def test_json_winner_summaries_without_rows(self):
        self.report({"winners": {"proctree": "impl-2 (121)"}})
        self.assertEqual(selector.select_winners()["proctree"]["score"], 121)

    def test_multiple_json_shapes_and_markdown_supplement(self):
        self.markdown("- portscan: impl-1 score=100 tests=4/5\n")
        self.report([{"tool": "portscan", "impl": "impl-2", "score": 120}], "a.json")
        self.report({"proctree": {"impl": "impl-3", "score": 110}}, "b.json")
        self.report({"impl": "impl-4", "score": 111.5}, "textparse.json")
        result = selector.select_winners(self.scores)
        self.assertEqual(result["portscan"]["impl"], "impl-2")
        self.assertEqual(result["proctree"]["impl"], "impl-3")
        self.assertEqual(result["textparse"]["score"], 111.5)

    def test_invalid_rows_ignored_and_paths_derived(self):
        self.report([
            {"tool": "unknown", "impl": "impl-1", "score": 999},
            {"tool": "portscan", "impl": "../../outside", "score": 999},
            {"tool": "portscan", "impl": "impl-1", "score": True},
            {"tool": "portscan", "impl": "impl-1", "score": "NaN"},
            {"tool": "portscan", "impl": "impl-1", "score": "Infinity"},
            {"tool": [], "impl": "impl-1", "score": 999},
            {"tool": "portscan", "impl": "impl-3", "score": "95.5", "run_py": "outside.py"},
        ])
        result = selector.select_winners()
        self.assertEqual(result["portscan"]["run_py"], str(self.toolkit / "portscan/impl-3/run.py"))
        self.assertEqual(result["portscan"]["score"], 95.5)

    def test_malformed_or_unreadable_sources_soft_miss(self):
        self.scores.mkdir()
        (self.scores / "bad.json").write_text("{", encoding="utf-8")
        (self.scores / "SCOREBOARD.md").write_bytes(b"\xff")
        self.assertEqual(selector.select_winners(), {})

    def test_utf8_bom_scores(self):
        self.scores.mkdir()
        (self.scores / "scores.json").write_text(
            '[{"tool":"errnorm","impl":"impl-1","score":100}]', encoding="utf-8-sig")
        self.assertEqual(selector.select_winners()["errnorm"]["score"], 100)

    def test_cli_json_and_tool_path(self):
        self.markdown("- portscan: impl-2 score=125 tests=5/5\n")
        completed = self.cli()
        self.assertEqual(completed.returncode, 0)
        expected = str(self.toolkit / "portscan/impl-2/run.py")
        self.assertEqual(json.loads(completed.stdout)["portscan"]["run_py"], expected)
        completed = self.cli("--tool", "portscan")
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(completed.stdout.strip(), expected)

    def test_invalid_cli_args_exit_two(self):
        for args in [("--tool", "unknown"), ("--tool",), ("--unexpected",)]:
            with self.subTest(args=args):
                completed = self.cli(*args)
                self.assertEqual(completed.returncode, 2)
                self.assertEqual(completed.stdout, "")

    def test_invoke_runs_real_fake_impl_with_exact_interface(self):
        fixture, out = self.fake_runner()
        result = selector.invoke("portscan", "crash", fixture, out, 2000)
        self.assertIsNotNone(result)
        self.assertTrue(result["ok"])
        self.assertEqual(result["case"], "crash")
        self.assertEqual(result["meta"]["timeout_ms"], 2000)
        self.assertEqual(result["meta"]["fixture"], str(fixture))
        self.assertEqual(result["meta"]["out"], str(out))
        self.assertEqual(result["meta"]["cwd"], str(self.root))
        self.assertTrue((out / "result.json").is_file())

    def test_handled_permission_result_is_not_a_failure(self):
        fixture, out = self.fake_runner()
        result = selector.invoke("portscan", "permission", fixture, out, 2000)
        self.assertEqual(result["error_class"], "permission")
        self.assertTrue(result["ok"])

    def test_invoke_missing_winner_does_not_start_child(self):
        with mock.patch("subprocess.run") as run:
            self.assertIsNone(selector.invoke("portscan", "crash", "missing", self.root, 800))
            run.assert_not_called()

    def test_invoke_pending_runner_soft_miss(self):
        self.markdown("- portscan: impl-2 score=125 tests=5/5\n")
        self.assertIsNone(selector.invoke("portscan", "crash", "missing", self.root, 800))

    def test_invoke_bad_inputs_do_not_start_child(self):
        with mock.patch("subprocess.run") as run:
            for tool, case, timeout in [("unknown", "crash", 800), ("portscan", "other", 800),
                                        ("portscan", "crash", 0), ("portscan", "crash", -1),
                                        ("portscan", "crash", True), ("portscan", "crash", "800")]:
                with self.subTest(tool=tool, case=case, timeout=timeout):
                    self.assertIsNone(selector.invoke(tool, case, "missing", self.root, timeout))
            run.assert_not_called()

    def test_invoke_missing_fixture_soft_miss(self):
        fixture, out = self.fake_runner()
        self.assertIsNone(selector.invoke("portscan", "crash", fixture.with_name("absent.json"), out, 800))
        self.assertFalse(out.exists())

    def test_child_failure_missing_malformed_array_or_nonzero_returns_none(self):
        fixture, out = self.fake_runner()
        for mode in ("exit", "missing", "malformed", "array", "result_and_exit"):
            with self.subTest(mode=mode):
                fixture.write_text(json.dumps({"mode": mode}), encoding="utf-8")
                self.assertIsNone(selector.invoke("portscan", "crash", fixture, out, 2000))

    def test_timeout_is_bounded_and_does_not_retry(self):
        fixture, out = self.fake_runner("timeout")
        with mock.patch("subprocess.run", wraps=subprocess.run) as run:
            self.assertIsNone(selector.invoke("portscan", "timeout", fixture, out, 100))
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.kwargs["timeout"], 0.1)

    def test_stale_result_not_returned(self):
        fixture, out = self.fake_runner("missing")
        out.mkdir()
        (out / "result.json").write_text('{"ok": true, "stale": true}', encoding="utf-8")
        self.assertIsNone(selector.invoke("portscan", "crash", fixture, out, 2000))

    def test_spawn_error_returns_none(self):
        fixture, out = self.fake_runner()
        with mock.patch("subprocess.run", side_effect=OSError("synthetic unavailable executable")):
            self.assertIsNone(selector.invoke("portscan", "crash", fixture, out, 800))

    def test_help_exit_zero(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            with self.assertRaises(SystemExit) as raised:
                selector.main(["--help"])
        self.assertEqual(raised.exception.code, 0)
        self.assertIn("--tool", output.getvalue())


if __name__ == "__main__":
    unittest.main()
