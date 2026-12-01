"""Read-only restart-loop probe implementing re-got/_contract/CONTRACT.md."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import sys
import time


PRIORITY = ("permission", "crash", "zombie", "timeout", "schema")
RESTART = re.compile(r"\brestarting\s+child\b(?:\s+(?:pid\s*[:=]?\s*)?(\d+))?", re.I)
EXIT = re.compile(r"\b(?:exited\s+with(?:\s+exit)?\s+code|exit[_ -]?code)"
                  r"\s*[:=]?\s*(-?(?:0x[0-9a-f]+|\d+))\b", re.I)
LOG_PID = re.compile(r"\b(?:pid|process)\s*[:=]?\s*(\d+)\b", re.I)


class SchemaError(ValueError):
    """Only static, redacted messages may be attached to this exception."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise SchemaError("invalid command arguments")


def _result(source="fixture"):
    return {"probe": "restartloop", "ok": True, "error_class": None,
            "suspects": [], "evidence": [], "meta": {"elapsed_ms": 0, "source": source}}


def _pid(value, *, nullable=False):
    if nullable and value is None:
        return None
    if type(value) is not int or value < 0:
        raise SchemaError("PID must be a nonnegative integer")
    return value


def _name(value):
    if value is not None and not isinstance(value, str):
        raise SchemaError("process name must be a string or null")
    return value


def _number(value, *, positive=False):
    if type(value) not in (int, float):
        raise SchemaError("time value must be finite and numeric")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise SchemaError("time value must be finite and numeric")
    if value < 0 or (positive and value == 0):
        raise SchemaError("time value outside allowed range")
    return value


def read_fixture(path):
    """Refuse credential paths before opening either fixtures or overlays."""
    path = Path(path)
    for candidate in (path, path.resolve()):
        if any(part.lower().startswith(".env") or part.lower() in (".secrets", "auth.json")
               for part in candidate.parts):
            raise PermissionError("credential path refused")

    def reject_constant(value):
        raise SchemaError("non-finite JSON number")

    doc = json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=reject_constant)
    if not isinstance(doc, dict):
        raise SchemaError("fixture must be an object")
    return doc


def merge_fixture(base, overlay):
    """Overlay wins; expected dictionaries merge as specified by the contract."""
    merged = {**base, **overlay}
    if "expected" in base or "expected" in overlay:
        first, second = base.get("expected", {}), overlay.get("expected", {})
        if not isinstance(first, dict) or not isinstance(second, dict):
            raise SchemaError("expected must be an object")
        merged["expected"] = {**first, **second}
    return merged


def analyze(doc, timeout_ms=800, started=None, source="fixture"):
    started = time.perf_counter() if started is None else started
    result = _result(source)
    classes = set()
    parents, names, restart_parents = {}, {}, {}

    def check():
        if (time.perf_counter() - started) * 1000 >= timeout_ms:
            raise TimeoutError

    def rows(key):
        value = doc.get(key, [])
        if not isinstance(value, list):
            raise SchemaError("record collection must be a list")
        for row in value:
            check()
            if not isinstance(row, dict):
                raise SchemaError("record must be an object")
            yield row

    def add(kind, pid, name, score, reason):
        classes.add(kind)
        result["suspects"].append({"pid": pid, "port": None, "name": name,
                                   "score": score, "reason": reason})
        result["evidence"].append(reason)

    if not isinstance(doc, dict):
        raise SchemaError("fixture must be an object")
    check()
    if _number(doc.get("hang_ms", 0)) > timeout_ms:
        raise TimeoutError

    denied = doc.get("access_denied_pids", [])
    if not isinstance(denied, list):
        raise SchemaError("access_denied_pids must be a list")
    for pid in denied:
        check()
        add("permission", _pid(pid), None, 0.9, "process access denied; no retry")

    for row in rows("processes"):
        # Shared crash fixtures explicitly model a null PID as a crashed read.
        if row.get("pid") is None:
            add("crash", None, None, 0.9, "process record has no PID")
            continue
        pid, parent = _pid(row["pid"]), _pid(row.get("ppid"))
        name = _name(row.get("name"))
        if pid in parents:
            raise SchemaError("duplicate process PID")
        parents[pid], names[pid] = parent, name

    # A functional graph permits an iterative O(n) walk without recursion.
    done = set()
    for start in parents:
        check()
        if start in done:
            continue
        trail, positions = [], {}
        current = start
        while current != 0 and current in parents and current not in done:
            check()
            if current in positions:
                cycle = trail[positions[current]:]
                for pid in cycle:
                    check()
                    add("zombie", pid, names[pid], 0.9,
                        "ppid cycle: PID {} -> parent {}".format(pid, parents[pid]))
                break
            positions[current] = len(trail)
            trail.append(current)
            current = parents[current]
        done.update(trail)

    for row in rows("restarts"):
        parent = _pid(row.get("parent_pid"))
        parent_name = _name(row.get("parent_name"))
        child_name = _name(row.get("child_name"))
        children = row.get("child_pids")
        window = _number(row.get("window_s"), positive=True)
        if not child_name or not isinstance(children, list):
            raise SchemaError("restart requires child_name and child_pids")
        distinct = set()
        for child in children:
            check()
            distinct.add(_pid(child))
        for child in distinct:
            check()
            restart_parents[child] = (parent, parent_name)
        # Each overlay row summarizes ONE parent/name bucket within window_s.
        if len(distinct) >= 3:
            add("crash", parent, parent_name, 0.98,
                "parent spawned {} distinct children of the same name within {}s".format(
                    len(distinct), window))

    for row in rows("agent_sessions"):
        pid = _pid(row.get("pid"), nullable=True)
        code = row.get("exit_code")
        if code is not None and type(code) is not int:
            raise SchemaError("session exit_code must be an integer or null")
        if code:
            add("crash", pid, names.get(pid), 0.95, "session has nonzero exit code")

    logs = doc.get("logs", [])
    if not isinstance(logs, list):
        raise SchemaError("logs must be a list")
    for index, line in enumerate(logs, 1):
        check()
        if not isinstance(line, str):
            raise SchemaError("log line must be a string")
        restart = RESTART.search(line)
        if restart:
            child = int(restart.group(1)) if restart.group(1) else None
            pid, name = restart_parents.get(child, (child, names.get(child)))
            add("crash", pid, name, 0.85, "restarting child log at line {}".format(index))
        exit_match = EXIT.search(line)
        if exit_match:
            token = exit_match.group(1)
            code = int(token, 16 if token.lstrip("-").lower().startswith("0x") else 10)
            if code:
                pid_match = LOG_PID.search(line)
                pid = int(pid_match.group(1)) if pid_match else None
                add("crash", pid, names.get(pid), 0.95,
                    "nonzero process exit code in log at line {}".format(index))
    check()
    result["error_class"] = next((kind for kind in PRIORITY if kind in classes), None)
    result["suspects"].sort(key=lambda item: (-item["score"],
                                             -1 if item["pid"] is None else item["pid"],
                                             item["reason"]))
    return result


