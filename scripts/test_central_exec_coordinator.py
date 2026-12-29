#!/usr/bin/env python3
"""Unit tests for central_exec_coordinator (CLI-level, isolated --store)."""
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import central_exec_coordinator as coord

SCRIPT = str(Path(__file__).resolve().parent / "central_exec_coordinator.py")


def dead_pid():
    """A pid that was real and is now provably gone."""
    proc = subprocess.Popen(
        [sys.executable, "-c", "pass"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    proc.wait(timeout=15)
    return proc.pid


class CentralExecCoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = self.tmp.name

    def run_cli(self, *argv):
        return subprocess.run(
            [sys.executable, "-B", SCRIPT, *argv, "--store", self.store],
            capture_output=True, text=True, timeout=60)

    def body(self, proc):
        return json.loads(proc.stdout)

    def test_fenced_rollout_blocks_new_claim_until_port_authority_released(self):
        auth = self.run_cli("acquire-port-auth", "--worker", "cycle", "--role",
                            "coordinator", "--fence-writers")
        self.assertEqual(auth.returncode, 0, auth.stdout)
        claim = ("claim-edit", "--worker", "writer", "--path", "main/java/App.java")
        blocked = self.run_cli(*claim)
        self.assertEqual(self.body(blocked)["reason"], "deployment-in-progress")
        self.assertEqual(self.run_cli("release-port-auth", "--worker", "cycle").returncode, 0)
        self.assertEqual(self.run_cli(*claim).returncode, 0)

    def test_completed_ticket_requires_claim(self):
        result = self.run_cli("enqueue-verify", "--worker", "unclaimed",
                              "--completed-edit", "--path", "main/java/App.java")
        self.assertEqual(result.returncode, 3)
        self.assertEqual(self.body(result)["reason"], "completion-scope-unproven")

    def test_completed_ticket_requeues_same_bytes_only_after_a_new_claim(self):
        root = Path(self.tmp.name)
        source = root / 'main/resources/fixture.txt'
        source.parent.mkdir(parents=True)
        path = source.relative_to(root).as_posix()
        postimage = hashlib.sha256(b'verified').hexdigest()
        with patch.object(coord, 'SCRIPT_DIR', root / 'scripts'):
            store = coord.Store(root / 'queue')
            claim = Namespace(worker='writer', path=[path], pid=os.getpid(), ttl_sec=300,
                              generation=None, run_id=None, allow_replace_stale=False)

            def complete(run_id):
                source.write_bytes(b'before')
                claimed, code = coord.cmd_claim_edit(store, claim)
                self.assertEqual(code, 0)
                receipt = claimed['claim']
                args = Namespace(worker='writer', path=[path], note='', completed_edit=True,
                                 claim_gen=receipt['generation'], claim_acquired_at=receipt['acquiredAt'],
                                 run_id=run_id, expected_postimages=json.dumps({path: postimage}))
                source.write_bytes(b'verified')
                ticket, code = coord.cmd_enqueue_verify(store, args)
                self.assertEqual(code, 0, ticket)
                return args, ticket['ticket']

            args, previous = complete('fixture-run-one')
            self.assertEqual(coord.cmd_enqueue_verify(store, args)[0]['ticket']['id'], previous['id'])
            with store.mutex():
                state = store.load()
                state['verifyQueue'][0]['state'] = 'verified'
                store.save(state)
            self.assertEqual(coord.cmd_enqueue_verify(store, args)[0]['ticket']['id'], previous['id'])
            self.assertEqual(coord.cmd_release_edit(store, Namespace(**vars(args)))[1], 0)
            _, current = complete('fixture-run-two')
        self.assertNotEqual(current['id'], previous['id'])
        self.assertEqual(current['state'], 'pending')

    def expired_registration_completion(self):
        root = Path(self.store)
        source = root / "main/resources/changed.txt"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(b"completed edit")
        path = source.relative_to(root).as_posix()
        full_scope = [path, "scripts/other.py"]
        now = coord.utc_now()
        claim = dict(coord._entry("writer", None, 300, now - timedelta(hours=3), "job"),
                     id="ce-writer", generation=2, runId="done-run", registrationAttemptId="attempt-one",
                     paths=full_scope, preimages={path: "1" * 64, full_scope[1]: None})
        expired = dict(coord._entry("other", None, 300, now - timedelta(hours=3)),
                       paths=["a/expired.py"])
        store = coord.Store(root / "coord")
        with store.mutex():
            store.save({"claims": [claim, expired], "verifyQueue": [], "portAuth": None})
        args = Namespace(worker="writer", path=[path], note="", completed_edit=True,
                         claim_gen=2, claim_acquired_at=claim["acquiredAt"], run_id="done-run",
                         task_id="job", registration_attempt_id="attempt-one", claim_path=full_scope,
                         expected_postimages=json.dumps({path: hashlib.sha256(source.read_bytes()).hexdigest()}))
        return store, root, claim, args

    def test_expired_exact_done_registration_can_enqueue_then_release(self):
        store, root, claim, args = self.expired_registration_completion()
        with patch.object(coord, "SCRIPT_DIR", root / "scripts"), \
                patch.object(coord, "fleet_run_lookup", return_value=lambda _: "DONE"), \
                patch.object(coord, "_notify_vision"):
            result, code = coord.cmd_enqueue_verify(store, args)
            self.assertEqual((code, result["status"]), (0, "enqueued"), result)
            ticket = result["ticket"]
            self.assertEqual(ticket["paths"], args.path)
            self.assertEqual(ticket["completion"]["registrationAttemptId"], "attempt-one")
            self.assertEqual(ticket["completion"]["claimPaths"], claim["paths"])
            self.assertEqual(store.load()["claims"], [claim])
            again, again_code = coord.cmd_enqueue_verify(store, args)
            self.assertEqual((again_code, again["ticket"]["id"]), (0, ticket["id"]))
            release_args = Namespace(**(vars(args) | {"path": claim["paths"]}))
            released, release_code = coord.cmd_release_edit(store, release_args)
            self.assertEqual((release_code, released["released"], released["remaining"]),
                             (0, claim["paths"], []))
        self.assertEqual(store.load()["claims"], [])
        self.assertEqual(store.load()["verifyQueue"], [ticket])

    def test_unproven_done_registration_does_not_enqueue_or_block_reaping(self):
        overrides = ({"registration_attempt_id": None}, {"registration_attempt_id": "another-attempt"},
                     {"claim_gen": 1}, {"run_id": "wrong-run"}, {"task_id": "wrong-job"},
                     {"claim_acquired_at": "2026-01-01T00:00:00+00:00"}, {"claim_path": []},
                     {"claim_path": ["main/resources/changed.txt"]}, {"expected_postimages": "{}"})
        for fields in overrides:
            with self.subTest(fields=fields):
                store, root, _, args = self.expired_registration_completion()
                with patch.object(coord, "SCRIPT_DIR", root / "scripts"), \
                        patch.object(coord, "fleet_run_lookup", return_value=lambda _: "DONE"):
                    reply, code = coord.cmd_enqueue_verify(store, Namespace(**(vars(args) | fields)))
                self.assertEqual((code, reply["status"]), (3, "denied"))
                self.assertEqual(store.load()["verifyQueue"], [])
                self.assertEqual(store.load()["claims"], [])

    def test_done_registration_ticket_leaves_original_expiry_reapable(self):
        store, root, _, args = self.expired_registration_completion()
        with patch.object(coord, "SCRIPT_DIR", root / "scripts"), \
                patch.object(coord, "fleet_run_lookup", return_value=lambda _: "DONE"), \
                patch.object(coord, "_notify_vision"):
            result, code = coord.cmd_enqueue_verify(store, args)
            self.assertEqual((code, result["status"]), (0, "enqueued"), result)
            result_claim, claim_code = coord.cmd_claim_edit(store, Namespace(
                worker="successor", pid=None, path=args.path, ttl_sec=300))
        self.assertEqual((claim_code, result_claim["reaped"]["claimsReaped"]), (0, 1))
        self.assertEqual(store.load()["claims"], [result_claim["claim"]])
        self.assertEqual(store.load()["verifyQueue"], [result["ticket"]])

    def test_completed_ticket_and_exact_release_commit_before_successor(self):
        store, root, claim, args = self.expired_registration_completion()
        args.release_on_enqueue = True
        expected_receipt = {
            "worker": "writer", "run_id": "done-run", "claimGen": 2,
            "acquiredAt": claim["acquiredAt"], "taskId": "job",
            "registrationAttemptId": "attempt-one", "paths": claim["paths"],
        }
        with patch.object(coord, "SCRIPT_DIR", root / "scripts"), \
                patch.object(coord, "fleet_run_lookup", return_value=lambda _: "DONE"), \
                patch.object(coord, "_notify_vision"), patch.object(store, "save", wraps=store.save) as saves:
            result, code = coord.cmd_enqueue_verify(store, args)
            self.assertEqual((code, result["status"]), (0, "enqueued"), result)
            self.assertEqual(saves.call_count, 1)
            persisted = store.load()
            self.assertEqual(persisted["claims"], [])
            self.assertEqual(persisted["verifyQueue"], [result["ticket"]])
            self.assertEqual(result["ticket"]["releaseReceipt"], expected_receipt)
            successor, claim_code = coord.cmd_claim_edit(store, Namespace(
                worker="writer", pid=None, path=args.path, ttl_sec=300, task_id="successor-job",
                registration_attempt_id="attempt-two"))
            self.assertEqual(claim_code, 0)
            self.assertEqual(successor["reaped"]["claimsReaped"], 0)
            before_retry = store.state_path.read_bytes()
            self.assertEqual(coord.cmd_enqueue_verify(store, args)[1], 3)
            self.assertEqual(store.state_path.read_bytes(), before_retry)

    def test_atomic_release_can_attach_receipt_to_existing_valid_ticket(self):
        store, root, claim, args = self.expired_registration_completion()
        with patch.object(coord, "SCRIPT_DIR", root / "scripts"), \
                patch.object(coord, "fleet_run_lookup", return_value=lambda _: "DONE"), \
                patch.object(coord, "_notify_vision"):
            first, code = coord.cmd_enqueue_verify(store, args)
            self.assertEqual((code, first["status"]), (0, "enqueued"))
            self.assertNotIn("releaseReceipt", first["ticket"])
            self.assertEqual(store.load()["claims"], [claim])
            args.release_on_enqueue = True
            second, code = coord.cmd_enqueue_verify(store, args)
        self.assertEqual((code, second["ticket"]["id"]), (0, first["ticket"]["id"]))
        self.assertEqual(second["ticket"]["releaseReceipt"]["paths"], claim["paths"])
        self.assertEqual(store.load()["claims"], [])
        self.assertEqual(store.load()["verifyQueue"], [second["ticket"]])

    def test_atomic_release_refuses_denied_or_ignored_completion(self):
        store, root, claim, args = self.expired_registration_completion()
        args.release_on_enqueue = True
        with patch.object(coord, "SCRIPT_DIR", root / "scripts"), \
                patch.object(coord, "fleet_run_lookup", return_value=lambda _: "DONE"):
            denied, code = coord.cmd_enqueue_verify(store, Namespace(
                **(vars(args) | {"registration_attempt_id": "different-attempt"})))
            self.assertEqual((code, denied["status"]), (3, "denied"))
            self.assertEqual(store.load()["claims"], [claim])
            with store.mutex():
                doc = store.load()
                doc["claims"][0]["preimages"].update(json.loads(args.expected_postimages))
                store.save(doc)
            ignored, code = coord.cmd_enqueue_verify(store, args)
        self.assertEqual((code, ignored["status"]), (0, "ignored"))
        self.assertEqual(store.load()["claims"][0]["registrationAttemptId"], "attempt-one")
        self.assertEqual(store.load()["verifyQueue"], [])

    def test_atomic_release_requires_tagged_completed_edit(self):
        advisory = self.run_cli("enqueue-verify", "--worker", "writer", "--release-on-enqueue")
        self.assertEqual(advisory.returncode, 3)
        self.assertEqual(self.body(advisory)["reason"], "completion-release-requires-completed-edit")
        store, root, claim, args = self.expired_registration_completion()
        with store.mutex():
            doc = store.load()
            doc["claims"][0].pop("registrationAttemptId")
            store.save(doc)
        claim.pop("registrationAttemptId")
        args.registration_attempt_id = None
        args.release_on_enqueue = True
        with patch.object(coord, "SCRIPT_DIR", root / "scripts"), \
                patch.object(coord, "fleet_run_lookup", return_value=lambda _: "DONE"):
            denied, code = coord.cmd_enqueue_verify(store, args)
        self.assertEqual((code, denied["reason"]), (3, "completion-release-binding-unproven"))
        self.assertEqual(store.load()["claims"], [claim])
        self.assertEqual(store.load()["verifyQueue"], [])

    def test_claim_edit_disjoint_workers(self):
        a = self.run_cli("claim-edit", "--worker", "w1",
                         "--path", "scripts/foo.py")
        b = self.run_cli("claim-edit", "--worker", "w2",
                         "--path", "scripts/bar.py")
        self.assertEqual(a.returncode, 0, a.stdout)
        self.assertEqual(b.returncode, 0, b.stdout)
        self.assertEqual(self.body(a)["status"], "claimed")

    def test_claim_edit_overlap_conflict(self):
        self.run_cli("claim-edit", "--worker", "w1",
                     "--path", "scripts/central")
        hit = self.run_cli("claim-edit", "--worker", "w2",
                           "--path", "scripts/central/x.py")
        self.assertEqual(hit.returncode, 7, hit.stdout)
        doc = self.body(hit)
        self.assertEqual(doc["reason"], "source-target-overlap")
        self.assertEqual(doc["conflicts"][0]["owner"], "w1")

    def test_claim_edit_same_worker_extends(self):
        self.run_cli("claim-edit", "--worker", "w1", "--path", "a/b.py")
        again = self.run_cli("claim-edit", "--worker", "w1",
                             "--path", "a/c.py")
        self.assertEqual(again.returncode, 0, again.stdout)
        self.assertEqual(self.body(again)["claim"]["paths"],
                         ["a/b.py", "a/c.py"])

    def test_claim_edit_extension_without_pid_preserves_live_owner_after_ttl(self):
        store = coord.Store(Path(self.store) / "bound-owner")
        now = coord.utc_now()
        original = Namespace(worker="w1", path=["a/b.py"], pid=9876, ttl_sec=30)
        extension = Namespace(worker="w1", path=["a/c.py"], pid=None, ttl_sec=30)
        with patch.object(coord, "utc_now", return_value=now), \
                patch.object(coord, "pid_state", return_value=("alive", 123)):
            first, first_code = coord.cmd_claim_edit(store, original)
            refreshed, refreshed_code = coord.cmd_claim_edit(store, extension)
            self.assertEqual((first_code, refreshed_code), (0, 0))
            self.assertEqual(refreshed["claim"]["paths"], ["a/b.py", "a/c.py"])
            snapshot = store.load()
            coord.reap_stale(snapshot, now + timedelta(seconds=31))
        self.assertEqual(len(snapshot["claims"]), 1)
        for key in ("pid", "pidStart", "hostHash"):
            self.assertEqual(snapshot["claims"][0][key], first["claim"][key])

    def test_release_edit_frees_overlap(self):
        self.run_cli("claim-edit", "--worker", "w1", "--path", "a/b.py")
        rel = self.run_cli("release-edit", "--worker", "w1")
        self.assertEqual(rel.returncode, 0, rel.stdout)
        self.assertEqual(self.body(rel)["released"], ["a/b.py"])
        retry = self.run_cli("claim-edit", "--worker", "w2",
                             "--path", "a/b.py")
        self.assertEqual(retry.returncode, 0, retry.stdout)

    def test_release_edit_subset(self):
        self.run_cli("claim-edit", "--worker", "w1",
                     "--path", "a/b.py", "--path", "a/c.py")
        rel = self.run_cli("release-edit", "--worker", "w1",
                           "--path", "a/b.py")
        self.assertEqual(self.body(rel)["released"], ["a/b.py"])
        block = self.run_cli("claim-edit", "--worker", "w2",
                             "--path", "a/c.py")
        self.assertEqual(block.returncode, 7, block.stdout)

    def test_worker_denied_port_auth(self):
        denied = self.run_cli("acquire-port-auth", "--worker", "w1",
                              "--role", "worker")
        self.assertEqual(denied.returncode, 3, denied.stdout)
        doc = self.body(denied)
        self.assertEqual(doc["reason"], "role-requires-coordinator")
        self.assertIn("enqueue-verify", doc["hint"])

    def test_port_auth_serialized(self):
        one = self.run_cli("acquire-port-auth", "--worker", "c1",
                           "--role", "coordinator")
        two = self.run_cli("acquire-port-auth", "--worker", "c2",
                           "--role", "coordinator")
        self.assertEqual(one.returncode, 0, one.stdout)
        self.assertEqual(two.returncode, 7, two.stdout)
        self.assertEqual(self.body(two)["reason"], "port-auth-held")
        self.run_cli("release-port-auth", "--worker", "c1")
        retry = self.run_cli("acquire-port-auth", "--worker", "c2",
                             "--role", "coordinator")
        self.assertEqual(retry.returncode, 0, retry.stdout)

    def test_port_auth_conflict_only_saves_actual_reaping(self):
        store = coord.Store(self.store)
        now = coord.utc_now()
        holder = coord._entry("holder", None, 300, now)
        expired = dict(coord._entry("expired", None, -60, now), paths=["a/expired.py"])
        args = Namespace(role="coordinator", worker="requester", pid=None, ttl_sec=300, fence_writers=False)
        with store.mutex():
            store.save({"claims": [], "portAuth": holder, "verifyQueue": []})
        before = store.state_path.read_bytes()
        with patch.object(store, "save", wraps=store.save) as save:
            reply, code = coord.cmd_acquire_port_auth(store, args)
            self.assertEqual((code, reply["reason"], reply["holder"]), (7, "port-auth-held", holder))
            save.assert_not_called()
        self.assertEqual(store.state_path.read_bytes(), before)

        with store.mutex():
            state = store.load()
            state["claims"].append(expired)
            store.save(state)
        with patch.object(store, "save", wraps=store.save) as save:
            reply, code = coord.cmd_acquire_port_auth(store, args)
            self.assertEqual((code, reply["reason"], reply["holder"]), (7, "port-auth-held", holder))
            save.assert_called_once()
        state = store.load()
        self.assertEqual((state["claims"], state["portAuth"], state["verifyQueue"]), ([], holder, []))

    def test_reconcile_overlap_conflict_saves_actual_reaping(self):
        store = coord.Store(self.store)
        now = coord.utc_now()
        file_path = "main/resources/synthetic-verify.txt"
        current = dict(coord._entry("active-owner", None, 300, now), paths=[file_path])
        expired = dict(coord._entry("expired", None, -60, now), paths=["a/expired.py"])
        auth = coord._entry("expired-auth", None, -60, now)
        ticket = {"id": "vq-overlap", "worker": "previous-owner", "state": "pending",
                  "paths": [file_path], "postimages": {file_path: "a" * 64}}
        args = Namespace(role="coordinator", worker=None, ticket=ticket["id"], replacement=None)
        with store.mutex():
            store.save({"claims": [current, expired], "portAuth": auth, "verifyQueue": [ticket]})

        with patch.object(store, "save", wraps=store.save) as save:
            reply, code = coord.cmd_reconcile_verify(store, args)
            self.assertEqual((code, reply["reason"]), (7, "active-claim-overlaps-ticket"))
            save.assert_called_once()
            state = store.load()
            self.assertEqual((state["claims"], state["portAuth"], state["verifyQueue"]), ([current], None, [ticket]))
            save.reset_mock()
            reply, code = coord.cmd_reconcile_verify(store, args)
            self.assertEqual((code, reply["reason"]), (7, "active-claim-overlaps-ticket"))
            save.assert_not_called()

    def test_enqueue_verify_ticket(self):
        enq = self.run_cli("enqueue-verify", "--worker", "w1",
                           "--note", "need restart", "--path", "a/b.py")
        self.assertEqual(enq.returncode, 0, enq.stdout)
        ticket = self.body(enq)["ticket"]
        self.assertEqual(ticket["state"], "pending")
        self.assertEqual(ticket["paths"], ["a/b.py"])
        status = self.run_cli("status", "--compact")
        self.assertEqual(self.body(status)["counts"]["verifyPending"], 1)

    def test_reap_stale_dead_pid(self):
        gone = dead_pid()
        self.run_cli("claim-edit", "--worker", "ghost",
                     "--pid", str(gone), "--path", "dead/zone.py")
        reap = self.run_cli("reap-stale")
        doc = self.body(reap)
        self.assertEqual(reap.returncode, 0, reap.stdout)
        self.assertEqual(doc["claimsReaped"], 1)
        freed = self.run_cli("claim-edit", "--worker", "w9",
                             "--path", "dead/zone.py")
        self.assertEqual(freed.returncode, 0, freed.stdout)

    def test_reap_stale_dead_port_auth(self):
        gone = dead_pid()
        self.run_cli("acquire-port-auth", "--worker", "c1",
                     "--role", "coordinator", "--pid", str(gone))
        reap = self.run_cli("reap-stale")
        self.assertTrue(self.body(reap)["portAuthReaped"])
        took = self.run_cli("acquire-port-auth", "--worker", "c2",
                            "--role", "coordinator")
        self.assertEqual(took.returncode, 0, took.stdout)

    def test_check_role(self):
        no = self.run_cli("check-role", "--role", "worker",
                          "--action", "acquire-port-auth")
        yes = self.run_cli("check-role", "--role", "coordinator",
                           "--action", "acquire-port-auth")
        ok = self.run_cli("check-role", "--role", "worker",
                          "--action", "claim-edit")
        self.assertEqual(no.returncode, 3)
        self.assertFalse(self.body(no)["allowed"])
        self.assertEqual(yes.returncode, 0)
        self.assertTrue(self.body(yes)["allowed"])
        self.assertEqual(ok.returncode, 0)

    def test_status_compact_json(self):
        proc = self.run_cli("status", "--compact")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        doc = self.body(proc)
        self.assertEqual(doc["schemaVersion"],
                         "awx.central-exec-coordinator.v1")
        self.assertIn("counts", doc)
        self.assertNotIn("\n", proc.stdout.strip())

    def test_status_read_only_does_not_initialize_an_empty_store(self):
        proc = self.run_cli("status", "--compact", "--read-only")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertEqual(list(Path(self.store).iterdir()), [])

    @unittest.skipUnless(os.name == "nt", "Windows read-only lock attribute")
    def test_status_reads_without_mutating_a_read_only_store(self):
        state = Path(self.store) / "state.json"
        lock = Path(self.store) / "state.lock"
        original = b'{"claims":[{"expiresAt":"2000-01-01T00:00:00Z"}],"verifyQueue":[],"portAuth":null}'
        state.write_bytes(original)
        lock.write_bytes(b"\0")
        for path in (state, lock):
            path.chmod(stat.S_IREAD)
            self.addCleanup(path.chmod, stat.S_IREAD | stat.S_IWRITE)
        proc = self.run_cli("status", "--compact", "--read-only")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertEqual(self.body(proc)["counts"]["claims"], 0)
        self.assertEqual(state.read_bytes(), original)
        self.assertEqual(lock.read_bytes(), b"\0")
        for path in (state, lock):
            path.chmod(stat.S_IREAD | stat.S_IWRITE)
        ordinary = self.run_cli("status", "--compact")
        self.assertEqual(ordinary.returncode, 0, ordinary.stdout)
        self.assertEqual(json.loads(state.read_bytes())["claims"], [])

    def test_canon_normalizes_repo_relative(self):
        proc = self.run_cli("claim-edit", "--worker", "w1",
                            "--path", r".\Scripts\Sub\X.PY")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertEqual(self.body(proc)["claim"]["paths"],
                         ["scripts/sub/x.py"])

    def test_canon_rejects_bad_paths(self):
        for bad in ("../outside.py", "C:/abs/x.py", ".git/config"):
            proc = self.run_cli("claim-edit", "--worker", "w1",
                                "--path", bad)
            self.assertEqual(proc.returncode, 6, bad + proc.stdout)
            self.assertEqual(self.body(proc)["reason"],
                             "target-path-invalid")

    def test_design_ticket_reservation_is_atomic_and_ends_with_port_authority(self):
        for worker in ('style', 'other'):
            self.assertEqual(self.run_cli('enqueue-verify', '--worker', worker).returncode, 0)
        auth = self.run_cli('acquire-port-auth', '--worker', 'cycle', '--role', 'coordinator',
                            '--pid', str(os.getpid()), '--fence-writers')
        self.assertEqual(auth.returncode, 0)
        store = coord.Store(Path(self.store))
        style, other = store.load()['verifyQueue']
        resolve = ('resolve-verify', '--role', 'coordinator', '--verdict', 'failed')
        self.assertFalse(coord.reserve_rollout_tickets(store, 'wrong', [style]))
        self.assertTrue(coord.reserve_rollout_tickets(store, 'cycle', [style]))
        refresh = self.run_cli('acquire-port-auth', '--worker', 'cycle', '--role', 'coordinator',
                               '--pid', str(os.getpid()), '--fence-writers')
        self.assertEqual(self.body(refresh)['reason'], 'ticket-in-rollout')
        self.assertEqual(self.run_cli(*resolve, '--ticket', other['id']).returncode, 0)
        for command in (resolve, (*resolve, '--ticket', style['id']),
                        ('reconcile-verify', '--role', 'coordinator', '--ticket', style['id'])):
            self.assertEqual(self.body(self.run_cli(*command))['reason'], 'ticket-in-rollout')
        self.assertEqual(self.run_cli('release-port-auth', '--worker', 'cycle').returncode, 0)
        self.assertEqual(self.run_cli(*resolve, '--ticket', style['id']).returncode, 0)
        self.assertEqual(self.run_cli('acquire-port-auth', '--worker', 'cycle', '--role', 'coordinator',
                                      '--pid', str(os.getpid()), '--fence-writers').returncode, 0)
        self.assertFalse(coord.reserve_rollout_tickets(store, 'cycle', [style]))

    def test_resolve_verify_requires_coordinator_and_drains_pending(self):
        self.run_cli("enqueue-verify", "--worker", "w1", "--note", "chat fix")
        self.run_cli("enqueue-verify", "--worker", "w2", "--note", "rag fix")
        denied = self.run_cli("resolve-verify", "--role", "worker")
        self.assertEqual(denied.returncode, 3)
        self.assertEqual(self.body(denied)["reason"],
                         "role-requires-coordinator")
        ok = self.run_cli("resolve-verify", "--role", "coordinator",
                          "--verdict", "verified", "--cycle-id", "cyc-1")
        self.assertEqual(ok.returncode, 0, ok.stdout)
        body = self.body(ok)
        self.assertEqual(body["resolvedCount"], 2)
        self.assertEqual(body["pendingRemaining"], 0)
        st = self.body(self.run_cli("status", "--compact"))
        self.assertEqual(st["counts"]["verifyPending"], 0)

    def test_claim_generation_and_run_id_fence_stale_release(self):
        c1 = self.run_cli("claim-edit", "--worker", "w1", "--run-id", "r1",
                          "--path", "a/b.py")
        self.assertEqual(c1.returncode, 0, c1.stdout)
        self.assertEqual(self.body(c1)["claim"]["generation"], 1)
        c2 = self.run_cli("claim-edit", "--worker", "w1", "--run-id", "r2",
                          "--path", "a/b.py")
        self.assertEqual(c2.returncode, 0, c2.stdout)
        self.assertEqual(self.body(c2)["claim"]["generation"], 2)
        stale_gen = self.run_cli("release-edit", "--worker", "w1", "--claim-gen", "1")
        self.assertEqual(stale_gen.returncode, 3, stale_gen.stdout)
        self.assertEqual(self.body(stale_gen)["reason"], "claim-generation-mismatch")
        stale_run = self.run_cli("release-edit", "--worker", "w1", "--run-id", "r1")
        self.assertEqual(stale_run.returncode, 3, stale_run.stdout)
        self.assertEqual(self.body(stale_run)["reason"], "claim-run-id-mismatch")
        ok_rel = self.run_cli("release-edit", "--worker", "w1",
                              "--run-id", "r2", "--claim-gen", "2")
        self.assertEqual(ok_rel.returncode, 0, ok_rel.stdout)

    def test_expired_live_pid_claim_is_not_reaped(self):
        claim = self.run_cli("claim-edit", "--worker", "live-writer",
                             "--pid", str(os.getpid()), "--ttl-sec", "0",
                             "--path", "a/live.py")
        self.assertEqual(claim.returncode, 0, claim.stdout)
        reap = self.run_cli("reap-stale")
        self.assertEqual(reap.returncode, 0, reap.stdout)
        self.assertEqual(self.body(reap)["claimsReaped"], 0)
        status = self.run_cli("status", "--compact", "--read-only")
        self.assertEqual(self.body(status)["counts"]["claims"], 1)

    def test_expired_unbound_claim_uses_ttl_fallback(self):
        claim = self.run_cli("claim-edit", "--worker", "unbound-writer",
                             "--ttl-sec", "0", "--path", "a/unbound.py")
        self.assertEqual(claim.returncode, 0, claim.stdout)
        reap = self.run_cli("reap-stale")
        self.assertEqual(reap.returncode, 0, reap.stdout)
        self.assertEqual(self.body(reap)["claimsReaped"], 1)

    def test_expired_bound_but_unverifiable_claim_is_not_reaped(self):
        now = coord.utc_now()
        entry = {"worker": "opaque-writer", "pid": os.getpid(), "pidStart": None,
                 "acquiredAt": (now - coord.timedelta(seconds=600)).isoformat(),
                 "expiresAt": (now - coord.timedelta(seconds=1)).isoformat(),
                 "paths": ["opaque/a.py"]}
        doc = {"claims": [dict(entry)], "portAuth": None}
        changed = coord.reap_stale(doc, now)
        self.assertEqual(changed["claimsReaped"], 0)
        self.assertEqual(len(doc["claims"]), 1)

    def test_remote_host_pid_is_not_proven_dead_locally(self):
        gone = dead_pid()
        now = coord.utc_now()
        entry = {"worker": "remote-writer", "pid": gone, "pidStart": 1,
                 "hostHash": "0" * 64,
                 "acquiredAt": now.isoformat(),
                 "expiresAt": (now + coord.timedelta(seconds=300)).isoformat(),
                 "paths": ["remote/a.py"]}
        doc = {"claims": [dict(entry)], "portAuth": None}
        changed = coord.reap_stale(doc, now)
        self.assertEqual(changed["claimsReaped"], 0)
        self.assertEqual(len(doc["claims"]), 1)
        entry["hostHash"] = coord.machine_host_hash()
        doc = {"claims": [dict(entry)], "portAuth": None}
        changed = coord.reap_stale(doc, now)
        self.assertEqual(changed["claimsReaped"], 1)
        self.assertEqual(doc["claims"], [])

    def test_release_edit_task_and_pid_owner_fence(self):
        claim = self.run_cli("claim-edit", "--worker", "owned-writer",
                             "--pid", str(os.getpid()), "--task-id", "task-one",
                             "--run-id", "run-one", "--path", "owned/a.py")
        self.assertEqual(claim.returncode, 0, claim.stdout)
        wrong_task = self.run_cli("release-edit", "--worker", "owned-writer",
                                  "--task-id", "task-other")
        self.assertEqual(wrong_task.returncode, 3, wrong_task.stdout)
        self.assertEqual(self.body(wrong_task)["reason"], "claim-task-id-mismatch")
        wrong_pid = self.run_cli("release-edit", "--worker", "owned-writer",
                                 "--pid", str(os.getpid() + 1))
        self.assertEqual(wrong_pid.returncode, 3, wrong_pid.stdout)
        self.assertEqual(self.body(wrong_pid)["reason"], "claim-owner-pid-mismatch")
        ok = self.run_cli("release-edit", "--worker", "owned-writer",
                          "--pid", str(os.getpid()), "--task-id", "task-one",
                          "--run-id", "run-one", "--claim-gen", "1")
        self.assertEqual(ok.returncode, 0, ok.stdout)
        self.assertEqual(self.body(ok)["released"], ["owned/a.py"])

    def test_acquire_port_auth_with_live_pid(self):
        proc = self.run_cli("acquire-port-auth", "--worker", "coord-live",
                            "--role", "coordinator", "--pid", str(os.getpid()))
        self.assertEqual(proc.returncode, 0, proc.stdout)
        body = self.body(proc)
        self.assertEqual(body["status"], "acquired")
        if os.name == "nt":
            self.assertIsNotNone(body["portAuth"]["pidStart"])
        rel = self.run_cli("release-port-auth", "--worker", "coord-live")
        self.assertEqual(rel.returncode, 0, rel.stdout)

    def test_release_by_id_verifies_optional_binding_and_nested_fleet_lookup(self):
        c1 = self.run_cli("claim-edit", "--worker", "w-nested", "--run-id", "run-gen1",
                          "--task-id", "t1", "--path", "n/a.py")
        self.assertEqual(c1.returncode, 0, c1.stdout)
        claim = self.body(c1)["claim"]
        bad = self.run_cli("release", "--id", claim["id"], "--run-id", "stale-run")
        self.assertEqual(bad.returncode, 3, bad.stdout)
        self.assertEqual(self.body(bad)["reason"], "claim-run-id-mismatch")
        ok = self.run_cli("release", "--id", claim["id"], "--worker", "w-nested",
                          "--run-id", "run-gen1", "--claim-gen", str(claim["generation"]))
        self.assertEqual(ok.returncode, 0, ok.stdout)

        unbound = self.run_cli("claim-edit", "--worker", "w-unbound-rel", "--path", "n/u.py")
        self.assertEqual(unbound.returncode, 0, unbound.stdout)
        u_claim = self.body(unbound)["claim"]
        bad_unbound = self.run_cli("release", "--id", u_claim["id"], "--run-id", "r-stale")
        self.assertEqual(bad_unbound.returncode, 3, bad_unbound.stdout)
        self.assertEqual(self.body(bad_unbound)["reason"], "claim-run-id-mismatch")
        rel_unbound = self.run_cli("release", "--id", u_claim["id"])
        self.assertEqual(rel_unbound.returncode, 0, rel_unbound.stdout)

        with tempfile.TemporaryDirectory() as td:
            nested_dir = Path(td) / "devin-fleet" / "wave1"
            nested_dir.mkdir(parents=True, exist_ok=True)
            (nested_dir / "wave1.fleet-progress.json").write_text(
                json.dumps({"jobs": {"j1": {"run_id": "20261209-100000-nested-111111", "state": "DONE"}}}),
                encoding="utf-8",
            )
            obs = coord.fleet_run_lookup(Path(td) / "devin-fleet")
            self.assertEqual(obs({"runId": "20261209-100000-nested-111111"}), "DONE")

    def test_registration_binding_requires_original_claim_and_exact_release(self):
        store = coord.Store(self.store)
        paths = ["a/one.py", "a/two.py"]
        claim_args = Namespace(worker="writer", path=paths, pid=None, ttl_sec=300,
                               task_id="job", registration_attempt_id="attempt-1")
        with patch.object(coord, "_claim_preimages", return_value={p: "a" * 64 for p in paths}), \
                patch.object(coord, "_notify_vision"):
            result, code = coord.cmd_claim_edit(store, claim_args)
        self.assertEqual(code, 0)
        original = result["claim"]
        release_args = dict(worker="writer", run_id="exact-run", task_id="job", path=paths,
                            claim_gen=original["generation"], claim_acquired_at=original["acquiredAt"],
                            registration_attempt_id="attempt-1")

        def bind(claim, run_id="exact-run"):
            return coord.bind_delegated_edit_run_outcome(
                self.store, "writer", ["A/Two.py", "a/one.py"], claim, run_id,
                registration_attempt_id="attempt-1")

        def release(**overrides):
            return coord.cmd_release_edit(store, Namespace(**(release_args | overrides)))

        with patch.object(coord, "fleet_run_lookup", return_value=lambda _: "DONE"), \
                patch.object(coord, "_notify_vision"):
            before = store.state_path.read_bytes()
            self.assertEqual(release()[0]["reason"], "claim-run-id-mismatch")
            for fields in ({"generation": None}, {"taskId": "other-job"},
                           {"registrationAttemptId": "attempt-2"}, {"paths": [paths[0]]},
                           {"preimages": {p: "b" * 64 for p in paths}}):
                with self.subTest(fields=fields):
                    self.assertFalse(bind(original | fields)["ok"])
            self.assertEqual(store.state_path.read_bytes(), before)
            self.assertEqual(bind(original)["claim"]["runId"], "exact-run")
            bound = store.state_path.read_bytes()
            self.assertEqual(bind(original)["status"], "bound")
            self.assertFalse(bind(original, "different-run")["ok"])
            for fields in ({"claim_gen": None}, {"run_id": None}, {"task_id": None},
                           {"claim_acquired_at": None}, {"path": [paths[0]]},
                           {"registration_attempt_id": "attempt-2"}):
                with self.subTest(fields=fields):
                    self.assertEqual(release(**fields)[1], 3)
            self.assertEqual(store.state_path.read_bytes(), bound)
            receipt, code = release()
            self.assertEqual((code, receipt["released"], receipt["remaining"]), (0, paths, []))
            self.assertEqual(release()[0]["reason"], "claim-not-found-or-expired")
        self.assertEqual(store.load()["claims"], [])

    def test_late_receipt_cannot_bind_to_reacquired_name(self):
        store = coord.Store(self.store)
        path = "a/source.py"
        args = Namespace(worker="writer", path=[path], pid=None, ttl_sec=0,
                         task_id="job", registration_attempt_id="attempt-1")
        with patch.object(coord, "_claim_preimages", return_value={path: None}), \
                patch.object(coord, "_notify_vision"):
            first, _ = coord.cmd_claim_edit(store, args)
            original = first["claim"]
            self.assertEqual(coord.cmd_claim_edit(store, args)[1], 7)
            result = coord.inspect_and_reap_stale(store)
            self.assertEqual(result["heldAmbiguous"][0]["reason"], "registration_run_unbound")
            released, code = coord.cmd_release_edit(store, Namespace(
                **vars(args), claim_gen=original["generation"], claim_acquired_at=original["acquiredAt"]))
            self.assertEqual((code, released["released"]), (0, [path]))
            args.registration_attempt_id = "attempt-2"
            second, code = coord.cmd_claim_edit(store, args)
        self.assertEqual(code, 0)
        self.assertEqual(second["claim"]["generation"], original["generation"])
        late = coord.bind_delegated_edit_run_outcome(
            self.store, "writer", [path], original, "late-run", registration_attempt_id="attempt-1")
        self.assertEqual(late["reason"], "claim-acquisition-mismatch")
        self.assertNotIn("runId", store.load()["claims"][0])

    def test_denied_bind_persists_expired_unbound_claim_and_port_reap(self):
        store = coord.Store(self.store)
        now = coord.utc_now()
        dead = coord._entry("expired", None, -5, now)
        with store.mutex():
            store.save({"claims": [{**dead, "paths": ["a/expired.py"]}],
                        "portAuth": dead, "verifyQueue": [{"id": "pending"}]})
        reply, code = coord.cmd_bind_edit_run(store, Namespace(
            worker="expired", path=["a/expired.py"], run_id="late-run", claim_gen=1,
            claim_acquired_at=dead["acquiredAt"]))
        self.assertEqual((code, reply["reason"]), (3, "claim-not-found-or-expired"))
        state = store.load()
        self.assertEqual(state["claims"], [])
        self.assertIsNone(state["portAuth"])
        self.assertEqual(state["verifyQueue"], [{"id": "pending"}])

    def test_takeover_release_requires_exact_scope_and_stopped_pid_owner(self):
        store = coord.Store(self.store)
        paths = ["a/one.py", "a/two.py"]
        with patch.object(coord, "_notify_vision"):
            result, code = coord.cmd_claim_edit(store, Namespace(
                worker="worker", path=paths, pid=os.getpid(), ttl_sec=300))
        self.assertEqual(code, 0)
        claim = result["claim"]
        args = Namespace(worker="worker", path=[paths[0]], claim_gen=claim["generation"],
                         claim_acquired_at=claim["acquiredAt"], require_full_scope=True,
                         require_owner_stopped=True)
        before = store.state_path.read_bytes()
        self.assertEqual(coord.cmd_release_edit(store, args)[0]["reason"], "claim-paths-mismatch")
        args.path = paths
        self.assertEqual(coord.cmd_release_edit(store, args)[0]["reason"], "claim-owner-stop-unproven")
        self.assertEqual(store.state_path.read_bytes(), before)
        with patch.object(coord, "pid_state", return_value=("exited", None)), patch.object(coord, "_notify_vision"):
            released, code = coord.cmd_release_edit(store, args)
        self.assertEqual((code, released["released"], released["remaining"]), (0, paths, []))

    def test_native_conflicts_skip_unrelated_reads_and_only_save_real_reap(self):
        root = Path(self.store)
        store = coord.Store(root / "store")
        fleet = root / "data" / "devin-fleet"
        run_id = "fixture-native-run"
        record = fleet.parent / "devin-sub" / run_id / "sub-run.json"
        record.parent.mkdir(parents=True)
        record.write_text('{"state":"RUNNING","terminal":false}', encoding="utf-8")
        fleet.mkdir()
        for i in range(200):
            (fleet / f"{i}.fleet-progress.json").write_text('{"jobs":{}}', encoding="utf-8")
        for i in range(5):
            fallback = fleet / "sol62-fallback" / "wave" / str(i) / "result.json"
            fallback.parent.mkdir(parents=True)
            fallback.write_text('{"status":"DONE"}', encoding="utf-8")
        block = "a/blocked.py"
        args = Namespace(worker="holder", path=[block], pid=None, ttl_sec=300, run_id=run_id)
        with patch.object(coord, "DEFAULT_FLEET_DIR", fleet), patch.object(coord, "SCRIPT_DIR", root / "scripts"), \
                patch.object(coord, "_notify_vision"), patch.object(coord, "_claim_preimages", return_value={}), \
                patch.object(coord, "_read_run_manifest", wraps=coord._read_run_manifest) as reads, \
                patch.object(store, "save", wraps=store.save) as saves:
            self.assertEqual(coord.cmd_claim_edit(store, args)[1], 0)
            before = store.state_path.read_bytes()
            other = Namespace(worker="other", path=[block], pid=None, ttl_sec=300)
            saves.reset_mock()
            for _ in range(20):
                reply, code = coord.cmd_claim_edit(store, other)
                self.assertEqual((code, reply["reason"]), (7, "source-target-overlap"))
            self.assertEqual(saves.call_count, 0)
            self.assertFalse(any(call.args[0].is_relative_to(fleet) and call.args[0].is_file()
                                 for call in reads.call_args_list))
            self.assertEqual(store.state_path.read_bytes(), before)
            with store.mutex():
                state = store.load()
                state["portAuth"] = coord._entry("expired", None, -10, coord.utc_now())
                state["verifyQueue"] = [{"id": "pending"}]
                store.save(state)
            saves.reset_mock()
            self.assertEqual(coord.cmd_claim_edit(store, other)[1], 7)
            self.assertEqual(saves.call_count, 1)
            state = store.load()
            self.assertIsNone(state["portAuth"])
            self.assertEqual(state["verifyQueue"], [{"id": "pending"}])
            other.path = ["a/independent.py"]
            self.assertEqual(coord.cmd_claim_edit(store, other)[1], 0)


if __name__ == "__main__":
    unittest.main()
