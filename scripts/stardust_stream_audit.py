"""Read-only audit of declared cooperative writer observations, never a source gate.

Input: <run>/writer-observations.json plus existing ChangeIntent authority data.
Missing observations cannot prove that every editor or writer is guarded.
Exit 0 PASS, 1 observed violation, 2 UNKNOWN/missing evidence. No mutation.

With --probe-live-stream the tool instead pings a live SSE endpoint (default
http://127.0.0.1:18180/api/chat/stream) and reports streaming latency or
disconnect diagnostics: causeCode TIMEOUT, DISCONNECT, BUFFER_FULL, or
HTTP_STATUS. The probe only reads the stream; it sends no chat payload unless
--stream-method POST --stream-body is given explicitly.
"""
from __future__ import annotations

import argparse
import ast
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import time
import urllib.error
import urllib.request

try:
    from .agent_scope_lease import canon, overlap, ScopeError
except ImportError:  # direct CLI invocation
    from agent_scope_lease import canon, overlap, ScopeError

SCHEMA = "awx.stardust.writer-audit.v1"
STREAM_SCHEMA = "awx.stardust.stream-probe.v1"
DEFAULT_STREAM_URL = "http://127.0.0.1:18180/api/chat/stream"
STREAM_MAX_BUFFER = 256 * 1024
MAX_BYTES = 4 * 1024 * 1024
HASH = re.compile(r"^[a-fA-F0-9]{64}$")


class EvidenceError(Exception):
    def __init__(self, code):
        self.code = code


def digest(data):
    return hashlib.sha256(data).hexdigest()


def timestamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def pin(value):
    return value is None or isinstance(value, str) and bool(HASH.fullmatch(value))


