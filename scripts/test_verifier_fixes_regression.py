#!/usr/bin/env python3
"""Regression suite proving every Sol-verifier finding across w03, w08, and w10 stays fixed."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ROOT / "tools" / "skill_absorb" / "hooks"))

import devin_atif_telemetry as atif  # noqa: E402
import devin_context_reset_plan as reset_plan  # noqa: E402
import devin_fleet_rebalancer as rebalancer  # noqa: E402
import tool_capability_registry as cap_reg  # noqa: E402
import skill_read_guard  # noqa: E402


class TestVerifierFixesRegression(unittest.TestCase):
    def test_w08_exact_file_scope_not_flagged_as_drift_and_distinct_paths_no_repeat(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="atif_reg_"))
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        exp = tmp / "conversation.export"
        exp.write_text(
            json.dumps({
                "schema_version": "ATIF-v1.7",
                "session_id": "s1",
                "allowed_paths": ["scripts/example.py"],
                "steps": [
                    {"source": "agent", "step_id": 1, "tool_calls": [{"function_name": "write", "arguments": {"file_path": "scripts/example.py"}}]},
                    {"source": "agent", "step_id": 2, "tool_calls": [{"function_name": "read", "arguments": {"file_path": "a/item.py"}}]},
                    {"source": "agent", "step_id": 3, "tool_calls": [{"function_name": "read", "arguments": {"file_path": "b/item.py"}}]},
                    {"source": "agent", "step_id": 4, "tool_calls": [{"function_name": "read", "arguments": {"file_path": "c/item.py"}}]},
                    {"source": "agent", "step_id": 5, "tool_calls": [{"function_name": "read", "arguments": {"file_path": "d/item.py"}}]},
                ],
            }),
            encoding="utf-8",
        )
        parsed = atif.parse_atif_file(exp)
        self.assertEqual(parsed["scope_drift_count"], 0)
        self.assertEqual(parsed["tool_repeat_streak"], 1)
        self.assertFalse(parsed["hot_loop_detected"])

    def test_w08_error_fingerprint_is_redacted_digest(self) -> None:
        fp = atif._error_fingerprint("failed calling with sk-secret1234567890abcd query=password123")
        self.assertIsNotNone(fp)
        self.assertNotIn("sk-secret", fp)
        self.assertNotIn("password", fp)

    def test_w08_reset_plan_preserves_hashes_and_rejects_unverified_artifacts(self) -> None:
        ctx = reset_plan.build_compressed_context({
            "previousRunId": "run-old",
            "goal": "Fix coordinator",
            "evidence": ["X" * 1190],
            "hashes": {"scripts/a.py": "a" * 64},
            "verifiedArtifacts": [
                {"path": "draft.txt", "verified": False, "hash": "unknown"},
                {"path": "scripts/real.py", "verified": True, "hash": "b" * 64},
            ],
            "failedHypotheses": ["retry 429 on same key"],
            "remainingAcceptance": ["run unit tests -> exit 0"],
        })
        self.assertLessEqual(len(ctx), 1200)
        self.assertIn("a" * 64, ctx)
        self.assertIn("retry 429 on same key", ctx)
        self.assertIn("run unit tests -> exit 0", ctx)
        self.assertNotIn("draft.txt", ctx)
        self.assertNotIn("unknown", ctx)

    def test_w10_skill_read_guard_blocks_read_text_step_islice_and_meta_bypass(self) -> None:
        self.assertIsNotNone(skill_read_guard.check('python -c "from pathlib import Path; print(Path(\'AGENTS.md\').read_text())"'))
        self.assertIsNotNone(skill_read_guard.check('python -c "from itertools import islice; print(*islice(open(\'AGENTS.md\'), 0, None, 2))"'))
        self.assertIsNotNone(skill_read_guard.check('python -c "print(len(open(\'AGENTS.md\').readlines()), open(\'AGENTS.md\').readlines()[:500])"'))
        self.assertIsNotNone(skill_read_guard.check('python -c "print(list(open(\'AGENTS.md\')))"'))
        self.assertIsNone(skill_read_guard.check('python -c "from itertools import islice; print(*islice(open(\'AGENTS.md\'), 0, 50))"'))
        self.assertIsNone(skill_read_guard.check('python -c "print(open(\'AGENTS.md\').read().splitlines()[:100])"'))

    def test_w03_bom_ipv6_loopback_and_tool_id_resolve(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="cap_reg_"))
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        allow = tmp / ".gemini" / "antigravity" / "browserAllowlist.txt"
        allow.parent.mkdir(parents=True)
        allow.write_bytes(b"\xef\xbb\xbflocalhost\n::1\n")
        cap_reg.clear_cache()
        rows = cap_reg.resolve(
            "antigravity_browser",
            live=True,
            deps={**cap_reg._default_deps(), "home": str(tmp)},
        )
        self.assertEqual(len(rows), 1)
        self.assertNotIn("public-domain", rows[0]["allowed_scope"])
        self.assertIn("localhost", rows[0]["allowed_scope"])

        local_rows = cap_reg.resolve("codex_safe_search", live=False)
        self.assertEqual(len(local_rows), 1)
        self.assertEqual(local_rows[0]["id"], "codex_safe_search")


if __name__ == "__main__":
    unittest.main()
