"""Build deterministic Mermaid graphs from Python ASTs or node/edge JSON.

Usage: python -B scripts/pytk_diagram.py imports scripts --json
Commands: imports <files|directories...>, calls <file.py>, json2mermaid <file>.
JSON has nodes [{id,label}] and edges [{source,target}], plus schemaVersion.
Default output is Mermaid on stdout; -o writes UTF-8 .mmd. --render out.svg
optionally invokes an installed mmdc; absence reports SKIP. No source executes.
Calls are static lexical references, not runtime dispatch/type inference.
Exit codes: 0 success (including optional render SKIP), 2 input/render error.
"""


SCHEMA = "pytk.diagram.v1"


def _graph(labels, edges):
    return {"schemaVersion": SCHEMA,
            "nodes": [{"id": name, "label": labels[name]} for name in sorted(labels)],
            "edges": [{"source": a, "target": b} for a, b in sorted(set(edges))]}


def _parse(path):
    import ast
    import tokenize

    with tokenize.open(path) as stream:
        return ast.parse(stream.read(), filename=str(path))


def _python_files(paths):
    import os
    from pathlib import Path

    files = set()
    bases = []
    for raw in paths:
        path = Path(raw).resolve()
        if path.is_dir():
            bases.append(path.parent if (path / "__init__.py").is_file() else path)
            for directory, dirs, names in os.walk(path, followlinks=False):
                dirs[:] = sorted(d for d in dirs if d != "__pycache__" and not (Path(directory) / d).is_symlink())
                files.update(Path(directory) / name for name in names
                             if name.endswith(".py") and not (Path(directory) / name).is_symlink())
        elif path.is_file() and path.suffix == ".py":
            files.add(path)
            base = path.parent
            while (base / "__init__.py").is_file():
                base = base.parent
            bases.append(base)
        else:
            raise ValueError("imports requires Python files or existing directories")
    if not files:
        raise ValueError("no Python files found")
    base = Path(os.path.commonpath(bases))
    return sorted(files), base


