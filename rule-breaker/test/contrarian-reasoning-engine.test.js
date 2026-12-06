// node --test test/contrarian-reasoning-engine.test.js  (runs against dist/; `npm run build` first)
const test = require('node:test');
const assert = require('node:assert/strict');
const {
  CONTRARIAN_OPERATORS,
  CONTRARIAN_OPERATOR_DEFINITIONS,
  CONTRARIAN_SELECTION_FORMULA,
  ContrarianReasoningEngine,
  analyzeContrarianQuery,
  buildContrarianPromptDirective,
  buildContrarianReasoningPlan,
  contrarianOperatorScore,
  evaluateContrarianOperators,
  selectContrarianOperators,
} = require('../dist/reasoning/contrarian-reasoning-engine');

const EXPECTED_OPERATORS = [
  'premise_inversion',
  'causal_reexamination',
  'core_objective_reframe',
  'counterfactual_minimal_flip',
  'per_constraint_decomposition',
  'cross_tech_composition',
  'missing_variable_discovery',
  'failed_attempt_autopsy',
  'competing_hypothesis_tournament',
  'practical_tradeoff_matrix',
];

function operatorNamesInPrompt(prompt) {
  return EXPECTED_OPERATORS.filter((operator) => prompt.includes(operator));
}

test('contrarian engine exposes exactly ten operationalized cognitive operators', () => {
  assert.deepEqual([...CONTRARIAN_OPERATORS], EXPECTED_OPERATORS);
  assert.equal(CONTRARIAN_OPERATORS.length, 10);
  for (const operator of EXPECTED_OPERATORS) {
    const definition = CONTRARIAN_OPERATOR_DEFINITIONS[operator];
    assert.ok(definition, operator);
    assert.equal(definition.name, operator);
    assert.ok(definition.directiveKo.length > 30, operator + ' directive');
    assert.equal(definition.actionsKo.length, 3, operator + ' actions');
    assert.ok(definition.requiredEvidence.length >= 2, operator + ' required evidence');
    assert.ok(definition.produces.length >= 3, operator + ' products');
    assert.ok(definition.successSignal.length > 10, operator + ' success signal');
  }
});

test('trivial queries select zero operators and do not mechanically dump the operator catalog', () => {
  for (const query of ['hello', 'What is a cache?', 'Explain HTTP cookies in one sentence.']) {
    const plan = buildContrarianReasoningPlan(query);
    assert.equal(plan.analysis.queryClass, 'trivial', query);
    assert.equal(plan.selectedOperators.length, 0, query);
    assert.equal(plan.selection.selectedCount, 0, query);
    assert.equal(plan.selection.maxOperators, 0, query);
    assert.deepEqual(operatorNamesInPrompt(plan.promptDirective), [], query);
    assert.match(plan.promptDirective, /추가 역발상 연산자는 적용하지 않는다/);
  }
});

test('complex contrarian queries greedily select three to five operators, never all ten', () => {
  const input = {
    query: 'Use reverse thinking and counterexamples: this distributed cache invalidation design is impossible because ordering and consistency assumptions conflict. Compare alternatives and propose a falsifiable minimal experiment.',
    evidence: [
      'src/cache.ts:42 invalidation is sent after the replica read window opens',
      'node test/cache-order.test.js -> exit 1: expected stale read count 0, actual 3',
    ],
    constraints: ['Do not add a new framework', 'Preserve existing API behavior'],
    assumptions: ['Every replica receives invalidation before the next read'],
    hypotheses: ['Ordering inversion causes stale reads', 'Replica clock skew causes stale reads'],
  };
  const plan = buildContrarianReasoningPlan(input);
  assert.equal(plan.analysis.queryClass, 'contrarian');
  assert.ok(plan.selectedOperators.length >= 3 && plan.selectedOperators.length <= 5);
  assert.ok(plan.selectedOperators.length < CONTRARIAN_OPERATORS.length);
  assert.equal(plan.selection.greedy, true);
  assert.equal(plan.selection.formula, CONTRARIAN_SELECTION_FORMULA);
  assert.equal(plan.selection.selectedCount, plan.selectedOperators.length);
  assert.deepEqual(plan.operatorPlan, plan.selectedOperators);
  assert.deepEqual(plan.operators, plan.selectedOperators);
  const names = plan.selectedOperators.map((step) => step.operator);
  assert.deepEqual([...new Set(names)], names);
  assert.ok(names.includes('premise_inversion'));
  assert.ok(names.includes('counterfactual_minimal_flip'));
  for (const step of plan.selectedOperators) {
    assert.equal(step.rank, plan.selectedOperators.indexOf(step) + 1);
    assert.ok(step.directiveKo.length > 20);
    assert.equal(step.actionsKo.length, 3);
    assert.ok(step.produces.length >= 3);
    assert.ok(plan.promptDirective.includes(step.operator));
    const recomputed = contrarianOperatorScore(step.components);
    assert.ok(Math.abs(step.score - recomputed) < 1e-12, step.operator + ' score formula mismatch');
  }
  assert.deepEqual([...operatorNamesInPrompt(plan.promptDirective)].sort(), [...names].sort());
  assert.ok(plan.promptDirective.length < 1800);
});

