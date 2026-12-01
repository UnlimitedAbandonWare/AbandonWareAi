"""Blend greedy decisions with temperature-scaled JEV sampling.

Usage: JevProbabilisticMixin().sample_choice(["focus", "expand"], [2, 1])
Or decorate a function returning (candidates, scores) or {candidate: score}.
Only the standard library is required. Importing performs no I/O. Sampling
uses Python's random module, so random.seed(...) enables reproducible runs.

Selection returns the original candidate object (None for empty/unreadable
inputs). A malformed score vector becomes all-zero logits: uniform sampling
and a first-candidate greedy baseline. Finite temperatures below 1e-5,
including zero and negative values, select the first maximum deterministically.
Invalid temperatures default to 1.0. Finite blend ratios clamp to [0, 1];
invalid ratios default to 0.0. Missing confidence always means EXPAND.

Ordinary caller exceptions fail soft; process-control BaseExceptions such as
KeyboardInterrupt and SystemExit propagate. Decorator fail_soft=False also
propagates provider exceptions and invalid return shapes. No diagnostics or
caller data are logged, and no per-call observation state is retained.
"""

from __future__ import annotations

import functools
import math
import random
from typing import Any, Callable


__all__ = [
    "softmax",
    "evaluate_gate",
    "jev_probabilistic_choice",
    "JevProbabilisticMixin",
]

_GREEDY_TEMPERATURE = 1e-5
_DEFAULT_THRESHOLD = 0.65


def _finite_number(value: Any, default: Any = None) -> Any:
    try:
        number = float(value)
        return number if math.isfinite(number) else default
    except Exception:
        # Caller-owned numeric conversions can raise arbitrary exceptions;
        # fail soft without logging potentially sensitive input values.
        return default


def _as_list(values: Any) -> list[Any]:
    if values is None or isinstance(values, (str, bytes, bytearray)):
        return []
    try:
        return list(values)
    except Exception:
        # An iterable's user-defined code may fail during materialization.
        return []


def _validated_logits(scores: Any, count: int) -> list[float]:
    values = _as_list(scores)
    if len(values) != count:
        return [0.0] * count
    numbers = [_finite_number(value) for value in values]
    if any(number is None for number in numbers):
        # Discard the entire vector to avoid bias from partially bad scores.
        return [0.0] * count
    return numbers


def _blend_ratio(value: Any) -> float:
    return min(1.0, max(0.0, _finite_number(value, 0.0)))


def _softmax_logits(logits: list[float], temperature: Any) -> list[float]:
    if not logits:
        return []
    temperature = _finite_number(temperature, 1.0)
    maximum = max(logits)
    if temperature < _GREEDY_TEMPERATURE:
        first_maximum = logits.index(maximum)
        return [1.0 if i == first_maximum else 0.0 for i in range(len(logits))]
    weights = []
    for logit in logits:
        difference = logit - maximum
        # Opposite finite float extremes can overflow during subtraction.
        # Divide first only then; ordinary deltas retain subtraction accuracy.
        scaled = (difference / temperature if math.isfinite(difference)
                  else logit / temperature - maximum / temperature)
        weights.append(math.exp(scaled))
    total = math.fsum(weights)
    return [weight / total for weight in weights]


def softmax(scores: Any, temperature: float = 1.0) -> list[float]:
    """Return stable Boltzmann probabilities in input order.

    Unreadable/empty input returns []. Any nonfinite, unconvertible, or
    overflowing score makes the complete vector uniform before temperature
    handling. Scores are logits, not pre-normalized probabilities. At least
    one exponential equals 1, so the denominator cannot underflow to zero.
    """
    values = _as_list(scores)
    return _softmax_logits(_validated_logits(values, len(values)), temperature)


def evaluate_gate(probability: Any, threshold: float = _DEFAULT_THRESHOLD) -> str:
    """Return FOCUS for valid probability >= threshold, otherwise EXPAND.

    Confidence must be finite and within [0, 1]. Invalid thresholds use 0.65;
    invalid/missing probabilities expand even when the threshold is zero.
    """
    probability = _finite_number(probability)
    threshold = _finite_number(threshold, _DEFAULT_THRESHOLD)
    if not 0.0 <= threshold <= 1.0:
        threshold = _DEFAULT_THRESHOLD
    if probability is None or not 0.0 <= probability <= 1.0:
        return "EXPAND"
    return "FOCUS" if probability >= threshold else "EXPAND"


def _sample_index(probabilities: list[float]) -> int:
    draw = random.random() * math.fsum(probabilities)
    cumulative = 0.0
    last_positive = 0
    for index, probability in enumerate(probabilities):
        if probability > 0.0:
            last_positive = index
        cumulative += probability
        # A zero draw must not select a zero-probability leading candidate.
        if draw < cumulative:
            return index
    # Rounding at the cumulative boundary must not select a zero-mass tail.
    return last_positive


