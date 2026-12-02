"""Independent, offline CLI checks against the immutable re-got contract."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


OWNED = Path(__file__).resolve().parents[1]
ROOT = OWNED.parent
RUN_KEYS = {"run_id", "verdict", "exit", "probes", "rag_hits", "breadcrumb", "next_spec"}
PROBES = {"portscan", "deadpid", "restartloop", "reportstate", "logfail", "load"}
PROBE_KEYS = {"probe", "ok", "error_class", "suspects", "evidence", "meta"}
SUSPECT_KEYS = {"pid", "port", "name", "score", "reason"}
VERDICT_KEYS = {"verdict", "score", "reasons", "primary_class", "next"}
RUNNER_KEYS = {"id", "runner", "status", "exit_code", "model", "effort", "cmd",
               "elapsed_ms", "error_class", "last_message_path"}


class ContractCLI(unittest.TestCase):
    def setUp(self):
        # The integration harness redirects this to its guarded scratch root.
        self.temporary = tempfile.TemporaryDirectory(prefix="confirm-test-", dir=OWNED)
        self.addCleanup(self.temporary.cleanup)
        self.work = Path(self.temporary.name)
        self.calls = 0

    def invoke(self, relative, *arguments):
        self.calls += 1
        stem = self.work / f"command-{self.calls}"
        stdout, stderr = stem.with_suffix(".stdout"), stem.with_suffix(".stderr")
        with stdout.open("w", encoding="utf-8") as out, stderr.open("w", encoding="utf-8") as err:
            child = subprocess.Popen([sys.executable, "-B", str(ROOT / relative),
                                      *map(str, arguments)], stdout=out, stderr=err)
            # A deadline is never authority to signal or kill a process.
            code = child.wait(timeout=60)
        output = stdout.read_text(encoding="utf-8") + stderr.read_text(encoding="utf-8")
        self.assertNotIn("Traceback (most recent call last)", output)
        return code

    def read(self, path):
        return json.loads(path.read_text(encoding="utf-8"))

    def check_case(self, case, verdict, exit_code):
        destination = self.work / case
        code = self.invoke("loop/re_got.py", "--case", case, "--run", "confirm-" + case,
                           "--out", destination, "--attempt", 0)
        self.assertEqual(code, exit_code)
        run = self.read(destination / "run.json")
        self.assertEqual(set(run), RUN_KEYS)
        self.assertEqual(run["run_id"], "confirm-" + case)
        self.assertEqual((run["verdict"], run["exit"]), (verdict, exit_code))
        self.assertIs(type(run["exit"]), int)
        self.assertEqual(set(run["probes"]), PROBES)
        self.assertTrue((destination / "report.md").is_file())
        self.assertEqual(run["breadcrumb"]["diagnostics"], [], "all real lane modules must load")
        for name, probe in run["probes"].items():
            with self.subTest(probe=name):
                self.assertEqual(set(probe), PROBE_KEYS)
                self.assertEqual(probe["probe"], name)
                self.assertIs(type(probe["ok"]), bool)
                self.assertIn(probe["error_class"], (None, "crash", "zombie", "timeout", "permission", "schema"))
                self.assertTrue({"elapsed_ms", "source"} <= probe["meta"].keys())
                source = probe["meta"]["source"]
                self.assertTrue(source == "fixture" or source.startswith("winner:"))
                self.assertNotIn("fallback", probe["meta"])
                for suspect in probe["suspects"]:
                    self.assertEqual(set(suspect), SUSPECT_KEYS)
                    self.assertGreaterEqual(suspect["score"], 0)
                    self.assertLessEqual(suspect["score"], 1)
        graph = self.read(destination / "graph.json")
        self.assertEqual(set(graph), {"run_id", "attempt", "nodes", "edges", "classes"})
        self.assertEqual((graph["run_id"], graph["attempt"]), (run["run_id"], 0))
        self.assertEqual(len(graph["classes"]), len(set(graph["classes"])))
        for edge in graph["edges"]:
            self.assertEqual(set(edge), {"from", "to", "rel"})
            self.assertEqual(edge["rel"], "implicates")
        decision = self.read(destination / "verdict.json")
        self.assertEqual(set(decision), VERDICT_KEYS)
        self.assertEqual(decision["verdict"], verdict)
        self.assertEqual(set(decision["next"]), {"executor", "why"})
        self.assertGreaterEqual(decision["score"], 0)
        self.assertLessEqual(decision["score"], 1)
        rag = self.read(destination / "rag.json")
        self.assertEqual(set(rag), {"query", "hits"})
        self.assertEqual(run["rag_hits"], len(rag["hits"]))
        for hit in rag["hits"]:
            self.assertEqual(set(hit), {"path", "line", "snippet", "score"})
        if verdict == "PROMOTE":
            result = self.read(destination / "codex/result.json")
            self.assertEqual(set(result), RUNNER_KEYS)
            self.assertEqual((result["status"], result["exit_code"]), ("dry_run", 0))
            self.assertEqual((result["model"], result["effort"]), ("gpt-6.2-sol", "ultra"))
            self.assertTrue(run["next_spec"]["dry_run"])
        elif verdict == "ABANDON":
            self.assertEqual(decision["next"]["executor"], "human")
            self.assertTrue(run["next_spec"]["dry_run"])
            self.assertFalse((destination / "fallback/queue.md").exists())
        else:
            self.assertIsNone(run["next_spec"])

    def test_crash_promotes_with_exit_3(self):
        self.check_case("crash", "PROMOTE", 3)

    def test_zombie_promotes_with_exit_3(self):
        self.check_case("zombie", "PROMOTE", 3)

    def test_timeout_retries_with_exit_2(self):
        self.check_case("timeout", "RETRY", 2)

    def test_permission_abandons_with_exit_4(self):
        self.check_case("permission", "ABANDON", 4)

    def test_schema_retries_with_exit_2(self):
        self.check_case("schema", "RETRY", 2)

    def test_every_probe_handles_malformed_json_without_traceback(self):
        fixture = self.work / "malformed.json"
        fixture.write_text("{", encoding="utf-8")
        for name in sorted(PROBES):
            with self.subTest(probe=name):
                destination = self.work / name
                self.assertEqual(self.invoke(f"probes/{name}/probe.py", "--fixture", fixture,
                                             "--out", destination, "--timeout-ms", 800), 0)
                probe = self.read(destination / "probe.json")
                self.assertEqual(set(probe), PROBE_KEYS)
                self.assertEqual(probe["error_class"], "schema")

    def test_retry_exhaustion_priority_and_healthy_exit(self):
        cases = [([], 0, "PASS", 0, "none", 1.0),
                 (["schema"], 1, "ABANDON", 4, "human", .3),
                 (["timeout"], 1, "PROMOTE", 3, "codex-sol61", .5),
                 (["schema", "timeout", "zombie", "crash", "permission"], 0,
                  "ABANDON", 4, "human", .7)]
        for index, (classes, attempt, expected, exit_code, executor, score) in enumerate(cases):
            with self.subTest(classes=classes):
                graph = self.work / f"graph-{index}.json"
                graph.write_text(json.dumps({"run_id": "confirm-policy", "attempt": attempt,
                                              "nodes": [{"id": "suspect:1", "kind": "suspect", "score": 1.0}],
                                              "edges": [], "classes": classes}), encoding="utf-8")
                output = self.work / f"verdict-{index}.json"
                self.assertEqual(self.invoke("got/breakgate/judge.py", "--graph", graph,
                                             "--out", output, "--max-retry", 1), exit_code)
                decision = self.read(output)
                self.assertEqual(set(decision), VERDICT_KEYS)
                self.assertEqual(decision["verdict"], expected)
                self.assertEqual(decision["next"]["executor"], executor)
                self.assertAlmostEqual(decision["score"], score)

    def test_loop_rejects_invalid_argument_combinations(self):
        variants = [[], ["--case", "crash", "--live"],
                    ["--case", "crash", "--attempt", "-1"],
                    ["--case", "crash", "--overlay", self.work / "overlay.json"]]
        for arguments in variants:
            with self.subTest(arguments=arguments):
                self.assertEqual(self.invoke("loop/re_got.py", *arguments, "--run", "confirm-invalid",
                                             "--out", self.work / "invalid"), 2)
        self.assertFalse((self.work / "invalid").exists())


if __name__ == "__main__":
    unittest.main()
