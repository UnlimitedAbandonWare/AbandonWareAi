"""Focused offline tests; fixtures contain synthetic source text and metadata."""
import hashlib
import importlib
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

target = importlib.import_module(os.environ.get(
    "EVIDENCE_COLLECTOR_TARGET", "runtime_evidence_summary"))
HERE = Path(__file__).resolve().parent
NOW = "2026-10-27T11:00:00+00:00"
OBSERVED = "2026-10-27T08:42:24.662032+00:00"
REPORT = "2026-10-27T08:45:11.513433+00:00"
SOURCE = "main/resources/static/assets/display/index.html"
MANIFEST = "data/agent-handoff/fixture/FINAL-MANIFEST.json"
SERVED = "data/agent-handoff/fixture/served.json"
IDENTITY = "data/agent-handoff/fixture/identity.json"


def sha(data):
    return hashlib.sha256(data).hexdigest()


class EvidenceContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="evidence-test-", dir=HERE)
        self.root = Path(self.tmp.name).resolve()
        self.root.relative_to(HERE)
        self.addCleanup(self.tmp.cleanup)
        self.body = b"<p>synthetic</p>\r\n"
        self.put(SOURCE, self.body)
        self.manifest = {
            "atUtc": REPORT,
            "status": "CANONICAL_EXACT05_INSTALLED_FOCUSED_PASS_LIVE_NOT_CURRENT",
            "sourceSetDigestSha256": "c5063a04595e19cc3fd820ac52bf87796726a0f5e9854581c325a219f3d1716a",
            "files": [{"path": SOURCE, "installedSha256": sha(self.body)}],
            "postInstallTestReceipts": [{"path": "not-read.json", "sha256": "1" * 64}],
            "limitations": {"wholeJavaAndSpringCompile": "NOT_RUN",
                            "loadedJavaIdentity": "NOT_PROVEN",
                            "mainChatLive": "NOT_RUN", "physicalGlasses": "NOT_RUN"}}
        self.served = {"atUtc": OBSERVED, "servedAssetReads": [{
            "canonicalPath": SOURCE, "servedRawSha256": sha(b"OLD\n"),
            "servedLfSha256": sha(b"OLD\n"), "httpStatus": 200}]}
        self.identity = {"atUtc": "2026-10-27T10:06:29.941708+00:00", "files": [{
            "path": SOURCE, "actual": sha(self.body), "buildExists": True,
            "buildOlderThanSource": True, "buildModifiedUtc": "2026-10-27T00:05:21+00:00"}]}
        self.flush()

    def put(self, rel, data):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def flush(self):
        for rel, obj in [(MANIFEST, self.manifest), (SERVED, self.served),
                         (IDENTITY, self.identity)]:
            self.put(rel, json.dumps(obj).encode())

    def run_collect(self, **kwargs):
        return target.collect(self.root, MANIFEST, **kwargs, now=NOW)

    def test_recorded_pass_does_not_grant_live_completion(self):
        self.assertFalse(self.run_collect(served=SERVED)["liveCompletionEligible"])

    def test_current_source_is_separate_from_recorded_served_and_unknown_java(self):
        r = self.run_collect(served=SERVED)
        self.assertEqual(r["source"]["status"], "MATCH")
        self.assertEqual(r["served"]["status"], "RECORDED_MISMATCH")
        self.assertEqual(r["loadedJava"]["status"], "NOT_PROVEN")

    def test_observation_time_is_never_report_or_collection_time(self):
        r = self.run_collect(served=SERVED)
        self.assertEqual(r["served"]["observedAtUtc"], OBSERVED)
        self.assertEqual(r["source"]["observedAtUtc"], NOW)
        self.assertEqual(r["immutableEvidence"]["recordedAtUtc"], REPORT)
        self.assertIsNone(r["actualChrome"]["lastVerifiedAtUtc"])

    def test_raw_and_lf_hashes_are_distinct(self):
        self.served["servedAssetReads"][0].update(
            servedRawSha256=sha(self.body.replace(b"\r\n", b"\n")),
            servedLfSha256=sha(self.body.replace(b"\r\n", b"\n")))
        self.flush()
        r = self.run_collect(served=SERVED)
        self.assertEqual(r["served"]["rawMatches"], 0)
        self.assertEqual(r["served"]["lfMatches"], 1)
        self.assertEqual(r["served"]["status"], "RECORDED_LF_MATCH")
        self.assertFalse(r["liveCompletionEligible"])

    def test_source_drift_is_visible_and_does_not_use_old_hash_as_current(self):
        self.put(SOURCE, b"changed\n")
        r = self.run_collect(served=SERVED)
        self.assertEqual(r["source"]["status"], "DRIFT")
        self.assertEqual(r["source"]["matches"], 0)
        self.assertNotEqual(r["source"]["files"][0]["rawSha256"], sha(self.body))

    def test_missing_source_is_not_a_pass(self):
        (self.root / SOURCE).unlink()
        r = self.run_collect()
        self.assertEqual(r["source"]["status"], "DRIFT")
        self.assertEqual(r["source"]["files"][0]["status"], "MISSING")

    def test_existing_identity_record_cannot_prove_loaded_java(self):
        r = self.run_collect(identity=IDENTITY)
        self.assertEqual(r["build"]["status"], "RECORDED_STALE_OR_MISSING")
        self.assertEqual(r["build"]["olderThanSource"], 1)
        self.assertEqual(r["loadedJava"]["status"], "NOT_PROVEN")

    def test_missing_build_and_browser_inputs_remain_not_run(self):
        r = self.run_collect()
        for key in ("build", "actualChrome", "virtualFixture", "physicalGlasses"):
            self.assertEqual(r[key]["status"], "NOT_RUN")
            self.assertIsNone(r[key]["lastVerifiedAtUtc"])

    def test_unbound_build_record_is_not_counted(self):
        self.identity["files"][0]["actual"] = "0" * 64
        self.flush()
        r = self.run_collect(identity=IDENTITY)
        self.assertEqual(r["build"]["status"], "RECORDED_UNBOUND")
        self.assertEqual(r["build"]["boundFiles"], 0)

    def test_no_secret_or_error_body_is_echoed(self):
        sentinel = "SENSITIVE_FIXTURE_SHOULD_NEVER_APPEAR"
        self.manifest["status"] = sentinel
        self.manifest["limitations"]["mainChatLive"] = sentinel
        self.manifest["errorBody"] = sentinel
        self.flush()
        self.assertNotIn(sentinel, json.dumps(self.run_collect()))

    def test_secret_path_is_rejected_before_read(self):
        self.manifest["files"][0]["path"] = ".env"
        self.flush()
        with self.assertRaises(target.EvidenceError) as cm:
            self.run_collect()
        self.assertEqual(cm.exception.code, "PATH_NOT_ALLOWED")

    def test_dependency_path_is_rejected_before_read(self):
        self.manifest["files"][0]["path"] = ".gradle/caches/dependency.jar"
        self.flush()
        with self.assertRaises(target.EvidenceError):
            self.run_collect()

    def test_traversal_is_rejected(self):
        self.manifest["files"][0]["path"] = "main/java/../../../outside.java"
        self.flush()
        with self.assertRaises(target.EvidenceError):
            self.run_collect()

    def test_duplicate_source_is_rejected(self):
        self.manifest["files"].append(self.manifest["files"][0].copy())
        self.flush()
        with self.assertRaises(target.EvidenceError) as cm:
            self.run_collect()
        self.assertEqual(cm.exception.code, "DUPLICATE_SOURCE")

    def test_size_budget_is_enforced(self):
        self.put(MANIFEST, b" " * (target.JSON_LIMIT + 1))
        with self.assertRaises(target.EvidenceError) as cm:
            self.run_collect()
        self.assertEqual(cm.exception.code, "INPUT_TOO_LARGE")

    def test_denied_read_stops_without_later_reads_or_error_body(self):
        real = Path.open
        attempted = []
        def deny(path, *args, **kwargs):
            attempted.append(path.relative_to(self.root).as_posix())
            if path == self.root / SOURCE:
                raise PermissionError("PRIVATE_ERROR_BODY")
            return real(path, *args, **kwargs)
        with patch.object(Path, "open", deny):
            with self.assertRaises(target.EvidenceError) as cm:
                self.run_collect(served=SERVED, identity=IDENTITY)
        self.assertEqual(cm.exception.code, "READ_DENIED")
        self.assertEqual(attempted, [MANIFEST, SOURCE])
        self.assertNotIn("PRIVATE_ERROR_BODY", str(cm.exception))

    def test_no_receipt_log_build_or_network_discovery(self):
        r = self.run_collect()
        self.assertEqual(r["reads"]["files"], 2)
        self.assertEqual(r["immutableEvidence"]["recordedTestReceiptCount"], 1)
        self.assertEqual(r["immutableEvidence"]["productSuitesRerun"], 0)
        self.assertEqual(r, self.run_collect())

    def test_future_observation_timestamp_is_rejected(self):
        self.served["atUtc"] = "2099-01-01T00:00:00Z"
        self.flush()
        with self.assertRaises(target.EvidenceError) as cm:
            self.run_collect(served=SERVED)
        self.assertEqual(cm.exception.code, "INVALID_TIMESTAMP")

    def test_missing_observation_timestamp_is_not_inferred(self):
        del self.served["atUtc"]
        self.flush()
        r = self.run_collect(served=SERVED)
        self.assertEqual(r["served"]["status"], "RECORDED_WITHOUT_TIMESTAMP")
        self.assertIsNone(r["served"]["observedAtUtc"])

    def test_mismatch_has_no_last_successful_verification_timestamp(self):
        r = self.run_collect(served=SERVED)
        self.assertIsNone(r["served"]["lastVerifiedAtUtc"])

    def test_unknown_asset_is_not_silently_dropped_from_recorded_match(self):
        self.served["servedAssetReads"][0].update(
            servedRawSha256=sha(self.body), servedLfSha256=sha(self.body.replace(b"\r\n", b"\n")))
        self.served["servedAssetReads"].append({
            "canonicalPath": "main/resources/static/assets/display/other.js", "httpStatus": 200,
            "servedRawSha256": "1" * 64, "servedLfSha256": "1" * 64})
        self.flush()
        r = self.run_collect(served=SERVED)
        self.assertEqual(r["served"]["status"], "RECORDED_INCOMPLETE")
        self.assertIsNone(r["served"]["lastVerifiedAtUtc"])

    def test_windows_case_alias_cannot_duplicate_source_count(self):
        other = self.manifest["files"][0].copy()
        other["path"] = "main/resources/static/assets/display/INDEX.html"
        self.manifest["files"].append(other)
        self.flush()
        with self.assertRaises(target.EvidenceError) as cm:
            self.run_collect()
        self.assertEqual(cm.exception.code, "DUPLICATE_SOURCE")

    def test_duplicate_asset_cannot_inflate_match_count(self):
        self.served["servedAssetReads"].append(self.served["servedAssetReads"][0].copy())
        self.flush()
        with self.assertRaises(target.EvidenceError) as cm:
            self.run_collect(served=SERVED)
        self.assertEqual(cm.exception.code, "DUPLICATE_ASSET")

    def assert_cli_error(self, code):
        output = io.StringIO()
        argv = ["summary", "--root", str(self.root), "--manifest", MANIFEST]
        with patch("sys.argv", argv), redirect_stdout(output):
            self.assertEqual(target.main(), 2)
        self.assertEqual(json.loads(output.getvalue()), {
            "status": "HOLD", "reasonCode": code, "liveCompletionEligible": False})

    def test_deep_json_has_safe_invalid_json_reason(self):
        self.put(MANIFEST, b'{"nested":' + b'[' * 1500 + b'0' + b']' * 1500 + b'}')
        with self.assertRaises(target.EvidenceError) as cm:
            self.run_collect()
        self.assertEqual(cm.exception.code, "INVALID_JSON")
        self.assert_cli_error("INVALID_JSON")

    def test_embedded_nul_is_rejected_before_filesystem_call(self):
        self.manifest["files"][0]["path"] = "main/java/synthetic\x00.java"
        self.flush()
        original = Path.lstat
        attempted = []
        def checked(path, *args, **kwargs):
            attempted.append(str(path))
            self.assertNotIn("\x00", str(path))
            return original(path, *args, **kwargs)
        with patch.object(Path, "lstat", checked):
            with self.assertRaises(target.EvidenceError) as cm:
                self.run_collect()
            self.assertEqual(cm.exception.code, "PATH_NOT_ALLOWED")
            self.assert_cli_error("PATH_NOT_ALLOWED")
        self.assertTrue(attempted)
        self.assertFalse(any("synthetic" in p for p in attempted))

    def test_duplicate_identity_cannot_inflate_unique_coverage(self):
        first, second = "main/java/FixtureOne.java", "main/java/FixtureTwo.java"
        b1, b2 = b"class FixtureOne {}\n", b"class FixtureTwo {}\n"
        self.put(first, b1)
        self.put(second, b2)
        self.manifest["files"] = [{"path": first, "installedSha256": sha(b1)},
                                  {"path": second, "installedSha256": sha(b2)}]
        row = {"path": first, "actual": sha(b1), "buildExists": True,
               "buildOlderThanSource": False}
        self.identity = {"atUtc": OBSERVED, "files": [row, row.copy()]}
        self.flush()
        r = self.run_collect(identity=IDENTITY)
        self.assertEqual(r["build"]["boundFiles"], 1)
        self.assertEqual(r["build"]["status"], "RECORDED_UNBOUND")
        self.assertFalse(r["liveCompletionEligible"])

    def test_deduplication_preserves_stale_observation(self):
        older = self.identity["files"][0].copy()
        newer = older.copy()
        newer["buildOlderThanSource"] = False
        self.identity["files"] = [older, newer, older.copy()]
        self.flush()
        build = self.run_collect(identity=IDENTITY)["build"]
        self.assertEqual(build["boundFiles"], 1)
        self.assertEqual(build["olderThanSource"], 1)
        self.assertEqual(build["status"], "RECORDED_STALE_OR_MISSING")

    def test_internal_programming_error_is_not_hidden_as_hold(self):
        argv = ["summary", "--root", str(self.root), "--manifest", MANIFEST]
        with patch("sys.argv", argv), patch.object(target, "collect", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                target.main()


if __name__ == "__main__":
    unittest.main()
