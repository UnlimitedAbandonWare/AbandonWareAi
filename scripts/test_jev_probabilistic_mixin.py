"""Exercise JEV probabilities, sampling, decorators, and malformed inputs.

Run: python -B scripts/test_jev_probabilistic_mixin.py
Uses unittest only; exit 0 means every test passed. RNG state is restored.
"""

import importlib
import math
import random
import unittest
from collections import Counter
from unittest.mock import patch


try:
    jev = importlib.import_module("scripts.jev_probabilistic_mixin")
except ModuleNotFoundError as exc:
    if exc.name not in ("scripts", "scripts.jev_probabilistic_mixin"):
        raise
    try:
        jev = importlib.import_module("jev_probabilistic_mixin")
    except ModuleNotFoundError as inner:
        if inner.name != "jev_probabilistic_mixin":
            raise
        jev = None


class BrokenIterable:
    """Model a caller-owned iterable that fails during consumption."""

    def __iter__(self):
        raise RuntimeError("unavailable iterable")


class BrokenNumber:
    """Model user conversion code raising an ordinary exception."""

    def __float__(self):
        raise RuntimeError("unavailable number")


class JevTestCase(unittest.TestCase):
    """Isolate randomness and report a missing library as an explicit failure."""

    def setUp(self):
        self.assertIsNotNone(jev, "JEV library has not been implemented")
        self.rng_state = random.getstate()
        self.addCleanup(random.setstate, self.rng_state)
        random.seed(271828)
        self.selector = jev.JevProbabilisticMixin()

    def assert_distribution(self, observed, expected, tolerance=1e-12):
        """Check normalization, finiteness, and independently supplied weights."""
        self.assertEqual(len(observed), len(expected))
        self.assertAlmostEqual(math.fsum(observed), 1.0, delta=1e-12)
        for actual, wanted in zip(observed, expected):
            self.assertTrue(math.isfinite(actual))
            self.assertGreaterEqual(actual, 0.0)
            self.assertAlmostEqual(actual, wanted, delta=tolerance)


class SoftmaxTests(JevTestCase):
    """Catch normalization, temperature, and floating-point overflow errors."""

    def test_large_logits_have_known_natural_probabilities(self):
        self.assert_distribution(
            jev.softmax([1000, 1001, 1002]),
            [0.09003057317038046, 0.24472847105479764, 0.6652409557748218],
        )

    def test_translation_does_not_change_distribution(self):
        self.assertEqual(jev.softmax([0, 1, 2]), jev.softmax([-1000, -999, -998]))

    def test_extreme_opposite_logits_keep_high_temperature_mass(self):
        self.assert_distribution(
            jev.softmax([-1e308, 1e308], temperature=1e308),
            [0.11920292202211755, 0.8807970779778823],
        )

    def test_nearby_large_logits_retain_their_representable_gap(self):
        high = 1e308
        gap = math.ulp(high)
        # A binary softmax has this independent logistic closed form.
        expected_low = 1.0 / (1.0 + math.exp(gap / 1e292))
        self.assert_distribution(
            jev.softmax([high - gap, high], temperature=1e292),
            [expected_low, 1.0 - expected_low],
        )

    def test_extreme_logits_at_normal_temperature_do_not_overflow(self):
        self.assertEqual(jev.softmax([-1e308, 1e308]), [0.0, 1.0])

    def test_temperature_below_cutoff_is_first_argmax_one_hot(self):
        for temperature in (0, -1, 1e-12, 0.000009999):
            with self.subTest(temperature=temperature):
                self.assertEqual(jev.softmax([2, 9, 9], temperature), [0.0, 1.0, 0.0])

    def test_cutoff_itself_still_uses_softmax(self):
        self.assert_distribution(jev.softmax([0, 0], 1e-5), [0.5, 0.5])

    def test_temperature_flattens_distribution(self):
        self.assert_distribution(jev.softmax([0, 2], 2), [0.2689414213699951, 0.7310585786300049])
        self.assert_distribution(jev.softmax([0, 2], 1e12), [0.5, 0.5], tolerance=1e-11)

    def test_singleton_and_equal_scores(self):
        self.assertEqual(jev.softmax([1000]), [1.0])
        self.assert_distribution(jev.softmax([7, 7, 7, 7]), [0.25] * 4)

    def test_invalid_scores_fall_back_to_uniform(self):
        for invalid in (math.nan, math.inf, -math.inf, None, "invalid", object(), BrokenNumber(), 10**1000):
            with self.subTest(invalid_type=type(invalid).__name__):
                self.assert_distribution(jev.softmax([2, invalid]), [0.5, 0.5])

    def test_empty_and_unreadable_scores_return_empty_distribution(self):
        for scores in ([], None, 3, "invalid", BrokenIterable()):
            with self.subTest(scores_type=type(scores).__name__):
                self.assertEqual(jev.softmax(scores), [])

    def test_invalid_temperature_uses_natural_softmax(self):
        for temperature in (None, "invalid", math.nan, math.inf, -math.inf, BrokenNumber()):
            with self.subTest(temperature_type=type(temperature).__name__):
                self.assert_distribution(
                    jev.softmax([0, 1], temperature),
                    [0.2689414213699951, 0.7310585786300049],
                )

    def test_generators_are_consumed_once(self):
        self.assert_distribution(jev.softmax(x for x in [0, 0]), [0.5, 0.5])


