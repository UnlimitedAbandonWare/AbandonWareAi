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


if __name__ == "__main__":
    unittest.main()
