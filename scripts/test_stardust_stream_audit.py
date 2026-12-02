"""Synthetic observation mutations exercise the real read-only audit CLI.

These fixtures do not establish global writer coverage or replace real leases.
"""
from __future__ import annotations

import copy
import hashlib
import http.server
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error

from scripts import test_scoped_blocker_recovery as guards
from scripts import stardust_stream_audit as auditor

AUDITOR = Path(__file__).with_name("stardust_stream_audit.py")
RUN = "data/agent-handoff/audit-fixture"


def sha(data):
    return hashlib.sha256(data).hexdigest()


class WriterAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="stardust-audit-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        shutil.copytree(Path(guards._empty_git_template().name) / ".git", self.root / ".git")
        self.run = self.root / RUN
        self.run.mkdir(parents=True)
        self.plane = self.root / "data/agent-handoff/change-plane"
        (self.plane / "manifests").mkdir(parents=True)
        revision = subprocess.run(["git", "-C", str(self.root), "rev-parse", "--verify", "HEAD"],
                                  capture_output=True, text=True)
        self.revision = revision.stdout.strip() if revision.returncode == 0 else "UNBORN"
        self.source = self.root / "scripts/writer.py"
        self.source.parent.mkdir()
        self.source.write_text("def apply(target, data):\n    target.write_bytes(data)\n", encoding="utf-8")
        self.writers = [{"writerId": "writer-a", "entrypoint": "scripts/writer.py", "symbol": "apply",
                         "sha256": sha(self.source.read_bytes())}]
        self.intents, self.events, self.operations, self.targets = [], [], [], []
        self.add_operation("a", "writer-a")

    def write_json(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")

    def add_operation(self, label, writer, start="2026-11-09T08:01:01+00:00", end="2026-11-09T08:01:02+00:00"):
        rel = "main/" + label + ".txt"
        before, after = ("before-" + label).encode(), ("after-" + label).encode()
        target = self.root / rel
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(after)
        backup = self.run / (label + ".before")
        backup.write_bytes(before)
        intent_id = "ci-" + label
        manifest = {"targets": [{"path": rel, "sha256": sha(before)}]}
        manifest_path = self.plane / "manifests" / (intent_id + ".json")
        self.write_json(manifest_path, manifest)
        fingerprint = sha(("lease-" + label).encode())
        fence = "f-" + str(len(self.intents) + 1)
        self.intents.append({"intentId": intent_id, "state": "released", "taskId": "fixture",
                             "fence": fence, "targets": manifest["targets"], "ttlMinutes": 10,
                             "admittedAtUtc": "2026-11-09T08:01:00+00:00",
                             "endedAtUtc": "2026-11-09T08:02:00+00:00",
                             "lease": {"ownerId": "fixture-owner", "fingerprint": fingerprint,
                                       "manifestPath": str(manifest_path.relative_to(self.root)).replace("\\", "/"),
                                       "manifestHash": sha(manifest_path.read_bytes())}})
        self.events.append({"type": "intent.admitted", "intentId": intent_id,
                            "atUtc": "2026-11-09T08:01:00+00:00",
                            "detail": {"fence": fence, "fingerprint": fingerprint, "targets": [rel]}})
        self.events.append({"type": "intent.released", "intentId": intent_id,
                            "atUtc": "2026-11-09T08:02:00+00:00", "detail": {"exitCode": 0}})
        receipt = self.run / (label + ".guard.json")
        self.write_json(receipt, {"allowed": True, "operation": "worktree-edit", "repositoryWideHold": False})
        self.operations.append({"writerId": writer, "intentId": intent_id, "ownerId": "fixture-owner",
                                "fence": fence, "leaseFingerprint": fingerprint, "kind": "write", "paths": [rel],
                                "startedAtUtc": start, "endedAtUtc": end, "guardInvoked": True,
                                "guardExitCode": 0, "guardRef": str(receipt.relative_to(self.root)).replace("\\", "/"),
                                "guardSha256": sha(receipt.read_bytes()), "guardAtUtc": "2026-11-09T08:01:00.500000+00:00",
                                "preimages": [{"path": rel, "sha256": sha(before),
                                               "backupRef": str(backup.relative_to(self.root)).replace("\\", "/")}],
                                "postimages": [{"path": rel, "sha256": sha(after)}]})
        self.targets.append(rel)

    def save(self):
        self.write_json(self.plane / "intents.json", {"schemaVersion": "awx.agent-change-plane.v1", "intents": self.intents})
        (self.plane / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in self.events), encoding="utf-8")
        self.write_json(self.run / "writer-observations.json",
                        {"schemaVersion": "awx.writer-observations.v1", "sourceRevision": self.revision,
                         "declaredWriters": self.writers, "declaredTargets": self.targets, "observations": self.operations})

    def invoke(self):
        self.save()
        result = subprocess.run([sys.executable, "-B", str(AUDITOR), "--root", str(self.root),
                                 "--run", RUN, "--check-writers", "--json"], capture_output=True, text=True,
                                encoding="utf-8", timeout=20)
        return result, json.loads(result.stdout)

    def expect_failure(self, code):
        result, report = self.invoke()
        self.assertEqual(result.returncode, 1, report)
        self.assertEqual(report["status"], "FAIL")
        self.assertIn(code, [v["code"] for v in report["violations"]])

    def test_disjoint_observed_writers_pass_without_mutation(self):
        self.writers.append(dict(self.writers[0], writerId="writer-b"))
        self.add_operation("b", "writer-b")
        self.save()
        before = {str(p.relative_to(self.root)): sha(p.read_bytes()) for p in self.root.rglob("*") if p.is_file()}
        result, report = self.invoke()
        after = {str(p.relative_to(self.root)): sha(p.read_bytes()) for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(result.returncode, 0, report)
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["globalWriterCoverage"], "NOT_CLAIMED")
        self.assertIs(report["sourceMutationAllowed"], False)
        self.assertEqual(before, after)

    def test_observed_writer_without_gate_fails(self):
        self.operations[0]["guardInvoked"] = False
        self.expect_failure("unguarded-write")

    def test_owner_fence_and_fingerprint_mismatches_fail(self):
        original = copy.deepcopy(self.operations[0])
        for key, value, code in [("ownerId", "foreign-owner", "owner-mismatch"),
                                  ("fence", "f-999", "fence-mismatch"),
                                  ("leaseFingerprint", "0" * 64, "lease-fingerprint-mismatch")]:
            with self.subTest(key=key):
                self.operations[0] = dict(original, **{key: value})
                self.expect_failure(code)

    def test_preimage_and_foreign_postimage_fail(self):
        self.operations[0]["preimages"][0]["sha256"] = "0" * 64
        self.expect_failure("preimage-mismatch")
        self.operations[0]["preimages"][0]["sha256"] = sha(b"before-a")
        (self.root / "main/a.txt").write_bytes(b"foreign-after")
        self.expect_failure("postimage-drift")

    def test_undeclared_writer_and_target_fail(self):
        self.operations[0]["writerId"] = "undeclared-writer"
        self.expect_failure("undeclared-writer")
        self.operations[0]["writerId"] = "writer-a"
        self.targets.clear()
        self.expect_failure("undeclared-target")

    def test_late_write_fails(self):
        self.operations[0]["startedAtUtc"] = "2026-11-09T08:03:00+00:00"
        self.operations[0]["endedAtUtc"] = "2026-11-09T08:03:01+00:00"
        self.expect_failure("write-outside-lease")

    def test_rejected_or_unknown_guard_exit_never_passes(self):
        self.operations[0]["guardExitCode"] = 6
        self.expect_failure("write-after-rejected-guard")
        self.operations[0]["guardExitCode"] = None
        result, report = self.invoke()
        self.assertEqual(result.returncode, 2, report)
        self.assertEqual(report["status"], "UNKNOWN")

    def test_missing_observations_are_unknown_not_pass(self):
        self.operations.clear()
        result, report = self.invoke()
        self.assertEqual(result.returncode, 2, report)
        self.assertEqual(report["status"], "UNKNOWN")

    def test_case_slash_alias_and_overlapping_writers_fail(self):
        self.writers.append(dict(self.writers[0], writerId="writer-b"))
        self.add_operation("b", "writer-b")
        other = self.operations[1]
        other["paths"] = ["MAIN\\A.TXT"]
        other["preimages"] = copy.deepcopy(self.operations[0]["preimages"])
        other["postimages"] = copy.deepcopy(self.operations[0]["postimages"])
        self.expect_failure("overlapping-writers")

    def test_rename_requires_both_declared_sides(self):
        self.operations[0]["kind"] = "rename"
        self.operations[0]["paths"].append("main/undeclared-old.txt")
        self.expect_failure("undeclared-target")

    def test_sensitive_path_is_rejected_without_echo(self):
        self.operations[0]["paths"] = [".env.synthetic-private"]
        result, report = self.invoke()
        self.assertEqual(result.returncode, 1, report)
        self.assertNotIn(".env.synthetic-private", result.stdout)
        self.assertIn("protected-path", [v["code"] for v in report["violations"]])

    def test_admission_manifest_or_entrypoint_drift_fails(self):
        self.intents[0]["lease"]["manifestHash"] = "0" * 64
        self.expect_failure("authority-manifest-drift")
        self.intents[0]["lease"]["manifestHash"] = sha((self.plane / "manifests/ci-a.json").read_bytes())
        self.source.write_text("def apply(target, data):\n    pass\n", encoding="utf-8")
        self.expect_failure("writer-source-drift")

    def test_parent_and_git_paths_are_rejected(self):
        for value in ("../outside.txt", "main/../outside.txt", ".GIT/config", "main//a.txt"):
            with self.subTest(path=value):
                self.operations[0]["paths"] = [value]
                self.expect_failure("invalid-path")

    def test_hardlink_is_rejected_before_read(self):
        alias = self.root / "main/hardlink.txt"
        os.link(self.root / "main/a.txt", alias)
        self.operations[0]["paths"] = ["main/hardlink.txt"]
        self.expect_failure("hardlink-path")

    def test_reparse_parent_is_rejected_before_read(self):
        alias = self.root / "linked"
        if os.name == "nt":
            code = "New-Item -ItemType Junction -Path '%s' -Target '%s' -ErrorAction Stop | Out-Null" % (
                str(alias).replace("'", "''"), str(self.root / "main").replace("'", "''"))
            made = subprocess.run(["powershell", "-NoProfile", "-Command", code], capture_output=True)
            self.assertEqual(made.returncode, 0, "fixture junction creation failed")
        else:
            alias.symlink_to(self.root / "main", target_is_directory=True)
        self.operations[0]["paths"] = ["linked/a.txt"]
        self.expect_failure("reparse-path")

    def test_missing_receipt_or_admission_never_passes(self):
        original = copy.deepcopy(self.operations[0])
        self.operations[0].pop("guardRef")
        result, report = self.invoke()
        self.assertEqual(result.returncode, 2, report)
        self.operations[0] = original
        self.events.pop(0)
        result, report = self.invoke()
        self.assertEqual(result.returncode, 2, report)

    def test_boolean_exit_is_not_numeric_success(self):
        self.operations[0]["guardExitCode"] = False
        result, report = self.invoke()
        self.assertEqual(result.returncode, 2, report)
        self.operations[0]["guardExitCode"] = 0
        self.events[-1]["detail"]["exitCode"] = False
        result, report = self.invoke()
        self.assertEqual(result.returncode, 2, report)

    def test_changed_guard_and_rejected_receipt_fail(self):
        receipt = self.root / self.operations[0]["guardRef"]
        self.write_json(receipt, {"allowed": False, "operation": "worktree-edit", "repositoryWideHold": False})
        self.expect_failure("guard-receipt-drift")
        self.operations[0]["guardSha256"] = sha(receipt.read_bytes())
        self.expect_failure("guard-receipt-rejected")

    def test_missing_revision_or_symbol_never_passes(self):
        self.revision = "0" * 40
        result, report = self.invoke()
        self.assertEqual(result.returncode, 2, report)
        self.revision = "UNBORN"
        self.writers[0]["symbol"] = "missing_apply"
        result, report = self.invoke()
        self.assertEqual(result.returncode, 2, report)

    def test_missing_postimage_is_observed_drift(self):
        (self.root / "main/a.txt").unlink()
        self.expect_failure("postimage-drift")

    def test_replaced_hardlink_is_rejected_before_content_read(self):
        self.save()
        relative = self.operations[0]["guardRef"]
        target = self.root / relative
        secret = self.root / ".env.synthetic-private"
        secret.write_bytes(b"SYNTHETIC_PRIVATE_SENTINEL")
        reader = auditor.EvidenceReader(self.root)
        original_path, original_open = reader.path, Path.open
        consumed, swapped = [], []

        def replace_after_validation(value):
            result = original_path(value)
            if value == relative and not swapped:
                target.unlink()
                os.link(secret, target)
                swapped.append(True)
            return result

        class Tracked:
            def __init__(self, stream): self.stream = stream
            def __enter__(self): return self
            def __exit__(self, *args): return self.stream.__exit__(*args)
            def fileno(self): return self.stream.fileno()
            def read(self, *args):
                consumed.append(True)
                return self.stream.read(*args)

        def tracked_open(path, *args, **kwargs):
            return Tracked(original_open(path, *args, **kwargs))

        with patch.object(reader, "path", side_effect=replace_after_validation), patch.object(Path, "open", tracked_open):
            with self.assertRaises(auditor.EvidenceError):
                reader.read(relative)
        self.assertEqual(consumed, [], "protected alias content was consumed before rejection")

    def test_guard_hash_and_parse_use_identical_captured_bytes(self):
        denied = json.dumps({"allowed": False, "operation": "worktree-edit", "repositoryWideHold": False}).encode()
        self.operations[0]["guardSha256"] = sha(denied)
        self.save()
        original_read = auditor.EvidenceReader.read
        reads = []
        reference = self.operations[0]["guardRef"]

        def alternating(reader, relative):
            if relative == reference:
                reads.append(True)
                if len(reads) == 1:
                    return denied
            return original_read(reader, relative)

        with patch.object(auditor.EvidenceReader, "read", alternating):
            report = auditor.audit(self.root, RUN)
        self.assertNotEqual(report["status"], "PASS", report)

    def test_datetime_overflow_is_json_unknown(self):
        self.operations[0]["startedAtUtc"] = "9999-12-31T23:59:59-01:00"
        result, report = self.invoke()
        self.assertEqual(result.returncode, 2, report)
        self.assertEqual(report["status"], "UNKNOWN")

    def test_expiry_overflow_is_json_unknown(self):
        admitted, released = "9999-12-31T23:59:00+00:00", "9999-12-31T23:59:10+00:00"
        self.intents[0].update(admittedAtUtc=admitted, endedAtUtc=released)
        self.events[0]["atUtc"], self.events[1]["atUtc"] = admitted, released
        self.operations[0].update(guardAtUtc="9999-12-31T23:59:01+00:00",
                                  startedAtUtc="9999-12-31T23:59:02+00:00",
                                  endedAtUtc="9999-12-31T23:59:03+00:00")
        result, report = self.invoke()
        self.assertEqual(result.returncode, 2, report)
        self.assertEqual(report["status"], "UNKNOWN")


