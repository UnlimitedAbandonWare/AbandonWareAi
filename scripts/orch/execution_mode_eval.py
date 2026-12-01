#!/usr/bin/env python3
"""Execution-mode efficiency evaluator for orchestrated task batches.

Compares ``PARALLEL_WAVE``, ``STAGGERED_BATCH``, and ``SEQUENTIAL_CHAIN`` using
stdlib-only deterministic cost models plus an optional seeded Monte Carlo
schedule simulator.  Completion-time uncertainty is represented by lognormal
distributions fitted from p50/p90 quantiles, while burst rate-limit hits add
cooldown delay and path/semantic overlap adds expected rework.

The public ``compare_execution_modes`` API intentionally keeps the stable keys
used by the dynamic orchestration prototype (``recommended_mode``,
``mode_scores``, ``recommended_batch_size``, ``recommended_stagger_sec``,
``mc_quantiles``, ``ram_slots`` and ``overlap_ratio``) and adds the component
costs needed to audit why a mode won.
"""
from __future__ import annotations

from dataclasses import dataclass
import heapq
import math
import random
import re
from typing import Any, Mapping

from scripts.orch.contracts import EXECUTION_MODES, TaskDescriptor, clamp

_LOGNORMAL_Z90 = 1.2815515655446004
_MODE_ORDER: tuple[str, ...] = ("PARALLEL_WAVE", "STAGGERED_BATCH", "SEQUENTIAL_CHAIN")
_TIE_ORDER: tuple[str, ...] = ("STAGGERED_BATCH", "SEQUENTIAL_CHAIN", "PARALLEL_WAVE")
_TOKEN_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9_]{2,}")
_GENERIC_TOKENS = frozenset({
    "agent", "and", "batch", "change", "code", "codex", "devin", "edit", "file", "fix",
    "for", "implement", "implementation", "lane", "make", "patch", "run", "slice", "task",
    "the", "update", "use", "with", "work", "worker",
})


@dataclass(frozen=True)
class TaskTiming:
    """A normalized task with its fitted lognormal completion-time law."""

    task: TaskDescriptor
    index: int
    p50_sec: float
    p90_sec: float
    mu: float
    sigma: float
    mean_sec: float


