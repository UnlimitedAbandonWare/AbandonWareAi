#!/usr/bin/env python3
"""Unit tests for w2-10 bounded signal candidate compilation."""
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from selfimprove.prescribe import compile_signal_candidates  # noqa: E402


def _prop(target_id, *, kind="fluid_parameter", proposal=None, ev=None, sess=None, explicit=False, score=1.0):
    return {
        "targetId": target_id,
        "kind": kind,
        "beforeRevision": 1,
        "proposal": proposal if proposal is not None else {"briefProfile": "compact", "readyBatchLimit": 8, "contextWeights": {"fixed": 50, "fluid": 30, "exp": 20}},
        "evidenceIds": ev if ev is not None else ["e1", "e2", "e3"],
        "sessionIds": sess if sess is not None else ["s1", "s2"],
        "controlHash": "ctrl-" + target_id,
        "canaryHash": "can-" + target_id,
        "explicitCorrection": explicit,
        "score": score,
    }


class CompileSignalCandidatesTests(unittest.TestCase):
    def test_deterministic_ids_max_five_and_one_target_exclusivity(self):
        props = [_prop(f"target.{i}", proposal={"note": f"n{i}"}, kind="shared_memory_note", score=float(10 - i)) for i in range(7)]
        props.append(_prop("target.active", proposal={"note": "blocked"}, kind="shared_memory_note", score=99.0))
        with tempfile.TemporaryDirectory() as d:
            r1 = compile_signal_candidates(props, measurement={"verdict": "IMPROVED", "guardBreaches": []}, output=Path(d), existing_trials={"target.active"})
            r2 = compile_signal_candidates(props, measurement={"verdict": "IMPROVED", "guardBreaches": []}, existing_trials={"target.active"})
            self.assertEqual(r1["compiledCount"], 5)
            self.assertEqual([c["candidateId"] for c in r1["candidates"]], [c["candidateId"] for c in r2["candidates"]])
            self.assertNotIn("target.active", [c["targetId"] for c in r1["candidates"]])
            self.assertTrue((Path(d) / "candidates.json").is_file())
            self.assertLess((Path(d) / "candidates.json").stat().st_size, 65536)

    def test_forbidden_targets_invalid_fluid_bounds_and_contradictory_duplicates(self):
        props = [
            _prop("source_edit:foo.py", kind="shared_memory_note"),
            _prop("provider_model:swe", kind="fluid_parameter"),
            _prop("fixed_core:hooks", kind="fluid_parameter"),
            _prop("fluid.bad_batch", kind="fluid_parameter", proposal={"readyBatchLimit": 99}),
            _prop("fluid.bad_weights", kind="fluid_parameter", proposal={"contextWeights": {"a": 60, "b": 60}}),
            _prop("note.dup", kind="shared_memory_note", proposal={"note": "A"}),
            _prop("note.dup", kind="shared_memory_note", proposal={"note": "B"}),
            _prop("note.insufficient", kind="shared_memory_note", proposal={"note": "C"}, ev=["only1"], sess=["s1"]),
        ]
        res = compile_signal_candidates(props)
        self.assertEqual(res["compiledCount"], 0)
        reasons = {r["reason"] for r in res["rejected"]}
        self.assertIn("forbidden_target_or_kind", reasons)
        self.assertIn("readyBatchLimit_out_of_bounds", reasons)
        self.assertIn("contextWeights_sum_must_equal_100", reasons)
        self.assertIn("contradictory_duplicate_target", reasons)
        self.assertIn("insufficient_evidence", reasons)

    def test_explicit_correction_opens_review_only_never_activation_ready(self):
        props = [_prop("note.corr", kind="shared_memory_note", proposal={"note": "user fix"}, ev=["e1"], sess=["s1"], explicit=True)]
        res = compile_signal_candidates(props, measurement={"verdict": "IMPROVED", "guardBreaches": []})
        self.assertEqual(res["compiledCount"], 1)
        c = res["candidates"][0]
        self.assertTrue(c["reviewOnly"])
        self.assertFalse(c["activationReady"])


if __name__ == "__main__":
    unittest.main()
