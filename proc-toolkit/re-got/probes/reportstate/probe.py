"""Read-only agent report-state probe implementing re-got CONTRACT.md."""
from __future__ import annotations

import argparse
import json
import math
import queue
import re
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
POOL_STATE = Path(r"C:\Users\nninn\grokbot-tools\devin-dispatch\pool-state.json")
CODEX_RUNS = ROOT / "var/grokbot-codex-runs"
DEFAULT_BOUND_MIN = 25
MAX_READ_BYTES = 2 * 1024 * 1024
PRIORITY = ("permission", "crash", "zombie", "timeout", "schema")
HTTP_PERMISSION = re.compile(r"(?<!\d)(401|403|429)(?!\d)")
REPORT_FILES = ("last_message.txt", "last_message.md", "last-message.txt",
                "last-message.md", "report.md", "report.txt", "result.md")


class InputError(Exception):
    """Handled input/availability problem; the message is a fixed reason code."""

    def __init__(self, reason, error_class="schema"):
        super().__init__(reason)
        self.error_class = error_class


def _number(value):
    return ((type(value) is int and value >= 0) or
            (type(value) is float and math.isfinite(value) and value >= 0))


def _pid(value):
    return type(value) is int and value > 0


def _timestamp(value):
    if not isinstance(value, str):
        raise InputError("invalid_started")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise InputError("invalid_started") from None
    if parsed.tzinfo is None:
        raise InputError("started_requires_timezone")
    return parsed


def _safe_path(path):
    path = Path(path)
    try:
        parts = (*path.parts, *path.resolve().parts)
    except (OSError, RuntimeError, ValueError):
        raise InputError("path_unresolvable") from None
    if any(part.lower().startswith(".env") or part.lower() in (".secrets", "auth.json") for part in parts):
        raise InputError("sensitive_path_denied")
    return path


def _read_text(path):
    path = _safe_path(path)
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_READ_BYTES + 1)
        if len(raw) > MAX_READ_BYTES:
            raise InputError("input_too_large")
        return raw.decode("utf-8-sig")
    except PermissionError:
        raise InputError("input_access_denied", "permission") from None
    except (OSError, UnicodeError):
        raise InputError("input_unreadable") from None


def _read_json(path):
    try:
        doc = json.loads(_read_text(path))
    except (ValueError, RecursionError):
        raise InputError("invalid_json") from None
    if not isinstance(doc, dict):
        raise InputError("input_must_be_object")
    return doc


def load_fixture(fixture, overlay=None):
    """Overlay wins at the top level, with dictionary merging for expected."""
    base = _read_json(fixture)
    if overlay is None:
        return base
    update = _read_json(overlay)
    merged = {**base, **update}
    if "expected" in base or "expected" in update:
        left, right = base.get("expected", {}), update.get("expected", {})
        if not isinstance(left, dict) or not isinstance(right, dict):
            raise InputError("invalid_expected")
        merged["expected"] = {**left, **right}
    return merged


def _result(source="fixture"):
    return {"probe": "reportstate", "ok": True, "error_class": None,
            "suspects": [], "evidence": [], "meta": {"elapsed_ms": 0, "source": source}}


def _issue(result, error_class, reason, row=None, port=None):
    row = row or {}
    name = row.get("name", row.get("id"))
    # Identity fields are optional; arbitrary text must not become diagnostics.
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,96}", name):
        name = None
    result["suspects"].append({"pid": row.get("pid") if _pid(row.get("pid")) else None,
                               "port": port, "name": name,
                               "score": {"permission": 0.95, "crash": 0.9, "zombie": 0.9,
                                         "timeout": 0.8, "schema": 0.4}[error_class],
                               "reason": reason})
    result["evidence"].append(reason)
    if result["error_class"] is None or PRIORITY.index(error_class) < PRIORITY.index(result["error_class"]):
        result["error_class"] = error_class


def _validate_session(row):
    if not isinstance(row, dict):
        raise InputError("session_must_be_object")
    if row.get("pid") is not None and not _pid(row["pid"]):
        raise InputError("invalid_pid")
    if type(row.get("alive")) is not bool:
        raise InputError("invalid_alive")
    if row.get("report") is not None and not isinstance(row["report"], str):
        raise InputError("invalid_report")
    for key in ("id", "name"):
        if row.get(key) is not None and not isinstance(row[key], str):
            raise InputError("invalid_" + key)
    if not _number(row.get("bound_min", DEFAULT_BOUND_MIN)):
        raise InputError("invalid_bound_min")
    if row.get("_inspection_error") not in (None, *PRIORITY):
        raise InputError("invalid_inspection_error")
    if row.get("started") is not None:
        _timestamp(row["started"])


