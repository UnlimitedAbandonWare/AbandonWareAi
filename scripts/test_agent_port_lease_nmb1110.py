"""nmb1110: swallowed best-effort failures must surface on stderr as [NMB] lines."""
import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock


SPEC = importlib.util.spec_from_file_location(
    "agent_port_lease", Path(__file__).with_name("agent_port_lease.py"))
APL = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(APL)


class SilentFailureVisibilityTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.rt = APL.AgentPortLease(Path(temporary.name))

    def test_list_leases_reports_corrupt_lease_file(self):
        leases_dir = self.rt.store / "leases"
        leases_dir.mkdir(parents=True)
        good = leases_dir / "apl-good1.json"
        good.write_text(
            json.dumps({"leaseId": "apl-good1", "state": "reserved"}),
            encoding="utf-8",
        )
        (leases_dir / "apl-bad01.json").write_text("{not json", encoding="utf-8")
        with mock.patch("sys.stderr", new_callable=io.StringIO) as stderr:
            rows = self.rt.list_leases()
        self.assertEqual([{"leaseId": "apl-good1", "state": "reserved"}], rows)
        self.assertIn("[NMB] list_leases: JSONDecodeError:", stderr.getvalue())
        self.assertIn("apl-bad01.json", stderr.getvalue())

    def test_read_traces_reports_malformed_line(self):
        self.rt.store.mkdir(parents=True)
        path = self.rt.store / "traces.jsonl"
        path.write_text('{"a": 1}\nnot-json\n{"b": 2}\n', encoding="utf-8")
        with mock.patch("sys.stderr", new_callable=io.StringIO) as stderr:
            rows = self.rt.read_traces()
        self.assertEqual([{"a": 1}, {"b": 2}], rows)
        self.assertIn("[NMB] read_traces: JSONDecodeError:", stderr.getvalue())

    @unittest.skipUnless(os.name == "nt", "listen_owner shells netstat on Windows")
    def test_listen_owner_reports_netstat_failure(self):
        with mock.patch.object(
            APL.subprocess, "run", side_effect=OSError("netstat missing")
        ), mock.patch("sys.stderr", new_callable=io.StringIO) as stderr:
            owner = self.rt.listen_owner(25123)
        self.assertIsNone(owner)
        self.assertIn("[NMB] listen_owner: OSError:", stderr.getvalue())

    @unittest.skipUnless(os.name == "nt", "listen_owner shells netstat on Windows")
    def test_listen_owner_scans_past_malformed_row(self):
        payload = (
            "  TCP    127.0.0.1:25123        0.0.0.0:0              LISTENING       notapid\n"
            "  TCP    127.0.0.1:25123        0.0.0.0:0              LISTENING       4321\n"
        ).encode("utf-8")
        completed = mock.Mock(stdout=payload)
        with mock.patch.object(APL.subprocess, "run", return_value=completed):
            owner = self.rt.listen_owner(25123)
        self.assertEqual(4321, owner)


if __name__ == "__main__":
    unittest.main()
