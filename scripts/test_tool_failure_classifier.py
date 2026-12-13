#!/usr/bin/env python3
"""Tests for tool_failure_classifier.py."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import tool_failure_classifier as tfc  # noqa: E402


class ToolFailureClassifierTests(unittest.TestCase):
    def test_01_eight_causes_plus_false_success_classified(self):
        cases = [
            ("AUTH", "HTTP 401 unauthorized missing_key", "", None, ""),
            ("PROVIDER_LIMIT", "HTTP 429 rate_limit cooldown active", "", None, ""),
            ("CONTRACT_MISMATCH", "error: unrecognized arguments: --no-trace", "", 2, ""),
            ("TIMEOUT", "registrationAttempt=invoke_timeout after 10s", "", None, ""),
            ("SESSION_EXIT", "sub_registration_owner_exited before registration", "", None, ""),
            ("STATE_DRIFT", "lease-conflict or preimage-changed detected", "", 7, ""),
            ("ENV_DIFF", "ParserError: The token '&&' is not a valid statement separator in PowerShell", "a && b", 1, ""),
            ("IMPL_DEFECT", "Traceback: KeyError: 'allTerminal'", "", 1, ""),
            ("FALSE_SUCCESS_UNFINISHED", "unconfirmed receipt", "", 0, "DONE"),
        ]
        for expected, err, cmd, rc, state in cases:
            with self.subTest(expected=expected):
                res = tfc.classify_failure(err, command=cmd, exit_code=rc, state=state)
                self.assertEqual(res["cause"], expected)

    def test_02_plugin_preservation_on_auth_and_rate_limit(self):
        for msg in ("429 rate_limit", "401 unauthorized"):
            res = tfc.classify_failure(msg, tool_name="exa-search")
            self.assertFalse(res["isStructuralDefect"])
            self.assertTrue(res["neverDisablePlugin"])
            self.assertFalse(res["autoRetryAllowed"])

    def test_03_compound_shell_rg_no_match_attribution(self):
        res = tfc.classify_failure(
            "",
            tool_name="shell",
            command="python -B scripts/agent_scope_lease.py who; rg -n foo scripts/",
            exit_code=1,
        )
        self.assertTrue(res["compoundRgNoMatchAttribution"])
        self.assertFalse(res["isStructuralDefect"])
        self.assertEqual(res["cause"], "CONTRACT_MISMATCH")

    def test_04_submitting_invoke_timeout_classifies_as_false_success_without_autoretry(self):
        res = tfc.classify_failure("registrationAttempt=invoke_timeout", state="SUBMITTING")
        self.assertEqual(res["cause"], "FALSE_SUCCESS_UNFINISHED")
        self.assertFalse(res["autoRetryAllowed"])

    def test_05_audit_workspace_returns_structured_summary(self):
        res = tfc.audit_workspace(ROOT)
        self.assertEqual(res["schema"], "awx.workspace-tool-audit.v1")
        self.assertIn("leaseTrace", res)
        self.assertIn("fleetProgressAudit", res)


if __name__ == "__main__":
    unittest.main()