class SamplingTests(JevTestCase):
    """Catch wrong greedy baselines, blend weights, and categorical sampling."""

    def test_zero_temperature_always_chooses_first_maximum(self):
        for _ in range(100):
            self.assertEqual(self.selector.sample_choice(["a", "b", "c"], [1, 3, 3], 0), "b")

    def test_zero_blend_is_greedy_and_consumes_no_randomness(self):
        before = random.getstate()
        for _ in range(100):
            self.assertEqual(self.selector.sample_choice(["a", "b"], [0, 1], blend_ratio=0), "b")
        self.assertEqual(random.getstate(), before)

    def test_probabilistic_frequency_converges_to_known_softmax(self):
        counts = Counter(self.selector.sample_choice(["a", "b", "c"], [1000, 1001, 1002]) for _ in range(20000))
        for item, expected in zip("abc", [0.09003057317038046, 0.24472847105479764, 0.6652409557748218]):
            self.assertAlmostEqual(counts[item] / 20000, expected, delta=0.012)

    def test_partial_blend_has_mixture_distribution(self):
        # Uniform softmax mixed 25% with greedy first: P(a)=.875, P(b)=.125.
        counts = Counter(self.selector.sample_choice(["a", "b"], [0, 0], blend_ratio=0.25) for _ in range(16000))
        self.assertAlmostEqual(counts["b"] / 16000, 0.125, delta=0.012)

    def test_unequal_scores_have_exact_blend_mass_on_scripted_draw_grid(self):
        # softmax([0, log(3)]) = [.25, .75]; r=.4 gives [.1, .9].
        first_count = 0
        for mixing_bin in range(10):
            for sampling_bin in range(100):
                draws = [(mixing_bin + 0.5) / 10, (sampling_bin + 0.5) / 100]
                with patch.object(random, "random", side_effect=draws):
                    chosen = self.selector.sample_choice(
                        ["a", "b"], [0, math.log(3)], blend_ratio=0.4
                    )
                first_count += chosen == "a"
        self.assertEqual(first_count, 100)

    def test_full_blend_explores_equal_scores(self):
        counts = Counter(self.selector.sample_choice(["a", "b"], [0, 0], blend_ratio=1) for _ in range(8000))
        self.assertAlmostEqual(counts["b"] / 8000, 0.5, delta=0.02)

    def test_no_scores_is_uniform(self):
        counts = Counter(self.selector.sample_choice(["a", "b"]) for _ in range(8000))
        self.assertAlmostEqual(counts["a"] / 8000, 0.5, delta=0.02)

    def test_mapping_supplies_candidates_and_scores(self):
        self.assertEqual(self.selector.sample_choice({"low": 0, "high": 3}, temperature=0), "high")

    def test_generator_inputs_preserve_alignment(self):
        result = self.selector.sample_choice((x for x in ["a", "b"]), (x for x in [1, 2]), temperature=0)
        self.assertEqual(result, "b")

    def test_candidate_identity_and_inputs_are_preserved(self):
        candidates, scores = [["first"], ["second"]], [0, 1]
        self.assertIs(self.selector.sample_choice(candidates, scores, blend_ratio=0), candidates[1])
        self.assertEqual(candidates, [["first"], ["second"]])
        self.assertEqual(scores, [0, 1])

    def test_zero_mass_candidate_cannot_win_at_zero_random_draw(self):
        with patch.object(random, "random", return_value=0.0):
            self.assertEqual(self.selector.sample_choice(["zero", "one"], [-1000, 0]), "one")

    def test_empty_and_malformed_candidates_fail_soft(self):
        for candidates in ([], {}, None, 1, "abc", b"abc", BrokenIterable()):
            with self.subTest(candidates_type=type(candidates).__name__):
                self.assertIsNone(self.selector.sample_choice(candidates))

    def test_invalid_and_mismatched_scores_use_first_greedy_candidate(self):
        for scores in ([1], [1, 2, 3], [math.nan, 3], [1, math.inf], [None, 1], 4, "oops", BrokenIterable()):
            with self.subTest(scores_type=type(scores).__name__):
                self.assertEqual(self.selector.sample_choice(["first", "second"], scores, blend_ratio=0), "first")

    def test_invalid_scores_are_uniform_when_sampling(self):
        counts = Counter(self.selector.sample_choice(["a", "b"], [math.nan, 1000]) for _ in range(8000))
        self.assertAlmostEqual(counts["b"] / 8000, 0.5, delta=0.02)

    def test_blend_ratio_is_clamped_and_invalid_values_are_deterministic(self):
        for ratio in (-4, None, "oops", math.nan, math.inf, BrokenNumber()):
            with self.subTest(ratio_type=type(ratio).__name__):
                self.assertEqual(self.selector.sample_choice(["a", "b"], [0, 1], blend_ratio=ratio), "b")
        random.seed(10)
        high_ratio = [self.selector.sample_choice(["a", "b"], blend_ratio=4) for _ in range(20)]
        random.seed(10)
        self.assertEqual(high_ratio, [self.selector.sample_choice(["a", "b"], blend_ratio=1) for _ in range(20)])

    def test_rng_failure_returns_a_safe_candidate(self):
        with patch.object(random, "random", side_effect=RuntimeError("rng unavailable")):
            self.assertEqual(self.selector.sample_choice(["first", "second"], [0, 1]), "first")

    def test_blend_decisions_endpoints_and_identity(self):
        deterministic, probabilistic = object(), object()
        before = random.getstate()
        self.assertIs(self.selector.blend_decisions(deterministic, probabilistic, 0), deterministic)
        self.assertIs(self.selector.blend_decisions(deterministic, probabilistic, 1), probabilistic)
        self.assertEqual(random.getstate(), before)

    def test_blend_decisions_frequency_matches_ratio(self):
        count = sum(self.selector.blend_decisions("d", "p", 0.3) == "p" for _ in range(12000))
        self.assertAlmostEqual(count / 12000, 0.3, delta=0.015)

    def test_blend_decisions_invalid_ratio_and_rng_failure_fail_soft(self):
        self.assertEqual(self.selector.blend_decisions("d", "p", math.nan), "d")
        with patch.object(random, "random", side_effect=RuntimeError("rng unavailable")):
            self.assertEqual(self.selector.blend_decisions("d", "p", 0.5), "d")