def no_duplicate_keys(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate-key")
        value[key] = item
    return value


def decode_json(data):
    try:
        return json.loads(data.decode("utf-8-sig"), object_pairs_hook=no_duplicate_keys)
    except (UnicodeError, ValueError):
        raise EvidenceError("evidence-json-invalid") from None


def opened_path(stream):
    """Resolve the opened handle without reading content or following a new path."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        import msvcrt
        function = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
        function.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
        function.restype = wintypes.DWORD
        buffer = ctypes.create_unicode_buffer(32768)
        size = function(msvcrt.get_osfhandle(stream.fileno()), buffer, len(buffer), 0)
        if not 0 < size < len(buffer):
            raise EvidenceError("opened-path-unavailable")
        value = buffer.value
        if value.startswith("\\\\?\\UNC\\"):
            return "\\\\" + value[8:]
        return value[4:] if value.startswith("\\\\?\\") else value
    try:
        return os.readlink("/proc/self/fd/" + str(stream.fileno()))
    except OSError:
        raise EvidenceError("opened-path-unavailable") from None


class EvidenceReader:
    """Only explicitly named, bounded, regular non-secret files; no traversal."""

    def __init__(self, root):
        self.root = Path(os.path.abspath(root))

    def path(self, relative):
        try:
            normalized = canon(relative)
        except ScopeError:
            raise EvidenceError("invalid-path") from None
        parts = normalized.split("/")
        if ".git" in parts:
            raise EvidenceError("invalid-path")
        if any(p.startswith((".env", ".secrets")) or p in
               {"auth.json", "credentials.json", "credentials", "id_rsa", "id_ed25519"}
               or p.endswith((".pem", ".key", ".p12", ".pfx", ".jks")) for p in parts):
            raise EvidenceError("protected-path")
        # Check the root's ancestors too: resolving first would conceal junctions.
        target = self.root.joinpath(*parts)
        for component in [*reversed(target.parents), target]:
            try:
                info = component.lstat()
            except FileNotFoundError:
                continue
            except OSError:
                raise EvidenceError("evidence-unavailable") from None
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise EvidenceError("reparse-path")
            if component == target and stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                raise EvidenceError("hardlink-path")
        return target

    def read(self, relative):
        path = self.path(relative)
        try:
            before = path.stat()
            if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_BYTES:
                raise EvidenceError("evidence-file-invalid")
            with path.open("rb") as stream:
                opened = os.fstat(stream.fileno())
                if opened.st_nlink > 1:
                    raise EvidenceError("hardlink-path")
                if (not stat.S_ISREG(opened.st_mode) or getattr(opened, "st_file_attributes", 0) & 0x400 or
                        (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino)):
                    raise EvidenceError("evidence-changed-during-read")
                if os.path.normcase(os.path.normpath(opened_path(stream))) != os.path.normcase(str(path)):
                    raise EvidenceError("reparse-path")
                self.path(relative)
                data = stream.read(MAX_BYTES + 1)
            after = path.stat()
            if len(data) > MAX_BYTES or any(
                    (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns) !=
                    (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
                    for s in (opened, after)):
                raise EvidenceError("evidence-changed-during-read")
            # Detect replacement by a link after the first path check as well.
            self.path(relative)
            return data
        except OSError:
            raise EvidenceError("evidence-unavailable") from None

    def json(self, relative):
        return decode_json(self.read(relative))


def revision(root):
    """Read Git identity only; never initialize or modify a repository."""
    try:
        args = ["git", "--no-optional-locks", "-C", str(root), "rev-parse"]
        result = subprocess.run(args + ["--verify", "HEAD"], capture_output=True, timeout=10)
        if result.returncode == 0:
            return result.stdout.decode("ascii").strip()
        inside = subprocess.run(args + ["--is-inside-work-tree"], capture_output=True, timeout=10)
        symbolic = subprocess.run(["git", "--no-optional-locks", "-C", str(root), "symbolic-ref", "-q", "HEAD"],
                                  capture_output=True, timeout=10)
        if inside.returncode == 0 and inside.stdout.strip() == b"true" and symbolic.returncode == 0:
            return "UNBORN"
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        pass
    return None


def audit(root, run):
    report = {"schemaVersion": SCHEMA, "scope": "declared-cooperative-observations",
              "sourceMutationAllowed": False, "globalWriterCoverage": "NOT_CLAIMED",
              "guardProof": "caller-recorded-consistency-only", "violations": [], "evidenceNeeded": [],
              "counts": {"declaredWriters": 0, "observations": 0, "guardedObservations": 0}}
    reader = EvidenceReader(root)

    def fail(code, index=None):
        item = {"code": code}
        if index is not None:
            item["observationIndex"] = index
        if item not in report["violations"]:
            report["violations"].append(item)

    def needed(code):
        if code not in report["evidenceNeeded"]:
            report["evidenceNeeded"].append(code)

    def read_error(error):
        if error.code in {"protected-path", "invalid-path", "reparse-path", "hardlink-path"}:
            fail(error.code)
        else:
            needed(error.code)

    def finish():
        report["status"] = "FAIL" if report["violations"] else "UNKNOWN" if report["evidenceNeeded"] else "PASS"
        return report

    def paths(items):
        if not isinstance(items, list) or len(items) > 128:
            raise EvidenceError("path-list-invalid")
        result = []
        for raw in items:
            reader.path(raw)
            result.append(canon(raw))
        if len(result) != len(set(result)):
            raise EvidenceError("path-alias-duplicate")
        return result

    def pins(items):
        if not isinstance(items, list) or any(not isinstance(i, dict) for i in items):
            raise EvidenceError("image-list-invalid")
        names = paths([i.get("path") for i in items])
        if any("sha256" not in i or not pin(i["sha256"]) for i in items):
            raise EvidenceError("image-pin-invalid")
        return dict(zip(names, [i["sha256"].lower() if i["sha256"] else None for i in items]))

    try:
        # Do not access .git via arbitrary input; Git's read-only builtin owns it.
        reader.path("scripts")
        checked_revision = revision(reader.root)
        report["checkedRevision"] = checked_revision
        data = reader.json(str(run).replace("\\", "/").rstrip("/") + "/writer-observations.json")
        if not isinstance(data, dict) or data.get("schemaVersion") != "awx.writer-observations.v1":
            raise EvidenceError("observation-schema-invalid")
        if not checked_revision or data.get("sourceRevision") != checked_revision:
            needed("source-revision-evidence-needed")
        writers, operations = data.get("declaredWriters"), data.get("observations")
        if (not isinstance(writers, list) or not writers or len(writers) > 64 or
                not isinstance(operations, list) or len(operations) > 256 or
                any(not isinstance(i, dict) for i in writers + operations)):
            raise EvidenceError("observation-list-invalid")
        declared_targets = paths(data.get("declaredTargets"))
        report["counts"].update(declaredWriters=len(writers), observations=len(operations),
                                declaredTargets=len(declared_targets))
        if not operations:
            needed("observations-missing")
        by_writer = {}
        for writer in writers:
            writer_id = writer.get("writerId")
            if not isinstance(writer_id, str) or not writer_id or writer_id in by_writer:
                raise EvidenceError("writer-identity-invalid")
            by_writer[writer_id] = writer
            source = reader.read(writer.get("entrypoint"))
            if not isinstance(writer.get("sha256"), str) or digest(source) != writer["sha256"].lower():
                fail("writer-source-drift")
            if str(writer.get("entrypoint")).endswith(".py"):
                try:
                    tree = ast.parse(source)
                    if not any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and
                               n.name == writer.get("symbol") for n in ast.walk(tree)):
                        needed("writer-symbol-not-observed")
                except (SyntaxError, ValueError):
                    needed("writer-source-not-parseable")
        plane = "data/agent-handoff/change-plane/"
        store = reader.json(plane + "intents.json")
        intents = store.get("intents") if isinstance(store, dict) else None
        if not isinstance(intents, list) or any(not isinstance(i, dict) for i in intents):
            raise EvidenceError("authority-store-invalid")
        by_intent = {i.get("intentId"): i for i in intents}
        if len(by_intent) != len(intents):
            raise EvidenceError("authority-identity-ambiguous")
        try:
            events = [json.loads(line, object_pairs_hook=no_duplicate_keys)
                      for line in reader.read(plane + "events.jsonl").decode("utf-8-sig").splitlines() if line.strip()]
            if any(not isinstance(e, dict) for e in events):
                raise ValueError()
        except (UnicodeError, ValueError):
            raise EvidenceError("authority-events-invalid") from None
        observed_writers, windows, latest_images = set(), [], {}
        for index, op in enumerate(operations):
            try:
                names = paths(op.get("paths"))
                if not names:
                    raise EvidenceError("operation-paths-missing")
                start, end, guard_at = [timestamp(op.get(k)) for k in ("startedAtUtc", "endedAtUtc", "guardAtUtc")]
                if start is None or end is None:
                    needed("operation-time-evidence-needed")
                elif start > end:
                    fail("operation-time-invalid", index)
                else:
                    windows.append((index, op.get("writerId"), names, start, end))
                if any(n not in declared_targets for n in names):
                    fail("undeclared-target", index)
                writer_id = op.get("writerId")
                if writer_id not in by_writer:
                    fail("undeclared-writer", index)
                else:
                    observed_writers.add(writer_id)
                if op.get("kind") not in {"write", "rename", "delete", "generate", "copy", "backwrite"}:
                    needed("operation-kind-evidence-needed")
                if op.get("kind") == "rename" and len(names) != 2:
                    fail("rename-sides-invalid", index)
                guard_code = op.get("guardExitCode")
                if op.get("guardInvoked") is False:
                    fail("unguarded-write", index)
                elif op.get("guardInvoked") is not True:
                    needed("guard-invocation-evidence-needed")
                if type(guard_code) is not int:
                    needed("guard-exit-evidence-needed")
                elif guard_code != 0:
                    fail("write-after-rejected-guard", index)
                guard_bytes = reader.read(op.get("guardRef")) if op.get("guardRef") else None
                if guard_bytes is None:
                    needed("guard-receipt-missing")
                elif digest(guard_bytes) != op.get("guardSha256"):
                    fail("guard-receipt-drift", index)
                else:
                    receipt = decode_json(guard_bytes)
                    if (not isinstance(receipt, dict) or receipt.get("allowed") is not True or
                            receipt.get("operation") != "worktree-edit" or receipt.get("repositoryWideHold") is not False):
                        fail("guard-receipt-rejected", index)
                    elif op.get("guardInvoked") is True and type(guard_code) is int and guard_code == 0:
                        report["counts"]["guardedObservations"] += 1
                intent = by_intent.get(op.get("intentId"))
                if not intent:
                    needed("admission-evidence-missing")
                    continue
                lease = intent.get("lease") or {}
                for field, expected, code in [
                        ("ownerId", lease.get("ownerId"), "owner-mismatch"),
                        ("fence", intent.get("fence"), "fence-mismatch"),
                        ("leaseFingerprint", lease.get("fingerprint"), "lease-fingerprint-mismatch")]:
                    if not expected or not op.get(field):
                        needed("lease-identity-evidence-needed")
                    elif op[field] != expected:
                        fail(code, index)
                manifest_bytes = reader.read(lease.get("manifestPath"))
                if digest(manifest_bytes) != lease.get("manifestHash"):
                    fail("authority-manifest-drift", index)
                manifest = decode_json(manifest_bytes)
                expected_pins = pins(intent.get("targets"))
                if not isinstance(manifest, dict) or pins(manifest.get("targets")) != expected_pins:
                    fail("authority-target-drift", index)
                if any(n not in expected_pins for n in names):
                    fail("lease-target-mismatch", index)
                admitted, released = timestamp(intent.get("admittedAtUtc")), timestamp(intent.get("endedAtUtc"))
                admissions = [e for e in events if e.get("type") == "intent.admitted" and
                              e.get("intentId") == op.get("intentId") and timestamp(e.get("atUtc")) == admitted]
                releases = [e for e in events if e.get("type") == "intent.released" and
                            e.get("intentId") == op.get("intentId") and timestamp(e.get("atUtc")) == released]
                if len(admissions) != 1 or len(releases) != 1 or intent.get("state") != "released":
                    needed("completed-lease-history-needed")
                else:
                    detail = admissions[0].get("detail") or {}
                    if detail.get("fence") != intent.get("fence") or detail.get("fingerprint") != lease.get("fingerprint"):
                        fail("admission-event-mismatch", index)
                    if set(paths(detail.get("targets"))) != set(expected_pins):
                        fail("admission-target-mismatch", index)
                    released_code = (releases[0].get("detail") or {}).get("exitCode")
                    if type(released_code) is not int or released_code != 0:
                        needed("lease-release-not-confirmed")
                if None in (admitted, released, start, end, guard_at):
                    needed("lease-time-evidence-needed")
                elif not admitted <= guard_at <= start <= end <= released:
                    fail("write-outside-lease", index)
                ttl = intent.get("ttlMinutes")
                if type(ttl) is not int or not 1 <= ttl <= 540:
                    needed("lease-expiry-evidence-needed")
                elif admitted and end and end > admitted + timedelta(minutes=ttl):
                    needed("lease-renewal-evidence-needed")
                pre, post = pins(op.get("preimages")), pins(op.get("postimages"))
                if set(pre) != set(names) or set(post) != set(names):
                    needed("operation-image-coverage-needed")
                for image in op["preimages"]:
                    name = canon(image["path"])
                    if name in names and (name not in expected_pins or pre[name] != expected_pins[name]):
                        fail("preimage-mismatch", index)
                    if pre[name] is not None:
                        if not image.get("backupRef"):
                            needed("preimage-backup-needed")
                        elif digest(reader.read(image["backupRef"])) != pre[name]:
                            fail("preimage-mismatch", index)
                for name, expected in post.items():
                    if name in latest_images:
                        # Multiple operations require chained admissions, outside this bounded schema.
                        needed("multi-operation-chain-evidence-needed")
                    latest_images[name] = (expected, index)
            except EvidenceError as error:
                read_error(error)
        for left in range(len(windows)):
            i, writer, names, start, end = windows[left]
            for j, other, theirs, other_start, other_end in windows[left + 1:]:
                if writer != other and max(start, other_start) <= min(end, other_end) and any(
                        overlap(a, b) for a in names for b in theirs):
                    fail("overlapping-writers", j)
        for name, (expected, index) in latest_images.items():
            path = reader.path(name)
            if expected is None:
                if path.exists():
                    fail("postimage-drift", index)
            elif not path.exists() or digest(reader.read(name)) != expected:
                fail("postimage-drift", index)
        if set(by_writer) != observed_writers:
            needed("declared-writer-not-observed")
        if revision(reader.root) != checked_revision:
            needed("source-revision-changed-during-audit")
    except EvidenceError as error:
        read_error(error)
    except (TypeError, AttributeError, KeyError, ValueError, OverflowError):
        # Malformed caller evidence must never become PASS or print raw input.
        needed("evidence-shape-invalid")
    return finish()


def _stream_finish(report, started, status, code, detail):
    report.update(status=status, causeCode=code,
                  elapsedMs=round((time.monotonic() - started) * 1000.0, 3))
    if detail:
        report["detail"] = detail
    return report


def probe_live_stream(url, timeout_sec=10.0, min_events=1, max_buffer=STREAM_MAX_BUFFER,
                      method="GET", body=None):
    """Ping one SSE endpoint and classify stream health.

    PASS means the peer answered and emitted at least min_events complete SSE
    blocks. Failures carry causeCode TIMEOUT (no connect/byte/event inside the
    budget), DISCONNECT (peer refused or closed before min_events), BUFFER_FULL
    (unbounded data without an event boundary), or HTTP_STATUS (non-streaming
    HTTP answer). Read-only; no provider credentials are sent.
    """
    report = {"schema": STREAM_SCHEMA, "url": url, "method": method.upper(),
              "status": "UNKNOWN", "causeCode": None, "httpStatus": None,
              "firstByteMs": None, "firstEventMs": None, "lastEventMs": None,
              "maxGapMs": 0.0, "events": 0, "bytes": 0, "elapsedMs": None,
              "endedByPeer": False,
              "budget": {"timeoutSec": timeout_sec, "minEvents": min_events,
                         "maxBuffer": max_buffer}}
    started = time.monotonic()
    deadline = started + max(0.05, timeout_sec)
    payload = body.encode("utf-8") if isinstance(body, str) else body
    try:
        request = urllib.request.Request(url, data=payload, method=method.upper(),
                                         headers={"Accept": "text/event-stream"})
        if payload is not None:
            request.add_header("Content-Type", "application/json")
        response = urllib.request.urlopen(request, timeout=max(0.05, timeout_sec))
    except urllib.error.HTTPError as error:
        report["httpStatus"] = error.code
        return _stream_finish(report, started, "FAIL", "HTTP_STATUS",
                              "endpoint answered HTTP %s before streaming" % error.code)
    except urllib.error.URLError as error:
        reason = getattr(error, "reason", error)
        if isinstance(reason, (socket.timeout, TimeoutError)) or "timed out" in str(reason).lower():
            return _stream_finish(report, started, "FAIL", "TIMEOUT", "connect timed out")
        return _stream_finish(report, started, "FAIL", "DISCONNECT",
                              "connect failed: %s" % type(reason).__name__)
    except (socket.timeout, TimeoutError):
        return _stream_finish(report, started, "FAIL", "TIMEOUT", "connect timed out")
    except (OSError, ValueError) as error:
        return _stream_finish(report, started, "FAIL", "DISCONNECT",
                              "connect failed: %s" % type(error).__name__)
    report["httpStatus"] = getattr(response, "status", None) or response.getcode()
    read_some = getattr(response, "read1", None) or response.read
    buffer = bytearray()
    events_seen = 0
    block_has_content = False
    last_rx_ms = None
    last_event_ms = 0.0

    def now_ms():
        return (time.monotonic() - started) * 1000.0

    try:
        while True:
            if time.monotonic() >= deadline:
                return _stream_finish(report, started, "FAIL", "TIMEOUT",
                                      "no complete SSE event inside timeout budget")
            try:
                chunk = read_some(4096)
            except (socket.timeout, TimeoutError):
                return _stream_finish(report, started, "FAIL", "TIMEOUT",
                                      "stream stalled before next event")
            except (OSError, ValueError) as error:
                if events_seen >= min_events:
                    report["endedByPeer"] = True
                    return _stream_finish(report, started, "PASS", None,
                                          "peer reset after %d event(s)" % events_seen)
                return _stream_finish(report, started, "FAIL", "DISCONNECT",
                                      "stream dropped: %s" % type(error).__name__)
            if not chunk:
                report["endedByPeer"] = True
                if events_seen >= min_events:
                    return _stream_finish(report, started, "PASS", None,
                                          "peer closed stream after %d event(s)" % events_seen)
                return _stream_finish(report, started, "FAIL", "DISCONNECT",
                                      "peer closed stream before first event")
            current = now_ms()
            if report["firstByteMs"] is None:
                report["firstByteMs"] = round(current, 3)
            elif last_rx_ms is not None:
                report["maxGapMs"] = round(max(report["maxGapMs"], current - last_rx_ms), 3)
            last_rx_ms = current
            report["bytes"] += len(chunk)
            buffer += chunk
            if len(buffer) > max_buffer or report["bytes"] > 4 * max_buffer:
                return _stream_finish(report, started, "FAIL", "BUFFER_FULL",
                                      "SSE buffer exceeded %d bytes" % max_buffer)
            while True:
                end = buffer.find(b"\n")
                if end < 0:
                    break
                line = bytes(buffer[:end])
                del buffer[:end + 1]
                if line.strip():
                    block_has_content = True
                elif block_has_content:
                    block_has_content = False
                    events_seen += 1
                    event_ms = now_ms()
                    report["events"] = events_seen
                    report["lastEventMs"] = round(event_ms, 3)
                    if report["firstEventMs"] is None:
                        report["firstEventMs"] = round(event_ms, 3)
                    report["maxGapMs"] = round(max(report["maxGapMs"], event_ms - last_event_ms), 3)
                    last_event_ms = event_ms
            if events_seen >= min_events:
                return _stream_finish(report, started, "PASS", None,
                                      "%d SSE event(s) observed" % events_seen)
    finally:
        try:
            response.close()
        except Exception:
            pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--run")
    parser.add_argument("--check-writers", action="store_true")
    parser.add_argument("--probe-live-stream", action="store_true",
                        help="probe the live SSE endpoint for latency/disconnect diagnostics")
    parser.add_argument("--stream-url", default=DEFAULT_STREAM_URL)
    parser.add_argument("--stream-method", choices=("GET", "POST"), default="GET")
    parser.add_argument("--stream-body")
    parser.add_argument("--timeout-sec", type=float, default=10.0)
    parser.add_argument("--probe-events", type=int, default=1)
    parser.add_argument("--max-buffer", type=int, default=STREAM_MAX_BUFFER)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.probe_live_stream:
        if not args.timeout_sec > 0 or args.probe_events < 1 or args.max_buffer < 1:
            print(json.dumps({"schema": STREAM_SCHEMA, "status": "UNKNOWN",
                              "causeCode": "PROBE_CONFIG",
                              "detail": "invalid probe arguments"}, sort_keys=True))
            return 2
        report = probe_live_stream(args.stream_url, args.timeout_sec, args.probe_events,
                                   args.max_buffer, args.stream_method, args.stream_body)
        print(json.dumps(report, ensure_ascii=True, sort_keys=True))
        return {"PASS": 0, "FAIL": 1, "UNKNOWN": 2}[report["status"]]
    if not args.run or not args.check_writers:
        parser.error("--run and --check-writers are required unless --probe-live-stream is set")
    report = audit(args.root, args.run)
    print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    return {"PASS": 0, "FAIL": 1, "UNKNOWN": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