def analyze(doc, *, now=None, timeout_ms=800, source="fixture"):
    """Classify every session without consulting processes or files."""
    started = time.monotonic()
    result = _result(source)
    if not isinstance(doc, dict):
        _issue(result, "schema", "input_must_be_object")
    elif not isinstance(doc.get("agent_sessions", []), list):
        _issue(result, "schema", "agent_sessions_must_be_list")
    elif not _number(doc.get("hang_ms", 0)):
        _issue(result, "schema", "invalid_hang_ms")
    elif doc.get("hang_ms", 0) > timeout_ms:
        _issue(result, "timeout", "hang_ms_exceeds_timeout_ms")
    else:
        now = now or datetime.now(timezone.utc)
        connections = doc.get("connections", [])
        ports = {}
        if not isinstance(connections, list):
            _issue(result, "schema", "connections_must_be_list")
            connections = []
        for connection in connections:
            if not isinstance(connection, dict):
                continue
            pid, port = connection.get("pid"), connection.get("local_port")
            if _pid(pid) and type(port) is int and 0 < port <= 65535:
                ports.setdefault(pid, port)
        for index, row in enumerate(doc.get("agent_sessions", [])):
            prefix = f"agent_sessions[{index}]: "
            try:
                _validate_session(row)
                report = row.get("report") or ""
                permission = HTTP_PERMISSION.search(report)
                if permission:
                    _issue(result, "permission", prefix + "report_permission:" + permission[1], row)
                elif report.strip():
                    result["evidence"].append(prefix + "report_present")
                elif row.get("_inspection_error"):
                    _issue(result, row["_inspection_error"], prefix + "live_state_unavailable", row)
                elif not row["alive"]:
                    port = ports.get(row.get("pid"))
                    _issue(result, "zombie" if port else "crash",
                           prefix + ("dead_without_report_holds_port" if port else "dead_without_report"),
                           row, port)
                else:
                    age = (now - _timestamp(row.get("started"))).total_seconds() / 60
                    if age > row.get("bound_min", DEFAULT_BOUND_MIN):
                        _issue(result, "timeout", prefix + "alive_without_report_past_bound", row)
                    else:
                        result["evidence"].append(prefix + "alive_within_bound")
            except InputError as exc:
                _issue(result, exc.error_class, prefix + str(exc))
        if source == "live":
            if doc.get("_live_error") in PRIORITY:
                _issue(result, doc["_live_error"], "live_inspection_incomplete")
            result["evidence"].extend(doc.get("_live_evidence", []))
    result["meta"]["elapsed_ms"] = int((time.monotonic() - started) * 1000)
    return result


def live_snapshot():
    """Only --live imports optional, already-installed psutil; no command lines."""
    try:
        import psutil
    except ImportError:
        raise InputError("live_inspection_unavailable") from None
    states, connections = {}, []
    try:
        for process in psutil.process_iter(["pid", "status"]):
            states[process.info["pid"]] = process.info["status"] not in ("zombie", "dead")
        for conn in psutil.net_connections(kind="inet"):
            if conn.laddr and _pid(conn.pid):
                connections.append({"pid": conn.pid, "local_port": conn.laddr.port})
    except psutil.AccessDenied:
        raise InputError("live_inspection_access_denied", "permission") from None
    except (psutil.Error, OSError):
        raise InputError("live_inspection_unavailable") from None
    return states, connections


def _run_file(run, name):
    path = run / name
    # Do not follow a report/pid symlink out of the selected run directory.
    if path.is_symlink() or not path.resolve().is_relative_to(run.resolve()):
        raise InputError("run_path_escape_denied")
    return path


def _pool_sessions(pool):
    for key in ("agent_sessions", "sessions", "runs", "lastStarts"):
        if key in pool:
            rows = pool[key]
            if isinstance(rows, dict) and key != "agent_sessions":
                rows = list(rows.values())
            if not isinstance(rows, list):
                raise InputError("pool_sessions_must_be_list")
            return rows
    return []


