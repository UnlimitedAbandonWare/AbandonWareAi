"""Read-only portscan adapter for the re-got probe contract."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import queue
import sys
import threading
import time


class ProbeInputError(Exception):
    def __init__(self, error_class, reason):
        super().__init__(reason)
        self.error_class = error_class
        self.reason = reason


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's message can contain arbitrary input; keep diagnostics fixed.
        raise ProbeInputError("schema", "invalid_cli_arguments")


def check_deadline(deadline):
    if time.monotonic() >= deadline:
        raise ProbeInputError("timeout", "probe_deadline_exceeded")


def read_object(path):
    try:
        target = Path(path).resolve()
        if any(part.lower().startswith(".env") or part.lower() in (".secrets", "auth.json")
               for part in target.parts):
            raise ProbeInputError("permission", "fixture_path_restricted")
        data = json.loads(target.read_text(encoding="utf-8-sig"))
    except PermissionError:
        raise ProbeInputError("permission", "fixture_read_permission_denied") from None
    except (OSError, UnicodeError, ValueError, RecursionError):
        raise ProbeInputError("schema", "fixture_unreadable_or_invalid_json") from None
    if not isinstance(data, dict):
        raise ProbeInputError("schema", "fixture_must_be_object")
    return data


def load_fixture(fixture, overlay=None):
    base = read_object(fixture)
    extra = read_object(overlay) if overlay is not None else {}
    for document in (base, extra):
        if "expected" in document and not isinstance(document["expected"], dict):
            raise ProbeInputError("schema", "expected_must_be_object")
    merged = {**base, **extra}
    if "expected" in base or "expected" in extra:
        merged["expected"] = {**base.get("expected", {}), **extra.get("expected", {})}
    return merged


def integer(value, minimum=0, maximum=None):
    return type(value) is int and value >= minimum and (maximum is None or value <= maximum)


def records(data, key, required=False):
    rows = data.get(key, None if required else [])
    if not isinstance(rows, list):
        raise ProbeInputError("schema", key + "_must_be_list")
    return rows


def scan(data, deadline, timeout_ms):
    check_deadline(deadline)
    hang_ms = data.get("hang_ms", 0)
    if not integer(hang_ms):
        raise ProbeInputError("schema", "hang_ms_must_be_nonnegative_integer")
    if hang_ms > timeout_ms:
        raise ProbeInputError("timeout", "fixture_hang_exceeds_timeout")

    processes = {}
    orphans = set()
    evidence = []
    crashed = False
    # Validate before deriving suspects: malformed process data must not turn a
    # valid listener into an invented missing-owner finding.
    for key in ("processes", "orphans"):
        for index, row in enumerate(records(data, key, required=(key == "processes"))):
            check_deadline(deadline)
            if not isinstance(row, dict):
                raise ProbeInputError("schema", key + "_record_must_be_object")
            pid = row.get("pid")
            if pid is None:
                crashed = True
                evidence.append(f"{key}_record index={index} missing_pid")
                continue
            if not integer(pid):
                raise ProbeInputError("schema", key + "_pid_must_be_integer")
            alive, name = row.get("alive", True), row.get("name")
            if type(alive) is not bool or (name is not None and not isinstance(name, str)):
                raise ProbeInputError("schema", key + "_metadata_invalid")
            processes[pid] = {"alive": alive, "name": name}
            if key == "orphans":
                orphans.add(pid)

    connections = []
    for row in records(data, "connections", required=True):
        check_deadline(deadline)
        if not isinstance(row, dict):
            raise ProbeInputError("schema", "connection_must_be_object")
        port, pid, state = row.get("local_port"), row.get("pid"), row.get("state")
        if not integer(port, maximum=65535) or not isinstance(state, str):
            raise ProbeInputError("schema", "connection_port_or_state_invalid")
        if pid is None:
            crashed = True
        elif not integer(pid):
            raise ProbeInputError("schema", "connection_pid_must_be_integer")
        connections.append((port, pid, state.strip().upper()))

    denied = records(data, "access_denied_pids")
    if any(not integer(pid) for pid in denied):
        raise ProbeInputError("schema", "access_denied_pid_must_be_integer")
    evidence.extend(f"access_denied pid={pid}" for pid in sorted(set(denied)))

    suspects = []
    for port, pid, state in sorted(connections, key=lambda item: (item[0], -1 if item[1] is None else item[1])):
        check_deadline(deadline)
        listening = state in ("LISTEN", "LISTENING")
        owner = processes.get(pid)
        alive = owner is not None and owner["alive"] and pid not in orphans
        evidence.append(f"connection local_port={port} pid={pid} state={state} "
                        f"listening={str(listening).lower()} alive={str(alive).lower()}")
        if not listening or alive:
            continue
        reason = ("listener_owner_missing_pid" if pid is None else
                  "listener_owner_not_in_processes" if owner is None else "listener_owner_not_alive")
        suspects.append({"pid": pid, "port": port, "name": owner["name"] if owner else None,
                         "score": 0.9, "reason": reason})
    error_class = "permission" if denied else "crash" if crashed else "zombie" if suspects else None
    return error_class, suspects, evidence


def collect_live(deadline):
    """Optional psutil use is isolated to --live; never mutate a process."""
    try:
        import psutil
    except ImportError:
        raise ProbeInputError("schema", "live_reader_unavailable") from None
    data = {"processes": [], "connections": [], "access_denied_pids": []}
    owners = set()
    try:
        for row in psutil.net_connections(kind="tcp"):
            check_deadline(deadline)
            data["connections"].append({"local_port": row.laddr.port, "pid": row.pid, "state": row.status})
            if row.pid is None or row.pid in owners:
                continue
            owners.add(row.pid)
            try:
                owner = psutil.Process(row.pid)
                data["processes"].append({"pid": row.pid, "alive": owner.is_running(), "name": owner.name()})
            except psutil.NoSuchProcess:
                pass
            except psutil.AccessDenied:
                data["access_denied_pids"].append(row.pid)
                # Unknown metadata is not evidence that the PID is dead.
                data["processes"].append({"pid": row.pid, "alive": True, "name": None})
    except psutil.AccessDenied:
        raise ProbeInputError("permission", "live_read_permission_denied") from None
    return data


def live_snapshot(deadline):
    # A daemon reader bounds a blocked OS read without killing any process or
    # waiting for that read on exit. It performs only the read-only calls above.
    result = queue.Queue(maxsize=1)

    def read():
        try:
            result.put(collect_live(deadline))
        except Exception as error:
            result.put(error)

    check_deadline(deadline)
    threading.Thread(target=read, daemon=True).start()
    try:
        value = result.get(timeout=max(0, deadline - time.monotonic()))
    except queue.Empty:
        raise ProbeInputError("timeout", "live_read_deadline_exceeded") from None
    if isinstance(value, Exception):
        raise value
    return value


def output_argument(argv):
    for index, arg in enumerate(argv):
        if arg.startswith("--out="):
            return arg.split("=", 1)[1]
        if arg == "--out" and index + 1 < len(argv) and not argv[index + 1].startswith("--"):
            return argv[index + 1]
    return None


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    started = time.monotonic()
    source = "live" if "--live" in argv and "--fixture" not in argv else "fixture"
    out = output_argument(argv)
    code = 0
    doc = {"probe": "portscan", "ok": True, "error_class": None,
           "suspects": [], "evidence": [], "meta": {"elapsed_ms": 0, "source": source}}
    try:
        parser = Parser(description=__doc__, allow_abbrev=False)
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--fixture", type=Path)
        mode.add_argument("--live", action="store_true")
        parser.add_argument("--overlay", type=Path)
        parser.add_argument("--out", required=True, type=Path)
        parser.add_argument("--timeout-ms", type=int, default=800)
        args = parser.parse_args(argv)
        out = args.out
        if args.timeout_ms < 0 or (args.live and args.overlay is not None):
            raise ProbeInputError("schema", "invalid_cli_arguments")
        deadline = started + args.timeout_ms / 1000
        data = live_snapshot(deadline) if args.live else load_fixture(args.fixture, args.overlay)
        doc["error_class"], doc["suspects"], doc["evidence"] = scan(data, deadline, args.timeout_ms)
    except ProbeInputError as error:
        doc["error_class"] = error.error_class
        doc["evidence"] = [error.reason]
    except PermissionError:
        doc["error_class"] = "permission"
        doc["evidence"] = ["snapshot_read_permission_denied"]
    except Exception:
        code = 1
        doc.update(ok=False, error_class="crash", evidence=["probe_internal_failure"])
    doc["meta"]["elapsed_ms"] = max(0, int((time.monotonic() - started) * 1000))
    if not out:
        print("portscan: output directory required", file=sys.stderr)
        return 1
    try:
        destination = Path(out)
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "probe.json").write_text(json.dumps(doc, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    except (OSError, ValueError):
        print("portscan: output write failed", file=sys.stderr)
        return 1
    return code


if __name__ == "__main__":
    raise SystemExit(main())
