import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from scripts.codex_token_diet import AUDIT_SCHEMA, advise


class CodexTokenDietTests(unittest.TestCase):
    def test_reuse_same_audit_keeps_receipt_stable_and_omits_payload(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "audit.json"
            now = datetime(2026, 11, 27, 10, tzinfo=timezone.utc)
            self.assertEqual(advise(path, 24, now)["status"], "audit_unavailable")
            path.write_text(json.dumps({
                "schemaVersion": AUDIT_SCHEMA, "generatedAtUtc": "2026-11-27T09:00:00+00:00",
                "tokenWaste": {"docRereadBytes": 200, "truncatedOutputEvents": 0,
                               "estWastedTokens": 50, "unrelated": "private fixture input"},
            }), encoding="utf-8")
            one = advise(path, 24, now)
            self.assertEqual(one, advise(path, 24, now))
            self.assertEqual(one["status"], "ready")
            self.assertEqual(one["sessionsScanned"], 0)
            self.assertEqual(one["metrics"]["truncatedOutputEvents"], 0)
            self.assertNotIn("private fixture input", json.dumps(one))
            self.assertEqual(advise(path, 1, now.replace(hour=11))["status"], "stale_audit")

    def test_missing_and_invalid_metrics_remain_unknown(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "audit.json"
            now = datetime(2026, 11, 27, 10, tzinfo=timezone.utc)
            path.write_text(json.dumps({
                "schemaVersion": AUDIT_SCHEMA, "generatedAtUtc": now.isoformat(),
                "tokenWaste": {"docRereadBytes": -1, "truncatedOutputEvents": True},
            }), encoding="utf-8")
            result = advise(path, 24, now)
            self.assertEqual(result["status"], "partial_audit")
            self.assertEqual(set(result["metrics"].values()), {None})