class GateTests(JevTestCase):
    """Catch gate boundary errors and fabricated confidence for missing data."""

    def test_threshold_is_inclusive(self):
        self.assertEqual(jev.evaluate_gate(0.65), "FOCUS")
        self.assertEqual(jev.evaluate_gate(0.649999), "EXPAND")
        self.assertEqual(jev.evaluate_gate(0), "EXPAND")
        self.assertEqual(jev.evaluate_gate(1), "FOCUS")

    def test_custom_and_extreme_valid_thresholds(self):
        self.assertEqual(jev.evaluate_gate(0.4, 0.3), "FOCUS")
        self.assertEqual(jev.evaluate_gate(0, 0), "FOCUS")
        self.assertEqual(jev.evaluate_gate(1, 1), "FOCUS")

    def test_invalid_probability_expands_even_with_zero_threshold(self):
        for probability in (None, math.nan, math.inf, -1, 2, "invalid", BrokenNumber()):
            with self.subTest(probability_type=type(probability).__name__):
                self.assertEqual(jev.evaluate_gate(probability, 0), "EXPAND")

    def test_invalid_threshold_uses_default(self):
        for threshold in (None, math.nan, math.inf, -1, 2, BrokenNumber()):
            with self.subTest(threshold_type=type(threshold).__name__):
                self.assertEqual(jev.evaluate_gate(0.6, threshold), "EXPAND")
                self.assertEqual(jev.evaluate_gate(0.9, threshold), "FOCUS")

    def test_explicit_probability_overrides_observation(self):
        self.assertEqual(self.selector.evaluate_focus_expand({"probability": 0.1}, probability=0.9), "FOCUS")

    def test_observation_and_mapping_probability(self):
        class ChoiceObservation:
            probability = 0.8

        self.assertEqual(self.selector.evaluate_focus_expand(ChoiceObservation()), "FOCUS")
        self.assertEqual(self.selector.evaluate_focus_expand({"probability": 0.5}), "EXPAND")

    def test_missing_or_unreadable_probability_expands(self):
        class BrokenObservation:
            @property
            def probability(self):
                raise RuntimeError("unavailable observation")

        for query in ("ordinary query", {}, None, BrokenObservation()):
            with self.subTest(query_type=type(query).__name__):
                self.assertEqual(self.selector.evaluate_focus_expand(query, threshold=0), "EXPAND")


