#!/usr/bin/env python3
"""Targeted regression tests for w14 coordinator fencing, verify-ticket attribution, and live-log stall triage."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import central_exec_coordinator as coord  # noqa: E402
import devin_fleet_orchestrate as fleet  # noqa: E402
import devin_fleet_parallel_ext as pext  # noqa: E402
import devin_fleet_rebalancer as rebalancer  # noqa: E402


class TestW14FleetHardening(unittest.TestCase):
    def test_release_failure_marks_worker_still_open_and_preserves_ticket_id(self) -> None:
        doc = {
            "store": self.enterContext(tempfile.TemporaryDirectory()),
            "workers": [
                {
                    "worker": "w-rt",
                    "access": "edit",
                    "run_id": "run-old",
                    "allowed_paths": ["main/java/com/example/lms/A.java"],
                    "claim": {"id": "ce-w-rt", "worker": "w-rt", "runId": "run-old", "generation": 1,
                              "paths": ["main/java/com/example/lms/a.java"],
                              "preimages": {"main/java/com/example/lms/a.java": None},
                              "acquiredAt": "2026-12-19T00:00:00+00:00"},
                }
            ],
        }
        store = coord.Store(doc["store"])
        with store.mutex():
            store.save(dict(store.load(), claims=[doc["workers"][0]["claim"]]))
        by_id = {"run-old": {"state": "DONE", "accepted": True, "acceptanceStatus": "PASS", "terminal": True}}

        seen_cmds: list[list[str]] = []

        def fake_detail(w, store, devin_sub):
            return {"ok": True, "status": "enqueued", "ticketId": "vq-12345", "paths": w["allowed_paths"]}

        def fake_proc(argv, timeout=180):
            seen_cmds.append(argv)
            return {"status": "denied", "reason": "claim-generation-mismatch"}

        with mock.patch.object(pext, "publish_runtime_completion_detail", fake_detail), \
             mock.patch.object(fleet, "run_process", fake_proc):
            released, still_open = fleet._release_terminal_workers(doc, by_id, dry_run=False)

        self.assertEqual(doc["workers"][0]["verifyTicketId"], "vq-12345")
        self.assertEqual(still_open, ["w-rt"])
        self.assertFalse(doc["workers"][0]["released"])
        self.assertIn("w-rt:FAIL:claim-generation-mismatch", released)
        self.assertIn("--run-id", seen_cmds[0])
        self.assertIn("--claim-gen", seen_cmds[0])

    def test_publish_runtime_completion_detail_fails_closed_without_ticket_id(self) -> None:
        source = "main/resources/static/js/chat.js"
        w = {"worker": "w1", "run_id": "r1", "accepted": True, "allowed_paths": [source],
             "claim": {"generation": 1, "acquiredAt": "2026-12-02T12:00:00+00:00"}}

        def fake_sub(argv, devin_sub=None, timeout=180):
            return {
                "ok": True,
                "run_id": "r1",
                "accepted": True,
                "acceptanceStatus": "PASS",
                "result_json": {"status": "DONE", "changedFiles": [{"path": source, "sha256": "b" * 64}]},
            }

        with mock.patch.object(fleet, "run_devin_sub", fake_sub), \
             mock.patch.object(fleet, "run_process", return_value={"status": "enqueued"}), \
             mock.patch("vibe_chat_autorefresh.packaged_path", return_value=True):
            detail = pext.publish_runtime_completion_detail(w, "C:/tmp/s", None)
        self.assertFalse(detail["ok"])

        with mock.patch.object(fleet, "run_devin_sub", fake_sub), \
             mock.patch.object(fleet, "run_process", return_value={"status": "enqueued", "ticket": {"id": "vq-999"}}), \
             mock.patch("vibe_chat_autorefresh.packaged_path", return_value=True):
            ok = pext.publish_runtime_completion(w, "C:/tmp/s", None)
        self.assertTrue(ok)
        self.assertEqual(w["verifyTicketId"], "vq-999")

    def test_rebalancer_live_log_stall_detection_and_claim_gen_rebind(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="w14_reb_"))
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        run_dir = tmp / "run-live"
        (run_dir / "runner-output").mkdir(parents=True)
        live_log = run_dir / "runner-output" / "command.live.log"
        live_log.write_text("waiting...\n", encoding="utf-8")
        old_time = time.time() - 420.0
        os.utime(live_log, (old_time, old_time))

        store_dir = tmp / "coord"
        store = coord.Store(store_dir)
        claimed, rc = coord.cmd_claim_edit(store, type("Args", (), {"worker": "w-a", "path": ["scripts/foo.py"],
                                               "pid": None, "ttl_sec": 900, "run_id": "run-1"})())
        self.assertEqual(rc, 0)

        manifest_path = tmp / "manifest.json"
        manifest_path.write_text(
            json.dumps({
                "fleetId": "f-test",
                "store": str(store_dir),
                "workers": [
                    {"worker": "w-a", "run_id": "run-1", "access": "edit", "allowed_paths": ["scripts/foo.py"],
                     "model": "swe-2-1-max", "claim": claimed["claim"]},
                    {"worker": "w-b", "run_id": "run-2", "access": "read-only", "model": "swe-2-flash-max"},
                ],
            }),
            encoding="utf-8",
        )

        old = {"run_id": "run-1", "state": "RUNNING", "runDir": str(run_dir), "pid": None}

        def fake_status(rids):
            return {
                "results": [
                    old,
                    {"run_id": "run-2", "state": "DONE", "accepted": True, "acceptanceStatus": "PASS"},
                ]
            }

        def fake_delegate(goal, acceptance, allowed_paths, **kw):
            self.assertIn("replaces=run-1", kw["context"])
            return {"ok": True, "run_id": "run-1-r1", "state": "PENDING"}

        # A stale log alone must never transfer an edit claim.
        stalled = rebalancer.rebalance_fleet(
            manifest_path, apply=True, stall_sec=300.0, batch_status_fn=fake_status,
            delegate_fn=lambda *a, **kw: self.fail("active writer replaced"),
            runs_dir=tmp, pid_alive_fn=lambda _p: False)
        self.assertFalse(stalled["respawns"])
        self.assertEqual(store.load()["claims"], [claimed["claim"]])

        old.update(state="FAILED", terminal=True, started=True, dispatchRunId="dispatch-1")
        (run_dir / "meta.json").write_text(json.dumps({"runDir": str(run_dir)}), encoding="utf-8")
        record = dict(scope="devin-dispatch", status="failed", runId="dispatch-1", cwd=str(tmp), pid=42,
                      ownerRun=dict(runId="dispatch-1", tool="run_verified_command"),
                      processExit=dict(pid=42, confirmed=True, scope="launched_process"))
        (run_dir / "runner-output" / "run.json").write_text(json.dumps(record), encoding="utf-8")

        def legacy_handoff(*args, **kwargs):
            return rebalancer._handoff_claim(*args, **kwargs)

        res = rebalancer.rebalance_fleet(
            manifest_path,
            repo_root=tmp,
            handoff_claim_fn=legacy_handoff,
            apply=True,
            stall_sec=300.0,
            batch_status_fn=fake_status,
            delegate_fn=fake_delegate,
            runs_dir=tmp,
            pid_alive_fn=lambda _p: False,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["respawns"]), 1)
        self.assertEqual(res["respawns"][0]["new_run_id"], "run-1-r1")
        self.assertGreaterEqual(res["respawns"][0]["claimGen"], 2)

        updated = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(updated["workers"][0]["run_id"], "run-1-r1")
        self.assertEqual(updated["workers"][0]["claim"], store.load()["claims"][0])
        self.assertEqual(updated["workers"][0]["claim"]["runId"], "run-1-r1")
        self.assertTrue(updated["workers"][0]["attemptId"].startswith("att-1-"))
        self.assertEqual(updated["workers"][1]["run_id"], "run-2")


if __name__ == "__main__":
    unittest.main()
