#!/usr/bin/env python3
"""Tests for 3-stage conditional_memory_router.py."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import conditional_memory_router as cmr  # noqa: E402


class ConditionalMemoryRouterTests(unittest.TestCase):
    def test_stage2_reuses_catalog_result_at_git_boundary(self):
        cat = {"status": "ok", "entries": [{
            "id": "HK-CASE", "sourceFreshness": "current", "score": 99,
            "identifierMatch": "exact", "validityClass": "IMMEDIATE_REUSE",
            "commits": ["a" * 40], "summary": "Synthetic fixture",
        }]}
        with tempfile.TemporaryDirectory() as directory, \
                patch("dev_knowledge_catalog.query_catalog", return_value=cat) as lookup, \
                patch("git_experience_recall.recall", return_value={"entries": []}) as git:
            root = Path(directory)
            s1 = {"triggers": []}
            current = cmr.retrieve_stage2_scoped(root, s1, ask="HK-CASE")
            self.assertFalse(current["usedGitFallback"])
            git.assert_not_called()
            past = cmr.retrieve_stage2_scoped(root, s1, ask="커밋 이력")
            self.assertTrue(past["usedGitFallback"])
            self.assertIs(git.call_args.kwargs["catalog_result"], cat)
            self.assertTrue(git.call_args.kwargs["force_git"])
            self.assertEqual(lookup.call_count, 2)
            self.assertEqual(git.call_count, 1)

    def test_01_stage1_clean_short_circuits_with_zero_history_scans(self):
        res = cmr.conditional_recall(ROOT, ask="README.md typo cleanup", targets=["README.md"])
        self.assertEqual(res["stageReached"], 1)
        self.assertTrue(res["sufficient"])
        self.assertEqual(res["historicalScans"], 0)
        self.assertIsNone(res["stage2"])
        self.assertIsNone(res["stage3"])
        self.assertTrue(res["stage1"]["gitState"]["available"])

    def test_02_seven_stage2_triggers_detected_and_scoped(self):
        cases = [
            ("C1_DIRECTIVE_DESIGN_CONFLICT", "Enable Groq API fallback", [], ""),
            ("C2_SIMILAR_PAST_ERROR", "Investigate crash", [], "KeyError: allTerminal"),
            ("C3_REPEATED_PATCH_REVERT", "Revert retrieval back to baseline", [], ""),
            ("C4_RECURRING_TOOL_OR_TEST_FAILURE", "Fix recurring agy_fleet_pulse MCP failure", [], ""),
            ("C5_OPAQUE_DESIGN_RATIONALE", "Why was CDR-01 kept?", [], ""),
            ("C6_METRIC_REGRESSION_OR_CONFLICT", "Check MRR and makespan conflict", [], ""),
            ("C7_MULTI_AGENT_CONFLICT_RISK", "Check foreign lease handoff", [], ""),
        ]
        for expected, ask, targets, err in cases:
            with self.subTest(trigger=expected):
                s1 = cmr.evaluate_stage1_scope(ROOT, ask=ask, targets=targets, error_hint=err)
                self.assertFalse(s1["sufficient"])
                self.assertIn(expected, s1["triggers"])

    def test_03_cdr_drift_recovered_instead_of_silently_dropped(self):
        rows = cmr.read_cdr_with_drift(ROOT, ask="claim-grounding fair-share", targets=["scripts/devin_fleet_progress.py"])
        by_id = {r["id"]: r for r in rows}
        self.assertIn("CDR-08", by_id)
        self.assertEqual(by_id["CDR-08"]["freshness"], "DRIFT")
        self.assertIn("scripts/devin_fleet_progress.py", by_id["CDR-08"]["driftedSources"])
        self.assertTrue(by_id["CDR-08"]["revalidateWhen"])

    def test_04_stage3_cross_source_activates_on_drift_with_active_source_primacy(self):
        res = cmr.conditional_recall(
            ROOT,
            ask="Check CDR-08 fair-share drift",
            targets=["scripts/devin_fleet_progress.py"],
            error_hint="DRIFT detected",
            allow_git_fallback=False,
        )
        self.assertEqual(res["stageReached"], 3)
        self.assertIsNotNone(res["stage3"])
        self.assertTrue(res["stage3"]["activeSourcePrimacy"])
        self.assertEqual(res["stage3"]["authorityOrder"][0], "live_active_source")
        self.assertIn("CDR-08", res["stage2"]["driftedCdrIds"])

    def test_05_pure_python_git_origin_state_detects_unpushed_head(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            git_dir = repo / ".git"
            (git_dir / "refs" / "heads").mkdir(parents=True)
            (git_dir / "refs" / "remotes" / "origin").mkdir(parents=True)
            (git_dir / "HEAD").write_text("ref: refs/heads/feat\n", encoding="utf-8")
            (git_dir / "refs" / "heads" / "feat").write_text("a" * 40 + "\n", encoding="utf-8")
            (git_dir / "refs" / "remotes" / "origin" / "main").write_text("b" * 40 + "\n", encoding="utf-8")
            st = cmr.inspect_git_origin_state(repo)
            self.assertTrue(st["available"])
            self.assertEqual(st["branch"], "feat")
            self.assertTrue(st["unpushedLocalHead"])
            self.assertFalse(st["headMatchesOriginRef"])

    def test_06_seven_factor_scoring_and_single_failure_cap(self):
        single_unverified = {
            "id": "TMP-SINGLE",
            "occurrenceCount": 1,
            "verified": False,
            "priorityFactors": {
                "usageFrequency": 1.0,
                "failureRecurrence": 0.9,
                "blastRadius": 0.9,
                "contradictionSeverity": 0.9,
                "reworkCost": 0.9,
                "crossFeatureRipple": 0.9,
                "evidenceReliabilityFreshness": 0.9,
            },
        }
        s_single = cmr.score_pattern_priority(single_unverified)
        self.assertLessEqual(s_single["score"], 45.0)
        self.assertTrue(s_single["singleFailureCapped"])
        self.assertEqual(s_single["lifecycleState"], "provisional")
        self.assertFalse(s_single["autoBlockEligible"])

        verified_recurring = dict(single_unverified, id="VERIFIED-REC", occurrenceCount=4, verified=True)
        s_ver = cmr.score_pattern_priority(verified_recurring)
        self.assertGreater(s_ver["score"], 85.0)
        self.assertEqual(s_ver["lifecycleState"], "active_verified")
        self.assertTrue(s_ver["autoBlockEligible"])

        unverified_multi = dict(single_unverified, id="UNVER-MULTI", occurrenceCount=3, verified=False)
        s_um = cmr.score_pattern_priority(unverified_multi)
        self.assertFalse(s_um["autoBlockEligible"])
        self.assertEqual(s_um["lifecycleState"], "active_candidate")

        str_false = dict(single_unverified, id="STR-FALSE", occurrenceCount=1, verified="false")
        self.assertFalse(cmr.score_pattern_priority(str_false)["autoBlockEligible"])
        self.assertEqual(cmr.route_storage_destination(str_false)["destination"], "session_log")

    def test_07_five_store_routing_and_redaction(self):
        self.assertEqual(cmr.route_storage_destination({"verified": False, "occurrenceCount": 1})["destination"], "session_log")
        self.assertEqual(cmr.route_storage_destination({"verified": True, "projectWideConstraint": True})["destination"], "project_rule")
        self.assertEqual(cmr.route_storage_destination({"verified": True, "reusableProcedure": True})["destination"], "skill")
        self.assertEqual(cmr.route_storage_destination({"verified": True, "commitSha": "7491f893"})["destination"], "github_record")
        self.assertEqual(cmr.route_storage_destination({"verified": True})["destination"], "memory")

        red = cmr.redact_text(r"C:\Users\alice\secret.txt api_key=sk-1234567890abcdef")
        self.assertNotIn("alice", red)
        self.assertNotIn("sk-1234567890abcdef", red)

    def test_08_benchmark_runs_cleanly(self):
        bm = cmr.run_benchmark(ROOT)
        self.assertEqual(bm["stage1CleanSkip"]["stageReached"], 1)
        self.assertEqual(bm["stage1CleanSkip"]["historicalScans"], 0)
        self.assertGreaterEqual(bm["stage2ScopedRecall"]["itemCount"], 1)
        self.assertEqual(bm["stage3CrossSource"]["stageReached"], 3)


if __name__ == "__main__":
    unittest.main()
