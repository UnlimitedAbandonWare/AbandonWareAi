const test = require('node:test');
const assert = require('node:assert/strict');
const {
  EXECUTION_MODES,
  EXECUTION_MODE_PRIORITY,
  PARALLEL_WARM_LOCAL_TIMEOUT_MS,
  SEQUENTIAL_WARM_LOCAL_TIMEOUT_MS,
  ExecutionModeSelector,
  createExecutionModeSelector,
  normalizeGpuReadiness,
  selectExecutionMode,
} = require('../dist/reasoning/execution-mode-selector');

const EXPECTED_PRIORITY = [
  'local_private_deep',
  'gpu_saturated_sol_fastpath',
  'rag_graphrag_direct_to_sol',
  'parallel_local_and_sol',
  'local_hypothesis_then_sol',
  'sol_direct_grounded',
];

test('selector exposes exactly the six v3 modes in SOL-03 priority order', () => {
  assert.deepEqual([...EXECUTION_MODES], EXPECTED_PRIORITY);
  assert.deepEqual([...EXECUTION_MODE_PRIORITY], EXPECTED_PRIORITY);
  assert.equal(new Set(EXECUTION_MODES).size, 6);
});

test('privacySensitive wins over saturation, grounding, and explicit high preference', () => {
  const decision = selectExecutionMode({
    privacySensitive: true,
    modelPreference: 'high',
    gpuReadiness: 'saturated',
    groundingItemCount: 8,
    complexity: 'high',
    depth: 'complex',
    remainingBudgetMs: 60_000,
  });
  assert.equal(decision.mode, 'local_private_deep');
  assert.equal(decision.localTimeoutMs, 0);
  assert.equal(decision.recommendedSolEffort, 'ultra');
  assert.match(decision.rationale, /privacySensitive=true/);
  assert.match(decision.rationale, /priority 1/);
  assert.equal(decision.signals.gpuReadiness, 'saturated');
});

test('warm private deep execution receives a sequential local budget within the 10000ms cap', () => {
  const decision = selectExecutionMode({
    privacySensitive: true,
    gpuReadiness: 'warm',
    depth: 'technical',
    remainingBudgetMs: 60_000,
  });
  assert.equal(decision.mode, 'local_private_deep');
  assert.ok(decision.localTimeoutMs > 0);
  assert.ok(decision.localTimeoutMs <= SEQUENTIAL_WARM_LOCAL_TIMEOUT_MS);
});

test('local preference and localOnly keep execution private even with grounding and unavailable GPU', () => {
  for (const [input, reason] of [
    [{ modelPreference: 'local' }, /modelPreference=local/],
    [{ localOnly: true, modelPreference: 'high' }, /localOnly=true/],
  ]) {
    const decision = ExecutionModeSelector.select({
      ...input,
      gpuReadiness: 'vram_constrained',
      groundingItemCount: 8,
      depth: 'technical',
    });
    assert.equal(decision.mode, 'local_private_deep');
    assert.equal(decision.localTimeoutMs, 0);
    assert.match(decision.rationale, reason);
  }
});

test('GPU saturation beats grounding and parallel candidates and forces localTimeoutMs to zero', () => {
  const decision = selectExecutionMode({
    gpuReadiness: { utilizationPct: 97, queueDepth: 2, warm: true },
    groundingItemCount: 5,
    complexity: 'high',
    remainingBudgetMs: 60_000,
  });
  assert.equal(decision.mode, 'gpu_saturated_sol_fastpath');
  assert.equal(decision.localTimeoutMs, 0);
  assert.equal(decision.signals.gpuReadiness, 'saturated');
  assert.match(decision.rationale, /priority 2/);
});

test('positive RAG/GraphRAG grounding beats local parallel execution', () => {
  const decision = selectExecutionMode({
    gpuReadiness: 'warm',
    groundingItemCount: 1,
    complexity: 0.95,
    depth: 'complex',
    remainingBudgetMs: 60_000,
  });
  assert.equal(decision.mode, 'rag_graphrag_direct_to_sol');
  assert.equal(decision.localTimeoutMs, 0);
  assert.equal(decision.recommendedSolEffort, 'ultra');
  assert.match(decision.rationale, /RAG\/GraphRAG evidence/);
});

test('warm GPU, high complexity, no grounding, and ample budget select parallel execution', () => {
  const decision = selectExecutionMode({
    gpuReadiness: 'warm',
    groundingItemCount: 0,
    complexity: 'high',
    depth: 'technical',
    remainingBudgetMs: 60_000,
  });
  assert.equal(decision.mode, 'parallel_local_and_sol');
  assert.ok(decision.localTimeoutMs > 0);
  assert.ok(decision.localTimeoutMs <= PARALLEL_WARM_LOCAL_TIMEOUT_MS);
  assert.equal(decision.recommendedSolEffort, 'ultra');
  assert.equal(decision.signals.complexityScore, 90);
});

test('remaining budget caps parallel local work and adjusts SOL effort', () => {
  const input = { gpuReadiness: 'warm_ready', depth: 'technical' };
  const tight = ExecutionModeSelector.select({ ...input, remainingBudgetMs: 5_000 });
  assert.equal(tight.mode, 'parallel_local_and_sol');
  assert.equal(tight.localTimeoutMs, 5_000);
  assert.equal(tight.recommendedSolEffort, 'high');
  assert.match(tight.rationale, /remainingBudgetMs/);

  const ample = ExecutionModeSelector.select({ ...input, remainingBudgetMs: 30_000 });
  assert.equal(ample.localTimeoutMs, PARALLEL_WARM_LOCAL_TIMEOUT_MS);
  assert.equal(ample.recommendedSolEffort, 'ultra');

  const exhausted = ExecutionModeSelector.select({ ...input, remainingBudgetMs: 0 });
  assert.equal(exhausted.mode, 'sol_direct_grounded');
  assert.equal(exhausted.localTimeoutMs, 0);
});