class _ProbeHandler(http.server.BaseHTTPRequestHandler):
    """Fixture SSE endpoint; mode is chosen by server.probe_mode."""

    def log_message(self, *args):
        pass

    def do_GET(self):
        mode = getattr(self.server, "probe_mode", "pass")
        if mode == "status":
            self.send_response(405)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if mode == "silent-close":
            return
        if mode == "stall":
            self.server.probe_hold.wait(10)
            return
        if mode == "flood":
            self.wfile.write(b"x" * 8192)
            self.wfile.flush()
            return
        self.wfile.write(b"event: tick\ndata: probe-ok\n\n")
        self.wfile.flush()


class LiveStreamProbeTests(unittest.TestCase):
    """Mock SSE servers exercise the live-probe mode without external APIs."""

    def serve(self, mode):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _ProbeHandler)
        server.daemon_threads = True
        server.probe_mode = mode
        server.probe_hold = threading.Event()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.probe_hold.set)
        return "http://127.0.0.1:%d/chat/stream" % server.server_address[1]

    def test_healthy_stream_passes_with_latency_fields(self):
        report = auditor.probe_live_stream(self.serve("pass"), timeout_sec=3.0)
        self.assertEqual(report["status"], "PASS", report)
        self.assertIsNone(report["causeCode"])
        self.assertEqual(report["httpStatus"], 200)
        self.assertIsNotNone(report["firstByteMs"])
        self.assertIsNotNone(report["firstEventMs"])
        self.assertGreaterEqual(report["events"], 1)

    def test_cli_probe_flag_emits_json_pass(self):
        result = subprocess.run([sys.executable, "-B", str(AUDITOR), "--probe-live-stream",
                                 "--stream-url", self.serve("pass"), "--timeout-sec", "3"],
                                capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["schema"], auditor.STREAM_SCHEMA)
        self.assertEqual(report["status"], "PASS")

    def test_peer_close_before_first_event_is_disconnect(self):
        report = auditor.probe_live_stream(self.serve("silent-close"), timeout_sec=3.0)
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["causeCode"], "DISCONNECT")
        self.assertIs(report["endedByPeer"], True)

    def test_refused_connection_is_disconnect(self):
        refused = urllib.error.URLError(ConnectionRefusedError(10061, "actively refused"))
        with patch.object(auditor.urllib.request, "urlopen", side_effect=refused):
            report = auditor.probe_live_stream("http://127.0.0.1:1/chat/stream",
                                               timeout_sec=2.0)
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["causeCode"], "DISCONNECT")

    def test_connect_timeout_is_timeout_not_disconnect(self):
        with patch.object(auditor.urllib.request, "urlopen",
                          side_effect=urllib.error.URLError(TimeoutError("timed out"))):
            report = auditor.probe_live_stream("http://127.0.0.1:1/chat/stream",
                                               timeout_sec=2.0)
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["causeCode"], "TIMEOUT")

    def test_stalled_stream_is_timeout(self):
        report = auditor.probe_live_stream(self.serve("stall"), timeout_sec=0.5)
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["causeCode"], "TIMEOUT")

    def test_unchecked_buffer_is_buffer_full(self):
        report = auditor.probe_live_stream(self.serve("flood"), timeout_sec=3.0, max_buffer=1024)
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["causeCode"], "BUFFER_FULL")

    def test_non_streaming_status_is_http_status(self):
        report = auditor.probe_live_stream(self.serve("status"), timeout_sec=3.0)
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["causeCode"], "HTTP_STATUS")
        self.assertEqual(report["httpStatus"], 405)

    def test_probe_failure_maps_to_cli_exit_one(self):
        result = subprocess.run([sys.executable, "-B", str(AUDITOR), "--probe-live-stream",
                                 "--stream-url", self.serve("status"), "--timeout-sec", "3"],
                                capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(json.loads(result.stdout)["causeCode"], "HTTP_STATUS")


if __name__ == "__main__":
    unittest.main()
