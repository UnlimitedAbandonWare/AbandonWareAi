"""Read-only dead-port-owner probe implementing re-got's probe JSON contract."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys
import threading
import time


class SchemaError(ValueError):
    """Invalid input; messages contain fixed diagnostics, never input values."""


class ProbeTimeout(Exception):
    pass


def _result(error_class=None, suspects=None, evidence=None, *, started, source="fixture", ok=True):
    return {
        "probe": "deadpid", "ok": ok, "error_class": error_class,
        "suspects": suspects or [], "evidence": evidence or [],
        "meta": {"elapsed_ms": max(0, int((time.monotonic() - started) * 1000)), "source": source},
    }


def _check_deadline(deadline):
    if time.monotonic() >= deadline:
        raise ProbeTimeout


def _integer(value, minimum=0, maximum=None):
    return type(value) is int and value >= minimum and (maximum is None or value <= maximum)


def _validate(snapshot, deadline):
    if not isinstance(snapshot, dict):
        raise SchemaError("snapshot must be a JSON object")
    for field in ("processes", "connections", "orphans", "access_denied_pids"):
        default = None if field in ("processes", "connections") else []
        if not isinstance(snapshot.get(field, default), list):
            raise SchemaError("process, connection, orphan and denied-PID fields must be lists")
    hang = snapshot.get("hang_ms", 0)
    if type(hang) not in (int, float) or hang < 0 or (type(hang) is float and not math.isfinite(hang)):
        raise SchemaError("hang_ms must be a finite nonnegative number")
    for field in ("processes", "orphans", "connections"):
        for record in snapshot.get(field, []):
            _check_deadline(deadline)
            if not isinstance(record, dict) or "pid" not in record:
                raise SchemaError("records must be objects with a PID")
            # The shared crash fixture explicitly uses null PID records.
            if record["pid"] is not None and not _integer(record["pid"]):
                raise SchemaError("PID must be a nonnegative integer or null")
            if field == "connections":
                if not _integer(record.get("local_port"), maximum=65535):
                    raise SchemaError("connection local_port must be an integer from 0 to 65535")
            else:
                if record.get("name") is not None and not isinstance(record["name"], str):
                    raise SchemaError("process name must be a string or null")
                if "alive" in record and type(record["alive"]) is not bool:
                    raise SchemaError("process alive must be a boolean")
    for pid in snapshot.get("access_denied_pids", []):
        _check_deadline(deadline)
        if not _integer(pid):
            raise SchemaError("access_denied_pids must contain nonnegative integers")


def analyze(snapshot, timeout_ms=800, *, source="fixture", started=None):
    """Normalize a snapshot without mutating it or consulting live processes."""
    started = time.monotonic() if started is None else started
    deadline = started + timeout_ms / 1000 if _integer(timeout_ms, 1) else started
    try:
        if not _integer(timeout_ms, 1):
            raise SchemaError("timeout-ms must be a positive integer")
        _check_deadline(deadline)
        _validate(snapshot, deadline)
        if snapshot.get("hang_ms", 0) > timeout_ms:
            raise ProbeTimeout

        processes, orphans, dead, classes = {}, {}, set(), set()
        for field, table in (("processes", processes), ("orphans", orphans)):
            for record in snapshot.get(field, []):
                _check_deadline(deadline)
                pid = record["pid"]
                if pid is None:
                    classes.add("crash")
                    continue
                table[pid] = record
                if record.get("alive") is False:
                    dead.add(pid)
        denied = set(snapshot.get("access_denied_pids", []))
        suspects, seen, connected = [], set(), set()

        def add(pid, port, score, reason):
            if (pid, port) in seen:
                return
            seen.add((pid, port))
            name = orphans.get(pid, {}).get("name") or processes.get(pid, {}).get("name")
            suspects.append({"pid": pid, "port": port, "name": name, "score": score, "reason": reason})

        for connection in snapshot["connections"]:
            _check_deadline(deadline)
            pid, port = connection["pid"], connection["local_port"]
            if pid is None:
                classes.add("crash")
                continue
            connected.add(pid)
            # A denied process may be alive but hidden; never call it dead on that basis.
            if pid in denied:
                classes.add("permission")
                add(pid, port, 0.7, "permission denied for owning PID")
                continue
            reasons = []
            if pid in orphans:
                reasons.append("owner listed in orphans")
            if pid in dead:
                reasons.append("owner has alive:false")
            if pid not in processes:
                reasons.append("owner missing from processes")
            if reasons:
                classes.add("zombie")
                score = 0.98 if pid in orphans else 0.95 if pid in dead else 0.9
                add(pid, port, score, "; ".join(reasons))
        for pid in denied | set(orphans):
            _check_deadline(deadline)
            if pid in connected:
                continue
            if pid in denied:
                classes.add("permission")
                add(pid, None, 0.7, "permission denied for PID")
            else:
                classes.add("zombie")
                add(pid, None, 0.95, "PID listed in orphans; no connection port supplied")
        suspects.sort(key=lambda item: (-1 if item["port"] is None else item["port"], item["pid"]))
        primary = next((kind for kind in ("permission", "crash", "zombie") if kind in classes), None)
        evidence = ["snapshot processes=%d connections=%d orphans=%d denied_pids=%d" % (
            len(processes), len(snapshot["connections"]), len(orphans), len(denied))]
        if "crash" in classes:
            evidence.append("null PID records were safely ignored")
        if suspects:
            evidence.append("suspects=%d; snapshot observations require confirmation before any action" % len(suspects))
        _check_deadline(deadline)
        return _result(primary, suspects, evidence, started=started, source=source)
    except SchemaError as exc:
        return _result("schema", evidence=[str(exc)], started=started, source=source)
    except ProbeTimeout:
        return _result("timeout", evidence=["probe deadline exceeded or fixture hang_ms exceeds timeout-ms"],
                       started=started, source=source)


def _read_object(path):
    path = Path(path)
    for candidate in (path, path.resolve()):
        if any(part.lower().startswith(".env") or part.lower() in (".secrets", "auth.json")
               for part in candidate.parts):
            raise SchemaError("credential paths are forbidden")

    def reject_constant(_value):
        raise SchemaError("JSON numbers must be finite")

    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=reject_constant)
    except PermissionError:
        raise
    except (OSError, ValueError, UnicodeError, RecursionError):
        raise SchemaError("fixture or overlay could not be read as JSON") from None
    if not isinstance(document, dict):
        raise SchemaError("fixture and overlay must be JSON objects")
    return document


def load_snapshot(fixture, overlay=None):
    """Apply overlay keys, merging expected dictionaries as required by CONTRACT."""
    base = _read_object(fixture)
    if overlay is None:
        return base
    update = _read_object(overlay)
    expected = {}
    for document in (base, update):
        if "expected" in document:
            if not isinstance(document["expected"], dict):
                raise SchemaError("expected must be an object")
            expected.update(document["expected"])
    merged = dict(base, **update)
    if "expected" in base or "expected" in update:
        merged["expected"] = expected
    return merged


def _collect_live(deadline):
    """Optional psutil reads only; never signal or modify a process."""
    try:
        import psutil
    except ImportError:
        raise SchemaError("optional psutil is unavailable for live collection") from None
    snapshot = {"processes": [], "connections": [], "access_denied_pids": []}
    try:
        for process in psutil.process_iter():
            _check_deadline(deadline)
            try:
                info = process.as_dict(attrs=["pid", "name", "status"], ad_value=None)
                if info["name"] is None or info["status"] is None:
                    snapshot["access_denied_pids"].append(process.pid)
                    continue
                snapshot["processes"].append({"pid": info["pid"], "name": info["name"],
                                               "alive": info["status"] not in ("zombie", "dead")})
            except psutil.AccessDenied:
                snapshot["access_denied_pids"].append(process.pid)
            except psutil.NoSuchProcess:
                continue
        for connection in psutil.net_connections(kind="inet"):
            _check_deadline(deadline)
            if connection.pid and connection.laddr:
                snapshot["connections"].append({"pid": connection.pid, "local_port": connection.laddr.port})
    except psutil.AccessDenied:
        raise PermissionError from None
    return snapshot


def _live_result(started, timeout_ms):
    deadline, finished, collected = started + timeout_ms / 1000, threading.Event(), []

    def collect():
        try:
            collected.append(analyze(_collect_live(deadline), timeout_ms, source="live", started=started))
        except PermissionError:
            collected.append(_result("permission", evidence=["live snapshot access denied; no retry"],
                                     started=started, source="live"))
        except ProbeTimeout:
            collected.append(_result("timeout", evidence=["live snapshot deadline exceeded"],
                                     started=started, source="live"))
        except SchemaError as exc:
            collected.append(_result("schema", evidence=[str(exc)], started=started, source="live"))
        except Exception:
            collected.append(_result("crash", evidence=["live collection failed internally"],
                                     started=started, source="live", ok=False))
        finally:
            finished.set()

    # A blocked OS read cannot delay CLI exit; no process is killed on timeout.
    threading.Thread(target=collect, daemon=True, name="deadpid-readonly").start()
    if not finished.wait(max(0, deadline - time.monotonic())):
        return _result("timeout", evidence=["live snapshot deadline exceeded"], started=started, source="live")
    return collected[0]


class _Parser(argparse.ArgumentParser):
    def error(self, _message):
        raise SchemaError("invalid CLI arguments")


def _output_arg(argv):
    output = None
    for index, argument in enumerate(argv):
        if argument == "--out" and index + 1 < len(argv):
            output = argv[index + 1]
        elif argument.startswith("--out="):
            output = argument.split("=", 1)[1]
    return output


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    started, output = time.monotonic(), _output_arg(argv)
    source = "live" if "--live" in argv else "fixture"
    parser = _Parser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fixture", type=Path)
    mode.add_argument("--live", action="store_true")
    parser.add_argument("--overlay", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--timeout-ms", type=int, default=800)
    try:
        args = parser.parse_args(argv)
        output = args.out
        if args.timeout_ms <= 0 or (args.live and args.overlay is not None):
            raise SchemaError("timeout-ms must be positive; overlay requires fixture mode")
        if args.live:
            result = _live_result(started, args.timeout_ms)
        else:
            result = analyze(load_snapshot(args.fixture, args.overlay), args.timeout_ms, started=started)
    except SchemaError as exc:
        result = _result("schema", evidence=[str(exc)], started=started, source=source)
    except PermissionError:
        result = _result("permission", evidence=["snapshot access denied; no retry"], started=started, source=source)
    except Exception:
        result = _result("crash", evidence=["probe failed internally"], started=started, source=source, ok=False)
    try:
        if not output:
            raise OSError
        directory = Path(output)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "probe.json").write_text(json.dumps(result, ensure_ascii=True, allow_nan=False, indent=2) + "\n",
                                              encoding="utf-8")
    except (OSError, ValueError):
        print("deadpid: could not write probe.json", file=sys.stderr)
        return 1
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