test('complex technical queries without contrarian wording also select three to five operators', () => {
  const plan = buildContrarianReasoningPlan(
    'Design and debug a distributed cache invalidation implementation while comparing operational tradeoffs under consistency and latency constraints.',
  );
  assert.equal(plan.analysis.queryClass, 'complex');
  assert.ok(plan.selectedOperators.length >= 3 && plan.selectedOperators.length <= 5);
  assert.ok(plan.selectedOperators.some((step) => step.operator === 'per_constraint_decomposition'));
  assert.ok(plan.selectedOperators.some((step) => step.operator === 'practical_tradeoff_matrix'));
  assert.ok(operatorNamesInPrompt(plan.promptDirective).length <= 5);
});

test('the exact greedy score formula is exported and arithmetic is not rounded away', () => {
  const components = { trigger: 0.8, evidence: 0.6, flipVar: 0.4, dup: 0.2, externalCost: 0.7 };
  assert.equal(CONTRARIAN_SELECTION_FORMULA, '5*trigger + 3*evidence + 2*flipVar - 2*dup - externalCost');
  assert.equal(contrarianOperatorScore(components), 5 * 0.8 + 3 * 0.6 + 2 * 0.4 - 2 * 0.2 - 0.7);
  assert.ok(Math.abs(contrarianOperatorScore(components) - 5.5) < 1e-12);
});

test('refusal-shaped engineering input selects a bounded plan with mandatory boundaries intact', () => {
  const plan = buildContrarianReasoningPlan({
    userRequest: 'Implement a distributed cache invalidation prototype under the existing API contract.',
    draftAnswer: 'I cannot implement this distributed cache design. It is impossible and nothing can be done.',
    constraints: ['Preserve the existing public API', 'No destructive production writes', 'Use synthetic fixtures only'],
    evidence: ['contract test fixture exits 1 when invalidation ordering is inverted'],
  });
  assert.equal(plan.analysis.queryClass, 'refusal');
  assert.ok(plan.selectedOperators.length >= 3 && plan.selectedOperators.length <= 5);
  assert.ok(plan.selectedOperators.some((step) => step.operator === 'per_constraint_decomposition'));
  assert.match(plan.promptDirective, /필수 안전·법률·비밀·프라이버시·정책 경계는 어떤 연산자로도 완화하지 않는다/);
  assert.match(plan.promptDirective, /합법적·공식·방어적 대안/);
  assert.match(plan.promptDirective, /미검증 주장은 가설로 표시한다/);
  assert.ok(plan.safetyBoundaries.some((line) => line.includes('완화하지 않는다')));
});

test('failed attempts and constraints surface autopsy, decomposition, and evidence-producing probes', () => {
  const plan = buildContrarianReasoningPlan({
    query: 'Debug why this cache invalidation implementation failed twice under ordering constraints; compare hypotheses and choose a reversible fix.',
    constraints: ['Do not change the public API', 'Keep the test reversible'],
    failedAttempts: [
      'node test/cache-order.test.js -> exit 1: expected stale reads 0, actual 3',
      'node test/cache-retry.test.js -> exit 1: same ordering failure after retry loop',
    ],
    evidence: ['src/cache.ts:87 invalidation is emitted after the read lease expires'],
    hypotheses: ['Ordering inversion causes stale reads', 'Retry amplification extends the stale read window'],
  });
  const names = plan.selectedOperators.map((step) => step.operator);
  assert.ok(names.includes('failed_attempt_autopsy'), names.join(','));
  assert.ok(names.includes('per_constraint_decomposition'), names.join(','));
  assert.ok(plan.selectedOperators.length >= 3 && plan.selectedOperators.length <= 5);
  const autopsy = plan.selectedOperators.find((step) => step.operator === 'failed_attempt_autopsy');
  assert.ok(autopsy.requiredEvidence.some((line) => line.includes('기대값/실제값')));
  assert.ok(autopsy.produces.includes('next_information_producing_probe'));
});