def _finite_float(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def fit_lognormal(p50_sec: Any, p90_sec: Any = None) -> tuple[float, float, float]:
    """Fit ``(mu, sigma, mean)`` for a lognormal from p50/p90 quantiles.

    Invalid or inverted quantiles degrade to a conservative 1.8x p90/p50 ratio
    rather than raising, because orchestration telemetry is often partial.
    """
    p50 = _finite_float(p50_sec)
    p90 = _finite_float(p90_sec)
    if p50 is None or p50 <= 0.0:
        p50 = 600.0
    if p90 is None or p90 <= p50:
        p90 = p50 * 1.8
    mu = math.log(p50)
    sigma = clamp((math.log(p90) - math.log(p50)) / _LOGNORMAL_Z90, 0.05, 2.5)
    mean = math.exp(mu + 0.5 * sigma * sigma)
    return mu, sigma, mean


def _default_duration_p50(task: TaskDescriptor) -> float:
    base = 240.0 if str(task.access).startswith("read") else 480.0
    difficulty = {"low": 0.65, "medium": 1.0, "high": 1.45}.get(task.difficulty, 1.0)
    path_scale = 1.0 + 0.12 * max(0, len(task.allowed_paths) - 1)
    return clamp(base * difficulty * path_scale, 30.0, 7200.0)


def _duration_hint(raw: Mapping[str, Any], prefix: str) -> float | None:
    for key in (
        f"duration_{prefix}_sec",
        f"dur_{prefix}_sec",
        f"{prefix}_sec",
        f"duration_{prefix}",
    ):
        value = _finite_float(raw.get(key))
        if value is not None and value > 0.0:
            return value
    return None


def _hint_from_mapping(hint: Any) -> tuple[float | None, float | None]:
    if isinstance(hint, Mapping):
        return _duration_hint(hint, "p50"), _duration_hint(hint, "p90")
    if isinstance(hint, (list, tuple)) and hint:
        p50 = _finite_float(hint[0])
        p90 = _finite_float(hint[1]) if len(hint) > 1 else None
        return (p50 if p50 and p50 > 0.0 else None), (p90 if p90 and p90 > 0.0 else None)
    single = _finite_float(hint)
    return (single if single and single > 0.0 else None), None


def normalize_task_timings(
    tasks: list[TaskDescriptor | Mapping[str, Any]] | tuple[TaskDescriptor | Mapping[str, Any], ...],
    *,
    duration_hints: Mapping[str, Any] | None = None,
) -> list[TaskTiming]:
    """Normalize dict/TaskDescriptor input and fit per-task lognormal timing laws."""
    normalized: list[TaskTiming] = []
    hints = duration_hints or {}
    for index, raw in enumerate(tasks or []):
        raw_map: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
        task = raw if isinstance(raw, TaskDescriptor) else TaskDescriptor.normalize(dict(raw_map), index)
        hint_p50 = hint_p90 = None
        worker_hint = hints.get(task.worker) if isinstance(hints, Mapping) else None
        if worker_hint is not None:
            hint_p50, hint_p90 = _hint_from_mapping(worker_hint)
        p50 = _duration_hint(raw_map, "p50") or hint_p50 or _default_duration_p50(task)
        p90 = _duration_hint(raw_map, "p90") or hint_p90 or p50 * (2.0 if task.difficulty == "high" else 1.8)
        mu, sigma, mean = fit_lognormal(p50, p90)
        normalized.append(TaskTiming(task=task, index=index, p50_sec=p50, p90_sec=p90, mu=mu, sigma=sigma, mean_sec=mean))
    return normalized


def _norm_path(path: str) -> str:
    text = str(path or "").replace("\\", "/").strip().lower()
    while text.startswith("./"):
        text = text[2:]
    return text.rstrip("/")


def _path_intensity(paths_a: tuple[str, ...], paths_b: tuple[str, ...]) -> float:
    best = 0.0
    for left in (_norm_path(p) for p in paths_a):
        if not left:
            continue
        for right in (_norm_path(p) for p in paths_b):
            if not right:
                continue
            if left == right:
                best = max(best, 1.0)
            elif left.startswith(right + "/") or right.startswith(left + "/"):
                best = max(best, 0.75)
    return best


def _semantic_tokens(task: TaskDescriptor) -> set[str]:
    text = f"{task.title} {task.goal}"
    return {
        token.lower()
        for token in _TOKEN_RE.findall(text)
        if token.lower() not in _GENERIC_TOKENS and not token.isdigit()
    }


def _semantic_intensity(a: TaskDescriptor, b: TaskDescriptor) -> float:
    left = _semantic_tokens(a)
    right = _semantic_tokens(b)
    if not left or not right:
        return 0.0
    jaccard = len(left & right) / max(1, len(left | right))
    if jaccard <= 0.0:
        return 0.0
    same_class_bonus = 0.08 if a.task_class == b.task_class else 0.0
    return clamp(jaccard + same_class_bonus, 0.0, 0.9)


def _overlap_profile(timings: list[TaskTiming]) -> tuple[list[tuple[int, int, float, float, float]], dict[str, Any]]:
    n = len(timings)
    pairs: list[tuple[int, int, float, float, float]] = []
    if n <= 1:
        return pairs, {
            "path_overlap_ratio": 0.0,
            "semantic_overlap_ratio": 0.0,
            "overlap_ratio": 0.0,
            "overlap_rework_risk": 0.0,
        }
    total_pairs = n * (n - 1) // 2
    path_hits = semantic_hits = any_hits = 0
    risk_sum = 0.0
    for i in range(n):
        for j in range(i + 1, n):
            ta = timings[i].task
            tb = timings[j].task
            path_intensity = _path_intensity(ta.allowed_paths, tb.allowed_paths)
            semantic_intensity = _semantic_intensity(ta, tb)
            intensity = max(path_intensity, 0.8 * semantic_intensity)
            if path_intensity > 0.0:
                path_hits += 1
            if semantic_intensity >= 0.34:
                semantic_hits += 1
            if intensity > 0.0:
                any_hits += 1
                pairs.append((i, j, intensity, path_intensity, semantic_intensity))
                risk_sum += intensity
    return pairs, {
        "path_overlap_ratio": round(path_hits / total_pairs, 4),
        "semantic_overlap_ratio": round(semantic_hits / total_pairs, 4),
        "overlap_ratio": round(any_hits / total_pairs, 4),
        "overlap_rework_risk": round(risk_sum / total_pairs, 4),
    }


def _dependency_data(tasks: list[TaskDescriptor]) -> tuple[list[set[int]], list[int], bool, bool]:
    key_to_index: dict[str, int] = {}
    for index, task in enumerate(tasks):
        for key in (task.worker, task.title):
            text = str(key or "").strip()
            if text and text not in key_to_index:
                key_to_index[text] = index
    deps: list[set[int]] = [set() for _ in tasks]
    for index, task in enumerate(tasks):
        for dep_name in task.depends_on:
            dep_index = key_to_index.get(str(dep_name).strip())
            if dep_index is not None and dep_index != index:
                deps[index].add(dep_index)
    has_deps = any(deps[index] for index in range(len(tasks)))

    children: list[set[int]] = [set() for _ in tasks]
    remaining = [len(deps[index]) for index in range(len(tasks))]
    for child, parents in enumerate(deps):
        for parent in parents:
            children[parent].add(child)
    available = [index for index in range(len(tasks)) if remaining[index] == 0]
    order: list[int] = []
    while available:
        index = available.pop(0)
        order.append(index)
        for child in sorted(children[index]):
            remaining[child] -= 1
            if remaining[child] == 0:
                available.append(child)
        available.sort()
    cycle = len(order) != len(tasks)
    if cycle:
        in_order = set(order)
        order.extend(index for index in range(len(tasks)) if index not in in_order)
    return deps, order, has_deps, cycle


def _schedule_tasks(
    durations: list[float],
    deps: list[set[int]],
    *,
    mode: str,
    stagger_sec: float,
    capacity: int,
) -> tuple[dict[int, float], dict[int, float], float, bool]:
    """Event-simulate one schedule and return starts, finishes, makespan, cycle-break flag."""
    n = len(durations)
    if n == 0:
        return {}, {}, 0.0, False
    capacity = max(1, int(capacity))
    children: list[set[int]] = [set() for _ in range(n)]
    remaining = [len(dep_set) for dep_set in deps]
    for child, parents in enumerate(deps):
        for parent in parents:
            if 0 <= parent < n and parent != child:
                children[parent].add(child)
    available = [index for index in range(n) if remaining[index] == 0]
    available.sort()
    running: list[tuple[float, int]] = []
    completed: set[int] = set()
    started: set[int] = set()
    starts: dict[int, float] = {}
    finishes: dict[int, float] = {}
    t_sec = 0.0
    last_start: float | None = None
    cycle_break = False
    guard = 0

    while len(completed) < n:
        while len(running) < capacity and available:
            if (
                mode == "STAGGERED_BATCH"
                and last_start is not None
                and stagger_sec > 0.0
                and t_sec < last_start + stagger_sec - 1e-9
            ):
                break
            index = available.pop(0)
            if index in started or index in completed:
                continue
            duration = max(1.0, float(durations[index]))
            starts[index] = t_sec
            finishes[index] = t_sec + duration
            started.add(index)
            heapq.heappush(running, (finishes[index], index))
            last_start = t_sec
            if mode == "STAGGERED_BATCH" and stagger_sec > 0.0:
                break

        if len(completed) >= n:
            break
        next_finish = running[0][0] if running else math.inf
        next_start = math.inf
        if available and len(running) < capacity:
            if mode != "STAGGERED_BATCH" or last_start is None or stagger_sec <= 0.0:
                next_start = t_sec
            else:
                next_start = last_start + stagger_sec

        if math.isinf(next_finish) and math.isinf(next_start):
            unresolved = [index for index in range(n) if index not in completed and index not in started]
            if not unresolved:
                break
            cycle_break = True
            available.append(min(unresolved))
            available.sort()
            continue

        next_t = min(next_finish, next_start)
        if math.isinf(next_t):
            break
        if next_t > t_sec + 1e-9:
            t_sec = next_t

        while running and running[0][0] <= t_sec + 1e-9:
            _, finished_index = heapq.heappop(running)
            if finished_index in completed:
                continue
            completed.add(finished_index)
            for child in sorted(children[finished_index]):
                remaining[child] -= 1
                if remaining[child] == 0 and child not in started and child not in available:
                    available.append(child)
            available.sort()

        guard += 1
        if guard > 10000:
            raise RuntimeError("schedule simulation guard exhausted")

    makespan = max(finishes.values(), default=0.0)
    return starts, finishes, round(makespan, 3), cycle_break


def _adjusted_rate_limit_prob(
    burst_rate_limit_prob: float,
    cooldown_hits_lookback: int,
    queue_depth: int,
) -> float:
    return clamp(
        float(burst_rate_limit_prob) + 0.08 * max(0, int(cooldown_hits_lookback)) + 0.02 * max(0, int(queue_depth)),
        0.0,
        0.95,
    )


def _mode_parameters(
    mode: str,
    n: int,
    ram_slots: int,
    adjusted_rate_limit_prob: float,
    cooldown_hits_lookback: int,
    queue_depth: int,
    max_batch_size: int,
) -> dict[str, float | int]:
    p_rl = clamp(adjusted_rate_limit_prob, 0.0, 0.95)
    if mode == "PARALLEL_WAVE":
        batch = max(1, min(n, max_batch_size))
        windows = max(1, math.ceil(n / 3))
        per_window = p_rl
        return {
            "batch_size": batch,
            "stagger_sec": 0.0,
            "burst_windows": windows,
            "per_window_rate_limit_prob": round(per_window, 4),
        }

    if mode == "STAGGERED_BATCH":
        slot_basis = max(1, ram_slots)
        pressure = clamp(p_rl + 0.03 * max(0, cooldown_hits_lookback) + 0.008 * max(0, queue_depth), 0.0, 0.95)
        throttle = 1.0 - 0.55 * pressure
        width = max(1, int(math.ceil(slot_basis * throttle)))
        batch = max(1, min(n, max_batch_size, slot_basis, width))
        if ram_slots <= 0 or pressure >= 0.97:
            batch = 1
        stagger = round(
            20.0 + 70.0 * p_rl + 12.0 * min(6, max(0, cooldown_hits_lookback)) + 4.0 * min(20, max(0, queue_depth)),
            1,
        )
        relief = 1.0 - math.exp(-stagger / 120.0)
        windows = max(1, math.ceil(n / 3))
        per_window = p_rl * (1.0 - 0.70 * relief)
        return {
            "batch_size": batch,
            "stagger_sec": stagger,
            "burst_windows": windows,
            "per_window_rate_limit_prob": round(per_window, 4),
        }

    return {
        "batch_size": 1,
        "stagger_sec": 0.0,
        "burst_windows": max(1, n),
        "per_window_rate_limit_prob": round(p_rl * 0.20, 4),
    }


def _rework_cost(
    starts: dict[int, float],
    finishes: dict[int, float],
    overlap_pairs: list[tuple[int, int, float, float, float]],
    *,
    mode: str,
    rework_mu: float,
    rework_sigma: float,
    rework_mean: float,
    rng: random.Random | None = None,
) -> float:
    if mode == "SEQUENTIAL_CHAIN" or not overlap_pairs:
        return 0.0
    mode_factor = 1.0 if mode == "PARALLEL_WAVE" else 0.65
    total = 0.0
    for left, right, intensity, _, _ in overlap_pairs:
        if left not in starts or right not in starts:
            continue
        overlap = max(0.0, min(finishes[left], finishes[right]) - max(starts[left], starts[right]))
        if overlap <= 0.0:
            continue
        left_span = max(1.0, finishes[left] - starts[left])
        right_span = max(1.0, finishes[right] - starts[right])
        exposure = clamp(overlap / min(left_span, right_span), 0.0, 1.0)
        probability = clamp(intensity * (0.25 + 0.75 * exposure) * mode_factor, 0.0, 0.95)
        if rng is None:
            total += probability * rework_mean
        elif rng.random() < probability:
            total += rng.lognormvariate(rework_mu, rework_sigma)
    return total


def _memory_penalty(mode: str, batch_size: int, ram_slots: int, n: int) -> float:
    if n <= 0:
        return 0.0
    zero_slot_penalty = 240.0 if ram_slots <= 0 else 0.0
    excess = max(0, batch_size - max(0, ram_slots)) if mode != "SEQUENTIAL_CHAIN" else (1 if ram_slots <= 0 else 0)
    return zero_slot_penalty + 120.0 * excess


def _queue_cost(queue_depth: int) -> float:
    return min(900.0, 12.0 * max(0, int(queue_depth)))


def _hit_probability(windows: int, per_window_prob: float) -> float:
    return clamp(1.0 - (1.0 - clamp(per_window_prob, 0.0, 1.0)) ** max(1, int(windows)), 0.0, 1.0)


def _evaluate_mode_deterministic(
    mode: str,
    timings: list[TaskTiming],
    deps: list[set[int]],
    overlap_pairs: list[tuple[int, int, float, float, float]],
    params: dict[str, float | int],
    *,
    ram_slots: int,
    queue_depth: int,
    cooldown_mu: float,
    cooldown_sigma: float,
    cooldown_mean: float,
    rework_mu: float,
    rework_sigma: float,
    rework_mean: float,
) -> dict[str, Any]:
    n = len(timings)
    batch_size = int(params["batch_size"])
    capacity = 1 if mode == "SEQUENTIAL_CHAIN" else max(1, min(batch_size, max(1, ram_slots)))
    durations = [timing.mean_sec for timing in timings]
    starts, finishes, makespan, cycle_break = _schedule_tasks(
        durations,
        deps,
        mode=mode,
        stagger_sec=float(params["stagger_sec"]),
        capacity=capacity,
    )
    windows = int(params["burst_windows"])
    per_window = float(params["per_window_rate_limit_prob"])
    expected_hits = windows * per_window
    cooldown_cost = expected_hits * cooldown_mean
    rework = _rework_cost(
        starts,
        finishes,
        overlap_pairs,
        mode=mode,
        rework_mu=rework_mu,
        rework_sigma=rework_sigma,
        rework_mean=rework_mean,
    )
    memory = _memory_penalty(mode, batch_size, ram_slots, n)
    queue = _queue_cost(queue_depth)
    total = makespan + cooldown_cost + rework + memory + queue
    return {
        "batch_size": batch_size,
        "stagger_sec": round(float(params["stagger_sec"]), 2),
        "effective_capacity": capacity,
        "burst_windows": windows,
        "per_window_rate_limit_prob": round(per_window, 4),
        "cooldown_hit_prob": round(_hit_probability(windows, per_window), 4),
        "expected_cooldown_hits": round(expected_hits, 4),
        "expected_cooldown_sec": round(cooldown_cost, 2),
        "expected_rework_sec": round(rework, 2),
        "memory_penalty_sec": round(memory, 2),
        "queue_cost_sec": round(queue, 2),
        "schedule_makespan_sec": round(makespan, 2),
        "total_cost_sec": round(total, 2),
        "dependency_cycle_break": cycle_break,
    }


def _simulate_mode_mc(
    mode: str,
    timings: list[TaskTiming],
    deps: list[set[int]],
    overlap_pairs: list[tuple[int, int, float, float, float]],
    params: dict[str, float | int],
    *,
    ram_slots: int,
    queue_depth: int,
    cooldown_mu: float,
    cooldown_sigma: float,
    rework_mu: float,
    rework_sigma: float,
    rework_mean: float,
    trials: int,
    seed: int,
) -> dict[str, float]:
    rng = random.Random(seed)
    n = len(timings)
    batch_size = int(params["batch_size"])
    capacity = 1 if mode == "SEQUENTIAL_CHAIN" else max(1, min(batch_size, max(1, ram_slots)))
    windows = int(params["burst_windows"])
    per_window = float(params["per_window_rate_limit_prob"])
    memory = _memory_penalty(mode, batch_size, ram_slots, n)
    queue = _queue_cost(queue_depth)
    total_samples: list[float] = []
    makespan_samples: list[float] = []
    hit_counts: list[int] = []
    trials_with_hit = 0

    for _ in range(max(1, int(trials))):
        durations = [rng.lognormvariate(timing.mu, timing.sigma) for timing in timings]
        starts, finishes, makespan, _ = _schedule_tasks(
            durations,
            deps,
            mode=mode,
            stagger_sec=float(params["stagger_sec"]),
            capacity=capacity,
        )
        hits = sum(1 for _window in range(windows) if rng.random() < per_window)
        hit_counts.append(hits)
        if hits:
            trials_with_hit += 1
        cooldown_cost = sum(rng.lognormvariate(cooldown_mu, cooldown_sigma) for _hit in range(hits))
        rework = _rework_cost(
            starts,
            finishes,
            overlap_pairs,
            mode=mode,
            rework_mu=rework_mu,
            rework_sigma=rework_sigma,
            rework_mean=rework_mean,
            rng=rng,
        )
        total_samples.append(makespan + cooldown_cost + rework + memory + queue)
        makespan_samples.append(makespan)

    total_samples.sort()
    makespan_samples.sort()
    count = len(total_samples)

    def quantile(samples: list[float], q: float) -> float:
        return samples[int(clamp(q, 0.0, 1.0) * (len(samples) - 1))]

    return {
        "p50_sec": round(quantile(total_samples, 0.50), 2),
        "p90_sec": round(quantile(total_samples, 0.90), 2),
        "mean_sec": round(sum(total_samples) / count, 2),
        "schedule_p50_sec": round(quantile(makespan_samples, 0.50), 2),
        "schedule_p90_sec": round(quantile(makespan_samples, 0.90), 2),
        "cliff_rate": round(trials_with_hit / count, 4),
        "mean_cooldown_hits": round(sum(hit_counts) / count, 4),
        "memory_penalty_sec": round(memory, 2),
        "queue_cost_sec": round(queue, 2),
    }


def _empty_result(
    *,
    free_ram_gb: float,
    slot_ram_gb: float,
    queue_depth: int,
    cooldown_hits_lookback: int,
    burst_rate_limit_prob: float,
    use_monte_carlo: bool,
    mc_trials: int,
    seed: int,
) -> dict[str, Any]:
    ram_slots = max(0, int(max(0.0, float(free_ram_gb)) // max(0.1, float(slot_ram_gb))))
    return {
        "recommended_mode": "SEQUENTIAL_CHAIN",
        "mode_scores": {"PARALLEL_WAVE": 0.0, "STAGGERED_BATCH": 0.0, "SEQUENTIAL_CHAIN": 1.0},
        "mode_details": {},
        "recommended_batch_size": 1,
        "recommended_stagger_sec": 0.0,
        "mc_quantiles": {},
        "ram_slots": ram_slots,
        "overlap_ratio": 0.0,
        "path_overlap_ratio": 0.0,
        "semantic_overlap_ratio": 0.0,
        "overlap_rework_risk": 0.0,
        "has_dependencies": False,
        "dependency_cycle": False,
        "adjusted_rate_limit_prob": round(clamp(burst_rate_limit_prob, 0.0, 0.95), 4),
        "task_count": 0,
        "queue_depth": int(queue_depth),
        "cooldown_hits_lookback": int(cooldown_hits_lookback),
        "use_monte_carlo": bool(use_monte_carlo),
        "mc_trials": int(mc_trials),
        "seed": int(seed),
        "scoring_basis": "deterministic_expected",
        "constraints": ["empty_task_batch"],
    }


def compare_execution_modes(
    tasks: list[TaskDescriptor | Mapping[str, Any]] | tuple[TaskDescriptor | Mapping[str, Any], ...],
    *,
    free_ram_gb: float = 16.0,
    queue_depth: int = 0,
    cooldown_hits_lookback: int = 0,
    burst_rate_limit_prob: float = 0.25,
    use_monte_carlo: bool = False,
    mc_trials: int = 200,
    seed: int = 42,
    cooldown_sec: float = 600.0,
    slot_ram_gb: float = 4.0,
    max_batch_size: int = 20,
    duration_hints: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare execution modes for a batch and return auditable cost components.

    ``free_ram_gb`` is converted into worker slots at ``slot_ram_gb`` per slot
    (4 GB by default).  PARALLEL_WAVE is never allowed to win when there is no
    free RAM slot or when adjusted cooldown pressure is high; the conservative
    fallback is the better of STAGGERED_BATCH and SEQUENTIAL_CHAIN.
    """
    slot_ram = max(0.1, float(slot_ram_gb))
    ram_slots = max(0, int(max(0.0, float(free_ram_gb)) // slot_ram))
    queue_depth = max(0, int(queue_depth))
    cooldown_hits_lookback = max(0, int(cooldown_hits_lookback))
    mc_trials = max(1, int(mc_trials))
    max_batch_size = max(1, int(max_batch_size))

    if not tasks:
        return _empty_result(
            free_ram_gb=free_ram_gb,
            slot_ram_gb=slot_ram,
            queue_depth=queue_depth,
            cooldown_hits_lookback=cooldown_hits_lookback,
            burst_rate_limit_prob=burst_rate_limit_prob,
            use_monte_carlo=use_monte_carlo,
            mc_trials=mc_trials,
            seed=seed,
        )

    timings = normalize_task_timings(tasks, duration_hints=duration_hints)
    task_descs = [timing.task for timing in timings]
    deps, _topo_order, has_deps, dependency_cycle = _dependency_data(task_descs)
    overlap_pairs, overlap_metrics = _overlap_profile(timings)
    p_rl = _adjusted_rate_limit_prob(burst_rate_limit_prob, cooldown_hits_lookback, queue_depth)
    cooldown_mu, cooldown_sigma, cooldown_mean = fit_lognormal(cooldown_sec, float(cooldown_sec) * 1.8)
    rework_mu, rework_sigma, rework_mean = fit_lognormal(180.0, 360.0)

    mode_details: dict[str, dict[str, Any]] = {}
    mc_quantiles: dict[str, dict[str, float]] = {}
    for mode in _MODE_ORDER:
        params = _mode_parameters(
            mode,
            len(timings),
            ram_slots,
            p_rl,
            cooldown_hits_lookback,
            queue_depth,
            max_batch_size,
        )
        details = _evaluate_mode_deterministic(
            mode,
            timings,
            deps,
            overlap_pairs,
            params,
            ram_slots=ram_slots,
            queue_depth=queue_depth,
            cooldown_mu=cooldown_mu,
            cooldown_sigma=cooldown_sigma,
            cooldown_mean=cooldown_mean,
            rework_mu=rework_mu,
            rework_sigma=rework_sigma,
            rework_mean=rework_mean,
        )
        if use_monte_carlo:
            mode_seed = int(seed) + 100003 * (_MODE_ORDER.index(mode) + 1)
            mc_quantiles[mode] = _simulate_mode_mc(
                mode,
                timings,
                deps,
                overlap_pairs,
                params,
                ram_slots=ram_slots,
                queue_depth=queue_depth,
                cooldown_mu=cooldown_mu,
                cooldown_sigma=cooldown_sigma,
                rework_mu=rework_mu,
                rework_sigma=rework_sigma,
                rework_mean=rework_mean,
                trials=mc_trials,
                seed=mode_seed,
            )
            details["simulated_total_cost_sec"] = mc_quantiles[mode]["mean_sec"]
        mode_details[mode] = details

    scoring_basis = "monte_carlo_mean" if use_monte_carlo else "deterministic_expected"
    scored_costs = {
        mode: float(mode_details[mode].get("simulated_total_cost_sec", mode_details[mode]["total_cost_sec"]))
        for mode in _MODE_ORDER
    }
    mode_scores = {
        mode: round(1000.0 / (1.0 + scored_costs[mode] / 600.0), 3)
        for mode in _MODE_ORDER
    }
    for mode in _MODE_ORDER:
        mode_details[mode]["score"] = mode_scores[mode]

    constraints: list[str] = []
    if dependency_cycle:
        constraints.append("dependency_cycle_detected")
    recommended = max(_TIE_ORDER, key=lambda mode: mode_scores[mode])
    if ram_slots <= 0:
        constraints.append("zero_free_ram_headroom_guard")
        if recommended == "PARALLEL_WAVE":
            recommended = max(("STAGGERED_BATCH", "SEQUENTIAL_CHAIN"), key=lambda mode: mode_scores[mode])
    if p_rl >= 0.55 or cooldown_hits_lookback >= 5:
        constraints.append("cooldown_pressure_guard")
        if recommended == "PARALLEL_WAVE":
            recommended = max(("STAGGERED_BATCH", "SEQUENTIAL_CHAIN"), key=lambda mode: mode_scores[mode])
    if has_deps and overlap_metrics["overlap_rework_risk"] >= 0.5:
        constraints.append("dependency_overlap_rework_guard")

    rec_details = mode_details[recommended]
    return {
        "recommended_mode": recommended,
        "mode_scores": mode_scores,
        "mode_details": mode_details,
        "recommended_batch_size": int(rec_details["batch_size"]),
        "recommended_stagger_sec": float(rec_details["stagger_sec"]),
        "mc_quantiles": mc_quantiles,
        "ram_slots": ram_slots,
        "overlap_ratio": overlap_metrics["overlap_ratio"],
        "path_overlap_ratio": overlap_metrics["path_overlap_ratio"],
        "semantic_overlap_ratio": overlap_metrics["semantic_overlap_ratio"],
        "overlap_rework_risk": overlap_metrics["overlap_rework_risk"],
        "has_dependencies": has_deps,
        "dependency_cycle": dependency_cycle,
        "adjusted_rate_limit_prob": round(p_rl, 4),
        "task_count": len(timings),
        "queue_depth": queue_depth,
        "cooldown_hits_lookback": cooldown_hits_lookback,
        "use_monte_carlo": bool(use_monte_carlo),
        "mc_trials": mc_trials,
        "seed": int(seed),
        "scoring_basis": scoring_basis,
        "constraints": constraints,
        "execution_modes_contract": list(EXECUTION_MODES),
    }


evaluate_execution_modes = compare_execution_modes

__all__ = [
    "TaskTiming",
    "compare_execution_modes",
    "evaluate_execution_modes",
    "fit_lognormal",
    "normalize_task_timings",
]