test('warm GPU and moderate complexity select sequential local hypothesis then SOL', () => {
  const decision = selectExecutionMode({
    gpuReadiness: 'warm',
    complexity: 'medium',
    depth: 'ideas',
    remainingBudgetMs: 30_000,
  });
  assert.equal(decision.mode, 'local_hypothesis_then_sol');
  assert.ok(decision.localTimeoutMs > 0);
  assert.ok(decision.localTimeoutMs <= SEQUENTIAL_WARM_LOCAL_TIMEOUT_MS);
  assert.equal(decision.recommendedSolEffort, 'high');
});

test('sequential warm timeout is clamped to preserve the SOL reserve under a tight budget', () => {
  const decision = selectExecutionMode({
    gpuReadiness: 'warm',
    complexity: 'medium',
    remainingBudgetMs: 10_000,
  });
  assert.equal(decision.mode, 'local_hypothesis_then_sol');
  assert.equal(decision.localTimeoutMs, 2_000);
  assert.ok(decision.localTimeoutMs <= SEQUENTIAL_WARM_LOCAL_TIMEOUT_MS);
});

test('cold GPU takes the zero-wait fastpath even when grounding is available', () => {
  for (const gpuReadiness of ['cold', { state: 'cold_unloaded' }, { available: false }]) {
    const decision = selectExecutionMode({
      gpuReadiness,
      groundingItemCount: 3,
      complexity: 'high',
      remainingBudgetMs: 10_000,
    });
    assert.equal(decision.mode, 'gpu_saturated_sol_fastpath');
    assert.equal(decision.localTimeoutMs, 0);
    assert.equal(decision.recommendedSolEffort, 'high');
    assert.match(decision.rationale, /gpuReadiness=cold/);
  }
});

test('VRAM and in-flight signals prevent a warm local launch', () => {
  for (const gpuReadiness of [
    'vram_constrained',
    { state: 'busy_inflight', inFlight: 1 },
    { state: 'warm_ready', inFlight: 1 },
    { state: 'warm_ready', vramConstrained: true },
  ]) {
    const decision = ExecutionModeSelector.select({ gpuReadiness, depth: 'technical' });
    assert.equal(decision.mode, 'gpu_saturated_sol_fastpath');
    assert.equal(decision.localTimeoutMs, 0);
    assert.equal(decision.recommendedSolEffort, 'ultra');
  }
});

test('explicit high model preference bypasses local hybrid modes and recommends ultra effort', () => {
  const decision = selectExecutionMode({
    modelPreference: 'high',
    gpuReadiness: 'warm',
    complexity: 'medium',
    remainingBudgetMs: 60_000,
  });
  assert.equal(decision.mode, 'sol_direct_grounded');
  assert.equal(decision.localTimeoutMs, 0);
  assert.equal(decision.recommendedSolEffort, 'ultra');
  assert.match(decision.rationale, /modelPreference=high/);
});

test('explicit hybrid preference promotes a warm sequential local hypothesis for simple work', () => {
  const decision = selectExecutionMode({
    modelPreference: 'hybrid',
    gpuReadiness: 'warm',
    complexity: 'low',
    remainingBudgetMs: 30_000,
  });
  assert.equal(decision.mode, 'local_hypothesis_then_sol');
  assert.equal(decision.localTimeoutMs, SEQUENTIAL_WARM_LOCAL_TIMEOUT_MS);
});

test('gpu readiness normalization accepts text and structured snapshots', () => {
  assert.equal(normalizeGpuReadiness('warm'), 'warm');
  assert.equal(normalizeGpuReadiness('busy'), 'saturated');
  assert.equal(normalizeGpuReadiness({ ready: true }), 'warm');
  assert.equal(normalizeGpuReadiness({ queueDepth: 1 }), 'saturated');
  assert.equal(normalizeGpuReadiness({ utilization: 40 }), 'warm');
  assert.equal(normalizeGpuReadiness({ status: 200, readiness: 'warm_ready' }), 'warm');
  assert.equal(normalizeGpuReadiness({ state: 'unreachable', status: 503 }), 'cold');
  assert.equal(normalizeGpuReadiness(undefined), 'unknown');
});

test('instance, static, and factory select APIs return equivalent decisions', () => {
  const input = {
    gpuReadiness: 'warm',
    complexity: 'high',
    remainingBudgetMs: 60_000,
  };
  const expected = selectExecutionMode(input);
  assert.deepEqual(ExecutionModeSelector.select(input), expected);
  assert.deepEqual(new ExecutionModeSelector().select(input), expected);
  assert.deepEqual(createExecutionModeSelector().select(input), expected);
});

test('negative grounding counts and budgets fail closed as invalid numeric input', () => {
  assert.throws(() => selectExecutionMode({ groundingItemCount: -1 }), /grounding_item_count/);
  assert.throws(() => selectExecutionMode({ remainingBudgetMs: -1 }), /remaining_budget_ms/);
});
