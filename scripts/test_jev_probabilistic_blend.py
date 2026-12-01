#!/usr/bin/env python3
"""scripts/jev_probabilistic_blend.py 계약 테스트 (오프라인, 외부 호출 0).

케이스: 결정적 선택(blend-ratio 0), 온도 스케일링, 블렌드 비율 혼합,
임계값 게이트(미달 시 안전 폴백), FAIL_SOFT(입력 결함 시 결정적 기본 옵션).
실행: python -B scripts/test_jev_probabilistic_blend.py
"""
import importlib.util
import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL_PATH = os.path.join(ROOT, "scripts", "jev_probabilistic_blend.py")


def load_tool():
    spec = importlib.util.spec_from_file_location("jev_probabilistic_blend", TOOL_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_cli(*cli_args):
    return subprocess.run(
        [sys.executable, "-B", TOOL_PATH, "--mock"] + list(cli_args),
        capture_output=True, text=True, timeout=60)


class JevBlendDeterministicTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = load_tool()

    def test_blend_zero_is_deterministic_argmax(self):
        # blend-ratio 0.0 = 결정적: 항상 최고 점수 후보(argmax)를 고른다.
        result = self.tool.evaluate(
            "fix this error now", candidates=["FOCUS", "EXPAND"], blend_ratio=0.0)
        self.assertEqual("FOCUS", result["selected"])
        self.assertEqual("deterministic", result["mode"])
        self.assertTrue(result["accepted"])

    def test_deterministic_pick_expand_on_expand_query(self):
        # 확장 큐어가 강한 쿼리는 EXPAND 후보가 argmax가 된다.
        result = self.tool.evaluate(
            "explore compare alternatives graph multi-hop",
            candidates=["FOCUS", "EXPAND"], blend_ratio=0.0)
        self.assertEqual("EXPAND", result["selected"])
        self.assertTrue(result["accepted"])

    def test_deterministic_repeated_same_result(self):
        # 같은 입력은 항상 같은 선택을 돌려준다(결정성).
        for _ in range(3):
            result = self.tool.evaluate(
                "alpha beta beta", candidates=["alpha", "beta"], blend_ratio=0.0)
            self.assertEqual("beta", result["selected"])

    def test_deterministic_effective_probability_one(self):
        # 결정적 모드에서 선택 후보의 유효 확률은 1.0이다.
        result = self.tool.evaluate(
            "fix bug", candidates=["FOCUS", "EXPAND"], blend_ratio=0.0)
        self.assertAlmostEqual(1.0, result["selectedProbability"])


class JevBlendSoftmaxTemperatureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = load_tool()

    def test_softmax_sums_to_one(self):
        probs = self.tool.softmax([0.5, 0.8, 0.2], 1.0)
        self.assertAlmostEqual(1.0, sum(probs))
        self.assertEqual(3, len(probs))

    def test_low_temperature_sharpens_argmax(self):
        # 낮은 온도는 argmax 확률을 1.0에 가깝게 뾰족하게 만든다.
        probs = self.tool.softmax([0.5, 0.9, 0.1], 0.01)
        self.assertGreater(probs[1], 0.9999)

    def test_high_temperature_flattens(self):
        # 높은 온도는 분포를 균등에 가깝게 평탄화한다.
        probs = self.tool.softmax([0.5, 0.9, 0.1], 100.0)
        self.assertLess(abs(probs[0] - probs[2]), 0.01)
        self.assertAlmostEqual(1.0, sum(probs))

    def test_softmax_order_preserved(self):
        probs = self.tool.softmax([0.3, 0.9, 0.6], 1.0)
        self.assertGreater(probs[1], probs[2])
        self.assertGreater(probs[2], probs[0])

    def test_invalid_temperature_falls_back_deterministic(self):
        # NaN/비정상 온도는 결정적 안전 폴백이다.
        for bad in (float("nan"), float("inf"), -1.0, 0.0):
            result = self.tool.evaluate(
                "fix bug", candidates=["FOCUS", "EXPAND"],
                temperature=bad, blend_ratio=1.0)
            self.assertEqual("FOCUS", result["selected"], repr(bad))
            self.assertIn("fail_soft", result["mode"], repr(bad))


class JevBlendRatioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = load_tool()

    def test_blend_half_raises_argmax_above_softmax(self):
        # eff = (1-lambda)*onehot(argmax) + lambda*softmax: lambda=0.5는
        # 순수 softmax보다 argmax 유효 확률을 끌어올린다.
        scores = [0.8, 0.5]
        probs = self.tool.softmax(scores, 1.0)
        eff = self.tool.blend_distribution(probs, 0, 0.5)
        self.assertGreater(eff[0], probs[0])
        self.assertAlmostEqual(1.0, sum(eff))
        self.assertAlmostEqual(0.5 + 0.5 * probs[0], eff[0])

    def test_blend_one_is_pure_softmax(self):
        scores = [0.8, 0.5]
        probs = self.tool.softmax(scores, 1.0)
        eff = self.tool.blend_distribution(probs, 0, 1.0)
        self.assertAlmostEqual(probs[0], eff[0])
        self.assertAlmostEqual(probs[1], eff[1])

    def test_blend_ratio_clamped(self):
        # 범위 밖 blend-ratio는 [0,1]로 클램프된다.
        eff = self.tool.blend_distribution([0.7, 0.3], 0, 5.0)
        self.assertAlmostEqual(0.7, eff[0])
        eff = self.tool.blend_distribution([0.7, 0.3], 0, -2.0)
        self.assertAlmostEqual(1.0, eff[0])

    def test_seeded_probabilistic_run_reproducible(self):
        # 같은 시드의 확률적 실행은 같은 선택을 재현한다.
        args = ("alpha beta", ["alpha", "beta"])
        first = self.tool.evaluate(args[0], candidates=args[1],
                                   blend_ratio=1.0, seed=42)
        second = self.tool.evaluate(args[0], candidates=args[1],
                                    blend_ratio=1.0, seed=42)
        self.assertEqual(first["selected"], second["selected"])

    def test_probabilistic_selection_varies_across_seeds(self):
        # blend-ratio 1에서 시드를 바꾸면 선택이 달라질 수 있다(비결정 확인).
        picked = set()
        for seed in range(20):
            result = self.tool.evaluate(
                "neutral", candidates=["a", "b", "c", "d"],
                threshold=0.0, blend_ratio=1.0, seed=seed)
            picked.add(result["selected"])
        self.assertGreater(len(picked), 1)


class JevBlendThresholdTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = load_tool()

    def test_below_threshold_falls_back_to_default(self):
        # 선택 후보 유효 확률이 임계값 미달이면 안전 기본 옵션(candidates[0])으로 폴백.
        result = self.tool.evaluate(
            "neutral", candidates=["SAFE", "x", "y", "z", "w", "v"],
            threshold=0.9, blend_ratio=1.0, seed=7)
        self.assertEqual("SAFE", result["selected"])
        self.assertIn("fallback", result["mode"])
        self.assertFalse(result["accepted"])

    def test_threshold_boundary_accepts(self):
        result = self.tool.evaluate(
            "q", candidates=["a", "b"], threshold=0.0, blend_ratio=0.0)
        self.assertTrue(result["accepted"])


class JevBlendFailSoftTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = load_tool()

    def test_garbage_query_fails_soft(self):
        for bad in (None, 0, [], "\x00\x01"):
            result = self.tool.evaluate(
                bad, candidates=["FOCUS", "EXPAND"], blend_ratio=0.5, seed=1)
            self.assertEqual("FOCUS", result["selected"], repr(bad))
            self.assertIn("fail_soft", result["mode"], repr(bad))
            self.assertFalse(result["accepted"], repr(bad))

    def test_empty_candidates_uses_default_pair(self):
        result = self.tool.evaluate("fix bug", candidates=[], blend_ratio=0.0)
        self.assertIn(result["selected"], ("FOCUS", "EXPAND"))

    def test_nan_blend_ratio_fails_soft_deterministic(self):
        result = self.tool.evaluate(
            "fix bug", candidates=["FOCUS", "EXPAND"],
            blend_ratio=float("nan"), seed=1)
        self.assertEqual("FOCUS", result["selected"])
        self.assertIn("fail_soft", result["mode"])


class JevBlendCliTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = load_tool()

    def test_cli_json_deterministic_exit_zero(self):
        proc = run_cli("--query", "fix this error now",
                       "--candidates", "FOCUS,EXPAND",
                       "--blend-ratio", "0.0", "--json")
        self.assertEqual(0, proc.returncode, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual("FOCUS", payload["selected"])
        self.assertEqual("deterministic", payload["mode"])
        self.assertTrue(payload["accepted"])

    def test_cli_threshold_fallback_exit_three(self):
        proc = run_cli("--query", "neutral",
                       "--candidates", "SAFE,x,y,z,w,v",
                       "--threshold", "0.9",
                       "--blend-ratio", "1.0", "--seed", "7", "--json")
        self.assertEqual(3, proc.returncode, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual("SAFE", payload["selected"])
        self.assertFalse(payload["accepted"])

    def test_cli_fail_soft_exit_three(self):
        proc = run_cli("--query", "fix bug",
                       "--candidates", "FOCUS,EXPAND",
                       "--blend-ratio", "nan", "--json")
        self.assertEqual(3, proc.returncode, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual("FOCUS", payload["selected"])

    def test_cli_text_output_has_selected(self):
        proc = run_cli("--query", "fix bug",
                       "--candidates", "FOCUS,EXPAND",
                       "--blend-ratio", "0.0")
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertIn("FOCUS", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
