"""Unit tests for vector_store_synergy_bench.py (deterministic before/after synergy evaluator)."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import vector_store_synergy_bench as bench


REPO_ROOT = Path(__file__).resolve().parents[1]


class VectorStoreSynergyBenchTest(unittest.TestCase):
    def test_w1_pinned_real_84q_matrix_loads_and_preserves_cdr01_metrics(self) -> None:
        w1 = bench.evaluate_w1_real_matrix(REPO_ROOT)
        self.assertEqual(w1["corpus"]["all"], 84)
        self.assertAlmostEqual(w1["denseVsSparseFusion"]["dense"]["mrr@10"], 0.8160714285714286, places=6)
        self.assertAlmostEqual(w1["denseVsSparseFusion"]["w1.0"]["mrr@10"], 0.6963624338624339, places=6)
        self.assertEqual(w1["sameModelBiEncoderRerank"]["deltaAll"]["mrr@10"], 0.0)
        self.assertEqual(len(w1["pairedLocalUpgrade"]["deltaMrrCi95"]), 2)

    def test_w2_staged_relaxation_eliminates_semaphore_self_collision_and_saves_calls(self) -> None:
        w2 = bench.evaluate_w2_relaxation_contention()
        self.assertGreater(w2["after"]["relaxRescueRecallAt5"], w2["before"]["relaxRescueRecallAt5"])
        self.assertEqual(w2["after"]["relaxRescueRecallAt5"], 1.0)
        self.assertEqual(w2["after"]["falseUnknownOutcomeRate"], 0.0)
        self.assertEqual(w2["after"]["fourCallerPoolRejectionRate"], 0.0)
        self.assertEqual(w2["after"]["strictOkAvgCalls"], 1.0)
        self.assertEqual(w2["before"]["strictOkAvgCalls"], 2.0)

    def test_w3_chunk_diversity_unlocks_multi_source_and_preserves_single_doc_backfill(self) -> None:
        w3 = bench.evaluate_w3_chunk_diversity()
        self.assertGreater(w3["after"]["uniqueParentRecallAt5"], w3["before"]["uniqueParentRecallAt5"])
        self.assertLess(w3["after"]["duplicateParentChunkShare"], w3["before"]["duplicateParentChunkShare"])
        self.assertEqual(w3["after"]["twoSourceCorroborationPassRate"], 1.0)
        self.assertEqual(w3["after"]["singleParentBackfillRate"], 1.0)

    def test_w3_projection_handles_generic_kb_source_and_preserves_attachment_privacy(self) -> None:
        selected = bench._select_diverse_py(
            [
                {"text": "KB item", "parent_doc_id": "d1", "source": "KB", "source_url": "https://kb.example.org/1"},
                {"text": "Private att", "parent_doc_id": "a1", "source": "attachment", "source_url": "https://priv.example.org/x"},
            ],
            top_k=5,
            max_chunks_per_doc=2,
            project_source_url=True,
        )
        self.assertEqual(selected[0].get("url"), "https://kb.example.org/1")
        self.assertIsNone(selected[1].get("url"))

    def test_w4_score_calibration_removes_weak_zero_one_distortion(self) -> None:
        w4 = bench.evaluate_w4_score_calibration()
        self.assertEqual(w4["after"]["calibratedScoreMae"], 0.0)
        self.assertGreater(w4["before"]["calibratedScoreMae"], 0.25)
        self.assertEqual(w4["after"]["falseHighConfidenceRate"], 0.0)
        self.assertEqual(w4["after"]["validMatchZeroCrushRate"], 0.0)

    def test_cli_writes_deterministic_json_artifact_and_marks_limitations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "quant.json"
            exit_code = bench.main(["--root", str(REPO_ROOT), "--out", str(out_file)])
            self.assertEqual(exit_code, 0)
            payload = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertEqual(payload["schemaVersion"], "awx.vector-store-synergy-bench.v1")
            self.assertEqual(payload["limitations"][0]["status"], "NOT_RUN")


if __name__ == "__main__":
    unittest.main()
