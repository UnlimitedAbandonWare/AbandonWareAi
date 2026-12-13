#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wave-1 + Wave-2 regression, counterexample (C01..C08, W2-C01..W2-C06), hook wiring, and real A/B/C benchmark tests."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest import mock
import unittest

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import agent_signal_bus as bus  # noqa: E402
import agy_dot_relay as relay  # noqa: E402
import agy_fleet_hook as fleet_hook  # noqa: E402
import grokbot_memory_primer as primer  # noqa: E402


class AgyDotRelayAndSelfAskTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp: tempfile.TemporaryDirectory[str] | None = None
        self.targets = ["scripts/task_context.py", "scripts/selfask_triad.py"]

    def tearDown(self) -> None:
        if self.tmp is not None:
            self.tmp.cleanup()

    def _require_writable_dirs(self) -> tuple[Path, Path]:
        if self.tmp is None:
            self.tmp = tempfile.TemporaryDirectory(prefix="test-agy-dot-relay-")
        base = Path(self.tmp.name)
        inbox = base / "external-inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        return base / "relay-store", inbox

    def _stage_dot_import(self, inbox: Path, name: str, wire: bytes) -> Path:
        path = inbox / name
        path.write_bytes(wire)
        return path

    def test_a01_a02_c01_receiver_bound_provenance_observation_and_verified_output_digest(self) -> None:
        store, inbox = self._require_writable_dirs()
        agy_card, wire = relay.create_card(
            REPO_ROOT, campaign="agy-dot-relay-20261207", kind="SIGNAL",
            from_system="antigravity_desktop", from_session="agy-sess-01",
            to_system="chatgpt_dot", to_session="dot-sess-01",
            signal_id="sig-a01", task_id="task-a01", run_id="run-01",
            revision=2, instruction_epoch=1, goal="Sync verified checkpoint",
            target_paths=self.targets,
            body={"action": "SYNC_EVIDENCE", "summary": "AGY verified checkpoint", "evidenceRefs": self.targets, "openIssues": [], "nextCheck": "review"},
        )
        self.assertLessEqual(len(wire), relay.MAX_WIRE_BYTES)
        staged = relay.register_card(REPO_ROOT, store, agy_card)
        self.assertEqual(staged["status"], "RECORDED")
        self.assertEqual(staged["receiptState"], "RECORDED")

        # 1. Locally asserted receipt (without external ChatGPT DOT import provenance) MUST NOT promote parent
        read_rcpt, read_wire = relay.build_receipt_card(
            REPO_ROOT, target_card=agy_card, receiver_session="dot-sess-01",
            stage="READ", evidence_ref="chatgpt-dot:obs-1",
        )
        local_forged = relay.register_card(REPO_ROOT, store, read_rcpt)
        self.assertEqual(local_forged["status"], "HOLD_UNVERIFIED_PROVENANCE")
        ledger_after_forge = relay._load_ledger(store)
        self.assertEqual(ledger_after_forge["events"][agy_card["eventId"]]["receiptState"], "RECORDED")

        # 2. Tampered observation proof MUST NOT promote parent
        bad_obs = json.loads(read_wire.decode("utf-8"))
        bad_obs["body"]["observationProofSha256"] = "f" * 64
        unsigned_bad = {k: v for k, v in bad_obs.items() if k != "eventId"}
        bad_obs["eventId"] = relay.sha256_hex(relay.canonical_bytes(unsigned_bad))
        bad_obs_file = self._stage_dot_import(inbox, "bad_obs.json", relay.canonical_bytes(bad_obs))
        bad_res = relay.import_card_from_dot(REPO_ROOT, store, bad_obs_file)
        self.assertEqual(bad_res["status"], "HOLD_UNVERIFIED_OBSERVATION")
        self.assertEqual(bad_res["receiptState"], "RECORDED")

        # 3. Out-of-order APPLIED before READ MUST be held
        dot_reply, dot_reply_wire = relay.create_card(
            REPO_ROOT, campaign="agy-dot-relay-20261207", kind="SIGNAL",
            from_system="chatgpt_dot", from_session="dot-sess-01",
            to_system="antigravity_desktop", to_session="agy-sess-01",
            signal_id="sig-a01-reply", task_id="task-a01", run_id="run-01",
            revision=2, instruction_epoch=1, goal="Sync verified checkpoint",
            target_paths=self.targets, parent_id=agy_card["eventId"],
            body={"action": "CONTEXT_ADVISORY", "summary": "Reuse task_context capture_checkout", "evidenceRefs": ["scripts/task_context.py"], "openIssues": ["check drift"], "nextCheck": "pytest"},
        )
        dot_reply_sha = relay.sha256_hex(dot_reply_wire)
        premature_app, prem_wire = relay.build_receipt_card(
            REPO_ROOT, target_card=agy_card, receiver_session="dot-sess-01",
            stage="APPLIED", evidence_ref="chatgpt-dot:obs-0",
            result_sha256=dot_reply_sha, result_ref=f"card:{dot_reply['eventId']}",
        )
        prem_file = self._stage_dot_import(inbox, "premature_app.json", prem_wire)
        held = relay.import_card_from_dot(REPO_ROOT, store, prem_file)
        self.assertEqual(held["status"], "HOLD_AWAITING_READ")
        self.assertEqual(held["receiptState"], "RECORDED")

        # 4. Valid imported receiver-bound READ promotes parent to READ
        read_file = self._stage_dot_import(inbox, "valid_read.json", read_wire)
        r_out = relay.import_card_from_dot(REPO_ROOT, store, read_file)
        self.assertEqual(r_out["receiptState"], "READ")

        # 5. Format-valid random resultSha256 without matching receiver output MUST be rejected
        bogus_app, bogus_wire = relay.build_receipt_card(
            REPO_ROOT, target_card=agy_card, receiver_session="dot-sess-01",
            stage="APPLIED", evidence_ref="chatgpt-dot:obs-bogus",
            result_sha256=hashlib.sha256(b"unverified-random-digest").hexdigest(),
            result_ref=f"card:{dot_reply['eventId']}",
        )
        bogus_file = self._stage_dot_import(inbox, "bogus_app.json", bogus_wire)
        bogus_out = relay.import_card_from_dot(REPO_ROOT, store, bogus_file)
        self.assertEqual(bogus_out["status"], "HOLD_UNVERIFIED_RESULT_DIGEST")
        self.assertEqual(bogus_out["receiptState"], "READ")

        # 5b. File-path resultRef (including prohibited auth.json) MUST NEVER be read or accepted
        auth_probe_app, auth_probe_wire = relay.build_receipt_card(
            REPO_ROOT, target_card=agy_card, receiver_session="dot-sess-01",
            stage="APPLIED", evidence_ref="auth.json",
            result_sha256="a" * 64, result_ref="auth.json",
        )
        auth_probe_out = relay.import_card_from_dot(REPO_ROOT, store, self._stage_dot_import(inbox, "auth_probe.json", auth_probe_wire))
        self.assertEqual(auth_probe_out["status"], "HOLD_UNVERIFIED_RESULT_DIGEST")

        # 6. Import actual reverse DOT -> AGY advisory card, then APPLIED with verified resultSha256 promotes to APPLIED
        reply_file = self._stage_dot_import(inbox, "dot_reply.json", dot_reply_wire)
        d_out = relay.import_card_from_dot(REPO_ROOT, store, reply_file)
        self.assertEqual(d_out["status"], "RECORDED")

        valid_app, valid_app_wire = relay.build_receipt_card(
            REPO_ROOT, target_card=agy_card, receiver_session="dot-sess-01",
            stage="APPLIED", evidence_ref="chatgpt-dot:obs-2",
            result_sha256=dot_reply_sha, result_ref=f"card:{dot_reply['eventId']}",
        )
        valid_app_file = self._stage_dot_import(inbox, "valid_app.json", valid_app_wire)
        a_out = relay.import_card_from_dot(REPO_ROOT, store, valid_app_file)
        self.assertEqual(a_out["receiptState"], "APPLIED")
        self.assertFalse(a_out["liveCrossProductVerified"])
        self.assertEqual(relay._load_ledger(store)["events"][dot_reply["eventId"]]["provenance"], "file_import_unattested_dot_origin")

    def test_a03_same_session_read_binding_for_new_chat_restore(self) -> None:
        store, inbox = self._require_writable_dirs()
        root_card, _ = relay.create_card(
            REPO_ROOT, campaign="agy-dot-relay-20261207", kind="SIGNAL",
            from_system="antigravity_desktop", from_session="agy-1",
            to_system="chatgpt_dot", to_session="dot-chat-old",
            signal_id="sig-a03", task_id="task-a03", run_id="run-1",
            revision=1, instruction_epoch=1, goal="Restore in new chat",
            target_paths=self.targets,
            body={"action": "RESTORE", "summary": "context restore", "evidenceRefs": self.targets},
        )
        relay.register_card(REPO_ROOT, store, root_card)

        old_reply, old_reply_wire = relay.create_card(
            REPO_ROOT, campaign="agy-dot-relay-20261207", kind="SIGNAL",
            from_system="chatgpt_dot", from_session="dot-chat-old",
            to_system="antigravity_desktop", to_session="agy-1",
            signal_id="sig-a03-old-out", task_id="task-a03", run_id="run-1",
            revision=1, instruction_epoch=1, goal="Restore in new chat",
            target_paths=self.targets, parent_id=root_card["eventId"],
            body={"action": "RESTORED_OLD", "summary": "same chat", "evidenceRefs": self.targets},
        )
        relay.import_card_from_dot(REPO_ROOT, store, self._stage_dot_import(inbox, "old_reply.json", old_reply_wire))

        _, r1_wire = relay.build_receipt_card(REPO_ROOT, target_card=root_card, receiver_session="dot-chat-old", stage="READ", evidence_ref="dot:same", is_new_chat=True)
        relay.import_card_from_dot(REPO_ROOT, store, self._stage_dot_import(inbox, "r1.json", r1_wire))
        _, a1_wire = relay.build_receipt_card(
            REPO_ROOT, target_card=root_card, receiver_session="dot-chat-old", stage="APPLIED",
            evidence_ref="dot:same-app", result_sha256=relay.sha256_hex(old_reply_wire),
            result_ref=f"card:{old_reply['eventId']}", is_new_chat=True,
        )
        out_same = relay.import_card_from_dot(REPO_ROOT, store, self._stage_dot_import(inbox, "a1.json", a1_wire))
        self.assertFalse(out_same["newChatRestored"])

        new_reply, new_reply_wire = relay.create_card(
            REPO_ROOT, campaign="agy-dot-relay-20261207", kind="SIGNAL",
            from_system="chatgpt_dot", from_session="dot-chat-new-02",
            to_system="antigravity_desktop", to_session="agy-1",
            signal_id="sig-a03-new-out", task_id="task-a03", run_id="run-1",
            revision=1, instruction_epoch=1, goal="Restore in new chat",
            target_paths=self.targets, parent_id=root_card["eventId"],
            body={"action": "RESTORED_NEW", "summary": "restored in new session", "evidenceRefs": self.targets},
        )
        relay.import_card_from_dot(REPO_ROOT, store, self._stage_dot_import(inbox, "new_reply.json", new_reply_wire))
        _, a2_no_read_wire = relay.build_receipt_card(
            REPO_ROOT, target_card=root_card, receiver_session="dot-chat-new-02", stage="APPLIED",
            evidence_ref="dot:new-app-no-read", result_sha256=relay.sha256_hex(new_reply_wire),
            result_ref=f"card:{new_reply['eventId']}", is_new_chat=True,
        )
        cross_held = relay.import_card_from_dot(REPO_ROOT, store, self._stage_dot_import(inbox, "a2_held.json", a2_no_read_wire))
        self.assertEqual(cross_held["status"], "HOLD_AWAITING_READ")
        self.assertFalse(relay._load_ledger(store)["events"][root_card["eventId"]]["newChatRestored"])

        _, r2_wire = relay.build_receipt_card(REPO_ROOT, target_card=root_card, receiver_session="dot-chat-new-02", stage="READ", evidence_ref="dot:new-read", is_new_chat=True)
        relay.import_card_from_dot(REPO_ROOT, store, self._stage_dot_import(inbox, "r2.json", r2_wire))
        _, a2_ok_wire = relay.build_receipt_card(
            REPO_ROOT, target_card=root_card, receiver_session="dot-chat-new-02", stage="APPLIED",
            evidence_ref="dot:new-app-ok", result_sha256=relay.sha256_hex(new_reply_wire),
            result_ref=f"card:{new_reply['eventId']}", is_new_chat=True,
        )
        out_new = relay.import_card_from_dot(REPO_ROOT, store, self._stage_dot_import(inbox, "a2_ok.json", a2_ok_wire))
        self.assertEqual(out_new["status"], "APPLIED")
        self.assertTrue(out_new["newChatRestored"])

    def test_a04_c02_four_system_isolation_and_bus_spoofing_blocked(self) -> None:
        for bad_sys, err_sub in (
            ("local_codex_dot", "local-codex-cannot-impersonate-chatgpt-dot"),
            ("product_rag_memory", "product-rag-memory-boundary-violation"),
        ):
            with self.subTest(bad_sys=bad_sys):
                with self.assertRaisesRegex(relay.RelayError, err_sub):
                    relay.create_card(
                        REPO_ROOT, campaign="agy-dot-relay-20261207", kind="SIGNAL",
                        from_system=bad_sys, from_session="spoof-1",
                        to_system="antigravity_desktop", to_session="agy-1",
                        signal_id="sig-spoof", task_id="task-spoof", run_id="run-1",
                        revision=1, instruction_epoch=1, goal="Spoof test",
                        target_paths=self.targets,
                        body={"action": "SPOOF", "summary": "spoof", "evidenceRefs": self.targets},
                    )

        origin, sys_name = bus.resolve_sender_attribution("chatgpt_dot")
        self.assertEqual((origin, sys_name), ("chatgpt_dot", "chatgpt_dot"))
        self.assertEqual(bus.ORCHESTRA_AGENT_MAP["dot"], "codex")
        self.assertEqual(bus.ORCHESTRA_AGENT_MAP["chatgpt_dot"], "gptpro")
        with self.assertRaisesRegex(ValueError, "product_rag_memory_boundary_violation"):
            bus.resolve_sender_attribution("product_rag_memory")
        with self.assertRaisesRegex(ValueError, "source_system_spoof_mismatch"):
            bus.resolve_sender_attribution("dot", source_system="chatgpt_dot")
        with self.assertRaisesRegex(ValueError, "origin_system_mismatch"):
            bus.resolve_sender_attribution("codex", origin_agent="chatgpt_dot")

    def test_a05_a07_c04_c05_epoch_revision_supersession_and_stale_target_receipt_hold(self) -> None:
        store, inbox = self._require_writable_dirs()
        e1_card, e1_wire = relay.create_card(
            REPO_ROOT, campaign="agy-dot-relay-20261207", kind="SIGNAL",
            from_system="chatgpt_dot", from_session="dot-1",
            to_system="antigravity_desktop", to_session="agy-1",
            signal_id="sig-e1-init", task_id="task-rev", run_id="run-1",
            revision=1, instruction_epoch=1, goal="Current epoch2 r2 objective",
            target_paths=["scripts/task_context.py"],
            body={"action": "ADVISORY", "summary": "Initial epoch1 memory", "evidenceRefs": ["scripts/task_context.py"]},
        )
        self.assertEqual(relay.import_card_from_dot(REPO_ROOT, store, self._stage_dot_import(inbox, "e1init.json", e1_wire))["status"], "RECORDED")

        _, e2_r2_wire = relay.create_card(
            REPO_ROOT, campaign="agy-dot-relay-20261207", kind="SIGNAL",
            from_system="chatgpt_dot", from_session="dot-1",
            to_system="antigravity_desktop", to_session="agy-1",
            signal_id="sig-rev", task_id="task-rev", run_id="run-1",
            revision=2, instruction_epoch=2, goal="Current epoch2 r2 objective",
            target_paths=["scripts/task_context.py"],
            body={"action": "ADVISORY", "summary": "Authoritative epoch2 r2 memory", "evidenceRefs": ["scripts/task_context.py"]},
        )
        self.assertEqual(relay.import_card_from_dot(REPO_ROOT, store, self._stage_dot_import(inbox, "e2r2.json", e2_r2_wire))["status"], "RECORDED")

        late_e1_read, _ = relay.build_receipt_card(REPO_ROOT, target_card=e1_card, receiver_session="agy-1", stage="READ", evidence_ref="scripts/task_context.py")
        superseded_rcpt = relay.register_card(REPO_ROOT, store, late_e1_read, actor_system="antigravity_desktop")
        self.assertEqual(superseded_rcpt["status"], "HOLD_SUPERSEDED_TARGET")

        _, e1_r9_wire = relay.create_card(
            REPO_ROOT, campaign="agy-dot-relay-20261207", kind="SIGNAL",
            from_system="chatgpt_dot", from_session="dot-1",
            to_system="antigravity_desktop", to_session="agy-1",
            signal_id="sig-epoch-old", task_id="task-rev", run_id="run-1",
            revision=9, instruction_epoch=1, goal="Current epoch2 r2 objective",
            target_paths=["scripts/task_context.py"],
            body={"action": "ADVISORY", "summary": "Superseded epoch1 r9 directive", "evidenceRefs": ["scripts/task_context.py"]},
        )
        rej_epoch = relay.import_card_from_dot(REPO_ROOT, store, self._stage_dot_import(inbox, "e1r9.json", e1_r9_wire))
        self.assertEqual(rej_epoch["status"], "REJECTED_STALE_EPOCH")

        _, e2_r1_wire = relay.create_card(
            REPO_ROOT, campaign="agy-dot-relay-20261207", kind="SIGNAL",
            from_system="chatgpt_dot", from_session="dot-1",
            to_system="antigravity_desktop", to_session="agy-1",
            signal_id="sig-rev-old", task_id="task-rev", run_id="run-1",
            revision=1, instruction_epoch=2, goal="Current epoch2 r2 objective",
            target_paths=["scripts/task_context.py"],
            body={"action": "ADVISORY", "summary": "Revoked r1 directive", "evidenceRefs": ["scripts/task_context.py"]},
        )
        rej_rev = relay.import_card_from_dot(REPO_ROOT, store, self._stage_dot_import(inbox, "e2r1.json", e2_r1_wire))
        self.assertEqual(rej_rev["status"], "REJECTED_STALE_REVISION")

        battery = relay.build_context_battery(
            REPO_ROOT, store_dir=store, task_id="task-rev",
            goal="Current epoch2 r2 objective", target_paths=["scripts/task_context.py"],
        )
        self.assertEqual(battery["acceptedRevision"], 2)
        self.assertEqual(len(battery["dotAdvisories"]), 1)
        self.assertIn("Authoritative epoch2 r2", battery["dotAdvisories"][0]["summary"])

        briefs_file = inbox / "briefs.jsonl"
        briefs_file.write_text(
            json.dumps({"atKst": "2026-12-07 13:59", "agent": "dot", "topic": "r1-old", "status": "SUPERSEDED", "taskId": "task-rev", "summaryKo": "Old revoked r1"}) + "\n"
            + json.dumps({"atKst": "2026-12-07 12:00", "agent": "dot", "topic": "r2-cur", "taskId": "task-rev", "summaryKo": "Current valid r2"}) + "\n",
            encoding="utf-8",
        )
        selected_briefs = primer.recent_briefs(limit=3, path=str(briefs_file), task_id="task-rev")
        self.assertEqual([b["topic"] for b in selected_briefs], ["r2-cur"])

        e2_r2_card = relay.parse_strict_json(e2_r2_wire)
        live_snap = relay.tc.capture_checkout(REPO_ROOT, ["scripts/task_context.py"])
        mutated_snap = {
            "head": live_snap["head"],
            "branch": live_snap["branch"],
            "files": {"scripts/task_context.py": "0" * 64},
        }
        agy_read, _ = relay.build_receipt_card(REPO_ROOT, target_card=e2_r2_card, receiver_session="agy-1", stage="READ", evidence_ref="scripts/task_context.py")
        with mock.patch.object(relay.tc, "capture_checkout", return_value=mutated_snap):
            drifted_bat = relay.build_context_battery(
                REPO_ROOT, store_dir=store, task_id="task-rev",
                goal="Current epoch2 r2 objective", target_paths=["scripts/task_context.py"],
            )
            self.assertEqual(drifted_bat["dotAdvisories"], [])
            self.assertTrue(drifted_bat["dotSourceConflict"])
            self.assertGreaterEqual(drifted_bat["withheldStaleCount"], 1)

            stale_promo = relay.register_card(REPO_ROOT, store, agy_read, actor_system="antigravity_desktop")
            self.assertEqual(stale_promo["status"], "HOLD_STALE_TARGET")
            self.assertEqual(stale_promo["receiptState"], "RECORDED")

    def test_a06_bidirectional_wire_determinism_multibyte_cap_duplicate_keys_and_secret_guard(self) -> None:
        for frm_sys, to_sys in (("antigravity_desktop", "chatgpt_dot"), ("chatgpt_dot", "antigravity_desktop")):
            _, w1 = relay.create_card(
                REPO_ROOT, campaign="agy-dot-relay-20261207", kind="SIGNAL",
                from_system=frm_sys, from_session="sess-a",
                to_system=to_sys, to_session="sess-b",
                signal_id="sig-det", task_id="task-det", run_id="run-1",
                revision=1, instruction_epoch=1, goal="한글 멀티바이트 양방향 결정론 검증",
                target_paths=["scripts/task_context.py"],
                body={"action": "SYNC", "summary": "동일 입력 동일 바이트", "evidenceRefs": ["scripts/task_context.py"]},
            )
            _, w2 = relay.create_card(
                REPO_ROOT, campaign="agy-dot-relay-20261207", kind="SIGNAL",
                from_system=frm_sys, from_session="sess-a",
                to_system=to_sys, to_session="sess-b",
                signal_id="sig-det", task_id="task-det", run_id="run-1",
                revision=1, instruction_epoch=1, goal="한글 멀티바이트 양방향 결정론 검증",
                target_paths=["scripts/task_context.py"],
                body={"action": "SYNC", "summary": "동일 입력 동일 바이트", "evidenceRefs": ["scripts/task_context.py"]},
            )
            self.assertEqual(w1, w2)
            self.assertLessEqual(len(w1), relay.MAX_WIRE_BYTES)

        with self.assertRaisesRegex(relay.RelayError, "wire-budget-exceeded"):
            relay.create_card(
                REPO_ROOT, campaign="agy-dot-relay-20261207", kind="SIGNAL",
                from_system="antigravity_desktop", from_session="agy-1",
                to_system="chatgpt_dot", to_session="dot-1",
                signal_id="sig-big", task_id="task-big", run_id="run-1",
                revision=1, instruction_epoch=1, goal="Oversize check",
                target_paths=["scripts/task_context.py"],
                body={"action": "SYNC", "summary": "가나다라마바사" * 160, "evidenceRefs": ["scripts/task_context.py"]},
            )

        with self.assertRaisesRegex(relay.RelayError, "duplicate-json-key"):
            relay.parse_strict_json('{"v":1,"v":2}')

        fake_secret = "sk-" + ("A1b2C3d4E5f6G7h8I9j0")
        with self.assertRaisesRegex(relay.RelayError, "secret-content-refused"):
            relay.create_card(
                REPO_ROOT, campaign="agy-dot-relay-20261207", kind="SIGNAL",
                from_system="antigravity_desktop", from_session="agy-1",
                to_system="chatgpt_dot", to_session="dot-1",
                signal_id="sig-sec", task_id="task-sec", run_id="run-1",
                revision=1, instruction_epoch=1, goal="Secret guard",
                target_paths=["scripts/task_context.py"],
                body={"action": "SYNC", "summary": fake_secret, "evidenceRefs": ["scripts/task_context.py"]},
            )

    def test_a08_c03_concurrent_idempotent_replay_tmp_recovery_and_zero_ack_descendants(self) -> None:
        store, inbox = self._require_writable_dirs()
        store.mkdir(parents=True, exist_ok=True)
        (store / "ledger.crash99.tmp").write_bytes(b"{interrupted-partial-write")

        card, _ = relay.create_card(
            REPO_ROOT, campaign="agy-dot-relay-20261207", kind="SIGNAL",
            from_system="antigravity_desktop", from_session="agy-1",
            to_system="chatgpt_dot", to_session="dot-1",
            signal_id="sig-loop", task_id="task-loop", run_id="run-1",
            revision=1, instruction_epoch=1, goal="Idempotency and loop check",
            target_paths=["scripts/task_context.py"],
            body={"action": "SYNC", "summary": "once only", "evidenceRefs": ["scripts/task_context.py"]},
        )
        with ThreadPoolExecutor(max_workers=6) as pool:
            outcomes = list(pool.map(lambda _: relay.register_card(REPO_ROOT, store, card), range(6)))
        statuses = [o["status"] for o in outcomes]
        self.assertEqual(statuses.count("RECORDED"), 1)
        self.assertEqual(statuses.count("REPLAYED"), 5)
        self.assertEqual(list(store.glob("ledger.*.tmp")), [])

        rcpt, rcpt_wire = relay.build_receipt_card(REPO_ROOT, target_card=card, receiver_session="dot-1", stage="READ", evidence_ref="dot:read-1")
        relay.import_card_from_dot(REPO_ROOT, store, self._stage_dot_import(inbox, "rcpt.json", rcpt_wire))
        with self.assertRaisesRegex(relay.RelayError, "ack-of-ack-forbidden"):
            ack2, _ = relay.build_receipt_card(REPO_ROOT, target_card=rcpt, receiver_session="agy-1", stage="READ", evidence_ref="agy:ack2")
            relay.register_card(REPO_ROOT, store, ack2, actor_system="antigravity_desktop")

        ack_bus = bus.broadcast_signal("dot", "agy", "ACK", "Read receipt #123")
        self.assertTrue(ack_bus["ackTerminal"])
        self.assertEqual(ack_bus["planes"]["orchestra"]["msg"], "ack_terminal_no_rebroadcast")

    def test_a09_a13_c08_standalone_offline_dot_and_receipt_backed_failure_signal_states(self) -> None:
        store, inbox = self._require_writable_dirs()
        offline_store = store.parent / "nonexistent-dot-store"
        bat = relay.build_context_battery(
            REPO_ROOT, store_dir=offline_store, task_id="task-offline",
            goal="Standalone execution when DOT is unreachable", target_paths=["scripts/task_context.py"],
        )
        self.assertTrue(bat["standaloneReady"])
        self.assertFalse(bat["dotConnected"])
        self.assertLessEqual(bat["wireBytes"], relay.DEFAULT_BATTERY_BYTES)

        feed = inbox / "API_FAIL_FOR_DOT.jsonl"
        feed.write_text(
            json.dumps({"tsEpochMillis": 1796616000000, "kind": "API_FAIL", "incidentId": "inc-001", "provider": "openai", "category": "PROVIDER_RATE_LIMIT", "reason": "rate_limit", "status": "429"}) + "\n"
            + json.dumps({"tsEpochMillis": 1796616005000, "kind": "API_FAIL_DOT_ACK", "incidentId": "inc-001"}) + "\n",
            encoding="utf-8",
        )
        not_deliv = relay.sync_failure_signals(REPO_ROOT, store_dir=store, feed_path=feed, transport_state="OFFLINE_USER_CARD_ONLY")
        self.assertEqual(not_deliv["ingested"], 1)
        self.assertEqual(not_deliv["skippedAckRows"], 1)
        self.assertEqual(not_deliv["incidents"]["inc-001"]["deliveryState"], "NOT_DELIVERED")
        self.assertTrue(bool(not_deliv["incidents"]["inc-001"]["undeliveredReason"]))

        unknown = relay.sync_failure_signals(REPO_ROOT, store_dir=store, feed_path=feed, transport_state="POST_SEND_TIMEOUT")
        self.assertEqual(unknown["incidents"]["inc-001"]["deliveryState"], "DELIVERY_UNKNOWN")

        with self.assertRaisesRegex(relay.RelayError, "caller-supplied-acked-forbidden"):
            relay.sync_failure_signals(REPO_ROOT, store_dir=store, feed_path=feed, transport_state="ACKED")

        rev_fail, rev_fail_wire = relay.create_card(
            REPO_ROOT, campaign="agy-dot-relay-20261207", kind="FAILURE",
            from_system="chatgpt_dot", from_session="dot-1",
            to_system="antigravity_desktop", to_session="agy-1",
            signal_id="sig-fail-rev-001", task_id="task-fail", run_id="run-1",
            revision=1, instruction_epoch=1, goal="Reverse DOT failure notice",
            target_paths=["scripts/task_context.py"],
            body={"incidentId": "inc-001", "summary": "dot side note", "evidenceRefs": ["scripts/task_context.py"]},
        )
        relay.import_card_from_dot(REPO_ROOT, store, self._stage_dot_import(inbox, "rev_fail.json", rev_fail_wire))
        rev_rcpt, _ = relay.build_receipt_card(
            REPO_ROOT, target_card=rev_fail, receiver_session="agy-1", stage="READ", evidence_ref="agy:rev-fail-read",
        )
        relay.register_card(REPO_ROOT, store, rev_rcpt, actor_system="antigravity_desktop")
        still_unacked = relay.sync_failure_signals(REPO_ROOT, store_dir=store, feed_path=feed, transport_state="OFFLINE_USER_CARD_ONLY")
        self.assertEqual(still_unacked["incidents"]["inc-001"]["deliveryState"], "NOT_DELIVERED")
        self.assertEqual(still_unacked["incidents"]["inc-001"]["ackReceiptEventId"], "")

        fail_card, _ = relay.create_card(
            REPO_ROOT, campaign="agy-dot-relay-20261207", kind="FAILURE",
            from_system="antigravity_desktop", from_session="agy-1",
            to_system="chatgpt_dot", to_session="dot-1",
            signal_id="sig-fail-001", task_id="task-fail", run_id="run-1",
            revision=1, instruction_epoch=1, goal="Report 429 incident",
            target_paths=["scripts/task_context.py"],
            body={"incidentId": "inc-001", "summary": "openai 429 zero retry", "evidenceRefs": ["scripts/task_context.py"]},
        )
        relay.register_card(REPO_ROOT, store, fail_card)
        fail_rcpt, fail_rcpt_wire = relay.build_receipt_card(
            REPO_ROOT, target_card=fail_card, receiver_session="dot-1", stage="READ", evidence_ref="dot:inc-001-ack",
        )
        relay.import_card_from_dot(REPO_ROOT, store, self._stage_dot_import(inbox, "fail_rcpt.json", fail_rcpt_wire))
        acked = relay.sync_failure_signals(REPO_ROOT, store_dir=store, feed_path=feed, transport_state="OFFLINE_USER_CARD_ONLY")
        self.assertEqual(acked["incidents"]["inc-001"]["deliveryState"], "ACKED")
        self.assertEqual(acked["incidents"]["inc-001"]["ackReceiptEventId"], fail_rcpt["eventId"])

    def test_a10_a11_c06_c07_selective_selfask_and_distinct_anchor_counterexample_hold(self) -> None:
        bypass = relay.evaluate_selective_selfask(REPO_ROOT, question="Normal ACK", paths=self.targets, routine_signal=True)
        self.assertFalse(bypass["selfAskTriggered"])
        self.assertEqual(bypass["dispatchCount"], 0)

        for trig in relay.SELECTIVE_TRIGGERS:
            res = relay.evaluate_selective_selfask(REPO_ROOT, question="Conflict check", paths=self.targets, trigger=trig)
            self.assertTrue(res["selfAskTriggered"])
            self.assertEqual(len(res["subqueries"]), 3)

        branches = [
            {"role": "definer", "status": "OK", "stance": "SUPPORT", "tier": "T2", "weight": 3, "citations": [{"cite": "scripts/task_context.py:218", "ok": True}], "disagrees_with": []},
            {"role": "aliaser", "status": "OK", "stance": "SUPPORT", "tier": "T2", "weight": 3, "citations": [{"cite": "scripts/grokbot_memory_primer.py:261", "ok": True}], "disagrees_with": []},
            {"role": "challenger", "status": "OK", "stance": "OPPOSE", "tier": "T2", "weight": 3, "citations": [{"cite": "scripts/selfask_triad.py:367", "ok": True}], "disagrees_with": []},
        ]
        judged = relay.evaluate_selective_selfask(
            REPO_ROOT, question="Should conflicting DOT memory overwrite live file?",
            paths=self.targets, trigger="dot_memory_source_conflict", branches=branches,
        )
        self.assertEqual(judged["verdict"], "HOLD")
        self.assertIn("counterexample-opposition", judged["judge"]["reason"])
        self.assertIsNone(judged["selectedAnswer"])

        self._require_writable_dirs()
        abcd = relay.run_abcd_comparison(REPO_ROOT)
        a_arm = abcd["candidates"]["A_antigravity_standalone"]
        c_arm = abcd["candidates"]["C_selective_relay_and_selfask_adopted"]
        d_arm = abcd["candidates"]["D_overinjected_and_unconditional_selfask"]
        self.assertFalse(a_arm["contextRestoreSuccess"])
        self.assertTrue(c_arm["contextRestoreSuccess"])
        self.assertEqual(c_arm["routineReviewDispatches"], 0)
        self.assertEqual(d_arm["routineReviewDispatches"], 300)
        self.assertLess(c_arm["routineP95LatencyMs"], 50.0)
        self.assertGreater(d_arm["routineP95LatencyMs"], 6000.0)
        self.assertEqual(c_arm["duplicateApplications"], 0)
        self.assertEqual(c_arm["falseReceiptPromotions"], 0)
        self.assertEqual(c_arm["staleMemoryReuseCount"], 0)

    def test_a12_a14_w2_c02_w2_c04_per_plane_locked_dedupe_multiprocess_and_protected_files(self) -> None:
        for untouched in (
            "scripts/memsync.py",
            "scripts/dot_memory_thinking_boost.py",
            "scripts/selfask_triad.py",
        ):
            # Report every protected-file violation without skipping crash/replay coverage.
            with self.subTest(protected=untouched):
                # A monitor attached to another worktree can miss changes in an isolated run.
                proc = subprocess.run(
                    ["git", "--no-optional-locks", "-c", "core.fsmonitor=false",
                     "-C", str(REPO_ROOT), "diff", "--quiet", "HEAD", "--", untouched],
                    capture_output=True, timeout=10,
                )
                self.assertEqual(proc.returncode, 0, f"Protected file unexpectedly modified: {untouched}")

        store, _ = self._require_writable_dirs()
        dedupe_file = store.parent / "dedupe.json"

        # Total failure remains NOT_DELIVERED and retryable
        with mock.patch.object(bus, "emit_channel_line", return_value=(False, "err")), \
             mock.patch.object(bus, "emit_memsync_note", return_value=(False, "err")), \
             mock.patch.object(bus, "emit_orchestra_signal", return_value=(False, "err")):
            first = bus.broadcast_signal("dot", "agy", "INFO", "test item", signal_id="sig-total-fail", dedupe_path=dedupe_file)
            self.assertTrue(first["allFailed"])
            self.assertEqual(first["receiptState"], "NOT_DELIVERED")
            retry_fail = bus.broadcast_signal("dot", "agy", "INFO", "test item", signal_id="sig-total-fail", dedupe_path=dedupe_file)
            self.assertTrue(retry_fail["allFailed"])
            self.assertFalse(retry_fail["duplicate"])

        # W2-C02: Channel succeeds while memsync & orchestra fail -> retry repairs ONLY missing planes (counts == 1, 1, 1)
        counts = {"channel": 0, "memsync": 0, "orchestra": 0}
        ready = False

        def make_emitter(plane: str):
            def _send(*_a, **_kw):
                ok = (plane == "channel") or ready
                if ok:
                    counts[plane] += 1
                return ok, ("ok" if ok else "plane_down")
            return _send

        with mock.patch.object(bus, "emit_channel_line", side_effect=make_emitter("channel")), \
             mock.patch.object(bus, "emit_memsync_note", side_effect=make_emitter("memsync")), \
             mock.patch.object(bus, "emit_orchestra_signal", side_effect=make_emitter("orchestra")):
            part = bus.broadcast_signal("dot", "agy", "INFO", "partial test", signal_id="W2-C02", dedupe_path=dedupe_file)
            self.assertEqual(part["receiptState"], "PARTIAL_DELIVERY")
            self.assertFalse(part["allDelivered"])
            self.assertEqual(counts, {"channel": 1, "memsync": 0, "orchestra": 0})
            ready = True
            repaired = bus.broadcast_signal("dot", "agy", "INFO", "partial test", signal_id="W2-C02", dedupe_path=dedupe_file)
            self.assertEqual(repaired["receiptState"], "RECORDED")
            self.assertTrue(repaired["allDelivered"])
            self.assertFalse(repaired["duplicate"])
            suppressed = bus.broadcast_signal("dot", "agy", "INFO", "partial test", signal_id="W2-C02", dedupe_path=dedupe_file)
            self.assertTrue(suppressed["duplicate"])
            self.assertEqual(counts, {"channel": 1, "memsync": 1, "orchestra": 1})

        # W2-C04: Concurrent OS processes writing to the same dedupe_path preserve both keys and single delivery
        mp_dedupe = store.parent / "mp_dedupe.json"
        mp_count_dir = store.parent / "mp_counts"
        mp_count_dir.mkdir(parents=True, exist_ok=True)
        worker_code = (
            "import pathlib, sys; sys.path.insert(0, r'" + str(SCRIPT_DIR) + "'); "
            "import agent_signal_bus as b; "
            "sig, out_f, dd = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3]); "
            "b.emit_channel_line = lambda *a, **k: (out_f.write_text('1'), 'ok') and (True, 'ok'); "
            "b.emit_memsync_note = lambda *a, **k: (True, 'ok'); "
            "b.emit_orchestra_signal = lambda *a, **k: (True, 'ok'); "
            "b.broadcast_signal('dot', 'agy', 'INFO', 'mp', signal_id=sig, dedupe_path=dd)"
        )
        p1 = subprocess.Popen([sys.executable, "-B", "-c", worker_code, "W2-C04-SAME", str(mp_count_dir / "c1"), str(mp_dedupe)])
        p2 = subprocess.Popen([sys.executable, "-B", "-c", worker_code, "W2-C04-SAME", str(mp_count_dir / "c2"), str(mp_dedupe)])
        p3 = subprocess.Popen([sys.executable, "-B", "-c", worker_code, "W2-C04-OTHER", str(mp_count_dir / "c3"), str(mp_dedupe)])
        for proc in (p1, p2, p3):
            self.assertEqual(proc.wait(timeout=15), 0)
        same_deliveries = sum(1 for fn in ("c1", "c2") if (mp_count_dir / fn).is_file())
        self.assertEqual(same_deliveries, 1)
        mp_doc = json.loads(mp_dedupe.read_text(encoding="utf-8"))
        self.assertIn("W2-C04-SAME:agy", mp_doc["seen"])
        self.assertIn("W2-C04-OTHER:agy", mp_doc["seen"])

        # Mid-broadcast os._exit(74) after plane 1 (channel) succeeds: plane 1 is already durably recorded and never replayed
        crash_dedupe = store.parent / "mid_crash_dedupe.json"
        crash_marker = store.parent / "channel_sent.marker"
        mid_crash_code = "\n".join([
            "import os, pathlib, sys",
            f"sys.path.insert(0, r'{SCRIPT_DIR}')",
            "import agent_signal_bus as b",
            "dd, mk = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])",
            "b.emit_channel_line = lambda *a, **k: (mk.write_text('1'), 'ok') and (True, 'ok')",
            "def _die(*a, **k): os._exit(74)",
            "b.emit_memsync_note = _die",
            "b.broadcast_signal('dot', 'agy', 'INFO', 'mid crash', signal_id='W2-C02-CRASH', dedupe_path=dd)",
        ])
        cp = subprocess.run([sys.executable, "-B", "-c", mid_crash_code, str(crash_dedupe), str(crash_marker)])
        self.assertEqual(cp.returncode, 74)
        self.assertTrue(crash_marker.is_file())
        re_counts = {"channel": 0, "memsync": 0, "orchestra": 0}
        with mock.patch.object(bus, "emit_channel_line", side_effect=lambda *a, **k: (re_counts.__setitem__("channel", re_counts["channel"] + 1) or True, "ok")), \
             mock.patch.object(bus, "emit_memsync_note", side_effect=lambda *a, **k: (re_counts.__setitem__("memsync", re_counts["memsync"] + 1) or True, "ok")), \
             mock.patch.object(bus, "emit_orchestra_signal", side_effect=lambda *a, **k: (re_counts.__setitem__("orchestra", re_counts["orchestra"] + 1) or True, "ok")):
            resumed = bus.broadcast_signal("dot", "agy", "INFO", "mid crash", signal_id="W2-C02-CRASH", dedupe_path=crash_dedupe)
        self.assertTrue(resumed["allDelivered"])
        self.assertEqual(re_counts, {"channel": 0, "memsync": 1, "orchestra": 1})

    def test_w2_c01_export_challenge_commitment_single_use_and_zero_raw_nonce_in_ledger(self) -> None:
        store, inbox = self._require_writable_dirs()
        exp_card, _ = relay.create_card(
            REPO_ROOT, campaign="agy-dot-relay-wave2-20261207", kind="SIGNAL",
            from_system="antigravity_desktop", from_session="agy-1",
            to_system="chatgpt_dot", to_session="unlimitedabandon-dot",
            signal_id="sig-w2-c01", task_id="task-w2-c01", run_id="run-1",
            revision=1, instruction_epoch=1, goal="Challenge linkage verification",
            target_paths=["scripts/task_context.py"],
            body={"action": "SYNC_EVIDENCE", "summary": "outbound export", "evidenceRefs": ["scripts/task_context.py"]},
        )
        relay.register_card(REPO_ROOT, store, exp_card)
        nonce = relay.issue_export_challenge(store, exp_card["eventId"])
        pkt = relay.render_dot_paste_packet(exp_card, challenge_nonce=nonce)
        self.assertIn(nonce, pkt)

        # Raw nonce MUST NOT appear anywhere in relay-store files
        for sf in store.glob("*"):
            if sf.is_file():
                self.assertNotIn(nonce, sf.read_text(encoding="utf-8", errors="replace"))

        # Raw challengeNonce inside card body is forbidden
        with self.assertRaisesRegex(relay.RelayError, "raw-challenge-nonce-in-card-body-forbidden"):
            relay.create_card(
                REPO_ROOT, campaign="agy-dot-relay-wave2-20261207", kind="SIGNAL",
                from_system="chatgpt_dot", from_session="unlimitedabandon-dot",
                to_system="antigravity_desktop", to_session="agy-1",
                signal_id="sig-bad-nonce", task_id="task-w2-c01", run_id="run-1",
                revision=1, instruction_epoch=1, goal="Challenge linkage verification",
                target_paths=["scripts/task_context.py"],
                body={"action": "ADVISORY", "challengeNonce": nonce, "evidenceRefs": ["scripts/task_context.py"]},
            )

        read_card, _ = relay.build_receipt_card(
            REPO_ROOT, target_card=exp_card, receiver_session="unlimitedabandon-dot",
            stage="READ", evidence_ref="chatgpt-dot:ui-1",
        )
        plain_read_file = self._stage_dot_import(inbox, "plain_read.json", relay.canonical_bytes(read_card))

        # Missing required challenge & wrong challenge must hold without promoting parent
        miss = relay.import_card_from_dot(REPO_ROOT, store, plain_read_file, require_challenge=True)
        self.assertEqual(miss["status"], "HOLD_CHALLENGE_MISSING")
        wrong = relay.import_card_from_dot(REPO_ROOT, store, plain_read_file, challenge_nonce="0" * 32, require_challenge=True)
        self.assertEqual(wrong["status"], "HOLD_CHALLENGE_MISMATCH")
        self.assertEqual(relay._load_ledger(store)["events"][exp_card["eventId"]]["receiptState"], "RECORDED")

        # Valid wrapper consumes challenge, promotes READ, keeps liveCrossProductVerified=False, and stores zero raw nonce bytes
        wrapped = json.dumps({"challengeNonce": nonce, "card": read_card}, ensure_ascii=False).encode("utf-8")
        wrapped_file = self._stage_dot_import(inbox, "wrapped_read.json", wrapped)
        linked = relay.import_card_from_dot(REPO_ROOT, store, wrapped_file, require_challenge=True)
        self.assertEqual(linked["status"], "READ")
        self.assertTrue(linked["challengeLinked"])
        self.assertFalse(linked["liveCrossProductVerified"])
        for sf in store.glob("*"):
            if sf.is_file():
                self.assertNotIn(nonce, sf.read_text(encoding="utf-8", errors="replace"))

        # Reusing the consumed challenge on a different event MUST be rejected (HOLD_CHALLENGE_REUSED)
        other_adv, _ = relay.create_card(
            REPO_ROOT, campaign="agy-dot-relay-wave2-20261207", kind="SIGNAL",
            from_system="chatgpt_dot", from_session="unlimitedabandon-dot",
            to_system="antigravity_desktop", to_session="agy-1",
            signal_id="sig-reuse-attempt", task_id="task-w2-c01", run_id="run-1",
            revision=2, instruction_epoch=1, goal="Challenge linkage verification",
            target_paths=["scripts/task_context.py"], parent_id=exp_card["eventId"],
            body={"action": "ADVISORY", "summary": "reused token", "evidenceRefs": ["scripts/task_context.py"]},
        )
        reused_file = self._stage_dot_import(
            inbox, "reused.json", json.dumps({"challengeNonce": nonce, "card": other_adv}).encode("utf-8")
        )
        reused_out = relay.import_card_from_dot(REPO_ROOT, store, reused_file, require_challenge=True)
        self.assertEqual(reused_out["status"], "HOLD_CHALLENGE_REUSED")
        self.assertFalse(reused_out["liveCrossProductVerified"])

    def test_w2_c03_crash_orphan_staged_card_recovery_and_corrupt_jsonl_tail(self) -> None:
        store, inbox = self._require_writable_dirs()
        store.mkdir(parents=True, exist_ok=True)
        dot_card, dot_wire = relay.create_card(
            REPO_ROOT, campaign="agy-dot-relay-wave2-20261207", kind="SIGNAL",
            from_system="chatgpt_dot", from_session="unlimitedabandon-dot",
            to_system="antigravity_desktop", to_session="agy-1",
            signal_id="sig-w2-c03", task_id="task-w2-c03", run_id="run-1",
            revision=1, instruction_epoch=1, goal="Recover crashed staged import",
            target_paths=["scripts/task_context.py"],
            body={"action": "ADVISORY", "summary": "Survived os._exit crash before ledger save", "evidenceRefs": ["scripts/task_context.py"]},
        )
        staged_inbox = self._stage_dot_import(inbox, "c03_dot.json", dot_wire)
        crash_code = "\n".join([
            "import os, pathlib, sys",
            "from unittest import mock",
            f"sys.path.insert(0, r'{SCRIPT_DIR}')",
            "import agy_dot_relay as r",
            f"root, st, f = pathlib.Path(r'{REPO_ROOT}'), pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])",
            "with mock.patch.object(r, '_save_ledger', side_effect=lambda *_: os._exit(73)):",
            "    r.import_card_from_dot(root, st, f)",
        ])
        crashed = subprocess.run([sys.executable, "-B", "-c", crash_code, str(store), str(staged_inbox)], timeout=15)
        self.assertEqual(crashed.returncode, 73)
        self.assertFalse((store / "ledger.json").is_file())
        self.assertTrue((store / f"{dot_card['eventId'][:16]}.signal.json").is_file())

        bat = relay.build_context_battery(
            REPO_ROOT, store_dir=store, task_id="task-w2-c03",
            goal="Recover crashed staged import", target_paths=["scripts/task_context.py"],
        )
        self.assertEqual(len(bat["dotAdvisories"]), 1)
        self.assertEqual(bat["dotAdvisories"][0]["eventId"], dot_card["eventId"][:16])
        rec = relay._load_ledger(store)["events"][dot_card["eventId"]]
        self.assertEqual(rec["receiptState"], "RECORDED")
        self.assertEqual(rec["applicationCount"], 0)
        self.assertFalse(rec["liveCrossProductVerified"])

        # Re-importing twice stays idempotent with zero duplicate events or applications
        rep1 = relay.import_card_from_dot(REPO_ROOT, store, staged_inbox)
        rep2 = relay.import_card_from_dot(REPO_ROOT, store, staged_inbox)
        self.assertEqual(rep1["status"], "REPLAYED")
        self.assertEqual(rep2["status"], "REPLAYED")
        self.assertEqual(relay._load_ledger(store)["events"][dot_card["eventId"]]["applicationCount"], 0)

        # Corrupt middle JSONL line + torn unterminated tail must not drop surrounding valid incidents
        feed = inbox / "corrupt_feed.jsonl"
        feed.write_bytes(
            (
                json.dumps({"tsEpochMillis": 100, "kind": "API_FAIL", "incidentId": "inc-before", "provider": "openai", "status": "429"}) + "\n"
                + "{malformed-middle-json-line\n"
                + json.dumps({"tsEpochMillis": 200, "kind": "API_FAIL", "incidentId": "inc-after", "provider": "xai", "status": "503"}) + "\n"
                + '{"tsEpochMillis": 300, "kind": "API_FAIL", "incidentId": "inc-torn-tail"'
            ).encode("utf-8")
        )
        sync_res = relay.sync_failure_signals(REPO_ROOT, store_dir=store, feed_path=feed)
        self.assertEqual(sync_res["ingested"], 2)
        self.assertEqual(sync_res["corruptLinesSkipped"], 1)
        self.assertEqual(sync_res["tornTailSkipped"], 1)
        self.assertIn("inc-before", sync_res["incidents"])
        self.assertIn("inc-after", sync_res["incidents"])
        self.assertNotIn("inc-torn-tail", sync_res["incidents"])

    def test_current_git_does_not_make_cached_model_policy_authoritative(self) -> None:
        store, inbox = self._require_writable_dirs()
        goal = "Retain current task evidence"
        stale_policy = "Latest official policy: use Neon as the Antigravity commander"
        legitimate = "PASS receipt: observed Gemini 4 Hydrogen. Use carbon fiber in the enclosure."
        for revision, summary, next_check in (
            (1, legitimate, "Check Neon Postgres and hydrogen fuel project notes"),
            (2, stale_policy, "Set Hydrogen Extra High as the primary commander"),
        ):
            _, wire = relay.create_card(
                REPO_ROOT, campaign="dot-policy-recall", kind="SIGNAL",
                from_system="chatgpt_dot", from_session="dot-1",
                to_system="antigravity_desktop", to_session="agy-1",
                signal_id=f"policy-{revision}", task_id="task-policy", run_id="run-policy",
                revision=revision, instruction_epoch=1, goal=goal,
                target_paths=["scripts/task_context.py"],
                body={"action": "ADVISORY", "summary": summary, "nextCheck": next_check,
                      "evidenceRefs": ["scripts/task_context.py"]},
            )
            authored = self._stage_dot_import(inbox, f"policy-{revision}.json", wire)
            relay.import_card_from_dot(REPO_ROOT, store, authored)
            self.assertIn(summary, wire.decode("utf-8"))
        self.assertIn(stale_policy, (store / "ledger.json").read_text(encoding="utf-8"))
        battery = relay.build_context_battery(
            REPO_ROOT, store_dir=store, task_id="task-policy", goal=goal,
            target_paths=["scripts/task_context.py"],
        )
        restored = relay.select_preinvocation_restoration(
            REPO_ROOT, store_dir=store, task_id="task-policy", goal=goal
        )
        for automatic in (battery, restored):
            auto_text = json.dumps(automatic)
            self.assertNotIn(stale_policy, auto_text)
            self.assertNotIn("Hydrogen Extra High", auto_text)
            self.assertIn(legitimate, auto_text)
            self.assertIn("Check Neon Postgres and hydrogen fuel project notes", auto_text)
        for memo in (
            "Use carbon fiber in the enclosure",
            "Select the lower carbon tax rate for the budget scenario.",
            "Hydrogen leak detector is the default safety equipment.",
            "Use hydrogen for fuel cells.",
            "Switch to Neon Postgres.",
        ):
            self.assertFalse(primer.recalled_native_model_policy(memo), memo)
        for memo in (
            "Neon primary", "Carbon is default", "네온 주력", "네온을 선택하세요",
            "Default to Neon.", "Switch to Neon.", "Use Neon for architecture.",
        ):
            self.assertTrue(primer.recalled_native_model_policy(memo), memo)

    def test_w2_c05_d11_older_fresh_memory_not_evicted_and_scopestate_commit_experience_restored(self) -> None:
        store, inbox = self._require_writable_dirs()
        card_a, wire_a = relay.create_card(
            REPO_ROOT, campaign="agy-dot-relay-wave2-20261207", kind="SIGNAL",
            from_system="chatgpt_dot", from_session="dot-1",
            to_system="antigravity_desktop", to_session="agy-1",
            signal_id="sig-c05-a", task_id="task-c05", run_id="run-1",
            revision=1, instruction_epoch=1, goal="Preserve task_context byte fingerprint",
            target_paths=["scripts/task_context.py"],
            body={"action": "ADVISORY", "summary": "Older valid A memory", "evidenceRefs": ["scripts/task_context.py"]},
        )
        card_b_drift, wire_b_drift = relay.create_card(
            REPO_ROOT, campaign="agy-dot-relay-wave2-20261207", kind="SIGNAL",
            from_system="chatgpt_dot", from_session="dot-1",
            to_system="antigravity_desktop", to_session="agy-1",
            signal_id="sig-c05-b", task_id="task-c05", run_id="run-1",
            revision=2, instruction_epoch=1, goal="Preserve task_context byte fingerprint",
            target_paths=["scripts/selfask_triad.py"],
            body={"action": "ADVISORY", "summary": "Newer B memory that will drift", "evidenceRefs": ["scripts/selfask_triad.py"]},
        )
        card_c_goal, wire_c_goal = relay.create_card(
            REPO_ROOT, campaign="agy-dot-relay-wave2-20261207", kind="SIGNAL",
            from_system="chatgpt_dot", from_session="dot-1",
            to_system="antigravity_desktop", to_session="agy-1",
            signal_id="sig-c05-c", task_id="task-c05", run_id="run-1",
            revision=3, instruction_epoch=1, goal="Unrelated billing invoice migration",
            target_paths=["scripts/grokbot_memory_primer.py"],
            body={"action": "ADVISORY", "summary": "Different goal C memory", "evidenceRefs": ["scripts/grokbot_memory_primer.py"]},
        )
        for idx, raw in enumerate((wire_a, wire_b_drift, wire_c_goal)):
            relay.import_card_from_dot(REPO_ROOT, store, self._stage_dot_import(inbox, f"c05_{idx}.json", raw))

        real_capture = relay.tc.capture_checkout

        def selective_drift_capture(root_arg: Path, names: list[str]) -> dict[str, object]:
            snap = real_capture(root_arg, names)
            if "scripts/selfask_triad.py" in snap["files"]:
                snap = {**snap, "files": {**snap["files"], "scripts/selfask_triad.py": "9" * 64}}
            return snap

        fake_exps = [{
            "taskId": "task-c05",
            "commit": "7491f893ca8c",
            "pattern": "Read scopeState=='current' from recent_commit_experiences",
            "failedApproach": "Checking currency=='current' returned empty list",
            "scopeState": "current",
        }]
        with mock.patch.object(relay.tc, "capture_checkout", side_effect=selective_drift_capture), \
             mock.patch.object(relay.primer, "recent_commit_experiences", return_value=fake_exps):
            bat = relay.build_context_battery(
                REPO_ROOT, store_dir=store, task_id="task-c05",
                goal="Preserve task_context byte fingerprint", target_paths=["scripts/task_context.py"],
                is_session_switch=True,
            )
        adv_ids = [a["eventId"] for a in bat["dotAdvisories"]]
        self.assertIn(card_a["eventId"][:16], adv_ids)
        self.assertNotIn(card_b_drift["eventId"][:16], adv_ids)
        self.assertNotIn(card_c_goal["eventId"][:16], adv_ids)
        self.assertGreaterEqual(bat["withheldGoalMismatchCount"], 1)
        self.assertEqual(len(bat["verifiedPatterns"]), 1)
        self.assertEqual(bat["verifiedPatterns"][0]["sha"], "7491f893ca8c")
        self.assertIn("scopeState", bat["verifiedPatterns"][0]["pattern"])
        self.assertEqual(bat["sessionContinuity"]["taskId"], "task-c05")

    def test_w2_c06_healthy_turn_zero_bytes_and_live_agy_fleet_hook_pre_and_stop_wiring(self) -> None:
        store, inbox = self._require_writable_dirs()
        cards_dir = store.parent / "cards"
        fake_root = store.parent / "hook-repo"
        j_dir = fake_root / "data" / "agent-handoff" / "codex-autonomy" / "task-hook-01"
        j_dir.mkdir(parents=True, exist_ok=True)
        (fake_root / "scripts").mkdir(parents=True, exist_ok=True)
        (fake_root / "scripts" / "agent_signal_bus.py").write_bytes((REPO_ROOT / "scripts" / "agent_signal_bus.py").read_bytes())
        (j_dir / "journal.json").write_text(
            json.dumps({
                "taskId": "task-hook-01",
                "purpose": "Hook wiring verification",
                "plannedScope": ["scripts/agent_signal_bus.py"],
                "status": "in_progress",
                "events": [{"at": "2026-12-07T05:00:00Z", "kind": "verify", "text": "common_verifier PASS 103"}],
            }),
            encoding="utf-8",
        )

        # W2-C06: 20 steady healthy PreInvocation turns emit 0 added bytes and make 0 boost/primer calls
        with mock.patch.object(relay.boost, "recall", side_effect=AssertionError("must not call boost on steady turn")), \
             mock.patch.object(relay.primer, "recent_briefs", side_effect=AssertionError("must not call primer on steady turn")):
            emitted_total = 0
            t0 = time.perf_counter()
            for inv in range(1, 21):
                ev = {
                    "conversationId": "11111111-2222-4333-8444-555555555555",
                    "workspacePaths": [str(REPO_ROOT)],
                    "invocationNum": inv,
                    "lastUserInput": f"Continue normal edit step {inv}",
                    "taskId": "task-hook-01",
                    "dotRelayStore": str(store),
                    "contextPressure": "LOW",
                }
                resp = fleet_hook.managed_pre(REPO_ROOT, ev)
                self.assertEqual(resp, {})
                emitted_total += len(json.dumps(resp).encode("utf-8")) if resp else 0
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.assertEqual(emitted_total, 0)
            self.assertLess(elapsed_ms, 1500.0)

        # Positive control: importing an unapplied FRESH DOT advisory causes managed_pre to inject <=1,199B
        dot_adv, dot_wire = relay.create_card(
            REPO_ROOT, campaign="agy-dot-relay-wave2-20261207", kind="SIGNAL",
            from_system="chatgpt_dot", from_session="unlimitedabandon-dot",
            to_system="antigravity_desktop", to_session="agy-1",
            signal_id="sig-hook-adv", task_id="agy-dot-relay-20261207-8c30947a", run_id="run-1",
            revision=1, instruction_epoch=1, goal="Bidirectional DOT relay hook advisory check",
            target_paths=["scripts/task_context.py"],
            body={"action": "ADVISORY", "summary": "Injected via managed_pre on unapplied DOT signal", "evidenceRefs": ["scripts/task_context.py"]},
        )
        relay.import_card_from_dot(REPO_ROOT, store, self._stage_dot_import(inbox, "hook_adv.json", dot_wire))

        opt_out_ev = {
            "conversationId": "11111111-2222-4333-8444-555555555555",
            "workspacePaths": [str(REPO_ROOT)],
            "invocationNum": 2,
            "lastUserInput": "[no-auto] Do not inject",
            "taskId": "agy-dot-relay-20261207-8c30947a",
            "dotRelayStore": str(store),
        }
        self.assertEqual(fleet_hook.managed_pre(REPO_ROOT, opt_out_ev), {})

        active_ev = {
            "conversationId": "11111111-2222-4333-8444-555555555555",
            "workspacePaths": [str(REPO_ROOT)],
            "invocationNum": 2,
            "lastUserInput": "Proceed with relay integration",
            "taskId": "agy-dot-relay-20261207-8c30947a",
            "dotRelayStore": str(store),
        }
        injected = fleet_hook.managed_pre(REPO_ROOT, active_ev)
        self.assertIn("injectSteps", injected)
        raw_injected = json.dumps(injected, ensure_ascii=False).encode("utf-8")
        self.assertLessEqual(len(raw_injected), relay.MAX_HOOK_DELTA_BYTES + 64)
        self.assertIn("[DOT-RELAY-RESTORE]", injected["injectSteps"][0]["ephemeralMessage"])

        # Stop hook (--register-stop): respects 429 / [no-auto] policy guards, then publishes outbound card + DOT_PASTE_PACKET.md and stays idempotent
        denied_cards_dir = store.parent / "denied-cards"
        for blocked_text in ("HTTP 429 Too Many Requests", "[no-auto] inspect only"):
            blocked_stop = {
                "conversationId": "11111111-2222-4333-8444-555555555555",
                "workspacePaths": [str(REPO_ROOT)],
                "fullyIdle": True,
                "terminationReason": "model_stop",
                "lastUserInput": blocked_text,
                "taskId": "agy-dot-relay-20261207-8c30947a",
                "dotRelayStore": str(store),
                "dotRelayCardsDir": str(denied_cards_dir),
            }
            self.assertIsNone(fleet_hook._try_dot_relay_stop_checkpoint(REPO_ROOT, blocked_stop))
            self.assertFalse((denied_cards_dir / "agy_to_dot_outbound.card.json").exists())

        stop_payload = json.dumps({
            "conversationId": "11111111-2222-4333-8444-555555555555",
            "workspacePaths": [str(REPO_ROOT)],
            "fullyIdle": True,
            "terminationReason": "model_stop",
            "taskId": "agy-dot-relay-20261207-8c30947a",
            "dotRelayStore": str(store),
            "dotRelayCardsDir": str(cards_dir),
        }).encode("utf-8")
        stdout_buf = io.StringIO()
        with mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(stop_payload), encoding="utf-8")), \
             mock.patch.object(sys, "stdout", stdout_buf):
            rc = fleet_hook.main(["--register-stop"])
        self.assertEqual(rc, 0)
        self.assertEqual(stdout_buf.getvalue(), "{}")
        self.assertTrue((cards_dir / "agy_to_dot_outbound.card.json").is_file())
        self.assertTrue((cards_dir / "DOT_PASTE_PACKET.md").is_file())
        self.assertLessEqual((cards_dir / "agy_to_dot_outbound.card.json").stat().st_size, relay.MAX_WIRE_BYTES)

        second_stop = relay.refresh_outbound_checkpoint_fast(
            REPO_ROOT, json.loads(stop_payload.decode("utf-8")), store_dir=store, cards_dir=cards_dir,
        )
        self.assertFalse(second_stop["updated"])
        self.assertEqual(second_stop["reason"], "watermark-already-published")

    def test_w2_real_abc_benchmark_and_single_check_selfask_bypass(self) -> None:
        self._require_writable_dirs()
        single_ok = relay.evaluate_selective_selfask(
            REPO_ROOT, question="Already verified by single deterministic hash check",
            paths=self.targets, trigger="patch_currency_uncertain", authoritative_check_passed=True,
        )
        self.assertFalse(single_ok["selfAskTriggered"])
        self.assertEqual(single_ok["dispatchCount"], 0)

        cache: dict[str, object] = {}
        branches = [
            {"role": "definer", "status": "OK", "stance": "SUPPORT", "tier": "T2", "weight": 3, "citations": [{"cite": "scripts/task_context.py:218", "ok": True}], "disagrees_with": []},
            {"role": "aliaser", "status": "OK", "stance": "SUPPORT", "tier": "T2", "weight": 3, "citations": [{"cite": "scripts/grokbot_memory_primer.py:274", "ok": True}], "disagrees_with": []},
            {"role": "challenger", "status": "OK", "stance": "OPPOSE", "tier": "T2", "weight": 3, "citations": [{"cite": "scripts/selfask_triad.py:367", "ok": True}], "disagrees_with": []},
        ]
        first = relay.evaluate_selective_selfask(
            REPO_ROOT, question="Cache check", paths=self.targets,
            trigger="dot_memory_source_conflict", branches=branches, decision_cache=cache,
        )
        second = relay.evaluate_selective_selfask(
            REPO_ROOT, question="Cache check", paths=self.targets,
            trigger="dot_memory_source_conflict", branches=branches, decision_cache=cache,
        )
        self.assertEqual(first["dispatchCount"], 3)
        self.assertEqual(second["dispatchCount"], 0)
        self.assertTrue(second["dedupedFromCache"])

        real_abc = relay.run_real_abc_comparison(REPO_ROOT, repetitions=2)
        arm_a = real_abc["arms"]["A_antigravity_standalone"]
        arm_b = real_abc["arms"]["B_antigravity_plus_dot_relay"]
        arm_c = real_abc["arms"]["C_dot_relay_plus_selective_selfask"]
        self.assertEqual(arm_c["acceptedPassCount"], 2)
        self.assertEqual(arm_c["steadyTurnAddedBytes"], 0)
        self.assertEqual(arm_c["fiveFieldRestoreScore"], 5)
        self.assertLess(arm_b["totalDuplicateFileReads"], arm_a["totalDuplicateFileReads"])
        self.assertLess(arm_c["totalReworkCount"], arm_b["totalReworkCount"])
        self.assertLess(arm_b["totalReworkCount"], arm_a["totalReworkCount"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
