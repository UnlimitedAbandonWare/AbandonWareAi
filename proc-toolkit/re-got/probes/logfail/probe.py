"""Read-only recent-log failure probe, using the re-got JSON contract."""
from __future__ import annotations

import argparse
from collections import Counter
import contextlib
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import time


sys.dont_write_bytecode = True
MAX_INPUT_BYTES = 512 * 1024
MAX_TAIL_BYTES = 64 * 1024
MAX_TAIL_LINES = 200
MAX_SCAN_ENTRIES = 2048
MAX_EVENTS = 8192
PROJECT_ROOT = Path(__file__).resolve().parents[4]
NORMALIZER = Path(__file__).resolve().parents[2] / "errnorm/normalize.py"
PRIORITY = {name: i for i, name in enumerate(("permission", "crash", "zombie", "timeout", "schema"))}
SCORES = {"permission": .95, "crash": .9, "zombie": .8, "timeout": .7, "schema": .5}


class InputSchemaError(ValueError):
    pass


class ProbeTimeout(TimeoutError):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's default exit 2 is outside the probe's handled/internal contract.
        raise InputSchemaError("invalid_cli")


def _check_deadline(deadline):
    if time.monotonic() >= deadline:
        raise ProbeTimeout


def _safe_path(path):
    path = Path(path).absolute()
    if any(part.lower().startswith(".env") or part.lower() in (".secrets", "auth.json") for part in path.parts):
        raise InputSchemaError("protected_path")
    # Refuse symlinks and Windows junctions before opening an input/output.
    for item in (path, *path.parents):
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise InputSchemaError("reparse_path")
    return path


def _read_json(path):
    path = _safe_path(path)
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_INPUT_BYTES + 1)
        if len(raw) > MAX_INPUT_BYTES:
            raise InputSchemaError("input_size_cap")
        def reject_constant(value):
            raise InputSchemaError("nonfinite_json")
        data = json.loads(raw.decode("utf-8-sig"), parse_constant=reject_constant)
    except PermissionError:
        raise
    except (OSError, UnicodeError, ValueError, RecursionError) as error:
        raise InputSchemaError("invalid_fixture") from error
    if not isinstance(data, dict):
        raise InputSchemaError("fixture_not_object")
    return data


def load_fixture(fixture, overlay=None):
    base = _read_json(fixture)
    if overlay is not None:
        extra = _read_json(overlay)
        expected = base.get("expected", {})
        base.update(extra)
        if isinstance(expected, dict) and isinstance(extra.get("expected", {}), dict):
            base["expected"] = {**expected, **extra.get("expected", {})}
    return base


def _load_normalizer():
    """Adapt optional text-normalization APIs; unsupported/missing APIs fail soft."""
    if not NORMALIZER.is_file():
        return None
    module_name = "_re_got_logfail_errnorm"
    try:
        _safe_path(NORMALIZER)
        spec = importlib.util.spec_from_file_location(module_name, NORMALIZER)
        if spec is None or spec.loader is None:
            return None
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            spec.loader.exec_module(module)
        for name in ("normalize_error", "normalize_text", "classify_text", "normalize"):
            function = getattr(module, name, None)
            if callable(function):
                return function
    except Exception:
        sys.modules.pop(module_name, None)
    return None


