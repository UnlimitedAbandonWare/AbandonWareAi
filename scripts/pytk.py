"""Dispatch local Python toolkits without importing them during discovery.

Usage: python -B scripts/pytk.py list --json
Batch lines use Windows-friendly quoting (backslashes stay literal). Only
cataloged read-only scripts share this interpreter; this is not a sandbox.
JSON output has schemaVersion, elapsed_ms, tools/results and exit_code.
Child exit codes pass through; usage/input failures return 2.
"""


def _load_catalog(manifest):
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    source = Path(manifest) if manifest else root / "data/pytk/toolkits.json"
    rows = json.loads(source.read_text(encoding="utf-8-sig"))
    if not isinstance(rows, list):
        raise ValueError("catalog must be a JSON array")
    seen = set()
    categories = {"verify", "diagram", "hash", "memory_prompt", "context_scan", "ops"}
    required = {"id", "path", "category", "purpose", "example", "read_only", "measured", "owner_lane"}
    for row in rows:
        if not isinstance(row, dict) or not required <= row.keys():
            raise ValueError("catalog entry is missing required fields")
        if any(not isinstance(row[key], str) or not row[key] for key in
               ("id", "path", "category", "purpose", "example", "owner_lane")):
            raise ValueError("catalog text fields must be nonempty strings")
        if row["id"] in seen or row["category"] not in categories:
            raise ValueError("duplicate id or unknown category")
        if type(row["read_only"]) is not bool:
            raise ValueError("read_only must be a boolean")
        measured = row["measured"]
        if not isinstance(measured, dict) or set(measured) != {"import_ms", "help_ms"}:
            raise ValueError("measured must contain import_ms and help_ms")
        for value in measured.values():
            if value is not None and (type(value) not in (int, float) or value < 0):
                raise ValueError("measurement must be nonnegative or null")
        if not (root / row["path"]).is_file():
            raise ValueError("catalog script path does not exist")
        seen.add(row["id"])
    return root, rows


def _parser():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", help="alternate catalog, primarily for offline fixtures")
    parser.add_argument("--json", action="store_true", help="emit one JSON document")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("list", "which", "run", "batch", "bench"):
        command = commands.add_parser(name)
        command.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
        command.add_argument("--manifest", default=argparse.SUPPRESS)
        if name == "list":
            command.add_argument("--category", choices=("verify", "diagram", "hash", "memory_prompt", "context_scan", "ops"))
        elif name == "which":
            command.add_argument("words", nargs="+")
        elif name == "batch":
            command.add_argument("file", help="UTF-8 batch file or - for stdin")
        else:
            command.add_argument("id")
    return parser


def _recommend(rows, words):
    import re

    aliases = {
        "검증": "verify", "테스트": "verify", "diagram": "diagram", "다이어그램": "diagram",
        "해시": "hash", "checksum": "hash", "memory": "memory_prompt", "메모리": "memory_prompt",
        "prompt": "memory_prompt", "context": "context_scan", "문맥": "context_scan",
        "lease": "ops", "운영": "ops", "channel": "ops", "추천": "context_scan",
    }
    tokens = re.findall(r"[\w]+", " ".join(words).lower())
    ranked = []
    for index, row in enumerate(rows):
        text = " ".join(str(row[k]) for k in ("id", "category", "purpose")).lower()
        score = sum(3 * (aliases.get(token, token) == row["category"]) + (token in text)
                    for token in tokens)
        if score:
            ranked.append((-score, index, row))
    return [item[2] for item in sorted(ranked)[:3]]


def _exit_code(value):
    if value is None:
        return 0
    return value if isinstance(value, int) else 1


def _inprocess(path, arguments):
    import contextlib
    import io
    import os
    import runpy
    import sys
    import warnings

    # Retain imported dependencies for speed; restore mutable execution context.
    argv, search_path = sys.argv, sys.path[:]
    cwd, environment = os.getcwd(), dict(os.environ)
    filters, streams = warnings.filters[:], (sys.stdin, sys.stdout, sys.stderr)
    stdout = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", write_through=True)
    stderr = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", write_through=True)
    code = 0
    try:
        sys.argv = [str(path), *arguments]
        sys.path.insert(0, str(path.parent))
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                runpy.run_path(str(path), run_name="__main__")
            except SystemExit as exc:
                code = _exit_code(exc.code)
                if exc.code is not None and not isinstance(exc.code, int):
                    print(str(exc.code), file=stderr)
            except Exception as exc:
                # A failed trusted tool must not discard later batch receipts.
                code = 1
                print(f"tool raised {type(exc).__name__}", file=stderr)
    finally:
        sys.argv, sys.path[:] = argv, search_path
        os.chdir(cwd)
        os.environ.clear()
        os.environ.update(environment)
        warnings.filters[:] = filters
        sys.stdin, sys.stdout, sys.stderr = streams
    return code, stdout.buffer.getvalue().decode("utf-8", errors="replace"), stderr.buffer.getvalue().decode("utf-8", errors="replace")