def collect_live(pool_path=POOL_STATE, runs_root=CODEX_RUNS):
    """Read dispatch state and codex run artifacts; never infer a report from exit 0."""
    pool = _read_json(pool_path)
    rows = []
    for raw in _pool_sessions(pool):
        if not isinstance(raw, dict):
            rows.append(raw)
            continue
        row = dict(raw)
        if "started" not in row:
            row["started"] = row.get("startedAt", row.get("started_at"))
        rows.append(row)
    evidence = ["pool_state_read"]
    runs_root = _safe_path(runs_root)
    if runs_root.exists():
        for run in sorted(runs_root.iterdir()):
            if run.is_symlink() or not run.is_dir():
                continue
            exit_path = _run_file(run, "exit_code.txt")
            pid_path = _run_file(run, "pid.txt")
            meta_path = _run_file(run, "meta.json")
            # Include active runs with pid evidence even before exit_code is written.
            if not exit_path.exists() and not pid_path.exists() and not meta_path.exists():
                continue
            row = {"id": run.name, "pid": None, "report": None}
            if meta_path.exists():
                metadata = _read_json(meta_path)
                row["pid"] = metadata.get("pid")
                row["started"] = metadata.get("started", metadata.get("startedAt"))
            if pid_path.exists():
                try:
                    row["pid"] = int(_read_text(pid_path).strip())
                except ValueError:
                    row["pid"] = "invalid"
            if exit_path.exists():
                try:
                    row["exit_code"] = int(_read_text(exit_path).strip())
                except ValueError:
                    row["_bad_exit_code"] = True
                # A completed wrapper is explicit dead evidence when its PID is unknown.
                row["alive"] = False
                evidence.append("codex_exit_code_read")
            for name in REPORT_FILES:
                report_path = _run_file(run, name)
                if report_path.is_file():
                    row["report"] = _read_text(report_path)
                    break
            rows.append(row)
    try:
        states, connections = live_snapshot()
        inspection_error = None
    except InputError as exc:
        states, connections = {}, []
        inspection_error = exc.error_class
        evidence.append(str(exc))
    for row in rows:
        if not isinstance(row, dict):
            continue
        if inspection_error:
            row["_inspection_error"] = inspection_error
        elif _pid(row.get("pid")):
            row["alive"] = states.get(row["pid"], False)
        if row.get("_bad_exit_code"):
            row["_inspection_error"] = "schema"
        if "alive" not in row:
            row["alive"] = False
            row["_inspection_error"] = inspection_error or "schema"
    return {"agent_sessions": rows, "connections": connections,
            "_live_evidence": evidence, "_live_error": inspection_error}


def _bounded_live(timeout_ms):
    answers = queue.Queue(maxsize=1)

    def worker():
        try:
            answers.put((collect_live(), None))
        except Exception as exc:
            answers.put((None, exc))

    threading.Thread(target=worker, daemon=True, name="reportstate-read-only").start()
    try:
        doc, error = answers.get(timeout=timeout_ms / 1000)
    except queue.Empty:
        raise InputError("live_deadline_exceeded", "timeout") from None
    if error is not None:
        raise error
    return doc


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise InputError("invalid_arguments")


def _out_arg(argv):
    # Allows a handled schema result even when argparse rejects other flags.
    for index, value in enumerate(argv):
        if value == "--out" and index + 1 < len(argv):
            return argv[index + 1]
        if value.startswith("--out="):
            return value.split("=", 1)[1]
    return None


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    started = time.monotonic()
    source = "live" if "--live" in argv else "fixture"
    out = _out_arg(argv)
    result, exit_code = _result(source), 0
    try:
        parser = _Parser(description=__doc__, allow_abbrev=False)
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--fixture", type=Path)
        mode.add_argument("--live", action="store_true")
        parser.add_argument("--overlay", type=Path)
        parser.add_argument("--out", required=True, type=Path)
        parser.add_argument("--timeout-ms", type=int, default=800)
        args = parser.parse_args(argv)
        out = args.out
        if args.timeout_ms <= 0 or (args.live and args.overlay is not None):
            raise InputError("invalid_arguments")
        if args.live:
            doc = _bounded_live(args.timeout_ms)
        else:
            doc = load_fixture(args.fixture, args.overlay)
        result = analyze(doc, timeout_ms=args.timeout_ms, source=source)
        if (time.monotonic() - started) * 1000 > args.timeout_ms:
            _issue(result, "timeout", "probe_deadline_exceeded")
    except InputError as exc:
        _issue(result, exc.error_class, str(exc))
    except Exception:
        result["ok"] = False
        _issue(result, "crash", "probe_internal_error")
        exit_code = 1
    result["meta"]["elapsed_ms"] = int((time.monotonic() - started) * 1000)
    try:
        if out is None:
            raise OSError("missing output")
        output = _safe_path(out)
        output.mkdir(parents=True, exist_ok=True)
        target = _run_file(output, "probe.json")
        target.write_text(json.dumps(result, ensure_ascii=True, allow_nan=False) + "\n", encoding="utf-8")
    except (OSError, InputError):
        sys.stderr.write("reportstate: output_unavailable\n")
        return 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
