#!/usr/bin/env python3
"""Focused tests for scripts/risk_tier_oracle.py and Workstream 3 integrations."""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import agent_work_guard as awg
import codex_question_classifier as cqc
import coop_verify as cv
import devin_pre_edit_guard as dpeg
import risk_tier_oracle as rto
import vibe_preflight as vp


class RiskTierOracleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "data" / "agent-handoff" / "reports").mkdir(parents=True)
        (self.root / "data" / "agent-handoff" / "reports" / "notes.md").write_text("# ok\n", encoding="utf-8")
        (self.root / "scripts").mkdir(parents=True)
        (self.root / "scripts" / "foo.py").write_text("print(1)\n", encoding="utf-8")
        (self.root / "scripts" / "bar.py").write_text("print(2)\n", encoding="utf-8")
        (self.root / "main" / "java" / "com" / "example").mkdir(parents=True)
        (self.root / "main" / "java" / "com" / "example" / "App.java").write_text("class App {}\n", encoding="utf-8")

    def test_classify_path_tiers(self):
        self.assertEqual(rto.classify_path_risk(self.root, "data/agent-handoff/reports/notes.md")["tier"], rto.LOW)
        self.assertEqual(rto.classify_path_risk(self.root, "scripts/foo.py")["tier"], rto.MEDIUM)
        self.assertEqual(rto.classify_path_risk(self.root, "main/java/com/example/App.java")["tier"], rto.HIGH)
        self.assertEqual(rto.classify_path_risk(self.root, ".env.local")["tier"], rto.HIGH)
        self.assertEqual(rto.classify_path_risk(self.root, "AGENTS.md")["tier"], rto.HIGH)
        outside = rto.classify_path_risk(self.root, "C:/Windows/System32/drivers/etc/hosts")
        self.assertEqual(outside["tier"], rto.HIGH)
        self.assertEqual(outside["reason"], "outside-root")

    def test_secret_edit_blocked_even_on_direct_write(self):
        err = dpeg.evaluate_targets(self.root, [("create", "write", ".env")])
        self.assertIsNotNone(err)
        self.assertIn("protected-secret-path", err)

    def test_heartbeat_extended_lease_unifies_preflight_and_pre_edit(self):
        import hashlib
        now = datetime.now(timezone.utc)
        past = (now - timedelta(hours=1)).isoformat()
        future = (now + timedelta(minutes=30)).isoformat()
        lease_id = "11" * 16
        lock_dir = self.root / "__patch_drop__" / "source-edit-locks" / "foreign.lock"
        lock_dir.mkdir(parents=True)
        lease_bytes = json.dumps({
            "schemaVersion": "awx.source_edit_session.lease.v1",
            "topic": "foreign",
            "leaseId": lease_id,
            "targetPaths": ["scripts/foo.py"],
            "expiresAtUtc": past,
        }).encode("utf-8")
        (lock_dir / "lease.json").write_bytes(lease_bytes)
        hb_dir = self.root / "__patch_drop__" / "source-edit-heartbeats"
        hb_dir.mkdir(parents=True)
        (hb_dir / f"{lease_id}.json").write_text(
            json.dumps({
                "leaseId": lease_id,
                "leaseFingerprint": hashlib.sha256(lease_bytes).hexdigest(),
                "renewedAtUtc": now.isoformat(),
                "expiresAtUtc": future,
            }),
            encoding="utf-8",
        )
        leases = vp.check_leases(self.root)
        self.assertEqual(leases["active"], 1)
        self.assertEqual(leases["expired"], 0)
        conflict = dpeg.evaluate_targets(self.root, [("modify", "edit", "scripts/foo.py")])
        self.assertIsNotNone(conflict)
        self.assertIn("source-target-overlap", conflict)

    def test_own_lease_requires_the_current_generation(self):
        lease_id = "11" * 16
        lock_dir = self.root / "__patch_drop__" / "source-edit-locks" / "same.lock"
        lock_dir.mkdir(parents=True)
        (lock_dir / "lease.json").write_text(json.dumps({
            "topic": "same", "leaseId": lease_id, "targetPaths": ["scripts/foo.py"],
            "expiresAtUtc": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
        }), encoding="utf-8")
        for topic, identity, allowed in (
                ("same", lease_id, True), ("", lease_id, True),
                ("same", "22" * 16, False), ("stale", lease_id, False),
                ("same", "", False), ("", "", False)):
            with self.subTest(topic=topic, identity=identity):
                self.assertEqual(rto.find_foreign_lease_conflict(
                    self.root, "scripts/foo.py", topic, identity) is None, allowed)
                self.assertIsNone(rto.find_foreign_lease_conflict(
                    self.root, "scripts/bar.py", topic, identity))

    def test_desktop_generation_hook_matrix(self):
        import hashlib
        import os
        import subprocess
        import uuid
        thread = str(uuid.uuid4())
        other = str(uuid.uuid4())
        identity = uuid.uuid4().hex
        acquisition = uuid.uuid4().hex
        lock = self.root / "__patch_drop__" / "source-edit-locks" / "lane.lock"
        lock.mkdir(parents=True)
        target = "scripts/foo.py"
        path = self.root / target
        manifest = self.root / "manifest.json"
        digest = lambda data: hashlib.sha256(data).hexdigest()
        manifest.write_text(json.dumps({"targets": [{"path": target, "sha256": digest(path.read_bytes())}]}))
        doc = {"topic": "lane", "role": "desktop", "mutationAllowed": True, "leaseId": identity,
               "targetPaths": [target], "targetManifestHash": digest(manifest.read_bytes()),
               "guardedAcquisitionHash": digest(acquisition.encode()),
               "expiresAtUtc": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()}
        raw = json.dumps(doc).encode()
        (lock / "lease.json").write_bytes(raw)
        fingerprint = digest(raw)
        proof = dpeg._desktop_receipt(thread, fingerprint)
        self.addCleanup(proof.unlink, missing_ok=True)
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if k in os.environ}
        env.update(DEVIN_PROJECT_DIR=str(self.root), CODEX_THREAD_ID=thread)
        cmd = [sys.executable, "-B", str(Path(dpeg.__file__))]
        verify = ["--verified-desktop", "lane", identity, fingerprint, str(manifest)]

        def check(case, rc, stdin, args=(), **extra):
            result = subprocess.run(cmd + list(args), env={**env, **extra}, input=stdin,
                                    capture_output=True, text=True, timeout=10)
            print("guard", case, "expected", rc, "actual", result.returncode, flush=True)
            self.assertEqual(result.returncode, rc, case)
            if rc == 2 and not args:
                self.assertIn("source-target-overlap", result.stderr, case)

        def event(tool="apply_patch", session=thread, name="tool_name", file=target):
            return json.dumps({name: tool, "session_id": session, "tool_input": {
                "patch": "*** Begin Patch\n*** Update File: " + file + "\n*** End Patch"}})

        check("acquisition-missing", 2, "", verify)
        check("acquisition-wrong", 2, uuid.uuid4().hex, verify)
        self.assertFalse(proof.exists())
        check("no-receipt", 2, event())
        check("other-file", 0, event(file="scripts/bar.py"))
        check("topic-only", 2, event(), AWX_SOURCE_LEASE_TOPIC="lane")
        check("generation-wrong", 2, event(), AWX_SOURCE_LEASE_TOPIC="lane", AWX_LEASE_ID=uuid.uuid4().hex)
        check("id-only", 0, event(), AWX_LEASE_ID=identity)
        check("both", 0, event(), AWX_LEASE_ID=identity, AWX_SOURCE_LEASE_TOPIC="lane")
        check("verify", 0, acquisition, verify)
        saved = proof.read_bytes()
        check("plain", 0, event())
        check("namespaced", 0, event("functions.apply_patch"))
        check("camel-case-field", 0, event("functions.apply_patch", name="toolName"))
        check("lookalike", 2, event("not_apply_patch"))
        check("other-session", 2, event(session=other))
        check("other-session-namespace", 2, event("functions.apply_patch", other))
        check("no-session", 2, event(session=""), CODEX_THREAD_ID="")
        check("explicit-conflict", 2, event(), AWX_LEASE_ID=uuid.uuid4().hex)
        second = lock.parent / "foreign.lock"
        second.mkdir()
        (second / "lease.json").write_text(json.dumps(dict(doc, leaseId=uuid.uuid4().hex, topic="foreign")))
        check("second-active-lock", 2, event())
        (second / "lease.json").unlink()
        second.rmdir()
        proof.write_text("{")
        check("bad-receipt", 2, event())
        proof.write_text(json.dumps(dict(json.loads(saved), verified=0)))
        check("stale-receipt", 2, event())
        proof.write_bytes(saved)
        before = path.read_bytes()
        path.write_bytes(before + b"# changed")
        check("changed-preimage", 2, event())
        path.write_bytes(before)
        (lock / "lease.json").write_bytes(raw + b" ")
        check("changed-fingerprint", 2, event())
        (lock / "lease.json").write_bytes(raw)
        check("release", 0, "", ["--release-desktop", fingerprint])
        self.assertFalse(proof.exists())
        check("released-receipt", 2, event())
        if sys.platform == "win32":
            # A failed native end must revoke local edit authority without removing the lock.
            check("verify-before-end-failure", 0, acquisition, verify)
            (self.root / "__patch_drop__" / "source_edit_session.ps1").write_text("exit 3\n")
            hook = self.root / "scripts" / "devin_pre_edit_guard.py"
            hook.write_bytes(Path(dpeg.__file__).read_bytes())
            opt = dict(root=str(self.root), topic="lane", owner="fixture",
                       manifest=str(manifest), leaseId=identity)
            js = "const edit=require(process.argv[1]);process.stdout.write(edit.command(" \
                 "JSON.parse(process.argv[2]),'end',process.argv[3]));"
            command = subprocess.check_output(["node", "-e", js, str(SCRIPTS / "guarded_source_edit.js"),
                                               json.dumps(opt), fingerprint], text=True)
            end = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                                 cwd=self.root, capture_output=True, timeout=35,
                                 env={**env, "PYTHONPATH": str(SCRIPTS)})
            self.assertEqual(end.returncode, 3)
            self.assertEqual((lock / "lease.json").read_bytes(), raw)
            self.assertFalse(proof.exists())
            check("failed-end-no-authority", 2, event())

    def test_disjoint_medium_writers_allow_parallel_coop_verify(self):
        store = self.root / "coop-store"
        cfg = dict(cv.DEFAULTS)
        cfg["source_quiet_seconds"] = 900
        state = cv.empty_state()
        now = datetime.now(timezone.utc)
        state["writers"]["w1"] = {
            "editBatchId": "w1",
            "agent": "devin",
            "state": "EDITING",
            "begunAtUtc": now.isoformat(),
            "heartbeatAtUtc": now.isoformat(),
            "changedPaths": ["scripts/foo.py"],
        }
        state["lastSourceChangeAtUtc"] = now.isoformat()
        state["lastSourcePaths"] = ["scripts/foo.py"]
        state["tickets"]["t-medium"] = {
            "ticketId": "t-medium",
            "state": "WAITING_FOR_RUNNER",
            "scope": ["scripts/bar.py"],
            "requestedAtUtc": now.isoformat(),
        }
        state["tickets"]["t-high"] = {
            "ticketId": "t-high",
            "state": "WAITING_FOR_RUNNER",
            "scope": ["main/java/com/example/App.java"],
            "requestedAtUtc": now.isoformat(),
        }
        state["runners"]["r1"] = {
            "runnerId": "r1",
            "pid": __import__("os").getpid(),
            "heartbeatAtUtc": now.isoformat(),
        }
        cv.refresh_ticket_states(state, now, cfg)
        self.assertEqual(state["tickets"]["t-medium"]["deferReason"], "eligible-queued")
        self.assertEqual(state["tickets"]["t-medium"]["riskTier"], "MEDIUM")
        self.assertEqual(state["tickets"]["t-high"]["state"], "DEFERRED")
        self.assertEqual(state["tickets"]["t-high"]["deferReason"], "writers-active")
        self.assertEqual(state["tickets"]["t-high"]["riskTier"], "HIGH")
        self.assertEqual(store.exists(), False)

    def test_work_guard_low_fast_path_and_high_invariant(self):
        ledger = str(self.root / "ledger.json")
        for i in range(3):
            awg.record(self.root, "data/agent-handoff/reports/notes.md", "fail", "parser", ledger,
                       agent="codex", actor="root", call_id=f"c{i}")
        low_v = awg.verdict_for_cmd(
            self.root, "Get-Content data/agent-handoff/reports/notes.md",
            ledger, agent="codex", actor="root"
        )
        self.assertEqual(low_v["decision"], "allow")
        self.assertEqual(low_v["riskTier"], "LOW")
        self.assertTrue(low_v["fastPath"])

        for i in range(3):
            awg.record(self.root, "main/java/com/example/App.java", "fail", "parser", ledger,
                       agent="codex", actor="root", call_id=f"h{i}")
        high_v = awg.verdict_for_cmd(
            self.root, "Get-Content main/java/com/example/App.java",
            ledger, agent="codex", actor="root"
        )
        self.assertEqual(high_v["decision"], "block")
        self.assertEqual(high_v["riskTier"], "HIGH")

    def test_vibe_preflight_low_skips_live_probe(self):
        rep = vp.collect(
            self.root, self.root / "home",
            live_url="http://127.0.0.1:18180/chat",
            risk_tier="LOW",
        )
        self.assertEqual(rep["riskTier"], "LOW")
        self.assertIn("live18180", rep["skippedChecks"])
        self.assertEqual(rep["checks"]["live18180"]["status"], "skip")

    def test_classifier_annotates_risk_tier(self):
        low_base = cqc.classify("문서의 라인 번호가 실제 트리와 다른데 어느 쪽을 따를까요?")
        self.assertEqual(set(low_base), {"verdict", "rule", "default_answer", "log_line",
                                         "laneAction", "preAskChecklist"})
        low = cqc.classify_with_risk("문서의 라인 번호가 실제 트리와 다른데 어느 쪽을 따를까요?")
        med = cqc.classify_with_risk("routing.enabled 기본값 true로 바꿀까요?")
        high = cqc.classify_with_risk("git push 할까요?")
        self.assertEqual(low["riskTier"], "LOW")
        self.assertEqual(low, {**low_base, "riskTier": "LOW"})
        self.assertEqual(med["riskTier"], "MEDIUM")
        self.assertEqual(high["riskTier"], "HIGH")

    def test_high_risk_writer_does_not_freeze_disjoint_medium_ticket(self):
        cfg = dict(cv.DEFAULTS)
        cfg["source_quiet_seconds"] = 900
        state = cv.empty_state()
        now = datetime.now(timezone.utc)
        state["writers"]["w-java"] = {
            "editBatchId": "w-java",
            "agent": "codex",
            "state": "EDITING",
            "begunAtUtc": now.isoformat(),
            "heartbeatAtUtc": now.isoformat(),
            "changedPaths": ["main/java/com/example/App.java"],
        }
        state["lastSourceChangeAtUtc"] = now.isoformat()
        state["lastSourcePaths"] = ["main/java/com/example/App.java"]
        state["tickets"]["t-disjoint-script"] = {
            "ticketId": "t-disjoint-script",
            "state": "WAITING_FOR_RUNNER",
            "scope": ["scripts/bar.py"],
            "requestedAtUtc": now.isoformat(),
        }
        state["tickets"]["t-compile"] = {
            "ticketId": "t-compile",
            "state": "WAITING_FOR_RUNNER",
            "scope": ["scripts/bar.py"],
            "compileReuse": True,
            "requestedAtUtc": now.isoformat(),
        }
        state["runners"]["r1"] = {
            "runnerId": "r1",
            "pid": __import__("os").getpid(),
            "heartbeatAtUtc": now.isoformat(),
        }
        cv.refresh_ticket_states(state, now, cfg)
        self.assertEqual(state["tickets"]["t-disjoint-script"]["riskTier"], "MEDIUM")
        self.assertEqual(state["tickets"]["t-disjoint-script"]["deferReason"], "eligible-queued")
        self.assertEqual(state["tickets"]["t-compile"]["riskTier"], "HIGH")
        self.assertEqual(state["tickets"]["t-compile"]["deferReason"], "writers-active")

    def test_unscoped_destructive_command_is_not_low_fast_path(self):
        res = rto.classify_cmd_risk(self.root, "Remove-Item foo.txt", [])
        self.assertEqual(res["tier"], rto.MEDIUM)
        self.assertFalse(res["fastPath"])
        self.assertEqual(res["reason"], "destructive-command-unscoped")


if __name__ == "__main__":
    unittest.main()