class DecoratorTests(JevTestCase):
    """Exercise real decorated functions and cooperative mixin inheritance."""

    def test_tuple_result_and_arguments(self):
        @jev.jev_probabilistic_choice(temperature=0)
        def choose(prefix, *, score):
            return [prefix + "a", prefix + "b"], [0, score]

        self.assertEqual(choose("x", score=4), "xb")

    def test_mapping_result(self):
        @jev.jev_probabilistic_choice(blend_ratio=0)
        def choose():
            return {"a": -1, "b": 2}

        self.assertEqual(choose(), "b")

    def test_metadata_and_configured_gate_are_preserved(self):
        @jev.jev_probabilistic_choice(threshold=0.9)
        def choose():
            """Original callable documentation."""
            return {"a": 1}

        self.assertEqual(choose.__name__, "choose")
        self.assertEqual(choose.__doc__, "Original callable documentation.")
        self.assertEqual(choose.__wrapped__(), {"a": 1})
        self.assertEqual(choose.evaluate_gate(0.8), "EXPAND")
        self.assertEqual(choose.evaluate_gate(0.9), "FOCUS")

    def test_decorator_passes_temperature_and_blend_to_sampling(self):
        @jev.jev_probabilistic_choice(temperature=2, blend_ratio=0.5)
        def choose():
            return ["a", "b"], [0, 2]

        counts = Counter(choose() for _ in range(16000))
        # P(a) = .5 * softmax([0, 1])[0] = .13447071068499755.
        self.assertAlmostEqual(counts["a"] / 16000, 0.13447071068499755, delta=0.012)

    def test_malformed_results_and_empty_inputs_fail_soft(self):
        for result in (None, [], (), ([], []), {}, (1, 2), "invalid", (1, 2, 3)):
            with self.subTest(result_type=type(result).__name__):
                decorated = jev.jev_probabilistic_choice()(lambda: result)
                self.assertIsNone(decorated())

    def test_provider_exceptions_fail_soft_without_retry(self):
        attempts = []

        @jev.jev_probabilistic_choice()
        def choose():
            attempts.append(1)
            raise RuntimeError("provider unavailable")

        self.assertIsNone(choose())
        self.assertEqual(len(attempts), 1)

    def test_strict_mode_propagates_original_exception(self):
        failure = RuntimeError("provider unavailable")

        @jev.jev_probabilistic_choice(fail_soft=False)
        def choose():
            raise failure

        with self.assertRaises(RuntimeError) as caught:
            choose()
        self.assertIs(caught.exception, failure)

    def test_strict_mode_rejects_wrong_return_shape(self):
        decorated = jev.jev_probabilistic_choice(fail_soft=False)(lambda: "invalid")
        with self.assertRaises((ValueError, TypeError)):
            decorated()

    def test_sampling_resilience_is_preserved_in_both_decorator_modes(self):
        for fail_soft in (True, False):
            with self.subTest(fail_soft=fail_soft):
                decorated = jev.jev_probabilistic_choice(fail_soft=fail_soft)(
                    lambda: (["first", "second"], [0, 1])
                )
                with patch.object(random, "random", side_effect=RuntimeError("rng unavailable")):
                    self.assertEqual(decorated(), "first")

    def test_interrupts_are_not_swallowed(self):
        @jev.jev_probabilistic_choice()
        def choose():
            raise KeyboardInterrupt()

        with self.assertRaises(KeyboardInterrupt):
            choose()

    def test_mixin_inheritance_requires_no_init_and_decorated_method_binds(self):
        class Base:
            def __init__(self, label):
                self.label = label

        class Workflow(jev.JevProbabilisticMixin, Base):
            @jev.jev_probabilistic_choice(temperature=0)
            def choose(self):
                return {self.label: 10, "other": 0}

        workflow = Workflow("chosen")
        self.assertEqual(workflow.choose(), "chosen")
        self.assertEqual(workflow.sample_choice(["low", "high"], [0, 1], temperature=0), "high")
        self.assertEqual(workflow.evaluate_focus_expand("query", 0.8), "FOCUS")


if __name__ == "__main__":
    unittest.main(verbosity=2)