# Specific errors precede generic exception names (e.g. JSONDecodeError).
_RULES = tuple((kind, pattern, re.compile(expression, re.I)) for kind, pattern, expression in (
    ("permission", "access_denied", r"\b(?:access(?:\s+is)?\s+denied|permission[ _-]+denied|winerror\s*5)\b"),
    ("permission", "http_permission", r"\b(?:http(?:/\d(?:\.\d)?)?|status(?:\s+code)?|error(?:\s+code)?|response|returned)\s*[:=]?\s*(?:401|403|429)\b|(?<!\w)(?:401|403|429)(?!\w)|\b(?:unauthorized|forbidden|too\s+many\s+requests)\b"),
    ("schema", "parse_schema", r"\b(?:JSONDecodeError|JSONParseException|JsonProcessingException|Schema(?:Validation)?(?:Error|Exception)|Parse(?:r)?(?:Exception|Error)|SyntaxError)\b|\b(?:parse|parsing|json|schema)\b.{0,40}\b(?:errors?|fail\w*|invalid|mismatch)\b|\b(?:invalid|malformed)\s+(?:json|schema)\b"),
    ("timeout", "timed_out", r"\b(?:timed?\s*out|timeout|deadline|TimeoutException|TimeoutError)\b"),
    ("zombie", "zombie", r"\b(?:address\s+already\s+in\s+use|not\s+running|zombie|orphan(?:ed)?|EADDRINUSE)\b"),
    ("crash", "oom", r"\bOOM\b|out[ _-]*of[ _-]*memory(?:error)?|\bjava\s+heap\s+space\b|\bcannot\s+allocate\s+memory\b"),
    ("crash", "exit_code", r"\b(?:exit(?:ed)?(?:\s+with)?[ _-]*(?:code|status)|return[ _-]*code)\s*[:=]?\s*(-?(?:0x[0-9a-f]+|\d+))\b"),
    ("crash", "exception", r"\b[\w.$]+(?:Exception|Error)\b|\b(?:exception|traceback|crash(?:ed)?|segmentation\s+fault)\b"),
))
_PID = re.compile(r"\b(?:pid|process(?:\s+id)?|child)\s*[=:#\[(]?\s*(\d+)\b", re.I)
_PORT = re.compile(r"\bport\s*[=:#\[(]?\s*(\d{1,5})(?!\d)|(?:https?://[\w.-]+|\b(?:\d{1,3}\.){3}\d{1,3}|\[[0-9a-f:]+\]|\blocalhost):(\d{1,5})(?!\d)", re.I)
_EXIT_CODE = next(regex for _, pattern, regex in _RULES if pattern == "exit_code")


def _status_is_identifier(text, match):
    if match.group(0) not in ("401", "403", "429"):
        return False
    for regex in (_PID, _PORT, _EXIT_CODE):
        for identifier in regex.finditer(text):
            if any(identifier.span(index) == match.span() for index in range(1, regex.groups + 1)):
                return True
    return False


def _classify(text, normalizer, *, raw_error=False):
    normalized_class = None
    if normalizer is not None:
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                value = normalizer(text)
            value = value.get("error_class") if isinstance(value, dict) else value
            if isinstance(value, str) and value in PRIORITY:
                normalized_class = value
        except Exception:
            pass
    for kind, pattern, regex in _RULES:
        for match in regex.finditer(text):
            if pattern == "http_permission" and _status_is_identifier(text, match):
                continue
            if pattern == "exit_code":
                number = match.group(1).lower().lstrip("-")
                if not number.removeprefix("0x").strip("0"):
                    continue
            if pattern == "exception" and normalized_class in ("permission", "zombie", "timeout"):
                return normalized_class, "errnorm"
            # Keep the probe's explicit regex semantics stable across lane versions.
            return kind, pattern
    # errnorm's default for unrecognized text is schema. Ordinary log lines are
    # not error records; that fallback alone must not turn a healthy log red.
    if normalized_class and normalized_class != "schema":
        return normalized_class, "errnorm"
    return ("schema", "unclassified_raw_error") if raw_error else (None, None)


def _identifiers(text, record):
    pid = record.get("pid")
    port = record.get("port")
    for key, value in (("pid", pid), ("port", port)):
        if value is not None and (type(value) is not int or value < 0 or (key == "port" and value > 65535)):
            raise InputSchemaError("invalid_identifier")
    if pid is None:
        match = _PID.search(text)
        try:
            pid = int(match.group(1)) if match else None
        except ValueError as error:
            raise InputSchemaError("invalid_identifier") from error
    if port is None:
        match = _PORT.search(text)
        if match:
            port = int(match.group(1) or match.group(2))
            if port > 65535:
                port = None
    return pid, port