class JevProbabilisticMixin:
    """Add fail-soft probabilistic decisions without an initializer or state.

    Mix into existing classes without altering their constructor chain.
    Candidate order defines tie-breaking. Mapping candidates use keys as
    items and values as scores when no explicit score vector is supplied.
    """

    def sample_choice(
        self,
        candidates: Any,
        scores: Any = None,
        temperature: float = 1.0,
        blend_ratio: float = 1.0,
    ) -> Any:
        """Return a candidate with law (1-r)*greedy + r*softmax(scores/T).

        Invalid score vectors become uniform. Missing/invalid candidates
        return None; other ordinary failures return the first candidate.
        Greedy, singleton, and low-temperature decisions consume no RNG.
        """
        items = []
        try:
            if isinstance(candidates, dict) and scores is None:
                scores = list(candidates.values())
            items = _as_list(candidates)
            if not items:
                return None
            logits = _validated_logits(scores, len(items))
            greedy_index = max(range(len(items)), key=logits.__getitem__)
            ratio = _blend_ratio(blend_ratio)
            effective_temperature = _finite_number(temperature, 1.0)
            if (len(items) == 1 or ratio == 0.0
                    or effective_temperature < _GREEDY_TEMPERATURE):
                return items[greedy_index]
            if ratio < 1.0 and random.random() >= ratio:
                return items[greedy_index]
            probabilities = _softmax_logits(logits, effective_temperature)
            return items[_sample_index(probabilities)]
        except Exception:
            # Caller-owned containers or the RNG may fail; preserve a safe
            # candidate without diagnostics, retries, or new external work.
            return items[0] if items else None

    def blend_decisions(
        self,
        deterministic_item: Any,
        probabilistic_item: Any,
        blend_ratio: float = 0.5,
    ) -> Any:
        """Return probabilistic_item with probability r, else deterministic_item.

        Endpoints consume no RNG. Invalid ratios or RNG failures use the
        deterministic item. Original object identity is preserved.
        """
        ratio = _blend_ratio(blend_ratio)
        if ratio == 0.0:
            return deterministic_item
        if ratio == 1.0:
            return probabilistic_item
        try:
            return probabilistic_item if random.random() < ratio else deterministic_item
        except Exception:
            # Random-source failure must not interrupt the caller's workflow.
            return deterministic_item

    def evaluate_focus_expand(
        self,
        query: Any,
        probability: Any = None,
        threshold: float = _DEFAULT_THRESHOLD,
    ) -> str:
        """Gate explicit confidence or a ChoiceObservation-like query object.

        An explicit probability takes precedence. Otherwise read the query's
        .probability attribute or dict['probability']; text alone carries no
        inferred confidence. No model calls or query-content heuristics run.
        """
        if probability is None:
            try:
                probability = (query.get("probability") if isinstance(query, dict)
                               else getattr(query, "probability", None))
            except Exception:
                # A caller's property getter can fail independently of gating.
                probability = None
        return evaluate_gate(probability, threshold)


def jev_probabilistic_choice(
    temperature: float = 1.0,
    threshold: float = _DEFAULT_THRESHOLD,
    blend_ratio: float = 1.0,
    fail_soft: bool = True,
) -> Callable:
    """Decorate a (candidates, scores) or {candidate: score} producer.

    The decorated callable returns the chosen candidate and preserves its
    metadata and arguments. Its evaluate_gate(probability) helper uses this
    decorator's threshold, without retaining mutable last-call confidence.
    The threshold classifies supplied confidence; it does not change the
    specified sampling distribution. Empty candidates return None in either
    mode. With fail_soft=False, provider exceptions and bad return shapes
    propagate; malformed scores still follow the mixin's safe fallback.
    """
    def decorate(function: Callable) -> Callable:
        @functools.wraps(function)
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            try:
                result = function(*args, **kwargs)
                if isinstance(result, dict):
                    candidates, scores = result, None
                elif isinstance(result, tuple) and len(result) == 2:
                    candidates, scores = result
                else:
                    raise ValueError("Expected (candidates, scores) or a score dict")
                return JevProbabilisticMixin().sample_choice(
                    candidates, scores, temperature, blend_ratio
                )
            except Exception:
                # The provider runs exactly once. Opt-in strict mode preserves
                # its original traceback; default mode never logs private data.
                if not fail_soft:
                    raise
                return None

        wrapped.evaluate_gate = functools.partial(evaluate_gate, threshold=threshold)
        return wrapped

    return decorate
