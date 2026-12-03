"""Exercise the explicit coordinator reaper against isolated state."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import central_exec_coordinator as coord


class CentralCoordLivenessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = coord.Store(self.root / "coord")
        self.fleet = self.root / "fleet"
        self.fleet.mkdir()
        self.now = datetime.now(timezone.utc)

    def cli(self, *args):
        proc = subprocess.run(
            [sys.executable, "-B", coord.__file__, *args,
             "--store", str(self.store.dir)],
            capture_output=True, encoding="utf-8", timeout=20,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        return json.loads(proc.stdout)

    def claim(self, worker, *, pid=None, run_id=None, expired=False):
        return {"id": f"ce-{worker}", "worker": worker, "pid": pid,
                "runId": run_id, "paths": [f"scripts/{worker}.py"],
                "expiresAt": (self.now + timedelta(minutes=-10 if expired else 10)).isoformat()}

    def seed(self, *claims):
        self.store.dir.mkdir(exist_ok=True)
        self.store.state_path.write_text(json.dumps({"claims": claims}), encoding="utf-8")

    def inspect(self, **kwargs):
        return coord.inspect_and_reap_stale(self.store, now=self.now, **kwargs)

    def progress(self, name, *workers):
        (self.fleet / f"{name}.fleet-progress.json").write_text(
            json.dumps({"workers": workers}), encoding="utf-8-sig")

    def test_claim_run_id_and_exact_id_release(self):
        claim = self.cli("claim-edit", "--worker", "bound", "--run-id", "run-one",
                         "--path", "scripts/liveness-fixture.py")["claim"]
        self.assertEqual(claim["runId"], "run-one")
        self.assertEqual(self.store.load()["claims"][0]["runId"], "run-one")
        self.assertEqual(self.cli("release", "--id", claim["id"])["id"], claim["id"])
        self.assertEqual(self.store.load()["claims"], [])

    def test_ttl_and_dead_pid_reap_and_preserve_count_fields(self):
        self.seed(self.claim("expired", expired=True), self.claim("dead", pid=999999))
        report = self.inspect(pid_alive_fn=lambda pid: False)
        self.assertEqual(report["reapedCount"], 2)
        self.assertEqual(report["claimsReaped"], 2)
        self.assertEqual([row["reason"] for row in report["reaped"]], ["ttl_expired", "dead_pid"])
        self.assertEqual(self.store.load()["claims"], [])

    def test_terminal_run_reap_with_verify_runs_and_bom(self):
        self.seed(self.claim("direct", run_id="run-one"), self.claim("linked"))
        self.progress("one", {"worker": "linked", "run_id": "run-two"})
        self.progress("two", {"worker": "direct", "run_id": "run-one", "state": "DONE"})
        run_dir = self.fleet.parent / "devin-sub" / "run-two"
        run_dir.mkdir(parents=True)
        (run_dir / "sub-run.json").write_text('{"run_id":"run-two","state":"FAILED"}',
                                              encoding="utf-8-sig")
        preview = self.cli("reap-stale", "--verify-runs", "--fleet-dir", str(self.fleet), "--dry-run")
        self.assertTrue(preview["dryRun"])
        self.assertEqual([row["reason"] for row in preview["reaped"]], ["terminal_run"] * 2)
        self.assertFalse(self.store.lock_path.exists())
        self.assertEqual(len(self.store.load()["claims"]), 2)
        self.assertEqual(self.cli("reap-stale", "--verify-runs", "--fleet-dir", str(self.fleet))
                         ["reapedCount"], 2)

    def test_exact_run_claim_waits_for_terminal_receipt_after_owner_exit(self):
        claim = self.claim("bound", pid=999999, run_id="remote-run", expired=True)
        claim["hostHash"] = coord.machine_host_hash()
        with patch.object(coord, "pid_state", return_value=("exited", None)), \
                patch.object(coord, "_read_run_manifest", return_value={}):
            for state, expected in ((None, True), ("DELIVERY_UNKNOWN", True), ("DONE", False)):
                with self.subTest(state=state), \
                        patch.object(coord, "fleet_run_lookup", return_value=lambda _: state):
                    self.assertEqual(coord._owner_live(claim, self.now), expected)

    def test_expired_exact_run_claim_without_pid_survives_missing_receipt(self):
        self.seed(self.claim("bound", run_id="remote-run", expired=True))
        before = self.store.state_path.read_bytes()
        held = self.inspect(verify_runs=True, fleet_dir=self.fleet)
        self.assertEqual(held["heldAmbiguousCount"], 1)
        self.assertEqual(held["reapedCount"], 0)
        self.assertEqual(self.store.state_path.read_bytes(), before)
        released = self.inspect(verify_runs=True, fleet_dir=self.fleet, run_state_fn=lambda _: "DONE")
        self.assertEqual(released["reapedCount"], 1)

    def test_unexpired_unbound_and_ambiguous_worker_links_are_held(self):
        self.seed(self.claim("absent"), self.claim("unknown", run_id="missing"),
                  self.claim("ambiguous"))
        self.progress("one", {"worker": "ambiguous", "run_id": "r1", "state": "DONE"})
        self.progress("two", {"worker": "ambiguous", "run_id": "r2", "state": "FAILED"})
        before = self.store.state_path.read_bytes()
        report = self.inspect(verify_runs=True, fleet_dir=self.fleet)
        self.assertEqual(report["heldAmbiguousCount"], 3)
        self.assertEqual(report["reapedCount"], 0)
        self.assertEqual(self.store.state_path.read_bytes(), before)

    def test_live_runs_and_live_os_pid_protect_expired_claims(self):
        self.seed(self.claim("running", run_id="r1", expired=True, pid=999999),
                  self.claim("pending", run_id="r2", expired=True),
                  self.claim("local", run_id="r3", expired=True, pid=os.getpid()))
        states = {"r1": "RUNNING", "r2": "PENDING", "r3": "STOPPED"}
        report = self.inspect(verify_runs=True, fleet_dir=self.fleet,
                              pid_alive_fn=lambda pid: pid == os.getpid(),
                              run_state_fn=states.get)
        self.assertEqual(report["liveCount"], 3)
        self.assertEqual(report["reaped"], [])

    def test_verify_runs_cli_reaps_terminal_and_preserves_active_and_live_claims(self):
        self.seed(self.claim("terminal", run_id="r-done"),
                  self.claim("local", pid=os.getpid(), run_id="r-done", expired=True),
                  self.claim("mixed", expired=True),
                  self.claim("starting", expired=True))
        runs_root = self.root / "receipts"
        for run_id, state in (("r-done", "DONE"), ("r-active", "RUNNING")):
            run_dir = runs_root / run_id
            run_dir.mkdir(parents=True)
            (run_dir / "sub-run.json").write_text(json.dumps({"run_id": run_id, "state": state}),
                                                  encoding="utf-8")
        self.progress("fleet", {"worker": "mixed", "run_id": "r-done"},
                      {"worker": "mixed", "run_id": "r-active"},
                      {"worker": "starting", "state": "PENDING"})

        report = self.cli("reap-stale", "--verify-runs", "--fleet-dir", str(self.fleet),
                          "--runs-root", str(runs_root))
        self.assertEqual([(row["worker"], row["reason"]) for row in report["reaped"]],
                         [("terminal", "terminal_run")])
        self.assertEqual({row["worker"]: row["reason"] for row in report["live"]},
                         {"local": "live_pid", "mixed": "active_run", "starting": "active_run"})
        self.assertEqual([row["worker"] for row in self.store.load()["claims"]],
                         ["local", "mixed", "starting"])

    def test_scan_blockers_classifies_claims_without_changing_state(self):
        self.seed(dict(self.claim("runtime"), paths=["main/java/Fixture.java"]),
                  dict(self.claim("gate"), paths=[
                      "src/test/java/com/example/lms/service/FinalVerifierRuntimeContractTest.java"]),
                  dict(self.claim("deploy"), paths=["Start-RAG.bat"]),
                  dict(self.claim("docs"), paths=["docs/fixture.md"]),
                  dict(self.claim("unknown"), paths=["unknown.txt"]),
                  dict(self.claim("unscoped"), paths=[]))
        before = self.store.state_path.read_bytes()

        report = self.cli("scan-blockers", "--compact")
        self.assertEqual({row["worker"]: row["impact"] for row in report["blocking"]}, {
            "runtime": "IMPACTS_RUNTIME_BUILD", "gate": "IMPACTS_GATE_TEST",
            "deploy": "IMPACTS_DEPLOY_CONTROL", "unknown": "IMPACTS_RUNTIME_BUILD",
            "unscoped": "IMPACTS_RUNTIME_BUILD",
        })
        self.assertEqual([row["worker"] for row in report["nonBlocking"]], ["docs"])

        narrowed = self.cli("scan-blockers", "--path", r".\Main\Java", "--path", "docs")
        self.assertEqual([row["worker"] for row in narrowed["blocking"]], ["runtime", "unscoped"])
        self.assertEqual(self.store.state_path.read_bytes(), before)
        self.assertFalse(self.store.lock_path.exists())

    def test_scan_blockers_empty_store_and_unavailable_classifier(self):
        report = self.cli("scan-blockers")
        self.assertEqual((report["blocking"], report["nonBlocking"]), ([], []))
        self.assertFalse(self.store.dir.exists())

        self.seed(dict(self.claim("docs"), paths=["docs/fixture.md"]))
        with patch.dict(sys.modules, {"rag_edit_impact_classifier": None}):
            report = coord.scan_blockers(self.store)
        self.assertEqual([row["reason"] for row in report["blocking"]], ["impact-classifier-unavailable"])
        self.assertEqual(report["nonBlocking"], [])


if __name__ == "__main__":
    unittest.main()