class _Findings:
    def __init__(self, started, source, notes=()):
        self.started = started
        self.source = source
        self.notes = list(notes)
        self.patterns = Counter()
        self.suspects = Counter()

    def add(self, kind, pattern, pid=None, port=None):
        self.patterns[kind, pattern] += 1
        self.suspects[kind, pattern, pid, port] += 1

    def result(self, ok=True):
        patterns = sorted(self.patterns.items(), key=lambda pair: (-pair[1], PRIORITY[pair[0][0]], pair[0][1]))
        suspects = sorted(self.suspects.items(), key=lambda pair: (PRIORITY[pair[0][0]], -pair[1], pair[0][1], pair[0][2] or 0, pair[0][3] or 0))
        return {
            "probe": "logfail", "ok": ok,
            "error_class": min((key[0] for key in self.patterns), key=PRIORITY.get, default=None),
            "suspects": [{"pid": pid, "port": port, "name": None, "score": SCORES[kind],
                          "reason": f"class={kind} pattern={pattern} count={count}"}
                         for (kind, pattern, pid, port), count in suspects[:20]],
            "evidence": [f"pattern={pattern} class={kind} count={count}" for (kind, pattern), count in patterns[:10]] + self.notes,
            "meta": {"elapsed_ms": max(0, int((time.monotonic() - self.started) * 1000)), "source": self.source},
        }


def analyze(data, timeout_ms=800, *, deadline=None, source="fixture", notes=(), started=None):
    started = time.monotonic() if started is None else started
    deadline = started + timeout_ms / 1000 if deadline is None else deadline
    findings = _Findings(started, source, notes)
    try:
        _check_deadline(deadline)
        if not isinstance(data, dict):
            raise InputSchemaError("fixture_not_object")
        hang = data.get("hang_ms", 0)
        if isinstance(hang, bool) or not isinstance(hang, (int, float)) or (isinstance(hang, float) and not math.isfinite(hang)) or hang < 0:
            raise InputSchemaError("invalid_hang_ms")
        if hang > timeout_ms:
            findings.add("timeout", "hang_budget")
            return findings.result()
        normalizer = _load_normalizer()
        _check_deadline(deadline)
        events = 0
        for field in ("logs", "raw_errors"):
            entries = data.get(field, [])
            if not isinstance(entries, list):
                findings.add("schema", "invalid_" + field)
                continue
            for entry in entries:
                _check_deadline(deadline)
                if isinstance(entry, str):
                    text, record = entry, {}
                elif field == "raw_errors" and isinstance(entry, dict) and isinstance(entry.get("text"), str):
                    text, record = entry["text"], entry
                else:
                    findings.add("schema", "nonstring_" + field)
                    continue
                try:
                    _identifiers("", record)
                except InputSchemaError:
                    findings.add("schema", "invalid_identifier")
                    continue
                for line in text.splitlines():
                    _check_deadline(deadline)
                    events += 1
                    if events > MAX_EVENTS:
                        raise InputSchemaError("event_cap")
                    kind, pattern = _classify(line, normalizer, raw_error=field == "raw_errors")
                    _check_deadline(deadline)
                    if kind is not None:
                        pid, port = _identifiers(line, record)
                        findings.add(kind, pattern, pid, port)
        _check_deadline(deadline)
    except InputSchemaError:
        findings.add("schema", "invalid_input")
    except ProbeTimeout:
        findings.add("timeout", "probe_budget")
    return findings.result()


