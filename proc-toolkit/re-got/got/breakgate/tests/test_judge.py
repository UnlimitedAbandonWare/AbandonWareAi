"""Contract tests; all temporary files stay inside the breakgate lane."""

import ast
import copy
import importlib.util
import itertools
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


LANE = Path(__file__).resolve().parents[1]
JUDGE_PATH = LANE / "judge.py"
SPEC = importlib.util.spec_from_file_location("breakgate_judge", JUDGE_PATH)
judge = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(judge)


def graph_for(classes=(), attempt=0, score=0.8):
    return {
        "run_id": "synthetic-breakgate",
        "attempt": attempt,
        "nodes": [{
            "id": "probe:synthetic", "kind": "probe",
            "error_class": classes[0] if classes else None,
            "suspects": [{"pid": 42, "score": score}],
        }],
        "edges": [],
        "classes": list(classes),
    }


class DecisionTests(unittest.TestCase):
    def test_each_class_at_attempt_zero_and_one(self):
        expected = {
            "crash": ("PROMOTE", "PROMOTE", 0.9),
            "zombie": ("PROMOTE", "PROMOTE", 0.8),
            "timeout": ("RETRY", "PROMOTE", 0.5),
            "permission": ("ABANDON", "ABANDON", 0.7),
            "schema": ("RETRY", "ABANDON", 0.3),
        }
        for klass, (first, second, severity) in expected.items():
            for attempt, verdict in enumerate((first, second)):
                with self.subTest(klass=klass, attempt=attempt):
                    result = judge.decide(graph_for([klass], attempt))
                    self.assertEqual(result["verdict"], verdict)
                    self.assertEqual(result["primary_class"], klass)
                    self.assertAlmostEqual(result["score"], 0.8 * severity)
                    self.assertTrue(result["reasons"])
                    if klass == "permission":
                        self.assertEqual(result["next"]["executor"], "human")
                    if verdict == "PROMOTE":
                        self.assertEqual(result["next"]["executor"], "codex-sol61")

    def test_pairwise_priority_in_both_orders_and_attempts(self):
        priority = ("permission", "crash", "zombie", "timeout", "schema")
        for higher, lower in itertools.combinations(priority, 2):
            for classes in ((higher, lower), (lower, higher)):
                for attempt in (0, 1):
                    with self.subTest(classes=classes, attempt=attempt):
                        actual = judge.decide(graph_for(classes, attempt))
                        alone = judge.decide(graph_for([higher], attempt))
                        self.assertEqual(actual["primary_class"], higher)
                        self.assertEqual(actual["verdict"], alone["verdict"])
                        self.assertEqual(actual["score"], alone["score"])

    def test_all_classes_priority_is_order_independent(self):
        for classes in itertools.permutations(
            ("schema", "timeout", "zombie", "crash", "permission")
        ):
            result = judge.decide(graph_for(classes))
            self.assertEqual(result["primary_class"], "permission")
            self.assertEqual(result["verdict"], "ABANDON")
            self.assertEqual(result["next"]["executor"], "human")

    def test_empty_graph_passes_with_full_score(self):
        for graph in ({}, {"classes": [], "nodes": [], "attempt": 1}):
            result = judge.decide(graph)
            self.assertEqual(result["verdict"], "PASS")
            self.assertEqual(result["score"], 1.0)
            self.assertIsNone(result["primary_class"])
            self.assertEqual(result["next"]["executor"], "none")

    def test_max_retry_zero_and_custom_boundary(self):
        for klass, exhausted in (("schema", "ABANDON"), ("timeout", "PROMOTE")):
            for attempt, max_retry, expected in (
                (0, 0, exhausted), (0, 2, "RETRY"), (1, 2, "RETRY"),
                (2, 2, exhausted), (8, 2, exhausted),
            ):
                with self.subTest(klass=klass, attempt=attempt, max_retry=max_retry):
                    self.assertEqual(
                        judge.decide(graph_for([klass], attempt), max_retry)["verdict"],
                        expected,
                    )

    def test_permission_never_retries_even_with_large_budget(self):
        self.assertEqual(
            judge.decide(graph_for(["permission"]), max_retry=999)["verdict"],
            "ABANDON",
        )

    def test_max_score_includes_probe_suspects_and_suspect_nodes(self):
        graph = graph_for(["crash"], score=0.2)
        graph["nodes"][0]["suspects"].append({"score": 0.6})
        graph["nodes"].append({"id": "suspect:99", "kind": "suspect", "score": 0.9})
        self.assertAlmostEqual(judge.decide(graph)["score"], 0.81)

    def test_global_max_uses_primary_class_weight(self):
        graph = graph_for(["permission", "crash"], score=0.2)
        graph["nodes"].append({
            "kind": "probe", "error_class": "crash", "suspects": [{"score": 0.9}],
        })
        self.assertAlmostEqual(judge.decide(graph)["score"], 0.63)

    def test_no_suspects_means_zero_non_pass_score(self):
        result = judge.decide({"classes": ["crash"], "nodes": []})
        self.assertEqual(result["verdict"], "PROMOTE")
        self.assertEqual(result["score"], 0.0)

    def test_score_endpoints(self):
        for score, expected in ((0, 0.0), (1, 0.9)):
            self.assertEqual(judge.decide(graph_for(["crash"], score=score))["score"], expected)

    def test_decide_does_not_modify_graph_and_is_deterministic(self):
        graph = graph_for(["timeout", "schema"])
        before = copy.deepcopy(graph)
        self.assertEqual(judge.decide(graph), judge.decide(graph))
        self.assertEqual(graph, before)

    def test_exact_output_shape(self):
        for graph in ({}, graph_for(["schema"])):
            result = judge.decide(graph)
            self.assertEqual(set(result), {"verdict", "score", "reasons", "primary_class", "next"})
            self.assertEqual(set(result["next"]), {"executor", "why"})
            self.assertTrue(all(isinstance(reason, str) for reason in result["reasons"]))
            self.assertIsInstance(result["next"]["why"], str)
            json.dumps(result, allow_nan=False)

    def test_invalid_graphs_and_retry_limits_raise_value_error(self):
        malformed = [
            None, [], {"classes": "crash"}, {"classes": ["unknown"]},
            {"classes": [None]}, {"attempt": -1}, {"attempt": True},
            {"attempt": "1"}, {"nodes": {}}, {"nodes": [None]},
            {"nodes": [{"suspects": {}}]}, {"nodes": [{"suspects": [None]}]},
        ]
        for graph in malformed:
            with self.subTest(graph=graph), self.assertRaises(ValueError):
                judge.decide(graph)
        for max_retry in (-1, True, "1", 1.5):
            with self.subTest(max_retry=max_retry), self.assertRaises(ValueError):
                judge.decide({}, max_retry=max_retry)

    def test_invalid_suspect_scores_raise_value_error(self):
        for score in (-0.1, 1.1, "0.8", True, None, float("nan"), float("inf")):
            with self.subTest(score=score), self.assertRaises(ValueError):
                judge.decide(graph_for(["crash"], score=score))

    def test_judge_imports_only_stdlib_and_has_no_process_calls(self):
        tree = ast.parse(JUDGE_PATH.read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0)
                imported.add(node.module.split(".")[0])
            elif isinstance(node, ast.Call):
                name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                self.assertNotIn(name, {"Popen", "system", "popen", "spawn", "exec", "eval", "__import__"})
        self.assertTrue(imported <= sys.stdlib_module_names)
        self.assertTrue(imported.isdisjoint({"subprocess", "multiprocessing", "os", "socket", "urllib"}))


class CliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="judge-case-", dir=LANE / "tests")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.graph_path = self.root / "graph.json"
        self.output = self.root / "nested" / "verdict.json"

    def run_cli(self, graph=None, raw=None, extra=()):
        if raw is not None:
            self.graph_path.write_bytes(raw)
        elif graph is not None:
            self.graph_path.write_text(json.dumps(graph), encoding="utf-8")
        child = subprocess.run(
            [sys.executable, "-B", str(JUDGE_PATH), "--graph", str(self.graph_path),
             "--out", str(self.output), *extra],
            capture_output=True, text=True, timeout=10, check=False,
        )
        result = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertNotIn("Traceback", child.stderr)
        return child, result

    def test_each_class_and_attempt_cli_exit_codes(self):
        for klass, expected in {
            "crash": (("PROMOTE", 3), ("PROMOTE", 3)),
            "zombie": (("PROMOTE", 3), ("PROMOTE", 3)),
            "timeout": (("RETRY", 2), ("PROMOTE", 3)),
            "permission": (("ABANDON", 4), ("ABANDON", 4)),
            "schema": (("RETRY", 2), ("ABANDON", 4)),
        }.items():
            for attempt, (verdict, code) in enumerate(expected):
                with self.subTest(klass=klass, attempt=attempt):
                    child, result = self.run_cli(graph_for([klass], attempt))
                    self.assertEqual(child.returncode, code, child.stderr)
                    self.assertEqual(result["verdict"], verdict)
                    self.assertEqual(result, judge.decide(graph_for([klass], attempt)))

    def test_empty_graph_cli_pass_exit_zero(self):
        child, result = self.run_cli({})
        self.assertEqual(child.returncode, 0)
        self.assertEqual(result["verdict"], "PASS")

    def test_custom_retry_cli_and_unicode_space_paths(self):
        self.graph_path = self.root / "graph 그래프.json"
        self.output = self.root / "out 결과" / "verdict.json"
        child, result = self.run_cli(graph_for(["timeout"], 1), extra=("--max-retry", "2"))
        self.assertEqual(child.returncode, 2)
        self.assertEqual(result["verdict"], "RETRY")

    def test_corrupt_graph_cli_exit_one_and_error_json(self):
        child, result = self.run_cli(raw=b'{"classes": [')
        self.assertEqual(child.returncode, 1)
        self.assertEqual(set(result), {"verdict", "error"})
        self.assertIsNone(result["verdict"])
        self.assertTrue(result["error"])

    def test_unreadable_missing_graph_cli_exit_one(self):
        child, result = self.run_cli()
        self.assertEqual(child.returncode, 1)
        self.assertIsNone(result["verdict"])
        self.assertTrue(result["error"])

    def test_directory_input_cli_exit_one(self):
        self.graph_path.mkdir()
        child, result = self.run_cli()
        self.assertEqual(child.returncode, 1)
        self.assertIsNone(result["verdict"])

    def test_invalid_utf8_cli_exit_one(self):
        child, result = self.run_cli(raw=b"\xff\xfe\x00")
        self.assertEqual(child.returncode, 1)
        self.assertIsNone(result["verdict"])

    def test_invalid_shape_and_budget_cli_exit_one(self):
        for graph, extra in (([], ()), ({"classes": ["other"]}, ()), ({}, ("--max-retry", "-1"))):
            with self.subTest(graph=graph, extra=extra):
                child, result = self.run_cli(graph, extra=extra)
                self.assertEqual(child.returncode, 1)
                self.assertIsNone(result["verdict"])

    def test_utf8_bom_input(self):
        child, result = self.run_cli(raw=b"\xef\xbb\xbf{}")
        self.assertEqual(child.returncode, 0)
        self.assertEqual(result["verdict"], "PASS")

    def test_error_does_not_echo_input_path(self):
        self.graph_path = self.root / "private-input-marker.json"
        child, result = self.run_cli()
        self.assertNotIn("private-input-marker", json.dumps(result) + child.stderr + child.stdout)


if __name__ == "__main__":
    unittest.main()
