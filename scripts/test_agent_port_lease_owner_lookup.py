import contextlib
import io
import json
import socket
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import agent_port_lease as port_lease


class PortOwnerLookupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.tool = port_lease.AgentPortLease(self.root)
        self.port = 25491

    def write_lease(self, state="running", ttl=300):
        lease = {
            "leaseId": "apl-lookup", "owner": "lane-2", "session": "test-session",
            "service": "test-service", "port": self.port, "pid": 12345, "state": state,
            "expiresAt": port_lease.iso(port_lease.utc_now() + timedelta(seconds=ttl)),
            "internalNote": "not-normalized",
        }
        self.tool.save_lease(lease)
        return lease

    def test_active_lease_has_only_normalized_owner_fields(self):
        lease = self.write_lease()
        expected = dict(lease)
        expected.pop("internalNote")
        expected["expiresAtUtc"] = expected.pop("expiresAt")
        self.assertEqual(port_lease.lookup_port_owner(self.port, self.tool.store), expected)
        self.assertIsNone(port_lease.lookup_port_owner(self.port + 1, self.tool.store))

    def test_terminal_and_expired_leases_are_ignored(self):
        for state, ttl in (("running", -300), ("released", 300), ("stopped", 300)):
            with self.subTest(state=state):
                self.write_lease(state, ttl)
                self.assertIsNone(port_lease.lookup_port_owner(self.port, self.tool.store))

    def test_cleanup_pending_still_holds_after_expiry(self):
        self.write_lease("cleanup_pending", -300)
        self.assertEqual(port_lease.lookup_port_owner(self.port, self.tool.store)["state"],
                         "cleanup_pending")

    def test_owner_of_cli_reads_existing_or_missing_store_without_writes(self):
        record = self.write_lease("reserved")
        missing = self.root / "missing"
        for store, leased in ((self.tool.store, True), (missing, False)):
            with self.subTest(leased=leased):
                before = {p.relative_to(self.root): p.read_bytes()
                          for p in self.root.rglob("*") if p.is_file()}
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    code = port_lease.main(
                        ["owner-of", "--port", str(self.port), "--store-dir", str(store), "--json"],
                    )
                self.assertEqual(code, 0)
                report = json.loads(output.getvalue())
                self.assertEqual((report["ok"], report["port"], report["leased"]),
                                 (True, self.port, leased))
                self.assertEqual(report["owner"]["owner"] if leased else report["owner"],
                                 record["owner"] if leased else None)
                self.assertFalse(missing.exists())
                after = {p.relative_to(self.root): p.read_bytes()
                         for p in self.root.rglob("*") if p.is_file()}
                self.assertEqual(before, after)

    def test_unleased_loopback_and_wildcard_listeners_block_acquire(self):
        for host in ("127.0.0.1", "0.0.0.0"):
            with self.subTest(host=host), socket.socket() as listener:
                listener.bind((host, 0))
                listener.listen()
                port = listener.getsockname()[1]
                with patch.object(self.tool, "listen_owner", return_value=None):
                    result = self.tool.acquire("owner", "session", port=port)
                self.assertFalse(result["ok"])
                self.assertEqual(result["cause"], "occupied-foreign")
                self.assertEqual(self.tool.list_leases(), [])

    def test_mocked_availability_does_not_probe_the_live_port(self):
        with patch.object(self.tool, "port_bindable", return_value=True), \
                patch.object(port_lease.socket, "socket") as probe:
            result = self.tool.acquire("owner", "session", port=59737)
        self.assertTrue(result["ok"])
        self.assertEqual(result["port"], 59737)
        probe.assert_not_called()


if __name__ == "__main__":
    unittest.main()