def collect_live(deadline):
    """Optional read-only collection. No process control methods are used."""
    try:
        import psutil
    except ImportError:
        raise SchemaError("optional live collector unavailable") from None
    doc = {"processes": [], "access_denied_pids": []}
    for process in psutil.process_iter():
        if time.perf_counter() >= deadline:
            raise TimeoutError
        try:
            doc["processes"].append({"pid": process.pid, "ppid": process.ppid(),
                                     "name": process.name()})
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied:
            doc["access_denied_pids"].append(process.pid)
    return doc


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    started = time.perf_counter()
    result, out, status = _result(), None, 0
    # Recover the output destination even when the remaining arguments are bad.
    for index, value in enumerate(argv):
        if value == "--out" and index + 1 < len(argv):
            out = argv[index + 1]
        elif value.startswith("--out="):
            out = value.split("=", 1)[1]
    try:
        parser = Parser(description=__doc__)
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--fixture", type=Path)
        mode.add_argument("--live", action="store_true")
        parser.add_argument("--overlay", type=Path)
        parser.add_argument("--out", type=Path, required=True)
        parser.add_argument("--timeout-ms", type=int, default=800)
        args = parser.parse_args(argv)
        out = args.out
        result["meta"]["source"] = "live" if args.live else "fixture"
        if args.timeout_ms <= 0 or (args.live and args.overlay is not None):
            raise SchemaError("invalid timeout or overlay mode")
        if args.live:
            doc = collect_live(started + args.timeout_ms / 1000)
        else:
            doc = read_fixture(args.fixture)
            if args.overlay is not None:
                doc = merge_fixture(doc, read_fixture(args.overlay))
        result = analyze(doc, args.timeout_ms, started, result["meta"]["source"])
    except PermissionError:
        result["error_class"] = "permission"
        result["evidence"] = ["input access denied; no retry"]
    except TimeoutError:
        result["error_class"] = "timeout"
        result["evidence"] = ["probe deadline exceeded; no simulated delay performed"]
    except (SchemaError, ValueError, OSError, UnicodeError, RecursionError):
        result["error_class"] = "schema"
        result["evidence"] = ["invalid or unreadable probe input"]
    except Exception:
        status = 1
        result["ok"] = False
        result["evidence"] = ["probe internal failure"]
    result["meta"]["elapsed_ms"] = max(0, int((time.perf_counter() - started) * 1000))
    try:
        if out is None:
            raise OSError
        destination = Path(out)
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "probe.json").write_text(
            json.dumps(result, ensure_ascii=True, allow_nan=False, indent=2) + "\n",
            encoding="utf-8")
    except (OSError, ValueError):
        print("restartloop: cannot write probe.json", file=sys.stderr)
        return 1
    return status


if __name__ == "__main__":
    raise SystemExit(main())
