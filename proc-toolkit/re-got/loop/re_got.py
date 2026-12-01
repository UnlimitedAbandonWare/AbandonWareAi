"""Contract-driven re-got loop; stdlib only, execution is opt-in."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.util
import inspect
import io
import json
import math
import re
import subprocess
import sys
import time
from pathlib import Path


LOOP_ROOT = Path(__file__).resolve().parent
RE_GOT_ROOT = LOOP_ROOT.parent
PROJECT_ROOT = RE_GOT_ROOT.parent.parent
FIXTURE_ROOT = RE_GOT_ROOT.parent / "_shared" / "fixtures"
PROBES = ("portscan", "deadpid", "restartloop", "reportstate", "logfail", "load")
CLASSES = ("permission", "crash", "zombie", "timeout", "schema")
EXITS = {"PASS": 0, "RETRY": 2, "PROMOTE": 3, "ABANDON": 4}
SEVERITY = {"crash": .9, "zombie": .8, "permission": .7, "timeout": .5, "schema": .3}
BUDGET_CHARS = 60000


def _json_text(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n"


def _write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_json_text(value), encoding="utf-8")


def _read_json(path):
    path = Path(path).resolve()
    for part in path.parts:
        lower = part.lower()
        if lower.startswith(".env") or lower in (".secrets", "auth.json"):
            raise PermissionError("protected_input")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def merge_fixture(base, overlay):
    """Shallow overlay, except expected keys are merged, as CONTRACT specifies."""
    if not isinstance(base, dict) or not isinstance(overlay, dict):
        raise ValueError("fixture_not_object")
    merged = {**base, **overlay}
    if isinstance(base.get("expected"), dict) and isinstance(overlay.get("expected"), dict):
        merged["expected"] = {**base["expected"], **overlay["expected"]}
    return merged


def _score(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return min(1., max(0., value))
    return 0.


def _integer(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _primary(classes):
    return next((item for item in CLASSES if item in classes), None)


class Components:
    """Load a sibling's CLI entry point, or run its Python CLI when necessary.

    Only Python sibling CLIs are launched here. Runner specs always carry the
    caller's explicit dry_run value; fallback destinations are always supplied.
    """

    def __init__(self, root, diagnostics):
        self.root = Path(root)
        self.diagnostics = diagnostics

    def call(self, relative, argv, output=None, timeout=30):
        path = self.root / relative
        if not path.is_file():
            self.diagnostics.append("missing:" + relative)
            return None
        stdout, stderr = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = self._import_cli(path, argv)
                if code is None:
                    child = subprocess.run(
                        [sys.executable, "-B", str(path), *map(str, argv)],
                        capture_output=True, text=True, encoding="utf-8", errors="replace",
                        timeout=timeout, check=False,
                    )
                    code = child.returncode
                    stdout.write(child.stdout)
            payload = _read_json(output) if output is not None else self._stdout_json(stdout.getvalue())
            return payload, code
        except PermissionError:
            self.diagnostics.append("permission:" + relative)
        except subprocess.TimeoutExpired:
            self.diagnostics.append("timeout:" + relative)
        except Exception as exc:
            # Never serialize exception messages: they can contain private input.
            self.diagnostics.append("unavailable:" + relative + ":" + type(exc).__name__)
        return None

    @staticmethod
    def _stdout_json(text):
        for line in reversed(text.splitlines()):
            try:
                value = json.loads(line)
                if isinstance(value, dict):
                    return value
            except ValueError:
                pass
        return {}

    @staticmethod
    def _import_cli(path, argv):
        name = "_re_got_" + hashlib.sha256(str(path.resolve()).encode()).hexdigest()[:16]
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        previous = sys.modules.get(name)
        bytecode = sys.dont_write_bytecode
        sys.modules[name] = module
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(path.parent))
        try:
            try:
                spec.loader.exec_module(module)
            except ImportError:
                # A CLI-only sibling may rely on script-local import semantics.
                # Main has not run: try its documented Python CLI once instead.
                return None
            main = getattr(module, "main", None)
            if not callable(main):
                return None
            try:
                inspect.signature(main).bind(list(argv))
            except TypeError:
                return None
            try:
                code = main(list(map(str, argv)))
            except SystemExit as exc:
                code = exc.code
            return code if isinstance(code, int) else (0 if code is None else 1)
        finally:
            sys.path.remove(str(path.parent))
            sys.dont_write_bytecode = bytecode
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous


def _fixture_observations(data):
    """Conservative fixture-only evidence for a missing probe, never expected labels."""
    classes, suspects = set(), []

    def add(kind, reason, record=None):
        classes.add(kind)
        record = record if isinstance(record, dict) else {}
        suspects.append({"pid": record.get("pid") if _integer(record.get("pid")) else None,
                         "port": record.get("local_port") if _integer(record.get("local_port")) else None,
                         "name": record.get("name") if isinstance(record.get("name"), str) else None,
                         "score": .8, "reason": reason})

    if not isinstance(data, dict) or data.get("_input_error"):
        return "schema", [], ["fixture_unreadable_or_malformed"]
    for key in ("processes", "connections", "orphans", "agent_sessions", "logs", "restarts", "access_denied_pids"):
        if key in data and not isinstance(data[key], list):
            add("schema", "invalid_" + key)
    processes = data.get("processes", [])
    processes = processes if isinstance(processes, list) else []
    live_pids = set()
    for process in processes:
        if not isinstance(process, dict):
            add("schema", "invalid_process")
        elif process.get("pid", "missing") is None:
            add("crash", "null_process_pid")
        elif not _integer(process.get("pid")) or not isinstance(process.get("name"), str):
            add("schema", "invalid_process_fields")
        elif process.get("alive", True):
            live_pids.add(process["pid"])
    for connection in data.get("connections", []) if isinstance(data.get("connections", []), list) else []:
        if not isinstance(connection, dict):
            add("schema", "invalid_connection")
        elif connection.get("pid", "missing") is None:
            add("crash", "null_connection_pid")
        elif not _integer(connection.get("pid")) or not _integer(connection.get("local_port")):
            add("schema", "invalid_connection_fields")
        elif connection["pid"] not in live_pids:
            add("zombie", "port_holder_not_alive", connection)
    if data.get("access_denied_pids"):
        add("permission", "access_denied")
    for session in data.get("agent_sessions", []) if isinstance(data.get("agent_sessions", []), list) else []:
        if not isinstance(session, dict):
            add("schema", "invalid_agent_session")
        elif session.get("exit_code") not in (None, 0):
            add("crash", "agent_exit_failed", session)
        elif session.get("alive") is False and session.get("report") is None:
            add("zombie", "agent_report_absent", session)
    for restart in data.get("restarts", []) if isinstance(data.get("restarts", []), list) else []:
        if not isinstance(restart, dict) or not _integer(restart.get("parent_pid")):
            add("schema", "invalid_restart")
        elif isinstance(restart.get("child_pids"), list) and len(restart["child_pids"]) >= 3:
            add("crash", "repeated_child_restarts")
    logs = data.get("logs", [])
    logs = logs if isinstance(logs, list) else []
    raw = data.get("raw_errors", [])
    if isinstance(raw, list):
        logs = logs + [item.get("text") for item in raw if isinstance(item, dict)]
    for line in logs:
        if not isinstance(line, str):
            add("schema", "invalid_log_record")
        elif re.search(r"\b(?:401|403|429)\b|access.{0,8}denied|forbidden", line, re.I):
            add("permission", "permission_log")
        elif re.search(r"exception|outofmemory|exited with code", line, re.I):
            add("crash", "failure_log")
        elif re.search(r"zombie|orphan", line, re.I):
            add("zombie", "orphan_log")
        elif re.search(r"timed?\s*out|deadline", line, re.I):
            add("timeout", "deadline_log")
    hang = data.get("hang_ms", 0)
    if not _integer(hang):
        add("schema", "invalid_hang_ms")
    elif hang > 800:
        add("timeout", "fixture_deadline_exceeded")
    load = data.get("load", {})
    if not isinstance(load, dict):
        add("schema", "invalid_load")
    elif isinstance(load.get("cpu_pct"), (int, float)) and load["cpu_pct"] >= 90:
        add("timeout", "high_cpu_load")
    primary = _primary(classes)
    return primary, [s for s in suspects if s["reason"]][:20], sorted(classes)


def _fallback_probe(name, data, live):
    kind, suspects, evidence = ("schema", [], ["live_evidence_unavailable"]) if live else _fixture_observations(data)
    return {"probe": name, "ok": True, "error_class": kind, "suspects": suspects,
            "evidence": evidence, "meta": {"elapsed_ms": 0, "source": "live" if live else "fixture",
                                          "fallback": True}}


def _fallback_graph(probes, run_id, attempt):
    nodes, edges, suspects, classes = [], [], {}, set()
    for name, probe in probes.items():
        nodes.append({"id": "probe:" + name, "kind": "probe", "error_class": probe["error_class"],
                      "suspects": probe["suspects"]})
        if probe["error_class"] in CLASSES:
            classes.add(probe["error_class"])
        for suspect in probe["suspects"]:
            identifier = suspect.get("pid") if suspect.get("pid") is not None else suspect.get("port")
            if identifier is None:
                continue
            node_id = "suspect:" + str(identifier)
            suspects[node_id] = max(suspects.get(node_id, 0), _score(suspect.get("score")))
            edges.append({"from": "probe:" + name, "to": node_id, "rel": "implicates"})
    nodes.extend({"id": key, "kind": "suspect", "score": value} for key, value in suspects.items())
    return {"run_id": run_id, "attempt": attempt, "nodes": nodes, "edges": edges,
            "classes": [kind for kind in CLASSES if kind in classes]}


def _fallback_judge(graph):
    primary = _primary(graph["classes"])
    if primary is None:
        verdict, executor = "PASS", "none"
    elif primary == "permission":
        verdict, executor = "ABANDON", "human"
    elif primary in ("crash", "zombie"):
        verdict, executor = "PROMOTE", "codex-sol61"
    elif graph["attempt"] < 1:
        verdict, executor = "RETRY", "none"
    elif primary == "timeout":
        verdict, executor = "PROMOTE", "codex-sol61"
    else:
        verdict, executor = "ABANDON", "human"
    scores = [_score(node.get("score")) for node in graph["nodes"] if isinstance(node, dict)]
    scores += [_score(s.get("score")) for node in graph["nodes"] if isinstance(node, dict)
               for s in node.get("suspects", []) if isinstance(s, dict)]
    score = 1. if primary is None else max(scores, default=0.) * SEVERITY[primary]
    reason = "no_error_classes" if primary is None else "break_gate:" + primary
    return {"verdict": verdict, "score": score, "reasons": [reason], "primary_class": primary,
            "next": {"executor": executor, "why": reason}}


def _fallback_breadcrumb(context, run_id, out):
    usage = len(context) / BUDGET_CHARS
    result = {"compacted": usage >= .8, "usage": usage}
    if result["compacted"]:
        raw_dir = out / "store" / run_id / "raw"
        raw_dir.mkdir(parents=True, exist_ok=True)
        index = 1
        while True:
            raw = raw_dir / f"{index}.txt"
            try:
                with raw.open("x", encoding="utf-8", newline="") as handle:
                    handle.write(context)
                break
            except FileExistsError:
                index += 1
        destination = out / "breadcrumb"
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "breadcrumb.md").write_text(
            f"# re-got {run_id}\nGoal: classify probe evidence.\nDecisions: contract break-gate.\n"
            f"Verdicts: pending judge.\nOpen suspects: see graph.json.\nRaw: {raw}\n", encoding="utf-8")
        result["raw_path"] = str(raw)
    return result


def _runner_spec(run_id, runner, execute, out, primary):
    return {"id": run_id, "runner": runner,
            "brief": f"[ANTI-STOP]\nRead-only re-got analysis: {primary or 'none'}.\n"
                     f"Evidence: {out / 'graph.json'}\nNo process mutation or 401/403/429 retry.\n"
                     "Acceptance: evidence-backed diagnosis; verify: SOL 6.1 CLI.\n",
            "workdir": str(PROJECT_ROOT), "timeout_s": 300, "dry_run": not execute,
            "out_dir": str(out / runner), "cap": 20}


def _fallback_enqueue(spec, out, execute):
    destination = out / "fallback" / "outbox"
    destination.mkdir(parents=True, exist_ok=True)
    date = time.strftime("%Y%m%d")
    stem = f"PASTE_DEVIN_re-got-{spec['id']}-1_{date}"
    number = 1
    while True:
        path = destination / (stem + (f"-{number}" if number > 1 else "") + ".txt")
        try:
            with path.open("x", encoding="utf-8") as handle:
                handle.write("@skill devin-cli-headless-spec\n" + spec["brief"])
            break
        except FileExistsError:
            number += 1
    # A missing enqueue module cannot establish live slot/queue safety.
    return {"status": "blocked" if execute else "dry_run", "queued": False,
            "briefs": [str(path)], "verify": "SOL 6.1 CLI"}


def _probe_valid(payload):
    return (isinstance(payload, dict) and payload.get("error_class") in (None, *CLASSES)
            and isinstance(payload.get("suspects"), list) and isinstance(payload.get("meta"), dict)
            and all(isinstance(suspect, dict) for suspect in payload["suspects"]))


def orchestrate(args, *, module_root=RE_GOT_ROOT, fixture_root=FIXTURE_ROOT, overlay_root=None):
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    diagnostics = []
    components = Components(module_root, diagnostics)
    fixture = {}
    if not args.live:
        try:
            base = Path(fixture_root) / (args.case + ".json") if args.case else Path(args.fixture)
            overlay = (Path(overlay_root or RE_GOT_ROOT / "_contract" / "fixtures") /
                       (args.case + ".overlay.json")) if args.case else args.overlay
            fixture = merge_fixture(_read_json(base), _read_json(overlay) if overlay else {})
        except (OSError, ValueError, UnicodeError):
            diagnostics.append("input:schema")
            fixture = {"_input_error": True}
    attempt = args.attempt if args.attempt is not None else fixture.get("attempt", 0)
    if not _integer(attempt):
        fixture["_input_error"] = True
        diagnostics.append("input:invalid_attempt")
        attempt = 0
    input_path = out / "input" / "fixture.json"
    if not args.live:
        _write_json(input_path, fixture)
    probes = {}
    context_paths = []
    for name in PROBES:
        directory = out / "probes" / name
        path = directory / "probe.json"
        argv = ["--live"] if args.live else ["--fixture", str(input_path)]
        result = components.call(f"probes/{name}/probe.py",
                                 [*argv, "--out", str(directory), "--timeout-ms", "800"], path)
        if (not fixture.get("_input_error") and result is not None
                and result[1] == 0 and _probe_valid(result[0])):
            probe = result[0]
        else:
            if result is not None:
                diagnostics.append("invalid:probes/" + name + "/probe.py")
            probe = _fallback_probe(name, fixture, args.live)
        _write_json(path, probe)
        probes[name] = probe
        context_paths.append(path)

    graph_path = out / "graph.json"
    result = components.call("got/graph/graph.py",
                             ["--probes", str(out / "probes"), "--out", str(graph_path),
                              "--attempt", str(attempt)], graph_path)
    graph = result[0] if result is not None and result[1] == 0 else None
    if not (isinstance(graph, dict) and isinstance(graph.get("classes"), list)
            and all(kind in CLASSES for kind in graph["classes"]) and isinstance(graph.get("nodes"), list)):
        graph = _fallback_graph(probes, args.run, attempt)
    graph.update(run_id=args.run, attempt=attempt)
    _write_json(graph_path, graph)
    primary = _primary(graph["classes"])
    identities = [str(s[key]) for probe in probes.values() for s in probe["suspects"]
                  for key in ("pid", "port") if _integer(s.get(key))]
    query = " ".join([primary or "healthy", *dict.fromkeys(identities)])
    rag_path = out / "rag.json"
    result = components.call("rag/fetch.py", ["--query", query, "--k", "5", "--out", str(rag_path)], rag_path)
    rag = result[0] if result is not None and result[1] == 0 else None
    if not (isinstance(rag, dict) and isinstance(rag.get("hits"), list)):
        rag = {"query": query, "hits": []}
    _write_json(rag_path, rag)
    context_paths.extend((graph_path, rag_path))
    context = "\n".join(path.read_text(encoding="utf-8") for path in context_paths)
    context_path = out / "context.txt"
    context_path.write_text(context, encoding="utf-8", newline="")
    result = components.call("breadcrumb/compact.py",
                             ["--run", args.run, "--context", str(context_path),
                              "--budget-chars", str(BUDGET_CHARS), "--store-root", str(out / "store"),
                              "--out", str(out / "breadcrumb")])
    breadcrumb = result[0] if result is not None and result[1] == 0 else None
    if not (isinstance(breadcrumb, dict) and isinstance(breadcrumb.get("compacted"), bool)):
        breadcrumb = _fallback_breadcrumb(context, args.run, out)
    breadcrumb.update(budget_chars=BUDGET_CHARS, context_chars=len(context))

    verdict_path = out / "verdict.json"
    result = components.call("got/breakgate/judge.py",
                             ["--graph", str(graph_path), "--out", str(verdict_path), "--max-retry", "1"],
                             verdict_path)
    if result is None:
        verdict = _fallback_judge(graph)
        exit_code = EXITS[verdict["verdict"]]
    else:
        verdict, exit_code = result
        if not (isinstance(verdict, dict) and verdict.get("verdict") in EXITS
                and exit_code == EXITS[verdict["verdict"]] and isinstance(verdict.get("next"), dict)):
            diagnostics.append("internal:got/breakgate/judge.py")
            verdict, exit_code = {"verdict": None, "next": {"executor": "none"}, "reasons": ["judge_internal_error"]}, 1
    _write_json(verdict_path, verdict)
    next_spec = None
    no_slot = False
    if verdict["verdict"] == "PROMOTE":
        next_spec = _runner_spec(args.run, "codex", args.execute, out, primary)
        spec_path = out / "codex" / "spec.json"
        _write_json(spec_path, next_spec)
        result_path = out / "codex" / "result.json"
        result = components.call("runners/codex/run_codex.py", ["--spec", str(spec_path)], result_path, timeout=310)
        if result is None:
            status = "blocked" if args.execute else "dry_run"
            _write_json(result_path, {"id": args.run, "runner": "codex", "status": status,
                                     "exit_code": 2 if args.execute else 0, "model": "gpt-6.1-sol",
                                     "effort": "ultra", "cmd": [], "elapsed_ms": 0,
                                     "error_class": "schema" if args.execute else None,
                                     "last_message_path": None})
            no_slot = args.execute
        else:
            no_slot = isinstance(result[0], dict) and result[0].get("status") in ("cap_full", "blocked")
    if no_slot or (verdict["verdict"] == "ABANDON" and verdict["next"].get("executor") == "human"):
        next_spec = _runner_spec(args.run, "devin", args.execute, out, primary)
        _write_json(out / "fallback" / "spec.json", next_spec)
        # A dry run gets a private queue path even if a sibling ignores --dry-run.
        queue = PROJECT_ROOT / "data" / "agent-queue" / "devin.md" if args.execute else out / "fallback" / "queue.md"
        argv = ["--verdict", str(verdict_path), "--graph", str(graph_path), "--run", args.run,
                "--fanout", "1", "--cap", "20", "--queue", str(queue),
                "--outbox", str(out / "fallback" / "outbox"), "--assume-no-slot"]
        if not args.execute:
            argv.append("--dry-run")
        result = components.call("fallback/enqueue.py", argv)
        enqueue = result[0] if result is not None and result[1] == 0 else _fallback_enqueue(next_spec, out, args.execute)
        _write_json(out / "fallback" / "result.json", enqueue)
    breadcrumb["diagnostics"] = diagnostics
    document = {"run_id": args.run, "verdict": verdict["verdict"], "exit": exit_code,
                "probes": probes, "rag_hits": len(rag["hits"]), "breadcrumb": breadcrumb, "next_spec": next_spec}
    _write_json(out / "run.json", document)
    lines = [f"# re-got {args.run}", f"Verdict: {document['verdict']}; exit: {exit_code}",
             f"Mode: {'execute' if args.execute else 'dry-run'}; probes: {len(probes)}; RAG hits: {len(rag['hits'])}",
             f"Breadcrumb: {breadcrumb['compacted']}; chars: {len(context)}/{BUDGET_CHARS}",
             "Evidence: probes/, graph.json, rag.json, verdict.json, context.txt", *diagnostics]
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return document


def _nonnegative(value):
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be nonnegative")
    return parsed


def parser():
    result = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    source = result.add_mutually_exclusive_group(required=True)
    source.add_argument("--case", choices=("crash", "zombie", "timeout", "permission", "schema"))
    source.add_argument("--fixture", type=Path)
    source.add_argument("--live", action="store_true")
    result.add_argument("--overlay", type=Path)
    result.add_argument("--run", required=True)
    result.add_argument("--out", required=True, type=Path)
    result.add_argument("--attempt", type=_nonnegative)
    result.add_argument("--execute", action="store_true")
    return result


def main(argv=None):
    cli = parser()
    args = cli.parse_args(argv)
    if args.overlay is not None and args.fixture is None:
        cli.error("--overlay requires --fixture")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", args.run) or args.run in (".", ".."):
        cli.error("invalid --run identifier")
    try:
        return orchestrate(args)["exit"]
    except Exception as exc:
        # stdout/stderr never include paths, fixture data, or exception messages.
        print("re-got: internal failure (" + type(exc).__name__ + ")", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