def _subprocess(command, capture):
    import os
    import subprocess

    kwargs = {"env": dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")}
    if capture:
        kwargs["capture_output"] = True
    result = subprocess.run(command, **kwargs)
    stdout = (result.stdout or b"").decode("utf-8", errors="replace") if capture else ""
    stderr = (result.stderr or b"").decode("utf-8", errors="replace") if capture else ""
    return result.returncode, stdout, stderr


def _execute(root, row, arguments, inprocess=False, capture=True):
    import sys
    import time

    started = time.perf_counter()
    path = (root / row["path"]).resolve()
    if inprocess:
        code, stdout, stderr = _inprocess(path, arguments)
    else:
        code, stdout, stderr = _subprocess([sys.executable, "-B", str(path), *arguments], capture)
    return {"id": row["id"], "mode": "inprocess" if inprocess else "subprocess",
            "exit_code": code, "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
            "stdout": stdout, "stderr": stderr}


def _batch_plan(filename, by_id):
    import shlex
    import sys
    from pathlib import Path

    text = sys.stdin.read() if filename == "-" else Path(filename).read_text(encoding="utf-8-sig")
    plan = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        lexer = shlex.shlex(line, posix=True)
        lexer.whitespace_split, lexer.commenters, lexer.escape = True, "", ""
        tokens = list(lexer)
        if not tokens or tokens[0] not in by_id:
            raise ValueError(f"unknown toolkit on batch line {number}")
        arguments = tokens[1:]
        if arguments[:1] == ["--"]:
            arguments = arguments[1:]
        plan.append((by_id[tokens[0]], arguments))
    return plan


def _emit(payload, as_json):
    import json
    import sys

    if as_json:
        print(json.dumps(payload, ensure_ascii=True))
    elif "error" in payload:
        print(payload["error"], file=sys.stderr)
    elif "tools" in payload:
        for row in payload["tools"]:
            timing = row["measured"]
            print(f'{row["id"]:38} {row["category"]:14} import={timing["import_ms"]} ms help={timing["help_ms"]} ms | {row["purpose"]}')
        print(f'elapsed={payload["elapsed_ms"]} ms')
    elif "benchmark" in payload:
        for key, value in payload["benchmark"].items():
            print(f"{key}: {value}")
    else:
        for row in payload["results"]:
            sys.stdout.write(row["stdout"])
            sys.stderr.write(row["stderr"])
            print(f'{row["id"]}: exit={row["exit_code"]} {row["mode"]} {row["elapsed_ms"]} ms', file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    """Run discovery or execution; JSON wraps child output and timing receipts.

    Put dispatcher options before ``--``; all arguments after it belong to
    the selected tool. Batch returns the first nonzero exit after all rows run.
    """
    import json
    import sys
    import time

    started = time.perf_counter()
    raw = list(sys.argv[1:] if argv is None else argv)
    split = raw.index("--") if "--" in raw else len(raw)
    prefix, forwarded = raw[:split], raw[split + 1:]
    as_json = "--json" in prefix
    payload = {"schemaVersion": 1}
    try:
        parser = _parser()
        args, unknown = parser.parse_known_args(prefix)
        if unknown and args.command != "run":
            raise ValueError("unexpected dispatcher arguments")
        if split < len(raw) and args.command != "run":
            raise ValueError("-- forwarding is only supported by run")
        as_json = args.json
        root, rows = _load_catalog(args.manifest)
        by_id = {row["id"]: row for row in rows}
        code = 0
        if args.command == "list":
            payload["tools"] = [row for row in rows if not args.category or row["category"] == args.category]
        elif args.command == "which":
            payload["tools"] = _recommend(rows, args.words)
        elif args.command == "batch":
            plan = _batch_plan(args.file, by_id)
            payload["results"] = [_execute(root, row, arguments, inprocess=row["read_only"])
                                  for row, arguments in plan]
            code = next((row["exit_code"] for row in payload["results"] if row["exit_code"]), 0)
        else:
            if args.id not in by_id:
                raise ValueError("unknown toolkit id")
            if args.command == "run":
                row = _execute(root, by_id[args.id], unknown + forwarded, capture=as_json)
                payload["results"], code = [row], row["exit_code"]
            else:
                command = [sys.executable, "-B", str(root / "data/pytk/work/pytk_bench.py"),
                           str(root / by_id[args.id]["path"]), "--json"]
                code, stdout, stderr = _subprocess(command, True)
                payload.update(benchmark=json.loads(stdout) if code == 0 else None)
                if code:
                    payload["error"] = "benchmark helper failed"
                    payload["stderr"] = stderr
    except SystemExit as exc:
        # argparse still owns text help, but JSON usage failures stay parseable.
        code = _exit_code(exc.code)
        if not code or not as_json:
            return code
        payload["error"] = "invalid dispatcher arguments"
    except (OSError, ValueError, TypeError, KeyError) as exc:
        code = 2
        payload["error"] = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
    payload.update(exit_code=code, elapsed_ms=round((time.perf_counter() - started) * 1000, 3))
    _emit(payload, as_json)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
