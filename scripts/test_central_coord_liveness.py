"""Exercise the explicit coordinator reaper against isolated state."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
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

    def test_native_done_overrides_stale_manifest_pending(self):
        self.seed(self.claim("ghost-native", run_id="20261206-native-done", expired=True))
        runs_root = self.root / "receipts"
        run_dir = runs_root / "20261206-native-done"
        run_dir.mkdir(parents=True)
        (run_dir / "sub-run.json").write_text(json.dumps({"id": "20261206-native-done", "state": "DONE"}),
                                              encoding="utf-8")
        self.progress("stale", {"worker": "ghost-native", "run_id": "20261206-native-done", "state": "PENDING"})
        report = self.inspect(verify_runs=True, fleet_dir=self.fleet, runs_root=runs_root)
        self.assertEqual([(r["worker"], r["reason"]) for r in report["reaped"]],
                         [("ghost-native", "terminal_run")])

    def test_needs_confirm_kst_expired_vs_fresh(self):
        from datetime import datetime, timedelta, timezone
        kst = timezone(timedelta(hours=9))
        old_ts = (datetime.now(kst) - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S KST")
        fresh_ts = datetime.now(kst).strftime("%Y-%m-%d %H:%M:%S KST")
        self.seed(self.claim("old-nc", run_id="20261206-old-nc", expired=True),
                  self.claim("fresh-nc", run_id="20261213-fresh-nc", expired=True))
        runs_root = self.root / "receipts"
        for rid, ts in (("20261206-old-nc", old_ts), ("20261213-fresh-nc", fresh_ts)):
            d = runs_root / rid
            d.mkdir(parents=True)
            (d / "sub-run.json").write_text(json.dumps({"id": rid, "state": "NEEDS_CONFIRM", "endedAt": ts, "pid": 999999}),
                                            encoding="utf-8")
        report = self.inspect(verify_runs=True, fleet_dir=self.fleet, runs_root=runs_root)
        self.assertEqual([(r["worker"], r["reason"]) for r in report["reaped"]], [("old-nc", "terminal_run")])
        self.assertEqual([r["worker"] for r in report["heldAmbiguous"]], ["fresh-nc"])

    def test_sol62_fallback_receipt_and_crashed_dead_pid(self):
        self.seed(
            self.claim("sol62-fb-fc-done", run_id="sol62-fc-done", expired=True),
            self.claim("sol62-fb-fc-crash", run_id="sol62-fc-crash", expired=True, pid=999999),
        )
        fb = self.fleet / "sol62-fallback" / "agy-test" / "fc-done"
        fb.mkdir(parents=True)
        (fb / "result.json").write_text(json.dumps({"worker": "fc-done", "status": "DONE", "ok": True}), encoding="utf-8")
        report = self.inspect(verify_runs=True, fleet_dir=self.fleet, pid_alive_fn=lambda pid: False)
        self.assertEqual({r["worker"]: r["reason"] for r in report["reaped"]},
                         {"sol62-fb-fc-done": "terminal_run", "sol62-fb-fc-crash": "dead_pid"})

    def test_reconcile_verify_allows_exited_unscoped_ticket_only_when_dead(self):
        boot = self.now - timedelta(minutes=10)
        with self.store.mutex():
            doc = self.store.load()
            doc["claims"] = []
            doc["verifyQueue"] = [
                {"id": "vq-dead", "worker": "w-dead", "pid": 999999, "state": "pending",
                 "paths": [], "enqueuedAt": "2026-12-07T03:03:14+00:00"},
                {"id": "vq-live", "worker": "w-live", "pid": os.getpid(), "state": "pending",
                 "paths": [], "enqueuedAt": self.now.isoformat()},
            ]
            self.store.save(doc)
        res = self.cli("reconcile-verify", "--role", "coordinator", "--ticket", "vq-dead")
        self.assertEqual(res["status"], "reconciled")
        self.assertEqual(res["supersededBy"], "worker-exited-unscoped-stale")
        scoped_f = self.root / "scoped.txt"
        scoped_f.write_text("changed", encoding="utf-8")
        with self.store.mutex():
            doc = self.store.load()
            doc["verifyQueue"].append({
                "id": "vq-scoped", "worker": "w-scoped", "pid": 999999, "state": "pending",
                "paths": ["scoped.txt"], "postimages": {"scoped.txt": "0" * 64},
                "enqueuedAt": "2026-12-07T03:03:14+00:00",
            })
            self.store.save(doc)
        res_s = self.cli("reconcile-verify", "--role", "coordinator", "--ticket", "vq-scoped")
        self.assertEqual(res_s["status"], "reconciled")
        self.assertEqual(res_s["supersededBy"], "live-source-postimage-diverged")
        with patch.object(coord, "pid_state", return_value=("alive", 1)), \
                patch.object(coord, "windows_last_boot_time", return_value=boot):
            out, rc = coord.cmd_reconcile_verify(
                self.store, type("A", (), {"role": "coordinator", "worker": None, "ticket": "vq-live", "replacement": None})()
            )
        self.assertEqual((rc, out["reason"]), (3, "ticket-worker-still-alive"))

        # Path-scoped ticket missing postimages must stay denied (not treated as unscoped).
        with self.store.mutex():
            doc = self.store.load()
            doc["verifyQueue"].append({
                "id": "vq-scoped-noimg", "worker": "w-dead", "pid": 999999, "state": "pending",
                "paths": ["scoped.txt"], "enqueuedAt": "2026-12-07T03:03:14+00:00",
            })
            self.store.save(doc)
        out_noimg, rc_noimg = coord.cmd_reconcile_verify(
            self.store, type("A", (), {"role": "coordinator", "worker": None, "ticket": "vq-scoped-noimg", "replacement": None})()
        )
        self.assertEqual((rc_noimg, out_noimg["reason"]), (3, "advisory-or-unscoped-ticket"))

    def test_reconcile_verify_allows_pre_boot_ticket_with_reused_live_pid(self):
        boot = self.now - timedelta(minutes=10)
        with self.store.mutex():
            doc = self.store.load()
            doc["verifyQueue"] = [{
                "id": "vq-preboot", "worker": "previous-worker", "pid": os.getpid(),
                "state": "pending", "paths": [],
                "enqueuedAt": (boot - timedelta(seconds=10)).isoformat(),
            }]
            self.store.save(doc)

        args = SimpleNamespace(role="coordinator", worker=None, ticket="vq-preboot", replacement=None)
        with patch.object(coord, "pid_state", return_value=("alive", 1)), \
                patch.object(coord, "windows_last_boot_time", return_value=boot):
            result, code = coord.cmd_reconcile_verify(self.store, args)
        self.assertEqual((code, result["status"]), (0, "reconciled"))
        self.assertEqual(result["supersededBy"], "worker-exited-unscoped-stale")
        self.assertEqual(self.store.load()["verifyQueue"][0]["state"], "superseded")

    def test_equal_rev_replica_and_sol62_short_prefix_and_unconfirmed_without_pid(self):
        self.seed(
            self.claim("tie-worker", run_id="20261213-tie-run", expired=True),
            self.claim("short-sol", run_id="sol62-unit", expired=True),
            self.claim("unconf-nopid", run_id="sol62-fc-unconfirmed-nopid", expired=True),
        )
        runs_root = self.root / "receipts"
        tie_dir = runs_root / "20261213-tie-run"
        tie_dir.mkdir(parents=True)
        (tie_dir / "sub-run.json").write_text(json.dumps({"id": "20261213-tie-run", "state": "DONE", "storageRevision": 5}), encoding="utf-8")
        (tie_dir / "sub-run.json.replica").write_text(json.dumps({"id": "20261213-tie-run", "state": "RUNNING", "storageRevision": 5}), encoding="utf-8")
        short_dir = runs_root / "sol62-unit"
        short_dir.mkdir(parents=True)
        (short_dir / "sub-run.json").write_text(json.dumps({"id": "sol62-unit", "state": "RUNNING"}), encoding="utf-8")

        fb1 = self.fleet / "sol62-fallback" / "agy-test" / "unit-other"
        fb1.mkdir(parents=True)
        (fb1 / "result.json").write_text(json.dumps({"worker": "unit-other", "status": "DONE", "ok": True}), encoding="utf-8")
        fb2 = self.fleet / "sol62-fallback" / "agy-test" / "fc-unconfirmed-nopid"
        fb2.mkdir(parents=True)
        (fb2 / "result.json").write_text(json.dumps({"worker": "fc-unconfirmed-nopid", "status": "UNCONFIRMED"}), encoding="utf-8")

        report = self.inspect(verify_runs=True, fleet_dir=self.fleet, runs_root=runs_root)
        self.assertEqual({r["worker"]: r["reason"] for r in report["live"]},
                         {"tie-worker": "active_run", "short-sol": "active_run"})
        self.assertEqual({r["worker"]: r["reason"] for r in report["heldAmbiguous"]},
                         {"unconf-nopid": "remote_run_unconfirmed"})

    def test_multi_fleet_sol62_malformed_receipts_and_partial_postimages(self):
        long_worker = "fc-multi-" + ("a" * 34)
        trunc_run_id = ("sol62-" + long_worker)[:44]
        self.seed(
            self.claim("multi-exact", run_id="sol62-w-multi", expired=True),
            self.claim("multi-trunc", run_id=trunc_run_id, expired=True),
            self.claim("bad-json", run_id="sol62-w-badjson", expired=True),
            self.claim("missing-status", run_id="sol62-w-nostatus", expired=True),
            self.claim("mismatch-a", run_id="sol62-unit-a", expired=True),
            self.claim("mismatch-b", run_id="sol62-unit-b", expired=True),
        )
        for fleet_name, worker_name, body in (
            ("fleet-a", "w-multi", json.dumps({"worker": "w-multi", "status": "RUNNING"})),
            ("fleet-b", "w-multi", json.dumps({"worker": "w-multi", "status": "DONE"})),
            ("fleet-a", long_worker, json.dumps({"worker": long_worker, "status": "RUNNING"})),
            ("fleet-b", long_worker, json.dumps({"worker": long_worker, "status": "DONE"})),
            ("fleet-a", "w-badjson", "{not valid json"),
            ("fleet-a", "w-nostatus", json.dumps({"worker": "w-nostatus", "ok": False})),
            ("fleet-a", "unit-a", json.dumps({"worker": "unit-b", "status": "DONE", "ok": True})),
        ):
            d = self.fleet / "sol62-fallback" / fleet_name / worker_name
            d.mkdir(parents=True)
            (d / "result.json").write_text(body, encoding="utf-8")

        report = self.inspect(verify_runs=True, fleet_dir=self.fleet)
        self.assertEqual({r["worker"]: r["reason"] for r in report["live"]},
                         {"multi-exact": "active_run", "multi-trunc": "active_run"})
        self.assertEqual({r["worker"]: r["reason"] for r in report["heldAmbiguous"]},
                         {"bad-json": "remote_run_unconfirmed", "missing-status": "remote_run_unconfirmed",
                          "mismatch-a": "remote_run_unconfirmed", "mismatch-b": "remote_run_unconfirmed"})

        import hashlib
        live_rel = "configs/orchestration-legacy-registry.json"
        live_hex = hashlib.sha256((coord.SCRIPT_DIR.parent / live_rel).read_bytes()).hexdigest()
        with self.store.mutex():
            doc = self.store.load()
            doc["claims"] = []
            doc["verifyQueue"] = [
                {"id": "vq-partial", "worker": "w-dead", "pid": 999999, "state": "pending",
                 "paths": ["a.txt", "b.txt"], "postimages": {"a.txt": "0" * 64},
                 "enqueuedAt": "2026-12-07T03:03:14+00:00"},
                {"id": "vq-badhex", "worker": "w-dead", "pid": 999999, "state": "pending",
                 "paths": ["a.txt"], "postimages": {"a.txt": "not-hex"},
                 "enqueuedAt": "2026-12-07T03:03:14+00:00"},
                {"id": "vq-extra", "worker": "w-dead", "pid": 999999, "state": "pending",
                 "paths": [live_rel], "postimages": {live_rel: live_hex, "extra.txt": "0" * 64},
                 "enqueuedAt": "2026-12-07T03:03:14+00:00"},
                {"id": "vq-unchanged", "worker": "w-dead", "pid": 999999, "state": "pending",
                 "paths": [live_rel], "postimages": {live_rel: live_hex},
                 "enqueuedAt": "2026-12-07T03:03:14+00:00"},
                {"id": "vq-protected", "worker": "w-dead", "pid": 999999, "state": "pending",
                 "paths": [".env"], "postimages": {".env": "0" * 64},
                 "enqueuedAt": "2026-12-07T03:03:14+00:00"},
                {"id": "vq-dir", "worker": "w-dead", "pid": 999999, "state": "pending",
                 "paths": ["scripts"], "postimages": {"scripts": "0" * 64},
                 "enqueuedAt": "2026-12-07T03:03:14+00:00"},
            ]
            self.store.save(doc)
        for tid in ("vq-partial", "vq-badhex", "vq-extra", "vq-protected", "vq-dir"):
            out, rc = coord.cmd_reconcile_verify(
                self.store, type("A", (), {"role": "coordinator", "worker": None, "ticket": tid, "replacement": None})()
            )
            self.assertEqual((rc, out["reason"]), (3, "advisory-or-unscoped-ticket"))
        out_u, rc_u = coord.cmd_reconcile_verify(
            self.store, type("A", (), {"role": "coordinator", "worker": None, "ticket": "vq-unchanged", "replacement": None})()
        )
        self.assertEqual((rc_u, out_u["status"], out_u["reason"]), (0, "unchanged", "postimages-still-current"))

        # Runtime-tree paths must also enforce _claim_preimages st_nlink == 1 check.
        import stat
        import vibe_chat_autorefresh as vca
        with self.store.mutex():
            doc = self.store.load()
            doc["verifyQueue"].append({
                "id": "vq-hardlink", "worker": "w-dead", "pid": 999999, "state": "pending",
                "paths": ["main/java/Fixture.java"], "postimages": {"main/java/Fixture.java": "0" * 64},
                "enqueuedAt": "2026-12-07T03:03:14+00:00",
            })
            self.store.save(doc)
        fake_stat = type("S", (), {"st_mode": stat.S_IFREG | 0o644, "st_nlink": 2})()
        with patch.object(vca, "assert_plain", return_value=fake_stat):
            out_hl, rc_hl = coord.cmd_reconcile_verify(
                self.store, type("A", (), {"role": "coordinator", "worker": None, "ticket": "vq-hardlink", "replacement": None})()
            )
        self.assertEqual((rc_hl, out_hl["reason"]), (3, "advisory-or-unscoped-ticket"))


if __name__ == "__main__":
    unittest.main()