def _newest_live_file(base, *, stderr, deadline, notes):
    """Bound traversal; stderr candidates are exactly <run>/stderr.txt."""
    base = _safe_path(base)
    stack = [(base, 0)]
    newest = None
    newest_key = None
    scanned = 0
    while stack:
        folder, depth = stack.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    _check_deadline(deadline)
                    scanned += 1
                    if scanned > MAX_SCAN_ENTRIES:
                        notes.append("live_scan_cap_reached")
                        return newest
                    if entry.name.lower().startswith(".env") or entry.name.lower() in (".secrets", "auth.json"):
                        continue
                    if entry.is_symlink():
                        continue
                    info = entry.stat(follow_symlinks=False)
                    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if not stderr or depth == 0:
                            stack.append((Path(entry.path), depth + 1))
                    elif entry.is_file(follow_symlinks=False) and ((stderr and depth == 1 and entry.name.lower() == "stderr.txt") or (not stderr and entry.name.lower().endswith(".log"))):
                        key = (info.st_mtime_ns, entry.path)
                        if newest_key is None or key > newest_key:
                            newest, newest_key = Path(entry.path), key
        except FileNotFoundError:
            continue
    return newest


def _tail(path, deadline):
    _check_deadline(deadline)
    path = _safe_path(path)
    with path.open("rb") as stream:
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        stream.seek(max(0, size - MAX_TAIL_BYTES))
        data = stream.read(MAX_TAIL_BYTES)
    _check_deadline(deadline)
    if size > MAX_TAIL_BYTES and b"\n" in data:
        data = data.split(b"\n", 1)[1]
    return data.decode("utf-8-sig", errors="replace").splitlines()[-MAX_TAIL_LINES:]


def read_live(root, deadline):
    notes, lines = [], []
    files = 0
    for base, stderr in ((Path(root) / "logs", False), (Path(root) / "var/grokbot-codex-runs", True)):
        _check_deadline(deadline)
        try:
            path = _newest_live_file(base, stderr=stderr, deadline=deadline, notes=notes)
            if path is not None:
                lines.extend(_tail(path, deadline))
                files += 1
        except FileNotFoundError:
            continue  # A log may disappear between enumeration and opening.
        except PermissionError:
            lines.append("Access is denied")
        except InputSchemaError:
            lines.append(None)
    notes.append(f"live_files={files}")
    return {"logs": lines}, notes


def _parser():
    parser = _Parser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fixture", type=Path)
    mode.add_argument("--live", action="store_true")
    parser.add_argument("--overlay", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--timeout-ms", default="800")
    return parser


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    started = time.monotonic()
    source = "live" if "--live" in argv else "fixture"
    out = None
    # Recover the output destination even for handled CLI schema errors.
    for index, value in enumerate(argv):
        if value == "--out" and index + 1 < len(argv):
            out = Path(argv[index + 1])
        elif value.startswith("--out="):
            out = Path(value.partition("=")[2])
    findings = _Findings(started, source)
    exit_code = 0
    try:
        args = _parser().parse_args(argv)
        out = args.out
        try:
            timeout_ms = int(args.timeout_ms)
        except ValueError as error:
            raise InputSchemaError("invalid_timeout") from error
        if timeout_ms <= 0 or (args.live and args.overlay is not None):
            raise InputSchemaError("invalid_cli")
        deadline = started + timeout_ms / 1000
        _check_deadline(deadline)
        if args.live:
            data, notes = read_live(PROJECT_ROOT, deadline)
        else:
            data, notes = load_fixture(args.fixture, args.overlay), []
        result = analyze(data, timeout_ms, deadline=deadline, source=source, notes=notes, started=started)
    except InputSchemaError:
        findings.add("schema", "invalid_input")
        result = findings.result()
    except ProbeTimeout:
        findings.add("timeout", "probe_budget")
        result = findings.result()
    except PermissionError:
        findings.add("permission", "access_denied")
        result = findings.result()
    except Exception:
        findings.add("crash", "probe_internal")
        result = findings.result(ok=False)
        exit_code = 1
    try:
        if out is None:
            raise InputSchemaError("missing_out")
        out = _safe_path(out)
        target = _safe_path(out / "probe.json")
        out.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    except Exception:
        print("logfail: unable to write probe.json", file=sys.stderr)
        return 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
