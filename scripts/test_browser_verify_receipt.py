#!/usr/bin/env python3
"""Unit tests for scripts/browser_verify_receipt.py."""
from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from scripts import browser_verify_receipt as bvr


class BrowserVerifyReceiptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def run_cli(self, *args: str) -> tuple[int, dict, str]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = bvr.main(list(args), root=self.root)
        raw = buf.getvalue()
        return code, json.loads(raw), raw

    def test_record_and_validate_pass_with_screenshot(self):
        shot = self.root / "var" / "shots" / "chat.png"
        shot.parent.mkdir(parents=True)
        shot.write_bytes(b"\x89PNG\r\n\x1a\nfake-png-bytes")
        artifact = self.root / "var" / "artifacts" / "chat-report.json"
        artifact.parent.mkdir(parents=True)
        artifact.write_text('{"verdict":"PASS"}\n', encoding="utf-8")
        code, rec, _ = self.run_cli(
            "record",
            "--run-id", "run-chat-01",
            "--url", "http://127.0.0.1:18180/chat?token=secret-token-value",
            "--client", "vibe-browser-session",
            "--auth-mode", "ANONYMOUS_LOOPBACK",
            "--check", "chat-basic-rendered",
            "--http-status", "200",
            "--console-errors", "0",
            "--page-errors", "0",
            "--screenshot", "var/shots/chat.png",
            "--artifact", "var/artifacts/chat-report.json",
            "--surface", "chat-basic",
            "--contract-version", "1",
            "--session-mode", "anonymous",
            "--channel", "chrome",
            "--final-path", "/chat",
            "--origin-matched",
            "--restart-persistence-verified",
        )
        self.assertEqual(code, 0)
        self.assertEqual(rec["verdict"], "RECORDED")
        saved = (self.root / rec["receipt"]).read_text(encoding="utf-8")
        self.assertNotIn("secret-token-value", saved)
        data = json.loads(saved)
        self.assertEqual(data["url"], "http://127.0.0.1:18180/chat")
        self.assertFalse(data["elevated"])
        self.assertTrue(data["restartPersistenceVerified"])
        self.assertIn("sha256", data["screenshot"])

        vcode, val, _ = self.run_cli(
            "validate", "--run-id", "run-chat-01", "--url", "http://127.0.0.1:18180/chat",
            "--surface", "chat-basic", "--max-age-sec", "60", "--require-restart-persistence"
        )
        self.assertEqual(vcode, 0)
        self.assertEqual(val["verdict"], "PASS")

    def test_validate_detects_missing_reauth_and_errors(self):
        vcode, val, _ = self.run_cli("validate", "--run-id", "nonexistent-run")
        self.assertEqual(vcode, 1)
        self.assertEqual(val["verdict"], "BROWSER_VERIFY_MISSING")

        self.run_cli(
            "record",
            "--run-id", "run-reauth",
            "--url", "http://127.0.0.1:3000/dashboard",
            "--client", "codex-chrome",
            "--auth-mode", "REAUTH_REQUIRED",
            "--check", "login-redirect-observed",
            "--http-status", "200",
            "--console-errors", "0",
            "--page-errors", "0",
        )
        vcode2, val2, _ = self.run_cli("validate", "--run-id", "run-reauth")
        self.assertEqual(vcode2, 1)
        self.assertEqual(val2["verdict"], "REAUTH_REQUIRED")

        self.run_cli(
            "record",
            "--run-id", "run-broken",
            "--url", "http://127.0.0.1:3000/dashboard",
            "--client", "playwright-persistent",
            "--auth-mode", "REUSE_VALID",
            "--http-status", "200",
            "--console-errors", "2",
            "--page-errors", "0",
        )
        vcode3, val3, _ = self.run_cli("validate", "--run-id", "run-broken")
        self.assertEqual(vcode3, 2)
        self.assertEqual(val3["verdict"], "FAIL")
        self.assertIn("browser-errors-or-counts-missing", val3["reasons"])
        self.assertIn("functional-check-missing", val3["reasons"])

    def test_redacts_credential_check_labels_and_rejects_external_origins(self):
        code, rec, _ = self.run_cli(
            "record",
            "--run-id", "run-redact",
            "--url", "http://localhost:5173/app",
            "--client", "codex-desktop",
            "--auth-mode", "ANONYMOUS_LOOPBACK",
            "--check", "Bearer super-secret-jwt-value-1234567890",
            "--http-status", "200",
            "--console-errors", "0",
            "--page-errors", "0",
        )
        self.assertEqual(code, 0)
        saved = (self.root / rec["receipt"]).read_text(encoding="utf-8")
        self.assertNotIn("super-secret-jwt-value", saved)
        self.assertIn("[redacted]", saved)

        ecode, err, _ = self.run_cli(
            "record",
            "--run-id", "run-ext",
            "--url", "https://unapproved.example.com/admin",
            "--client", "codex-desktop",
            "--auth-mode", "REUSE_VALID",
            "--check", "loaded",
            "--http-status", "200",
            "--console-errors", "0",
            "--page-errors", "0",
        )
        self.assertEqual(ecode, 2)
        self.assertEqual(err["verdict"], "FAIL")

    def test_bidirectional_handoff_plan_honors_account_protection(self):
        c1, p1, _ = self.run_cli(
            "handoff-plan",
            "--from-client", "codex-desktop",
            "--reason", "extension_unavailable",
            "--url", "http://127.0.0.1:3000/dashboard",
            "--task-id", "vibe-dash-1",
            "--profile", "dash-dev",
        )
        self.assertEqual(c1, 0)
        self.assertEqual(p1["verdict"], "PLANNED")
        self.assertEqual(p1["toClient"], "antigravity-desktop")
        self.assertFalse(p1["requiresAdmin"])
        self.assertTrue(p1["continuation"]["manualOpen"])
        self.assertIn("scripts/vibe_browser_session.py", p1["fallback"]["command"])
        self.assertIn("--to", p1["continuation"]["signalCommand"])
        self.assertIn("agy", p1["continuation"]["signalCommand"])

        c2, p2, _ = self.run_cli(
            "handoff-plan",
            "--from-client", "antigravity-desktop",
            "--reason", "origin_not_in_allowlist",
            "--url", "https://abandonwareai.kro.kr/chat",
            "--task-id", "vibe-chat-2",
            "--profile", "public-chat",
        )
        self.assertEqual(c2, 0)
        self.assertEqual(p2["toClient"], "codex-desktop")
        self.assertTrue(p2["continuation"]["manualOpen"])
        self.assertIn("codex", p2["continuation"]["signalCommand"])


if __name__ == "__main__":
    unittest.main()
