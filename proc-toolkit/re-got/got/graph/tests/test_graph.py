"""Synthetic graph contract checks; all temporary files stay in this lane."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


OWNED = Path(__file__).resolve().parents[1]
SCRIPT = OWNED / "graph.py"
SPEC = importlib.util.spec_from_file_location("re_got_graph", SCRIPT)
graph = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(graph)
CLASSES = ("crash", "zombie", "timeout", "permission", "schema")


def suspect(pid=41, port=18180, score=0.5):
    return {"pid": pid, "port": port, "name": "synthetic", "score": score,
            "reason": "synthetic evidence"}


def probe(name, error_class=None, suspects=None):
    return {"probe": name, "ok": True, "error_class": error_class,
            "suspects": [] if suspects is None else suspects,
            "evidence": ["synthetic"],
            "meta": {"elapsed_ms": 0, "source": "fixture"}}


class GraphTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="graph-test-", dir=OWNED)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.probes = self.root / "synthetic-run"
        self.probes.mkdir()
        self.output = self.root / "output" / "graph.json"

    def put(self, name, doc):
        folder = self.probes / name
        folder.mkdir(exist_ok=True)
        (folder / "probe.json").write_text(json.dumps(doc), encoding="utf-8")
        return folder

    def cli(self, *args):
        return subprocess.run([sys.executable, "-B", str(SCRIPT), *map(str, args)],
                              capture_output=True, text=True, timeout=10)

    def test_all_five_classes_and_exact_json_shapes(self):
        for index, klass in enumerate(CLASSES):
            self.put(klass, probe(klass, klass, [suspect(pid=100 + index)]))
        doc = graph.build_graph(self.probes)
        self.assertEqual(set(doc), {"run_id", "attempt", "nodes", "edges", "classes"})
        self.assertEqual(doc["run_id"], "synthetic-run")
        self.assertEqual(doc["attempt"], 0)
        self.assertEqual(set(doc["classes"]), set(CLASSES))
        self.assertEqual(len(doc["classes"]), 5)
        self.assertEqual(len(doc["nodes"]), 10)
        self.assertEqual(len(doc["edges"]), 5)
        for node in doc["nodes"]:
            if node["kind"] == "probe":
                self.assertEqual(set(node), {"id", "kind", "error_class", "suspects"})
            else:
                self.assertEqual(set(node), {"id", "kind", "score"})
                self.assertIsInstance(node["score"], float)
        for edge in doc["edges"]:
            self.assertEqual(set(edge), {"from", "to", "rel"})
            self.assertEqual(edge["rel"], "implicates")

    def test_missing_malformed_and_invalid_utf8_do_not_lose_valid_probes(self):
        self.put("healthy", probe("healthy", "crash", [suspect()]))
        (self.probes / "missing").mkdir()
        broken = self.probes / "broken"
        broken.mkdir()
        (broken / "probe.json").write_text("{bad json", encoding="utf-8")
        invalid = self.probes / "encoding"
        invalid.mkdir()
        (invalid / "probe.json").write_bytes(b"\xff\xfe\x00")
        self.put("nonobject", [])
        doc = graph.build_graph(self.probes)
        nodes = {n["id"]: n for n in doc["nodes"] if n["kind"] == "probe"}
        for name in ("missing", "broken", "encoding", "nonobject"):
            self.assertEqual(nodes["probe:" + name]["error_class"], "schema")
            self.assertEqual(nodes["probe:" + name]["suspects"], [])
        self.assertEqual(nodes["probe:healthy"]["error_class"], "crash")
        self.assertEqual(set(doc["classes"]), {"crash", "schema"})

    def test_pid_precedes_port_and_max_score_is_retained(self):
        self.put("a", probe("a", "zombie", [suspect(7, 80, 0.2),
                 suspect(7, 81, 0.8), suspect(None, 443, 0.3)]))
        self.put("b", probe("b", "zombie", [suspect(7, 82, 0.5),
                 suspect(8, 80, 0.4), suspect(None, 443, 0.9)]))
        doc = graph.build_graph(self.probes)
        scores = {n["id"]: n["score"] for n in doc["nodes"] if n["kind"] == "suspect"}
        self.assertEqual(scores, {"suspect:7": 0.8, "suspect:8": 0.4,
                                  "suspect:443": 0.9})
        self.assertEqual(len(doc["edges"]), 5)
        self.assertEqual(len({(e["from"], e["to"]) for e in doc["edges"]}), 5)
        self.assertEqual(doc["classes"], ["zombie"])

    def test_zero_identity_and_score_are_not_treated_as_missing(self):
        self.put("zero", probe("zero", suspects=[suspect(0, 80, 0)]))
        doc = graph.build_graph(self.probes)
        self.assertIn({"id": "suspect:0", "kind": "suspect", "score": 0.0}, doc["nodes"])
        self.assertEqual(doc["edges"][0]["to"], "suspect:0")

    def test_unidentified_suspect_stays_in_probe_without_fabricated_node(self):
        record = suspect(None, None, 0.5)
        self.put("unknown", probe("unknown", "crash", [record]))
        doc = graph.build_graph(self.probes)
        self.assertEqual(doc["nodes"][0]["suspects"], [record])
        self.assertEqual(len(doc["nodes"]), 1)
        self.assertEqual(doc["edges"], [])

    def test_bad_probe_shapes_become_schema(self):
        invalid = [{}, [], None, "invalid"]
        for field, value in (("probe", []), ("ok", "yes"), ("error_class", []),
                             ("error_class", "other"), ("suspects", {}),
                             ("evidence", [1]), ("meta", []),
                             ("meta", {"elapsed_ms": True, "source": "fixture"})):
            doc = probe("bad")
            doc[field] = value
            invalid.append(doc)
        for value in invalid:
            with self.subTest(value=value):
                self.put("bad", value)
                doc = graph.build_graph(self.probes)
                self.assertEqual(doc["classes"], ["schema"])
                self.assertEqual(doc["nodes"][0]["error_class"], "schema")

    def test_bad_suspects_are_schema_and_valid_records_survive(self):
        invalid = [None, [], "bad"]
        for field, value in (("pid", True), ("port", "80"), ("score", True),
                             ("score", -0.1), ("score", 1.1), ("score", float("nan")),
                             ("score", float("inf")), ("name", []), ("reason", {})):
            record = suspect()
            record[field] = value
            invalid.append(record)
        for value in invalid:
            with self.subTest(value=value):
                self.put("bad", probe("bad", suspects=[value, suspect(pid=99)]))
                doc = graph.build_graph(self.probes)
                self.assertEqual(doc["classes"], ["schema"])
                self.assertEqual(doc["nodes"][0]["suspects"], [suspect(pid=99)])
                self.assertEqual(doc["edges"][0]["to"], "suspect:99")

    def test_empty_input_ignores_non_directories(self):
        (self.probes / "notes.txt").write_text("not a probe", encoding="utf-8")
        doc = graph.build_graph(self.probes)
        self.assertEqual(doc, {"run_id": "synthetic-run", "attempt": 0,
                               "nodes": [], "edges": [], "classes": []})

    def test_utf8_bom_and_unicode_names(self):
        folder = self.put("한글", probe("한글", "timeout"))
        (folder / "probe.json").write_text(json.dumps(probe("한글", "timeout")),
                                          encoding="utf-8-sig")
        doc = graph.build_graph(self.probes)
        self.assertEqual(doc["nodes"][0]["id"], "probe:한글")
        self.assertEqual(doc["classes"], ["timeout"])

    def test_graph_is_deterministic(self):
        self.put("z", probe("z", "timeout", [suspect(2), suspect(1)]))
        self.put("a", probe("a", "crash", [suspect(1)]))
        self.assertEqual(graph.build_graph(self.probes), graph.build_graph(self.probes))

    def test_cli_contract_and_run_id_override(self):
        for klass in CLASSES:
            self.put(klass, probe(klass, klass))
        self.put("malformed", None)
        result = self.cli("--probes", self.probes, "--out", self.output,
                          "--attempt", 3, "--run-id", "explicit-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "")
        doc = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(doc["run_id"], "explicit-run")
        self.assertEqual(doc["attempt"], 3)
        self.assertEqual(set(doc["classes"]), set(CLASSES))

    def test_cli_defaults(self):
        result = self.cli("--probes", self.probes, "--out", self.output)
        self.assertEqual(result.returncode, 0, result.stderr)
        doc = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(doc["run_id"], self.probes.name)
        self.assertEqual(doc["attempt"], 0)

    def test_cli_usage_errors(self):
        for extra in ([], ["--probes", self.probes],
                      ["--probes", self.probes, "--out", self.output, "--attempt", "bad"]):
            with self.subTest(args=extra):
                result = self.cli(*extra)
                self.assertEqual(result.returncode, 2)
                self.assertNotIn("Traceback", result.stderr)

    def test_cli_input_and_output_failures(self):
        for source, output in ((self.root / "absent", self.output),
                               (self.probes, self.probes)):
            with self.subTest(source=source, output=output):
                result = self.cli("--probes", source, "--out", output)
                self.assertEqual(result.returncode, 1)
                self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
