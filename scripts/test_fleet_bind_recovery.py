from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import devin_fleet_orchestrate as fleet
import devin_fleet_progress as progress
import vibe_chat_autorefresh as refresh
from test_devin_fleet_progress import run_id, task

CLAIM_AND_DELEGATE = fleet._claim_and_delegate


class FleetProgressLockTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.plan = root / "plan.json"
        self.manifest = root / "check.fleet-progress.json"
        self.args = fleet.build_parser().parse_args([
            "advance", "--plan", str(self.plan), "--manifest", str(self.manifest),
            "--store", str(root / "coord"),
        ])
        self.submissions = []
        self.patcher = patch.object(fleet, "_claim_and_delegate", side_effect=self.delegate)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def write_plan(self, *tasks):
        self.plan.write_text(json.dumps({"tasks": tasks}), encoding="utf-8")

    def delegate(self, spec, _args):
        name = spec["title"]
        self.submissions.append(name)
        return {"run_id": run_id(name), "state": "PENDING"}

    def test_concurrent_ticks_do_not_repeat_submission_or_terminal_acceptance(self):
        self.write_plan(task("first"), task("second", after=["first"]))
        first_tick = progress.tick(self.manifest, self.args, fleet)
        self.assertEqual(first_tick["jobs"]["first"]["stage"], "ACTIVE")
        first_id = run_id("first")
        row = {"run_id": first_id, "state": "DONE", "terminal": True, "started": True,
               "returned": True, "accepted": True, "acceptanceStatus": "PASS"}
        result = {**row, "ok": True, "result_json": {"status": "DONE", "acceptance": [
            {"check": "synthetic check -> PASS", "result": "PASS", "evidence": "fixture"},
        ]}}
        polling = Event()
        proceed = Event()
        competing = Event()
        receipt_reads = []
        progress_lock = self.manifest.with_name(self.manifest.name + ".lock")
        original_mutex = progress.coord.Store.mutex

        @contextmanager
        def observe_competitor(store):
            if store.dir == progress_lock and polling.is_set():
                competing.set()
            with original_mutex(store):
                yield

        def bridge(argv, *args, **kwargs):
            if argv[0] == "result":
                receipt_reads.append(argv[-1])
                return {"ok": True, "results": [result]}
            if first_id in argv:
                polling.set()
                self.assertTrue(proceed.wait(5))
                return {"ok": True, "runs": [row]}
            return {"ok": True, "runs": [{"run_id": run_id("second"), "state": "PENDING"}]}

        with (patch.object(fleet, "run_devin_sub", side_effect=bridge),
              patch.object(progress.coord.Store, "mutex", observe_competitor), ThreadPoolExecutor(2) as pool):
            one = pool.submit(progress.tick, self.manifest, self.args, fleet)
            try:
                self.assertTrue(polling.wait(5))
                two = pool.submit(progress.tick, self.manifest, self.args, fleet)
                self.assertTrue(competing.wait(5))
            finally:
                proceed.set()
            self.assertEqual(one.result()["jobs"]["first"]["stage"], "PASS")
            self.assertEqual(two.result()["jobs"]["first"]["stage"], "PASS")
        state = json.loads(self.manifest.read_text(encoding="utf-8"))
        self.assertEqual(self.submissions, ["first", "second"])
        self.assertEqual(receipt_reads, [first_id])
        self.assertTrue({"progressLockWait", "campaignLockWait", "nativeStatusCall"} <= state["tickTimingMs"].keys())

    def test_plan_change_during_lock_entry_prevents_any_registration(self):
        self.write_plan(task("before"))
        lock_dir = self.manifest.with_name(self.manifest.name + ".lock")
        original_mutex = progress.coord.Store.mutex

        @contextmanager
        def change_before_lock(store):
            if store.dir == lock_dir:
                self.write_plan(task("after"))
            with original_mutex(store):
                yield

        with patch.object(progress.coord.Store, "mutex", change_before_lock):
            with self.assertRaisesRegex(ValueError, "manifest-plan-changed-while-waiting-for-lock"):
                progress.tick(self.manifest, self.args, fleet)
        self.assertFalse(self.manifest.exists())
        self.assertEqual(self.submissions, [])

    def test_definite_registration_rejection_releases_only_original_unbound_claim(self):
        target = "scripts/fixture-rejected.py"
        self.write_plan(task("first", access="edit", allowed_paths=[target]))
        writes = []

        def coordinator(argv, **_kwargs):
            parsed = progress.coord.build_parser().parse_args(argv[3:])
            store = progress.coord.Store(parsed.store)
            writes.append(parsed.action)
            body, code = parsed.func(store, parsed)
            return {**body, "exit": code}

        def bridge(argv, *_args, **_kwargs):
            self.assertEqual(argv[0], "delegate")
            saved = json.loads(self.manifest.read_text(encoding="utf-8"))["jobs"]["first"]
            self.assertEqual(saved["stage"], "SUBMITTING")
            self.assertEqual(saved["claim"]["registrationAttemptId"], saved["registrationAttemptId"])
            self.assertIn(saved["registrationAttemptId"], argv[argv.index("--context") + 1])
            return {"ok": False, "state": "HOLD", "reason": "campaign_registration_unavailable"}

        with (patch.object(fleet, "_claim_and_delegate", CLAIM_AND_DELEGATE),
              patch.object(fleet, "run_process", side_effect=coordinator),
              patch.object(fleet, "run_devin_sub", side_effect=bridge)):
            state = progress.tick(self.manifest, self.args, fleet)
        self.assertEqual(writes, ["claim-edit", "release-edit"])
        self.assertEqual(state["jobs"]["first"]["stage"], "READY")
        self.assertIsNone(state["jobs"]["first"]["run_id"])
        self.assertEqual(progress.coord.Store(self.args.store).load()["claims"], [])

    def test_unavailable_ledger_can_recover_original_registration_on_next_tick(self):
        spec = task("first", allowed_paths=[])
        job = {"access": "read-only", "stage": "REGISTRATION_HOLD", "run_id": None,
               "blockerReason": "registration_lookup_unavailable", "receiptLookups": 2,
               "receiptLookupVersion": progress.RECEIPT_LOOKUP_VERSION,
               "registrationBinding": {"contextSha256": "fixture", "scopePreimages": {}}}
        with patch.object(progress, "lookup_registrations", return_value={"first": run_id("first")}):
            self.assertTrue(progress.recover_registrations({"first": job}, [("first", spec)], fleet))
        self.assertEqual((job["stage"], job["run_id"]), ("ACTIVE", run_id("first")))
        self.assertTrue(job["registrationReceiptRecovered"])

    def test_progress_persists_only_the_unique_native_status_for_its_run(self):
        self.write_plan(task("first"))
        progress.tick(self.manifest, self.args, fleet)
        rid = run_id("first")
        native = {"run_id": rid, "state": "RUNNING", "started": True, "nativeStarted": False,
                  "returned": False, "alternateStarted": False, "reason": "fixture private status"}
        wrong = {**native, "run_id": run_id("wrong"), "nativeStarted": True, "returned": True}
        replies = [
            {"runs": [native, {**native, "nativeStarted": True}, wrong]},
            {"runs": [{**native, "nativeStarted": "false", "returned": 1}, wrong]},
            {"runs": [native, wrong]},
        ]
        with patch.object(fleet, "run_devin_sub", side_effect=replies):
            tick = progress.tick(self.manifest, self.args, fleet)
            self.assertNotIn("nativeDevin", tick["jobs"]["first"])
            tick = progress.tick(self.manifest, self.args, fleet)
            self.assertEqual(tick["jobs"]["first"]["nativeDevin"], {
                "run_id": rid, "state": "RUNNING", "alternateStarted": False,
            })
            progress.tick(self.manifest, self.args, fleet)
        saved = json.loads(self.manifest.read_text(encoding="utf-8"))["jobs"]["first"]
        self.assertEqual(saved["nativeDevin"], {
            "run_id": rid, "state": "RUNNING", "nativeStarted": False,
            "alternateStarted": False, "returned": False,
        })

    def test_fallback_retains_exact_native_flags_and_ignores_other_ids(self):
        rid = run_id("first")
        wrong = run_id("wrong")
        job = {"run_id": rid, "nativeDevin": {"run_id": wrong, "nativeStarted": True}}
        elig = {"failureClass": "LOCAL_WAIT_TIMEOUT"}
        outcome = {"stage": "FAIL"}
        executor = SimpleNamespace(SOL62_MODEL="fixture")
        native = {"run_id": rid, "state": "FAILED", "returned": True, "started": True,
                  "fallbackProvider": "sol", "alternateStarted": True, "reason": "fixture private status"}
        progress._record_sol_fallback_outcome(job, elig, outcome, executor, native)
        self.assertEqual(job["nativeDevin"], {
            "run_id": rid, "state": "FAILED", "returned": True, "fallbackProvider": "sol", "alternateStarted": True,
        })
        progress._record_sol_fallback_outcome(job, elig, outcome, executor, {"run_id": rid, "nativeStarted": False})
        progress._record_sol_fallback_outcome(job, elig, outcome, executor, {"run_id": wrong, "nativeStarted": True})
        self.assertEqual(job["nativeDevin"], {
            "run_id": rid, "state": "FAILED", "nativeStarted": False, "returned": True,
            "fallbackProvider": "sol", "alternateStarted": True,
        })

    @contextmanager
    def atomic_edit(self, after_enqueue=None, fake_ack=False):
        target = "main/java/FleetAtomicFixture.java"
        rid, digest = run_id("first"), "a" * 64
        self.write_plan(task("first", access="edit", allowed_paths=[target]))
        store = progress.coord.Store(self.args.store)
        operations = []
        row = {"run_id": rid, "state": "DONE", "terminal": True, "started": True,
               "returned": True, "accepted": True, "acceptanceStatus": "PASS"}
        result = {**row, "ok": True, "verifies": [{"state": "DONE", "accepted": True}], "result_json": {
            "status": "DONE", "changedFiles": [{"path": target, "sha256": digest}], "acceptance": [
                {"check": "synthetic check -> PASS", "result": "PASS", "evidence": "fixture"},
            ],
        }}

        def coordinator(argv, **_kwargs):
            parsed = progress.coord.build_parser().parse_args(argv[3:])
            operations.append(parsed.action)
            if parsed.action == "enqueue-verify" and fake_ack:
                return {"status": "enqueued", "ticket": {"id": "fake-ticket"}, "exit": 0}
            body, code = parsed.func(store, parsed)
            if parsed.action == "enqueue-verify" and after_enqueue:
                after_enqueue()
            return {**body, "exit": code}

        def bridge(argv, *_args, **_kwargs):
            if argv[0] == "delegate":
                return {"ok": True, "run_id": rid, "state": "PENDING"}
            if argv[0] == "status":
                return {"ok": True, "runs": [row]}
            self.assertEqual(argv[0], "result")
            return {"ok": True, "results": [result]}

        with (patch.object(fleet, "_claim_and_delegate", CLAIM_AND_DELEGATE),
              patch.object(fleet, "run_process", side_effect=coordinator),
              patch.object(fleet, "run_devin_sub", side_effect=bridge),
              patch.object(fleet, "REPO_ROOT", self.plan.parent),
              patch.object(refresh, "scoped_postimages", return_value={target.lower(): digest})):
            first_job = progress.tick(self.manifest, self.args, fleet)["jobs"]["first"]
            self.assertEqual(first_job["stage"], "ACTIVE")
            self.assertFalse(first_job["bindHold"])
            yield store, operations, result

    def test_tagged_runtime_enqueue_atomically_releases_and_persists_proof(self):
        with self.atomic_edit() as (store, operations, _):
            job = progress.tick(self.manifest, self.args, fleet)["jobs"]["first"]
        self.assertEqual(operations, ["claim-edit", "enqueue-verify"])
        self.assertEqual(job["stage"], "PASS")
        self.assertIs(job["released"], True)
        doc = store.load()
        self.assertEqual(doc["claims"], [])
        self.assertEqual(len(doc["verifyQueue"]), 1)
        ticket = doc["verifyQueue"][0]
        saved = json.loads(self.manifest.read_text(encoding="utf-8"))["jobs"]["first"]
        self.assertEqual((saved["verifyTicketId"], saved["verifyEnqueueStatus"]), (ticket["id"], "enqueued"))
        self.assertEqual(saved["releaseReceipt"], ticket["releaseReceipt"])

    def test_lost_atomic_enqueue_ack_recovers_after_terminal_proof(self):
        def crash():
            raise RuntimeError("fixture crash after coordinator save")

        with self.atomic_edit(after_enqueue=crash) as (store, operations, result):
            with self.assertRaisesRegex(RuntimeError, "fixture crash"):
                progress.tick(self.manifest, self.args, fleet)
            job = json.loads(self.manifest.read_text(encoding="utf-8"))["jobs"]["first"]
            self.assertIs(job["released"], False)
            self.assertNotIn("verifyTicketId", job)
            with store.mutex():
                doc = store.load()
                self.assertEqual(doc["claims"], [])
                doc["verifyQueue"][0]["state"] = "verified"
                store.save(doc)
            verifies = result.pop("verifies")
            held = progress.tick(self.manifest, self.args, fleet)["jobs"]["first"]
            self.assertIs(held["released"], False)
            self.assertNotIn("verifyTicketId", held)
            result["verifies"] = verifies
            recovered = progress.tick(self.manifest, self.args, fleet)["jobs"]["first"]
            self.assertEqual(recovered["stage"], "PASS")
            self.assertEqual(recovered["verifyTicketId"], store.load()["verifyQueue"][0]["id"])
            self.assertIs(recovered["released"], True)
        self.assertEqual(operations, ["claim-edit", "enqueue-verify"])

    def test_atomic_recovery_holds_for_reused_owner_mismatched_receipt_or_duplicates(self):
        def crash():
            raise RuntimeError("fixture crash after coordinator save")

        with self.atomic_edit(after_enqueue=crash) as (store, operations, _):
            with self.assertRaisesRegex(RuntimeError, "fixture crash"):
                progress.tick(self.manifest, self.args, fleet)
            job = json.loads(self.manifest.read_text(encoding="utf-8"))["jobs"]["first"]
            doc = store.load()
            ticket = doc["verifyQueue"][0]
            successor = {**job["claim"], "runId": run_id("successor"), "acquiredAt": "2030-01-01T00:00:00+00:00"}
            wrong_receipt = {**ticket, "releaseReceipt": {**ticket["releaseReceipt"], "acquiredAt": successor["acquiredAt"]}}
            wrong_completion = {**ticket, "completion": {**ticket["completion"], "claimPaths": ["main/java/wrong.java"]}}
            cases = {"successor": ([successor], [ticket]), "receipt": ([], [wrong_receipt]),
                     "completion": ([], [wrong_completion]), "duplicate": ([], [ticket, {**ticket, "id": "duplicate"}])}
            for name, (claims, queue) in cases.items():
                with self.subTest(name=name):
                    with store.mutex():
                        store.save({**doc, "claims": claims, "verifyQueue": queue})
                    self.assertIsNone(progress.refresh_atomic_release_receipt(job, self.args.store, ticket["id"]))
                    held = progress.tick(self.manifest, self.args, fleet)["jobs"]["first"]
                    self.assertIs(held["released"], False)
                    self.assertNotIn("verifyTicketId", held)
                    self.assertEqual(store.load()["claims"], claims)
        self.assertEqual(operations, ["claim-edit", "enqueue-verify"])

    def test_tagged_runtime_enqueue_ack_without_durable_proof_keeps_claim(self):
        with self.atomic_edit(fake_ack=True) as (store, operations, _):
            job = progress.tick(self.manifest, self.args, fleet)["jobs"]["first"]
        self.assertEqual(operations, ["claim-edit", "enqueue-verify"])
        self.assertEqual(job["stage"], "RELEASE_PENDING")
        self.assertIs(job["released"], False)
        self.assertNotIn("verifyTicketId", job)
        self.assertEqual(store.load()["claims"][0]["runId"], run_id("first"))