def _imports(paths):
    import ast

    files, base = _python_files(paths)
    modules = {}
    for path in files:
        parts = list(path.relative_to(base).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        name = ".".join(parts) or base.name
        if name in modules:
            raise ValueError("ambiguous module name")
        modules[name] = path
    labels = {name: name for name in modules}
    edges = []
    for name, path in modules.items():
        package = name.split(".") if path.name == "__init__.py" else name.split(".")[:-1]
        for node in ast.walk(_parse(path)):
            if isinstance(node, ast.Import):
                targets = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                prefix = package[:len(package) - node.level + 1] if node.level else []
                if node.level > len(package):
                    raise ValueError(f"relative import beyond package: {name}")
                parent = ".".join(prefix + ([node.module] if node.module else []))
                targets = []
                for alias in node.names:
                    candidate = ".".join(filter(None, (parent, alias.name)))
                    targets.append(candidate if candidate in modules else parent or alias.name)
            else:
                continue
            for target in targets:
                labels[target] = target
                edges.append((name, target))
    return _graph(labels, edges)


def _dotted(node):
    import ast

    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _dotted(node.value)
        return parent + "." + node.attr if parent else None
    return None


def _calls(path):
    import ast

    tree = _parse(path)
    definitions = set()
    classes = set()

    def collect(node, prefix=""):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + child.name
                definitions.add(name)
                if isinstance(child, ast.ClassDef):
                    classes.add(name)
                collect(child, name + ".")
            else:
                collect(child, prefix)

    collect(tree)
    labels = {name: name for name in definitions | {"<module>"}}
    edges = []

    class Calls(ast.NodeVisitor):
        def __init__(self):
            self.scope = []
            self.caller = "<module>"
            self.class_scope = None

        def visit_ClassDef(self, node):
            for expr in node.bases + node.decorator_list + [k.value for k in node.keywords]:
                self.visit(expr)
            previous = self.class_scope
            self.scope.append(node.name)
            self.class_scope = ".".join(self.scope)
            for child in node.body:
                self.visit(child)
            self.scope.pop()
            self.class_scope = previous

        def visit_FunctionDef(self, node):
            for expr in node.decorator_list + node.args.defaults + [v for v in node.args.kw_defaults if v]:
                self.visit(expr)
            previous = self.caller
            self.scope.append(node.name)
            self.caller = ".".join(self.scope)
            for child in node.body:
                self.visit(child)
            self.scope.pop()
            self.caller = previous

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_Call(self, node):
            target = _dotted(node.func)
            if target:
                if self.class_scope and target.startswith(("self.", "cls.")):
                    candidate = self.class_scope + "." + target.split(".", 1)[1]
                    target = candidate if candidate in definitions else target
                else:
                    for depth in range(len(self.scope), -1, -1):
                        # A method does not close over its class namespace.
                        if depth < len(self.scope) and ".".join(self.scope[:depth]) in classes:
                            continue
                        candidate = ".".join(self.scope[:depth] + [target])
                        if candidate in definitions:
                            target = candidate
                            break
                labels[target] = target
                edges.append((self.caller, target))
            self.generic_visit(node)

    Calls().visit(tree)
    return _graph(labels, edges)


def _json_graph(path):
    import json
    from pathlib import Path

    obj = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(obj, dict) or not isinstance(obj.get("nodes"), list) or not isinstance(obj.get("edges"), list):
        raise ValueError("graph needs nodes and edges arrays")
    labels = {}
    for node in obj["nodes"]:
        name = node.get("id") if isinstance(node, dict) else node
        label = node.get("label", name) if isinstance(node, dict) else name
        if not isinstance(name, str) or not name or not isinstance(label, str):
            raise ValueError("node id and label must be strings; id must be nonempty")
        if name in labels:
            raise ValueError("duplicate node id")
        labels[name] = label
    edges = []
    for edge in obj["edges"]:
        if isinstance(edge, dict):
            source, target = edge.get("source"), edge.get("target")
        elif isinstance(edge, list) and len(edge) == 2:
            source, target = edge
        else:
            raise ValueError("edge must have source and target")
        if not isinstance(source, str) or not isinstance(target, str) or source not in labels or target not in labels:
            raise ValueError("edge references an unknown node")
        edges.append((source, target))
    return _graph(labels, edges)


def _mermaid(graph):
    names = {node["id"]: f"n{i}" for i, node in enumerate(graph["nodes"])}
    lines = ["flowchart TD"]
    for node in graph["nodes"]:
        # IDs never enter Mermaid syntax; labels encode delimiter/control chars.
        label = "".join(f"#{ord(c)};" if c in '&<>"[]{}|`#\\' or ord(c) < 32 else c
                        for c in node["label"])
        lines.append(f'    {names[node["id"]]}["{label}"]')
    lines.extend(f'    {names[e["source"]]} --> {names[e["target"]]}' for e in graph["edges"])
    return "\n".join(lines) + "\n"


def _render(source, output):
    import shutil
    import subprocess

    executable = shutil.which("mmdc")
    if executable is None:
        return "SKIP: mmdc not found"
    subprocess.run([executable, "-i", str(source), "-o", str(output)],
                   check=True, capture_output=True, timeout=60)
    return "PASS"


def _parser():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("imports", "calls", "json2mermaid"):
        child = commands.add_parser(name)
        child.add_argument("paths", nargs="+" if name == "imports" else 1)
        child.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
        child.add_argument("-o", "--output", help="write Mermaid to this .mmd file")
        child.add_argument("--render", metavar="SVG", help="optional local mmdc output")
    return parser


def _produce(args):
    from pathlib import Path
    import tempfile

    if args.command == "imports":
        graph = _imports(args.paths)
    elif args.command == "calls":
        graph = _calls(args.paths[0])
    else:
        graph = _json_graph(args.paths[0])
    mermaid = _mermaid(graph)
    inputs = {Path(p).resolve() for p in args.paths}
    outputs = [Path(p).resolve() for p in (args.output, args.render) if p]
    if args.output and Path(args.output).suffix.lower() != ".mmd":
        raise ValueError("Mermaid output must have .mmd extension")
    if args.render and Path(args.render).suffix.lower() != ".svg":
        raise ValueError("render output must have .svg extension")
    if len(set(outputs)) != len(outputs) or any(p in inputs for p in outputs):
        raise ValueError("output must differ from input and other outputs")
    if args.output:
        Path(args.output).write_text(mermaid, encoding="utf-8")
    if args.render:
        # Temporary input avoids leaving a file when only SVG output was asked.
        with tempfile.TemporaryDirectory(prefix="pytk-diagram-") as temp:
            source = Path(args.output) if args.output else Path(temp) / "graph.mmd"
            if not args.output:
                source.write_text(mermaid, encoding="utf-8")
            graph["render"] = _render(source, Path(args.render))
    return graph, mermaid


def main(argv=None) -> int:
    """Emit a graph, or a structured error with exit 2, without running source."""
    import json
    import subprocess
    import sys

    args = _parser().parse_args(argv)
    try:
        graph, mermaid = _produce(args)
    except (OSError, ValueError, TypeError, SyntaxError, subprocess.SubprocessError) as exc:
        error = {"schemaVersion": SCHEMA, "ok": False, "error": str(exc)}
        if args.json:
            print(json.dumps(error, ensure_ascii=True))
        else:
            print(error["error"], file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(graph, ensure_ascii=True))
    else:
        if not args.output:
            print(mermaid, end="")
        if "render" in graph:
            print(graph["render"], file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
