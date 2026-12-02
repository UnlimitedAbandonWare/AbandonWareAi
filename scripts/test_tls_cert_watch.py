import contextlib
import io
import json
from pathlib import Path
import tempfile
import ssl
import os
import shutil
import subprocess
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone

from scripts import tls_cert_watch as watch


class TlsWatchTests(unittest.TestCase):
    now = datetime(2026, 10, 11, tzinfo=timezone.utc)

    def certificate(self, days=90, fingerprint="a"):
        return {"issuer": "Synthetic CA", "validFromUtc": watch.utc_text(self.now - timedelta(days=10)),
                "expiresAtUtc": watch.utc_text(self.now + timedelta(days=days)),
                "fingerprintSha256": fingerprint, "trustVerified": True}

    def test_thresholds(self):
        for days, code in ((90, 0), (30, 0), (21, 1), (20.99, 1), (7, 1), (6.99, 2), (0, 2), (-1, 2)):
            with self.subTest(days=days):
                self.assertEqual(code, watch.evaluate(self.certificate(days), self.now)["exitCode"])

    def test_due_is_not_proof_of_stuck_without_history(self):
        result = watch.evaluate(self.certificate(25), self.now)
        self.assertEqual("DUE_UNCONFIRMED", result["renewalStatus"])
        self.assertIsNone(result["lastRenewalObservedAtUtc"])

    def test_same_certificate_after_due_is_stuck(self):
        previous = {"fingerprintSha256": "a", "firstSeenUtc": watch.utc_text(self.now - timedelta(days=40))}
        result = watch.evaluate(self.certificate(25), self.now, previous=previous)
        self.assertEqual("RENEWAL_STUCK", result["reasonCode"])

    def test_renewal_grace_period(self):
        previous = {"fingerprintSha256": "a", "firstSeenUtc": watch.utc_text(self.now - timedelta(days=10))}
        self.assertEqual("DUE_UNCONFIRMED", watch.evaluate(self.certificate(29.9), self.now, previous=previous)["renewalStatus"])

    def test_fresh_baseline_after_due_is_not_immediately_stuck(self):
        previous = {"fingerprintSha256": "a", "firstSeenUtc": watch.utc_text(self.now - timedelta(minutes=1))}
        self.assertEqual("DUE_UNCONFIRMED", watch.evaluate(self.certificate(25), self.now, previous=previous)["renewalStatus"])

    def test_trust_handshake_transport_failure_is_unknown(self):
        from unittest.mock import MagicMock
        context = MagicMock()
        first = MagicMock()
        first.wrap_socket.return_value.__enter__.return_value.getpeercert.return_value = b"fixture"
        with patch.object(watch.ssl, "SSLContext", return_value=first), patch.object(watch, "decode_der", return_value=self.certificate()), \
             patch.object(watch.socket, "create_connection", side_effect=[context, TimeoutError()]), \
             patch.object(watch.ssl, "create_default_context", return_value=MagicMock()):
            with self.assertRaises(TimeoutError):
                watch.inspect_tls("test.example", 443, None, 1)

    def test_new_certificate_clears_stuck_and_records_observation(self):
        previous = {"fingerprintSha256": "b", "firstSeenUtc": watch.utc_text(self.now - timedelta(days=40))}
        result = watch.evaluate(self.certificate(), self.now, previous=previous)
        self.assertEqual("NOT_DUE", result["renewalStatus"])
        self.assertEqual(watch.utc_text(self.now), result["lastRenewalObservedAtUtc"])

    def test_manual_does_not_claim_automatic_renewal(self):
        result = watch.evaluate(self.certificate(25), self.now, automatic=False)
        self.assertEqual(0, result["exitCode"])
        self.assertEqual("NOT_AUTOMATED", result["renewalStatus"])

    def test_untrusted_and_future_certificates_fail(self):
        cert = self.certificate()
        cert["trustVerified"] = False
        self.assertEqual(2, watch.evaluate(cert, self.now)["exitCode"])
        cert["trustVerified"] = True
        cert["validFromUtc"] = watch.utc_text(self.now + timedelta(days=1))
        self.assertEqual("CERTIFICATE_NOT_YET_VALID", watch.evaluate(cert, self.now)["reasonCode"])

    def invoke(self, args, certificate=None):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch.object(watch, "inspect_tls", return_value=certificate or self.certificate()):
            code = watch.main(args + ["--json"])
        self.assertEqual(1, len(output.getvalue().splitlines()))
        return code, json.loads(output.getvalue())

    def test_read_only_creates_no_file(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "watch.json"
            self.invoke(["--state-file", str(state), "--read-only"])
            self.assertFalse(state.exists())

    def test_record_and_read_only_preserve_history(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "watch.json"
            self.invoke(["--state-file", str(state)])
            before = state.read_bytes()
            self.invoke(["--state-file", str(state), "--read-only"])
            self.assertEqual(before, state.read_bytes())

    def test_corrupt_history_is_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "watch.json"
            state.write_text("broken", encoding="utf8")
            code, result = self.invoke(["--state-file", str(state)])
            self.assertEqual(3, code)
            self.assertEqual("TLS_OBSERVATION_UNAVAILABLE", result["reasonCode"])
            self.assertEqual("broken", state.read_text())

    def test_history_for_other_domain_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "watch.json"
            self.invoke(["--state-file", str(state)])
            code, _ = self.invoke(["--state-file", str(state), "--domain", "different.test"])
            self.assertEqual(3, code)

    def test_incomplete_or_mistyped_history_is_unknown_without_write(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "watch.json"
            for fields in ({"firstSeenUtc": watch.utc_text(self.now)},
                           {"firstSeenUtc": 123, "fingerprintSha256": "a"},
                           {"firstSeenUtc": watch.utc_text(self.now), "fingerprintSha256": "a", "lastRenewalObservedAtUtc": 42}):
                state.write_text(json.dumps(dict(fields, domain="abandonwareai.kro.kr", port=443)))
                before = state.read_bytes()
                code, result = self.invoke(["--state-file", str(state)])
                self.assertEqual(3, code)
                self.assertEqual("UNKNOWN", result["level"])
                self.assertEqual(before, state.read_bytes())

    def test_refuses_certificate_storage_or_non_json_output(self):
        with tempfile.TemporaryDirectory() as folder:
            for suffix in ("Caddy/watch.json", "leaf.crt", "private.key"):
                code, _ = self.invoke(["--state-file", str(Path(folder) / suffix)])
                self.assertEqual(3, code)

    def test_transport_error_is_unknown_and_redacted(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch.object(watch, "inspect_tls", side_effect=OSError("sensitive detail")):
            code = watch.main(["--json"])
        self.assertEqual(3, code)
        self.assertNotIn("sensitive", output.getvalue())


@unittest.skipUnless(os.name == "nt", "Windows BAT integration")
class BatTlsContractTests(unittest.TestCase):
    def run_bat(self, name, debug_exit, tls_exit, json_mode):
        with tempfile.TemporaryDirectory(prefix="awx-tls-bat-") as folder:
            root = Path(folder)
            (root / "scripts").mkdir()
            shutil.copyfile(Path(__file__).resolve().parents[1] / name, root / name)
            (root / "scripts/debug_rag_stack.ps1").write_text(
                "param([string]$Role,[string]$Action,[switch]$WithCompile,[switch]$JsonStdout)\n"
                "Write-Output '{\"fixture\":true}'; exit ([int]$env:TLS_TEST_DEBUG_EXIT)\n")
            (root / "scripts/domain_optional_https.ps1").write_text(
                "param([string]$Mode,[switch]$CheckCertificate)\n"
                "Write-Output '[TLS] issuer=Synthetic-CA remainingDays=90'; exit ([int]$env:TLS_TEST_CERT_EXIT)\n")
            env = dict(os.environ, TLS_TEST_DEBUG_EXIT=str(debug_exit), TLS_TEST_CERT_EXIT=str(tls_exit), AWX_RAG_NO_PAUSE="1")
            for key in ("AWX_RAG_JSON", "AWX_AGENT", "CI"):
                env.pop(key, None)
            if json_mode:
                env["AWX_RAG_JSON"] = "1"
            result = subprocess.run(["cmd.exe", "/d", "/c", str(root / name)], cwd=root, env=env,
                                    text=True, capture_output=True, timeout=30)
            if json_mode:
                self.assertEqual({"fixture": True}, json.loads(result.stdout))
                self.assertIn("issuer=Synthetic-CA", result.stderr)
            else:
                self.assertIn("issuer=Synthetic-CA", result.stdout)
            return result.returncode

    def test_status_preserves_exit_and_single_json(self):
        self.assertEqual(3, self.run_bat("Status-RAG.bat", 3, 2, True))

    def test_verify_combines_certificate_failure(self):
        self.assertEqual(6, self.run_bat("Verify-RAG.bat", 0, 2, True))
        self.assertEqual(6, self.run_bat("Verify-RAG.bat", 0, 3, True))

    def test_verify_preserves_existing_failure(self):
        self.assertEqual(3, self.run_bat("Verify-RAG.bat", 3, 2, True))

    def test_success_and_visible_status(self):
        self.assertEqual(0, self.run_bat("Verify-RAG.bat", 0, 0, False))
        self.assertEqual(0, self.run_bat("Status-RAG.bat", 0, 0, False))


if __name__ == "__main__":
    unittest.main()
