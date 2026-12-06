import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import shared_vision_commanders as commanders


class CommanderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = commanders.Store(self.root / "commanders")
        self.ids = {slot: str(uuid4()) for slot in commanders.SLOTS}
        self.command = [sys.executable, "-B", str(commanders.ROOT / "scripts/shared_vision_hub.py"),
                        "commander", "--store", str(self.root)]

    def args(self, op, slot, *tail):
        return [op, "--slot", slot, "--instance", self.ids[slot], *tail]

    def run_cli(self, *args, code=0):
        result = subprocess.run(self.command + list(args), cwd=commanders.ROOT, capture_output=True,
                                text=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def pulse(self, *slots):
        for slot in slots:
            self.run_cli(*self.args("pulse", slot, "--can-handoff"))

    def test_four_process_clients_request_and_acknowledge(self):
        self.pulse(*commanders.SLOTS)
        self.run_cli(*self.args("claim", "agy-01", "--task", "fixture-read", "--read-only", "--goal", "Review fixtures"))
        request = self.run_cli(*self.args("send", "agy-01", "--kind", "REVIEW_REQUEST", "--task", "fixture-read",
                                          "--to", "codex-02", "--note", "Verify the isolated records"))["signal"]
        statuses = [self.run_cli("status") for _ in commanders.SLOTS]
        self.assertTrue(all(status["tasks"] == statuses[0]["tasks"] and status["revision"] == statuses[0]["revision"]
                            for status in statuses))
        self.assertEqual(sum(row["defaultSol62"] for row in statuses[0]["sessions"].values()), 10)
        self.assertEqual(sum(row["defaultDevin"] for row in statuses[0]["sessions"].values()), 120)
        self.assertTrue(all(r["counts"]["devin"] is None for r in statuses[0]["sessions"].values()))
        self.assertEqual(self.run_cli("inbox", "--slot", "codex-02")[0]["id"], request)
        ack = ("--task", "fixture-read", "--signal", request, "--receipt", "fixture-review-received")
        before = self.store.state_path.read_bytes()
        self.run_cli(*self.args("ack", "codex-03", *ack), code=3)
        self.assertEqual(self.store.state_path.read_bytes(), before)
        received = self.run_cli(*self.args("ack", "codex-02", *ack))
        repeated = self.run_cli(*self.args("ack", "codex-02", *ack))
        self.assertEqual(received["signal"], repeated["signal"])
        self.assertTrue(repeated["unchanged"])
        self.assertEqual(self.run_cli("inbox", "--slot", "agy-01")[0]["replyTo"], request)

    def test_simultaneous_claim_has_one_winner_and_scope_remains_reserved(self):
        self.pulse("codex-01", "codex-02", "codex-03")
        gate = self.root / "start"
        wait_script = ("import pathlib,sys,time,runpy; sys.argv.pop(0); gate=pathlib.Path(sys.argv.pop(0)); "
                       "sys.path.insert(0, str(pathlib.Path(sys.argv[0]).parent)); "
                       "exec('while not gate.exists(): time.sleep(0.01)'); runpy.run_path(sys.argv[0],run_name='__main__')")
        children = []
        try:
            for slot in ("codex-01", "codex-02"):
                args = self.args("claim", slot, "--task", "fixture-race", "--goal", "Race", "--path", "docs/fixture-coord-race")
                child = subprocess.Popen([sys.executable, "-B", "-c", wait_script, str(gate), *self.command[2:], *args],
                                         cwd=commanders.ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                children.append(child)
            gate.touch()
            results = [child.communicate(timeout=30) for child in children]
            self.assertEqual(sorted(child.returncode for child in children), [0, 3], results)
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                    child.communicate()
        related = self.run_cli(*self.args("claim", "codex-03", "--task", "fixture-overlap", "--goal", "Overlap",
                                          "--path", r"DOCS\FIXTURE-COORD-RACE\file.py"), code=3)
        self.assertEqual(related["reason"], "SHARED_SCOPE")
        self.run_cli(*self.args("claim", "codex-03", "--task", "fixture-disjoint", "--goal", "Disjoint",
                                "--path", "docs/fixture-coord-races"))

    def test_rate_limit_keeps_independent_lane_open_and_counts_separate(self):
        self.pulse("agy-01", "codex-01")
        self.run_cli(*self.args("pulse", "agy-01", "--sol62", "1", "--devin", "0", "--count-ref", "fixture-running-ids"))
        self.run_cli(*self.args("send", "agy-01", "--kind", "RATE_LIMIT", "--provider", "devin", "--ref", "fixture-429",
                                "--to", "codex-01"))
        self.run_cli(*self.args("claim", "codex-01", "--task", "fixture-disjoint", "--goal", "Inspect artifacts", "--read-only"))
        status = self.run_cli("status")
        self.assertEqual(status["sessions"]["agy-01"]["status"], "RATE_LIMIT")
        self.assertEqual(status["sessions"]["agy-01"]["counts"]["devin"]["value"], 0)
        self.assertIsNone(status["sessions"]["codex-01"]["counts"]["devin"])
        for reason in ("AUTHENTICATION", "LOCAL_TIMEOUT", "DELIVERY_UNKNOWN"):
            self.run_cli(*self.args("send", "agy-01", "--kind", "BLOCKED", "--reason", reason))
        self.assertEqual([r["reason"] for r in self.run_cli("status")["signals"] if r["kind"] == "BLOCKED"],
                         ["AUTHENTICATION", "LOCAL_TIMEOUT", "DELIVERY_UNKNOWN"])

    def prepare_handoff(self):
        self.pulse("codex-01", "codex-02")
        task = "fixture-handoff"
        self.run_cli(*self.args("claim", "codex-01", "--task", task, "--goal", "Recover work", "--read-only"))
        sent = self.run_cli(*self.args("send", "codex-01", "--kind", "HANDOFF", "--to", "codex-02", "--task", task,
                                       "--confirmed", "Checked fixture", "--evidence", "test-result",
                                       "--open-item", "One check pending", "--next-check", "Run focused test"))["signal"]
        ack = self.run_cli(*self.args("ack", "codex-02", "--task", task, "--signal", sent, "--receipt", "fixture-received"))["signal"]
        return task, sent, ack

    def test_handoff_transfers_after_ack_and_fences_old_owner(self):
        task, sent, ack = self.prepare_handoff()
        self.run_cli(*self.args("transfer", "codex-01", "--task", task, "--signal", sent, "--ack", ack))
        row = self.run_cli("status")["tasks"][task]
        self.assertEqual((row["owner"], row["state"], row["handoffAck"]), ("codex-02", "WAITING", ack))
        self.run_cli(*self.args("pulse", "codex-01", "--task", task, "--state", "WORKING"), code=3)
        self.run_cli(*self.args("pulse", "codex-02", "--task", task, "--state", "WORKING"))

    def test_reboot_marks_activity_stale_and_invalidates_preboot_ack(self):
        task, sent, ack = self.prepare_handoff()
        doc = commanders.load(self.store)
        boot = commanders.utc_now() + timedelta(minutes=1)
        now = boot + timedelta(minutes=1)
        view = commanders.snapshot(doc, now, boot)
        self.assertEqual(view["sessions"]["codex-01"]["status"], "STALE")
        self.assertEqual(view["tasks"][task]["observedState"], "STALE")
        for slot in ("codex-01", "codex-02"):
            self.in_memory(doc, now, boot, *self.args("pulse", slot))
        self.assertEqual(doc["tasks"][task]["state"], "WAITING")
        with self.assertRaisesRegex(commanders.HubError, "handoff-ack-mismatch"):
            self.in_memory(doc, now, boot, *self.args("transfer", "codex-01", "--task", task, "--signal", sent, "--ack", ack))
        self.assertEqual(doc["tasks"][task]["owner"], "codex-01")

    def in_memory(self, doc, now, boot, *args):
        cli = commanders.parser().parse_args(["--store", str(self.root), *args])
        return commanders.mutate(self.store, doc, cli, now, boot)

    def test_missing_acceptance_preserves_reservation_and_bound_receipt_completes(self):
        self.pulse("codex-01")
        task = "fixture-acceptance"
        command = (sys.executable, "-B", "-c", "assert 2 + 2 == 4")
        self.run_cli(*self.args("claim", "codex-01", "--task", task, "--goal", "Inspect fixtures", "--read-only",
                                "--accept-command", *command))
        args = self.args("complete", "codex-01", "--task", task, "--receipt", "fixture-check")
        before = self.store.state_path.read_bytes()
        self.run_cli(*args, code=3)
        self.assertEqual(self.store.state_path.read_bytes(), before)
        base = self.args("verify", "codex-01", "--task", task, "--receipt", "fixture-check")
        self.run_cli(*base, "--run", sys.executable, "-V", code=3)
        check = (*base, "--run", *command)
        self.run_cli(*check)
        path = self.store.dir / "receipts" / "fixture-check.json"
        payload = path.read_bytes()
        path.write_text(json.dumps({**json.loads(payload), "task": "unrelated"}), encoding="utf-8")
        self.run_cli(*args, code=3)
        path.write_bytes(payload)
        self.run_cli(*args)
        verification = self.run_cli("status")["tasks"][task]["verification"]
        self.assertEqual(verification["receiptSha256"], hashlib.sha256(payload).hexdigest())

    def test_unplanned_claim_can_register_check_or_be_released_by_owner(self):
        self.pulse("codex-01", "codex-02")
        task = "fixture-unplanned"
        self.run_cli(*self.args("claim", "codex-01", "--task", task, "--goal", "Plan verification later", "--read-only"))
        command = ("--task", task, "--accept-command", sys.executable, "-V")
        self.run_cli(*self.args("plan-check", "codex-02", *command), code=3)
        self.run_cli(*self.args("plan-check", "codex-01", *command))
        self.run_cli(*self.args("plan-check", "codex-01", *command), code=3)
        release = ("--task", task, "--reason", "Work superseded", "--receipt", "fixture-reconciled")
        self.run_cli(*self.args("release", "codex-02", *release), code=3)
        self.run_cli(*self.args("release", "codex-01", *release))
        self.assertEqual(self.run_cli("status")["tasks"][task]["state"], "RELEASED")

    def test_killed_writer_leaves_previous_snapshot_and_releases_lock(self):
        self.pulse("codex-01")
        before = self.store.state_path.read_bytes()
        child_script = ("import sys,time; sys.path.insert(0,sys.argv[1]); from shared_vision_hub import Store; "
                        "s=Store(sys.argv[2]); exec('with s.mutex():\\n "
                        "s.state_path.with_name(\"state.json.incomplete.tmp\").write_text(\"{incomplete\"); "
                        "print(\"locked\",flush=True); time.sleep(60)')")
        child = subprocess.Popen([sys.executable, "-B", "-c", child_script,
                                  str(commanders.ROOT / "scripts"), str(self.store.dir)],
                                 stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), "locked")
        finally:
            child.kill()
            child.communicate(timeout=10)
        self.assertEqual(self.store.state_path.read_bytes(), before)
        self.pulse("codex-02")
        self.assertEqual(self.run_cli("status")["revision"], 2)
        self.store.state_path.write_bytes(b'{"broken"')
        self.run_cli("status", code=6)
        self.run_cli(*self.args("pulse", "codex-03"), code=6)
        self.assertEqual(self.store.state_path.read_bytes(), b'{"broken"')

    def test_redaction_and_invalid_scope_leave_state_unchanged(self):
        self.pulse("codex-01")
        before = self.store.state_path.read_bytes()
        for note in ("Authorization: Bearer synthetic-value-for-fixture", "Cookie: synthetic-value-for-fixture",
                     "oauth_token=synthetic-value-for-fixture", "https://user:secret@example.invalid", "x\ny",
                     "AKIA" + "SYNTHETIC1234567"):
            self.run_cli(*self.args("send", "codex-01", "--kind", "BLOCKED", "--reason", "OTHER", "--note", note), code=6)
        for scope in ("../outside", "main/.env", "main/CON", "main/..", "C:/tmp/file", "main/trailing."):
            self.run_cli(*self.args("claim", "codex-01", "--task", "fixture-path", "--goal", "Reject", "--path", scope), code=6)
        self.assertEqual(self.store.state_path.read_bytes(), before)

    def test_six_slot_agy_peer_handoff_vs_cross_family_orchestra_fence(self):
        self.assertEqual(set(commanders.SLOTS), {"agy-01", "agy-02", "agy-03", "codex-01", "codex-02", "codex-03"})
        self.pulse("agy-01", "agy-02", "codex-01")
        self.run_cli(*self.args("claim", "agy-01", "--task", "agy-peer-t1", "--read-only", "--goal", "Infra check"))
        # Cross-family agy-01 -> codex-01 without --orchestra must fail with exit 3
        self.run_cli(*self.args("send", "agy-01", "--kind", "HANDOFF", "--task", "agy-peer-t1",
                                "--to", "codex-01", "--confirmed", "Infra checked",
                                "--evidence", "ev-001", "--next-check", "python -B -V"), code=3)
        # Intra-Antigravity agy-01 -> agy-02 succeeds with checkpoint + ACK + transfer
        sig = self.run_cli(*self.args("send", "agy-01", "--kind", "HANDOFF", "--task", "agy-peer-t1",
                                      "--to", "agy-02", "--confirmed", "Infra checked",
                                      "--evidence", "ev-001", "--next-check", "python -B -V"))["signal"]
        ack = self.run_cli(*self.args("ack", "agy-02", "--task", "agy-peer-t1", "--signal", sig, "--receipt", "ack-02"))["signal"]
        self.run_cli(*self.args("transfer", "agy-01", "--task", "agy-peer-t1", "--signal", sig, "--ack", ack))
        self.assertEqual(self.run_cli("status")["tasks"]["agy-peer-t1"]["owner"], "agy-02")


if __name__ == "__main__":
    unittest.main()