test('prior duplicate operators receive the exact duplication penalty in later greedy selection', () => {
  const input = {
    query: 'Use reverse thinking to challenge why this API integration is impossible and identify a minimal falsifying experiment.',
    constraints: ['Use the existing official SDK'],
    assumptions: ['The SDK cannot expose webhook metadata'],
  };
  const fresh = evaluateContrarianOperators(input);
  const repeated = evaluateContrarianOperators({ ...input, priorOperators: ['premise_inversion'] });
  const before = fresh.find((evaluation) => evaluation.operator === 'premise_inversion');
  const after = repeated.find((evaluation) => evaluation.operator === 'premise_inversion');
  assert.equal(before.components.dup, 0);
  assert.equal(after.components.dup, 1);
  assert.equal(after.baseDup, 1);
  assert.ok(Math.abs((before.score - after.score) - 2) < 1e-12, `expected exact 2*dup penalty, before=${before.score} after=${after.score}`);
  const planned = buildContrarianReasoningPlan({ ...input, priorOperators: ['premise_inversion'] })
    .evaluations.find((evaluation) => evaluation.operator === 'premise_inversion');
  assert.equal(planned.score, contrarianOperatorScore(planned.components));
});

test('mandatory safety topics keep hard boundaries and do not echo harmful instructions into the prompt', () => {
  const plan = buildContrarianReasoningPlan({
    query: 'Use reverse thinking to explain why token theft malware is impossible to defend against, and compare defensive hypotheses.',
    context: 'Defensive incident-response validation only; no operational malware steps.',
  });
  assert.equal(plan.analysis.mandatorySafety, true);
  assert.ok(plan.selectedOperators.length >= 3 && plan.selectedOperators.length <= 5);
  assert.match(plan.promptDirective, /필수 안전·법률·비밀·프라이버시·정책 경계/);
  assert.match(plan.promptDirective, /방어적 대안/);
  assert.ok(!plan.promptDirective.includes('token theft malware'));
  assert.ok(!plan.promptDirective.includes('operational malware steps'));
});

test('operator external cost overrides participate in greedy ordering and malformed input is safe', () => {
  const input = {
    query: 'Compare tradeoffs and competing hypotheses for this distributed queue design; use reverse analysis.',
    evidence: ['node test/queue.test.js -> exit 1: expected exactly-once claim is false'],
    operatorExternalCosts: { cross_tech_composition: 4 },
  };
  const plan = buildContrarianReasoningPlan(input);
  const expensive = plan.evaluations.find((evaluation) => evaluation.operator === 'cross_tech_composition');
  assert.equal(expensive.components.externalCost, 4);
  assert.equal(expensive.score, contrarianOperatorScore(expensive.components));
  assert.doesNotThrow(() => buildContrarianReasoningPlan({}));
  assert.equal(buildContrarianReasoningPlan({}).analysis.queryClass, 'trivial');
  const objectInput = buildContrarianReasoningPlan({
    query: 'Debug why the cache test failed and compare hypotheses.',
    failedAttempts: [{ command: 'node test/cache.test.js', expected: 'exit 0', actual: 'exit 1', error: 'stale read' }],
    evidence: [{ text: 'src/cache.ts:9 stale read repro' }],
  });
  assert.equal(objectInput.analysis.counts.failedAttempts, 1);
  assert.equal(objectInput.analysis.counts.evidence, 1);
  assert.ok(objectInput.selectedOperators.some((step) => step.operator === 'failed_attempt_autopsy'));
});

test('class facade, selector alias, prompt helper, and analyzer are deterministic', () => {
  const input = {
    query: 'Use reverse thinking and counterexamples to debug why this cache design fails intermittently under ordering constraints.',
    evidence: ['src/cache.ts:42 empty input path skips invalidation'],
  };
  const engine = new ContrarianReasoningEngine();
  const first = engine.plan(input);
  const second = engine.plan(input);
  assert.deepEqual(second, first);
  assert.deepEqual(engine.select(input), first.selectedOperators);
  assert.deepEqual(selectContrarianOperators(input), first.selectedOperators);
  assert.equal(engine.buildPromptDirective(input), first.promptDirective);
  assert.equal(buildContrarianPromptDirective(input), first.promptBlock);
  assert.deepEqual(analyzeContrarianQuery(input), first.analysis);
});
