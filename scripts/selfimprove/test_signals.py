#!/usr/bin/env python3
"""Unit tests for w2-04 seven-signal normalization, redaction, paired emission, and loop wiring."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from selfimprove import signals as sig_mod  # noqa: E402
from selfimprove.measure import SIGNAL_SCHEMA, measure_signals  # noqa: E402
from selfimprove.signals import (  # noqa: E402
    SEVEN_SIGNALS,
    collect_seven_signals,
    emit_matched_pair,
    propose_candidates_from_signals,
    validate,
)


class SignalsTests(unittest.TestCase):
    def test_validate_sanitizes_secrets_and_rejects_invalid_shapes(self):
        ev = validate({
            "schemaVersion": SIGNAL_SCHEMA,
            "signalId": "tool_skill_roi",
            "arm": "treatment",
            "match": {"matchId": "m-1", "host": "codex"},
            "metrics": {
                "measuredTokens": 1200,
                "api_key": "sk-secret1234567890",
                "accessToken": "tok-secret-xyz",
                "raw_prompt": "private user text",
                "note": "Authorization: Bearer abcdef123456",
            },
        })
        self.assertEqual(ev["signalId"], "tool_skill_roi")
        self.assertEqual(ev["metrics"]["measuredTokens"], 1200)
        self.assertNotIn("api_key", ev["metrics"])
        self.assertNotIn("accessToken", ev["metrics"])
        self.assertNotIn("raw_prompt", ev["metrics"])
        self.assertIn("[REDACTED]", ev["metrics"]["note"])
        with self.assertRaises(ValueError):
            validate({"signalId": "unknown_sig", "match": {"matchId": "m-1"}})
        with self.assertRaises(ValueError):
            validate({"signalId": "task_outcome", "match": {}})

    def test_collect_seven_signals_emits_all_seven_and_pairs_with_measure_signals(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out = root / "var/selfimprove"
            out.mkdir(parents=True)
            (root / "data/agent-handoff").mkdir(parents=True)
            (root / "data/agent-handoff/LIVE_STATE.md").write_text("swe-2-1-max", encoding="utf-8")
            (out / "stop-receipts.jsonl").write_text(json.dumps({"corruptArtifacts": 0, "partial": False}) + "\n", encoding="utf-8")
            base_audit = {
                "totals": {"commands": 100, "repeatRuns": 10, "encodingErrors": 2, "sessionTokens": 50000},
                "tokenWaste": {"agentsMdReads": 8, "skillMdReads": 40, "docRereadBytes": 300000, "estWastedTokens": 90000},
                "waitBreakdown": {"serial": {"calls": 30, "repollCalls": 25}, "batch": {"calls": 2}},
                "offloadRoi": {"commandSuccessRate": 0.85, "delegationRatioObserved": 0.04},
            }
            cand_audit = {
                "totals": {"commands": 90, "repeatRuns": 2, "encodingErrors": 0, "sessionTokens": 30000},
                "tokenWaste": {"agentsMdReads": 2, "skillMdReads": 8, "docRereadBytes": 20000, "estWastedTokens": 10000},
                "waitBreakdown": {"serial": {"calls": 4, "repollCalls": 1}, "batch": {"calls": 10}},
                "offloadRoi": {"commandSuccessRate": 0.96, "delegationRatioObserved": 0.12},
            }
            all_rows = []
            with patch.object(sig_mod, "_pack_stale", return_value=False):
                for host in ("codex", "agy"):
                    for i in range(6):
                        all_rows.extend(emit_matched_pair(
                            root, out, baseline_audit=base_audit, candidate_audit=cand_audit,
                            match_id=f"{host}-{i}", host=host,
                        ))
            self.assertEqual({r["signalId"] for r in all_rows if r["arm"] == "treatment"}, set(SEVEN_SIGNALS))
            res = measure_signals(all_rows, output=out, min_pairs=12, min_pairs_per_stratum=3, bootstrap_resamples=200)
            self.assertEqual(res["matchedPairs"], 12)
            self.assertIn(res["verdict"], ("NO_IMPROVEMENT", "IMPROVED"))
            res_tok = measure_signals(all_rows, primary_metric="cost_tokens", min_pairs=12, min_pairs_per_stratum=3, bootstrap_resamples=200)
            self.assertEqual(res_tok["verdict"], "IMPROVED")
            proposals = propose_candidates_from_signals(collect_seven_signals(root, out, audit_report=base_audit))
            self.assertTrue(any(p["targetId"] == "fluid.batch_and_compact" for p in proposals))
            self.assertTrue(any(p["explicitCorrection"] for p in proposals if p["kind"] == "shared_memory_note"))
            import build_codex_context_pack as pack_mod
            with patch.object(pack_mod, "startup_digest", side_effect=lambda r, s, p, **kw: {"digest": {"check": "FRESH"}}):
                self.assertFalse(sig_mod._pack_stale(root))
            with patch.object(pack_mod, "startup_digest", side_effect=lambda r, s, p, **kw: {"digest": {"check": "STALE"}}):
                self.assertTrue(sig_mod._pack_stale(root))


if __name__ == "__main__":
    unittest.main()
