"""Real candidate module, TempDir fake grants, no live OAuth/network/ACL change."""
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from types import SimpleNamespace

SCRIPT = Path(__file__).with_name("chatgpt_oauth_flow.py")
sys.path.insert(0, str(SCRIPT.parent))
SPEC = importlib.util.spec_from_file_location("oauth_savegate_candidate", SCRIPT)
F = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(F)


def fake_document():
    return dict(schemaVersion="awx.chatgpt-oauth.v1", client_id="synthetic-client",
        access_token="synthetic-access", refresh_token="synthetic-original",
        token_type="Bearer", scope="chatgpt.tokens.use.direct", expires_at=100)


def worker(root, name):
    """Only spawned by this suite; never accept a non-synthetic fixture root."""
    root = Path(root)
    if not (root / "synthetic-only.marker").is_file():
        return 91
    original = F.load_credentials(root)
    if original.get("client_id") != "synthetic-client":
        return 92
    (root / ("ready-" + name)).touch()
    deadline = time.monotonic() + 10
    while not (root / "go").exists():
        if time.monotonic() >= deadline:
            return 93
        time.sleep(.01)

    def fake_http(method, url, headers=None, form=None, **kwargs):
        receipt = dict(worker=name, usedOriginalGrant=form["refresh_token"] == "synthetic-original",
            usedReplacement=form["refresh_token"].startswith("synthetic-rotated-"),
            started=time.monotonic())
        (root / ("exchange-" + name + ".json")).write_text(json.dumps(receipt), encoding="utf-8")
        time.sleep(.2)  # Force overlap of the real refresh control flow without a lock.
        receipt["ended"] = time.monotonic()
        (root / ("exchange-" + name + ".json")).write_text(json.dumps(receipt), encoding="utf-8")
        return 200, {}, dict(access_token="synthetic-access-" + name,
            refresh_token="synthetic-rotated-" + name, expires_in=3600,
            token_type="Bearer", scope="chatgpt.tokens.use.direct")
    try:
        F._refresh(root, original, fake_http, 1000)
        result = {"ok": True}
    except Exception as error:
        result = {"ok": False, "errorType": type(error).__name__}
    (root / ("result-" + name + ".json")).write_text(json.dumps(result), encoding="utf-8")
    return 0 if result["ok"] else 94


class RefreshSaveGateContractTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / ".secrets").mkdir()
        self.path = F.cred_file(self.root)
        self.path.write_text(json.dumps(fake_document()), encoding="utf-8")

    @unittest.skipUnless(os.name == "nt", "Windows descriptor precheck")
    def test_save_gate_mismatch_prevents_exchange_and_keeps_grant(self):
        before = self.path.read_bytes()
        calls = []
        def descriptors(path):
            return b"existing-owner" if Path(path) == self.path else b"different-owner"
        with mock.patch.object(F, "_windows_file_security", side_effect=descriptors):
            with self.assertRaises(F.FlowError) as caught:
                F._refresh(self.root, fake_document(), lambda *a, **k: calls.append(1), 1000)
        self.assertEqual(caught.exception.code, 3)
        self.assertEqual(calls, [], "refused storage must not consume a grant")
        self.assertEqual(self.path.read_bytes(), before)

    def test_matching_storage_persists_rotated_grant(self):
        attempts = []
        def fake_http(*args, **kwargs):
            attempts.append(1)
            return 200, {}, dict(access_token="synthetic-new-access",
                refresh_token="synthetic-new-refresh", expires_in=3600)
        F._refresh(self.root, fake_document(), fake_http, 1000)
        stored = F.load_credentials(self.root)
        self.assertEqual(len(attempts), 1)
        self.assertTrue(stored["refresh_token"] == "synthetic-new-refresh")
        self.assertTrue(stored["access_token"] == "synthetic-new-access")

    def test_readonly_save_gate_refuses_before_exchange(self):
        before = self.path.read_bytes()
        attempts = []
        original_stat = F._storage_stat

        def readonly_stat(path):
            result = original_stat(path)
            if Path(path) == self.path and result is not None:
                fields = {key: getattr(result, key) for key in dir(result) if key.startswith("st_")}
                fields["st_mode"] &= ~stat.S_IWUSR
                return SimpleNamespace(**fields)
            return result

        def fake_http(*args, **kwargs):
            attempts.append(1)
            return 200, {}, {"access_token": "synthetic-new", "refresh_token": "synthetic-rotated"}

        with mock.patch.object(F, "_storage_stat", side_effect=readonly_stat):
            try:
                F._refresh(self.root, fake_document(), fake_http, 1000)
            except (F.FlowError, PermissionError):
                pass
            else:
                self.fail("read-only storage was accepted")
        self.assertEqual(attempts, [], "known read-only save failure consumed a grant")
        self.assertEqual(self.path.read_bytes(), before)

    def test_lock_open_denial_is_typed_and_never_exchanges(self):
        attempts = []
        observed = None
        with mock.patch.object(F.os, "open", side_effect=PermissionError("synthetic lock denial")):
            try:
                F._refresh(self.root, fake_document(), lambda *a, **k: attempts.append(1), 1000)
            except Exception as error:
                observed = error
        self.assertIsInstance(observed, F.FlowError, "lock failure lost the refresh exit contract")
        self.assertEqual(observed.code, 3)
        self.assertEqual(observed.reason_code, "storage_blocked")
        self.assertFalse(observed.retryable)
        self.assertEqual(attempts, [])

    def test_two_processes_serialize_and_use_latest_replacement(self):
        (self.root / "synthetic-only.marker").touch()
        processes = []
        try:
            for name in ("a", "b"):
                processes.append(subprocess.Popen([sys.executable, "-B", str(Path(__file__)),
                    "--synthetic-worker", str(self.root), name], stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE))
            deadline = time.monotonic() + 10
            while not all((self.root / ("ready-" + name)).exists() for name in ("a", "b")):
                self.assertTrue(time.monotonic() < deadline, "synthetic workers did not initialize")
                time.sleep(.01)
            (self.root / "go").touch()
            for process in processes:
                process.communicate(timeout=15)
            receipts = [json.loads((self.root / ("exchange-" + n + ".json")).read_text()) for n in ("a", "b")]
            self.assertEqual(sum(r["usedOriginalGrant"] for r in receipts), 1,
                             "two refreshes submitted the same stale grant")
            self.assertEqual(sum(r["usedReplacement"] for r in receipts), 1)
            receipts.sort(key=lambda row: row["started"])
            self.assertLessEqual(receipts[0]["ended"], receipts[1]["started"],
                                 "refresh exchange/save regions overlap")
            self.assertTrue(all(p.returncode == 0 for p in processes), "synthetic refresh failed")
            stored = F.load_credentials(self.root)
            self.assertTrue(stored["refresh_token"] == "synthetic-rotated-" + receipts[-1]["worker"],
                            "latest replacement was lost")
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.communicate(timeout=5)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--synthetic-worker":
        sys.exit(worker(sys.argv[2], sys.argv[3]))
    unittest.main(verbosity=2)
