"""Offline regression tests for the scheduled OAuth keepalive runner."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import chatgpt_oauth_keepalive as keepalive


class KeepaliveTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.receipt = self.root / "state.json"
        self.probe = Mock(return_value=keepalive.Check("healthy", "none"))
        self.send = Mock(return_value="sent")

    def run_once(self):
        return keepalive.run_once(self.receipt, self.probe, self.send)

    def test_healthy_is_silent_and_persists_a_redacted_receipt(self):
        state = self.run_once()
        self.send.assert_not_called()
        self.probe.assert_called_once_with(True)
        self.assertEqual(state["status"], "healthy")
        self.assertEqual(state["alert"], "silent")
        self.assertEqual(json.loads(self.receipt.read_text(encoding="utf-8")), state)

    def test_auth_latch_skips_refresh_and_alert_until_healthy_again(self):
        self.probe.side_effect = [
            keepalive.Check("reauth_required", "invalid_grant"),
            keepalive.Check("reauth_required", "credential_missing"),
            keepalive.Check("transient", "access_refresh_due"),
            keepalive.Check("healthy", "none"),
            keepalive.Check("reauth_required", "invalid_grant"),
        ]
        states = [self.run_once() for _ in range(5)]
        self.assertEqual([call.args[0] for call in self.probe.call_args_list],
                         [True, False, False, False, True])
        self.assertEqual([state["alert"] for state in states],
                         ["sent", "suppressed", "suppressed", "silent", "sent"])
        self.assertEqual(self.send.call_count, 2)

    def test_new_credentials_rearm_even_when_their_access_token_has_expired(self):
        for previous in (None, 1000000000):
            with self.subTest(previous=previous):
                self.receipt.unlink(missing_ok=True)
                self.probe.reset_mock()
                self.send.reset_mock()
                self.probe.side_effect = [keepalive.Check("reauth_required", "invalid_grant"),
                                          keepalive.Check("transient", "access_refresh_due"),
                                          keepalive.Check("healthy", "none")]

                def state(marker):
                    return keepalive.run_once(self.receipt, self.probe, self.send,
                                              credential_revision=lambda: marker)

                self.assertTrue(state(previous)["refreshSuppressed"])
                self.assertTrue(state(previous)["refreshSuppressed"])
                self.assertEqual(state(1000000001)["status"], "healthy")
                self.assertEqual([call.args[0] for call in self.probe.call_args_list], [True, False, True])
                self.send.assert_called_once()

    def test_auth_and_transient_messages_have_different_safe_guidance(self):
        self.probe.side_effect = [
            keepalive.Check("transient", "provider_error"),
            keepalive.Check("transient", "task_timeout"),
            keepalive.Check("reauth_required", "invalid_grant"),
        ]
        self.assertEqual(self.run_once()["alert"], "sent")
        self.assertEqual(self.run_once()["alert"], "suppressed")
        self.assertEqual(self.run_once()["alert"], "sent")
        temporary, auth = [call.args[0] for call in self.send.call_args_list]
        self.assertIn("일시적", temporary)
        self.assertNotIn("login", temporary)
        self.assertIn("다시 로그인", auth)
        self.assertIn("python -B scripts/chatgpt_oauth_flow.py --root . login", auth)

    def test_uncertain_delivery_is_recorded_before_send_and_never_repeated(self):
        self.probe.return_value = keepalive.Check("reauth_required", "invalid_grant")

        def interrupted_send(_message):
            state = json.loads(self.receipt.read_text(encoding="utf-8"))
            self.assertEqual(state["alert"], "attempted")
            raise OSError("synthetic-private-payload")

        self.send.side_effect = interrupted_send
        self.assertEqual(self.run_once()["alert"], "delivery_unconfirmed")
        self.assertEqual(self.run_once()["alert"], "suppressed")
        self.send.assert_called_once()
        self.assertNotIn("synthetic-private-payload", self.receipt.read_text(encoding="utf-8"))

    def test_invalid_pairing_never_creates_or_calls_transport(self):
        make_transport = Mock()
        for ids, pair in [
            ([], {"confirmed": True, "matched": True, "fromId": 7}),
            ([7, 8], {"confirmed": True, "matched": True, "fromId": 7}),
            ([7, 7], {"confirmed": True, "matched": True, "fromId": 7}),
            ([7], {"confirmed": False, "matched": True, "fromId": 7}),
            ([7], {"confirmed": True, "matched": True, "fromId": 8}),
            ([7], {"confirmed": True, "matched": True, "fromId": 7, "chatId": -7}),
            ([7], {"confirmed": True, "matched": True, "fromId": 7, "private": False}),
            ([True], {"confirmed": True, "matched": True, "fromId": 1}),
        ]:
            with self.subTest(ids=ids, pair=pair):
                self.write_pairing(ids, pair)
                self.assertEqual(keepalive.send_paired_dm(self.root, "fixture", make_transport),
                                 "recipient_refused")
        (self.root / "pending.json").unlink()
        self.assertEqual(keepalive.send_paired_dm(self.root, "fixture", make_transport),
                         "recipient_refused")
        make_transport.assert_not_called()

    def write_pairing(self, ids, pair):
        (self.root / "allowlist.json").write_text(json.dumps({"ids": ids}), encoding="utf-8-sig")
        (self.root / "pending.json").write_text(json.dumps(pair), encoding="utf-8-sig")

    def test_approved_private_pair_sends_once(self):
        self.write_pairing([7], {"confirmed": True, "matched": True, "fromId": 7})
        transport = Mock()
        factory = Mock(return_value=transport)
        self.assertEqual(keepalive.send_paired_dm(self.root, "fixture", factory), "sent")
        transport.send.assert_called_once_with(7, "fixture")

    def test_bridge_requires_live_approval_and_the_paired_store_bot(self):
        self.write_pairing([7], {"confirmed": True, "matched": True, "fromId": 7})
        cfg = SimpleNamespace(store_dir=self.root, allowlist={7}, live_approved=False,
                              get_token=Mock(), token_present=Mock(return_value=True))
        from_env = Mock(return_value=cfg)
        transport = Mock()
        live = Mock(return_value=transport)
        modules = {"bridge.config": SimpleNamespace(Config=SimpleNamespace(from_env=from_env),
                                                    ENV_TOKEN="TELEGRAM_BOT_TOKEN"),
                   "bridge.transport": SimpleNamespace(LiveTelegramTransport=live)}
        env = {"GROK_TELEGRAM_STORE_DIR": str(self.root), "TELEGRAM_BOT_TOKEN": "fixture"}
        with patch.dict(sys.modules, modules), patch.dict(os.environ, env, clear=True):
            self.assertEqual(keepalive.bridge_alert("fixture"), "recipient_refused")
            live.assert_not_called()
            cfg.live_approved = True
            self.assertEqual(keepalive.bridge_alert("fixture"), "sent")
        self.assertNotIn("TELEGRAM_BOT_TOKEN", from_env.call_args.args[0])
        transport.send.assert_called_once_with(7, "fixture")

    def test_provider_blocks_and_rate_limit_do_not_retry_refresh(self):
        for status, reason in [("access_blocked", "unauthorized"),
                               ("access_blocked", "forbidden"), ("transient", "rate_limited")]:
            with self.subTest(reason=reason):
                self.receipt.unlink(missing_ok=True)
                self.probe.reset_mock()
                self.send.reset_mock()
                self.probe.side_effect = [keepalive.Check(status, reason),
                                          keepalive.Check("transient", "access_refresh_due")]
                self.run_once()
                self.run_once()
                self.assertEqual([call.args[0] for call in self.probe.call_args_list], [True, False])
                self.send.assert_called_once()
                self.assertNotIn("login", self.send.call_args.args[0])

    def test_check_command_and_stale_helper_verdict(self):
        def fake_run(argv, **kwargs):
            self.assertIn("-NoAsk", argv)
            self.assertIn("-WithRefresh", argv)
            self.assertEqual(kwargs["stdout"], subprocess.DEVNULL)
            self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
            report = {"schemaVersion": "awx.chatgpt-oauth-auth-check.v1", "exitCode": 3,
                      "verdict": "AUTH_REQUIRED", "reasonCode": "invalid_grant"}
            Path(argv[argv.index("-VerdictPath") + 1]).write_text(json.dumps(report), encoding="utf-8")
            return subprocess.CompletedProcess(argv, 3)

        with patch.object(keepalive.subprocess, "run", side_effect=fake_run) as run:
            self.assertEqual(keepalive.check_oauth(self.root, True),
                             keepalive.Check("transient", "unverified_refresh"))
            run.assert_called_once()

    def test_checker_classifies_only_fresh_evidence_and_allows_status_only(self):
        (self.root / "var").mkdir()
        for verdict, reason, code, refresh, expected in [
            ("AUTH_REQUIRED", "invalid_grant", 3, True, "reauth_required"),
            ("AUTH_REQUIRED", "credential_unreadable", 2, False, "transient"),
            ("AUTH_REQUIRED", "forbidden", 3, True, "access_blocked"),
            ("REFRESH_FAILED", "rate_limited", 3, True, "transient"),
            ("REFRESH_DUE", "access_refresh_due", 3, False, "transient"),
            ("OK", "none", 0, False, "healthy"),
            ("REFRESH_FAILED", "fixture-sensitive-text", 3, True, "transient"),
        ]:
            def fake_run(argv, **_kwargs):
                self.assertEqual("-WithRefresh" in argv, refresh)
                doc = {"schemaVersion": keepalive.CHECK_SCHEMA, "exitCode": code,
                       "verdict": verdict, "reasonCode": reason}
                target = Path(argv[argv.index("-VerdictPath") + 1])
                target.write_text(json.dumps(doc), encoding="utf-8")
                if refresh:
                    doc["schemaVersion"] = keepalive.HELPER_SCHEMA
                    helper = self.root / "var/chatgpt-oauth-refresh-limited.verdict.json"
                    helper.write_text(json.dumps(doc), encoding="utf-8")
                return subprocess.CompletedProcess(argv, code)

            with self.subTest(verdict=verdict, reason=reason), patch.object(
                    keepalive.subprocess, "run", side_effect=fake_run):
                check = keepalive.check_oauth(self.root, refresh)
                self.assertEqual(check.status, expected)
                self.assertEqual(check.reason, reason if reason in keepalive.REASONS
                                 else "checker_result_invalid")

    def test_active_run_refuses_overlap_before_probe_or_send(self):
        with keepalive.receipt_lock(self.receipt), self.assertRaises(OSError):
            self.run_once()
        self.probe.assert_not_called()
        self.send.assert_not_called()

    def test_ollama_failure_or_unapproved_text_uses_fixed_guidance(self):
        status = "reauth_required"
        fixed = keepalive.alert_message(status)
        for phrase in [Mock(return_value="https://example.invalid/unsafe"), Mock(side_effect=OSError)]:
            self.assertEqual(keepalive.alert_message(status, phrase), fixed)


if __name__ == "__main__":
    unittest.main()
