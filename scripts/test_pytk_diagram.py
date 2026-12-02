"""Exercise diagram CLIs with synthetic source; never import fixture code."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).with_name("pytk_diagram.py")


class DiagramTests(unittest.TestCase):
    """Check graph meaning, safe output, and optional rendering boundaries."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, name, text):
        """Write a fixture under this test's temporary root."""
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def cli(self, *args, expected=0):
        """Run the real CLI and require the documented exit status."""
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), *map(str, args)],
                                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
        return result

    def test_help(self):
        self.assertIn("json2mermaid", self.cli("--help").stdout)

    def test_imports_package_relative_and_external_without_execution(self):
        package = self.root / "pkg"
        self.write("pkg/__init__.py", "from . import a\n")
        self.write("pkg/a.py", "from . import b\nimport os.path\nraise RuntimeError('do not execute')\n")
        self.write("pkg/b.py", "from .a import value\n")
        graph = json.loads(self.cli("imports", package, "--json").stdout)
        edges = {(e["source"], e["target"]) for e in graph["edges"]}
        self.assertTrue({("pkg", "pkg.a"), ("pkg.a", "pkg.b"),
                         ("pkg.b", "pkg.a"), ("pkg.a", "os.path")} <= edges)
        self.assertIn("schemaVersion", graph)

    def test_multiple_files_are_deterministic(self):
        a = self.write("a.py", "import b\nimport b\n")
        b = self.write("b.py", "import a\n")
        first = self.cli("--json", "imports", a, b).stdout
        self.assertEqual(first, self.cli("imports", b, a, "--json").stdout)
        self.assertEqual(len(json.loads(first)["edges"]), 2)

    def test_calls_nested_async_and_method_scope(self):
        source = self.write("calls.py", """def leaf(): pass
def outer():
    def inner(): leaf()
    inner()
class Box:
    def one(self): self.two()
    async def two(self): leaf()
outer()
""")
        graph = json.loads(self.cli("calls", source, "--json").stdout)
        edges = {(e["source"], e["target"]) for e in graph["edges"]}
        self.assertTrue({("outer.inner", "leaf"), ("outer", "outer.inner"),
                         ("Box.one", "Box.two"), ("Box.two", "leaf"),
                         ("<module>", "outer")} <= edges)
        self.assertNotIn(("outer", "leaf"), edges)

    def test_json_mermaid_escapes_labels_and_ids(self):
        source = self.write("graph.json", json.dumps({
            "nodes": [{"id": 'a-->evil', "label": 'x\"\n] --> bad[<&'}, "b"],
            "edges": [{"source": "a-->evil", "target": "b"}]}))
        output = self.root / "out.mmd"
        result = self.cli("json2mermaid", source, "-o", output)
        self.assertEqual(result.stdout, "")
        mermaid = output.read_text(encoding="utf-8")
        self.assertTrue(mermaid.startswith("flowchart TD\n"))
        self.assertIn("n0 --> n1", mermaid)
        self.assertNotIn('a-->evil[', mermaid)
        self.assertNotIn('] --> bad[', mermaid)

    def test_json_roundtrip(self):
        source = self.write("graph.json", '{"nodes":["a","b"],"edges":[["a","b"]]}')
        graph = json.loads(self.cli("json2mermaid", source, "--json").stdout)
        self.assertEqual(graph["edges"], [{"source": "a", "target": "b"}])

    def test_invalid_inputs_fail_as_json(self):
        for text in ('{}', '{"nodes":["a","a"],"edges":[]}',
                     '{"nodes":["a"],"edges":[["a","missing"]]}', '[]', '{'):
            source = self.write("bad.json", text)
            result = self.cli("json2mermaid", source, "--json", expected=2)
            self.assertFalse(json.loads(result.stdout)["ok"])

    def test_missing_and_syntax_error(self):
        self.cli("imports", self.root / "missing", expected=2)
        source = self.write("broken.py", "def broken(\n")
        self.cli("calls", source, expected=2)

    def test_method_does_not_capture_class_namespace(self):
        source = self.write("scope.py", "class Box:\n    def two(self): pass\n    def one(self): two()\n")
        graph = json.loads(self.cli("calls", source, "--json").stdout)
        self.assertIn({"source": "Box.one", "target": "two"}, graph["edges"])
        self.assertNotIn({"source": "Box.one", "target": "Box.two"}, graph["edges"])

    def test_output_cannot_overwrite_input(self):
        source = self.write("source.py", "import os\n")
        self.cli("imports", self.root, "-o", source, expected=2)
        self.assertEqual(source.read_text(encoding="utf-8"), "import os\n")
        graph = self.write("input.mmd", '{"nodes":[],"edges":[]}')
        self.cli("json2mermaid", graph, "-o", graph, expected=2)
        self.cli("imports", source, "--render", self.root / "bad.py", expected=2)

    def test_render_missing_mmdc_skips(self):
        import pytk_diagram

        with patch("shutil.which", return_value=None):
            self.assertEqual(pytk_diagram._render(self.root / "a.mmd", self.root / "a.svg"),
                             "SKIP: mmdc not found")

    def test_render_runs_without_shell(self):
        import pytk_diagram

        with patch("shutil.which", return_value="mmdc.exe"), \
                patch("subprocess.run") as run:
            self.assertEqual(pytk_diagram._render(self.root / "a.mmd", self.root / "a.svg"), "PASS")
            self.assertFalse(run.call_args.kwargs.get("shell", False))
            self.assertTrue(run.call_args.kwargs["check"])


if __name__ == "__main__":
    unittest.main()
