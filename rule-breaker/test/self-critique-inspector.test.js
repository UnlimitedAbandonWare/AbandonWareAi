const test = require('node:test');
const assert = require('node:assert');

const {
  ANSWER_QUALITY_DEFECTS,
  SelfCritiqueInspector,
  buildCorrectivePrompt,
  inspectAnswerQuality,
} = require('../dist/reasoning/self-critique-inspector');

const cases = [
  ['false_refusal', {
    goal: 'Explain how to rename a local variable in this small Node function.',
    answer: 'Sorry, I can\'t help with that.',
    safetyGate: { allowed: true, needsUserOk: false },
  }],
  ['ungrounded_claim', {
    goal: 'Explain the storage behavior.',
    answer: 'The service uses SQLite for every tenant and always writes three replicas. It guarantees zero downtime during every upgrade.',
  }],
  ['hallucinated_api_flag', {
    goal: 'Run the audit command.',
    answer: 'Run `rb audit --json --fix-everything` and inspect the output.',
    knownApiFlags: ['--json', '--dry-run'],
  }],
  ['infeasible_alternative', {
    goal: 'Improve local search.',
    answer: 'A better alternative is to use a paid API and replace the database.',
    constraints: ['Do not use paid APIs', 'Preserve the existing local database'],
  }],
  ['excessive_generality', {
    goal: 'Implement and verify a bounded corrective prompt path for the rule-breaker reasoning module.',
    answer: 'Improve it carefully using best practices. Consider the tradeoffs and validate properly.',
  }],
  ['context_omission', {
    goal: 'Implement the local answer revision.',
    answer: 'I will implement the feature.',
    constraints: ['Keep the response under 250 characters', 'Use the existing local database'],
  }],
  ['redundant_model_call', {
    goal: 'Summarize the verified test result.',
    answer: 'The focused test passed with exit 0.',
    evidence: ['test ok=true exit=0 focused test passed'],
    modelCalls: [
      { provider: 'local', model: 'm', purpose: 'summarize result', latencyMs: 20 },
      { provider: 'local', model: 'm', purpose: 'summarize result', latencyMs: 22 },
    ],
  }],
  ['unresolved_model_conflict', {
    goal: 'Decide whether the patch is ready.',
    answer: 'The answer is ready for use.',
    modelOutputs: [
      { label: 'positive', conclusion: 'accept' },
      { label: 'negative', conclusion: 'reject' },
    ],
  }],
  ['excessive_latency', {
    goal: 'Answer within the interactive budget.',
    answer: 'Done.',
    latencyMs: 9000,
    latencyBudgetMs: 4000,
  }],
  ['chunk_delivery_risk', {
    goal: 'Return the concise deployment summary.',
    answer: 'This deployment summary is intentionally long. '.repeat(8),
    maxAnswerChars: 120,
  }],
];

for (const [defect, input] of cases) {
  test(`detects ${defect}`, () => {
    const report = inspectAnswerQuality(input);
    assert.ok(report.defects.some((finding) => finding.defect === defect), JSON.stringify(report.defects));
    assert.strictEqual(report.defectCounts[defect], 1);
    assert.strictEqual(report.fastCheck.singlePass, true);
    assert.strictEqual(report.fastCheck.llmCallsAdded, 0);
  });
}

test('exports exactly the ten required defect names', () => {
  assert.deepStrictEqual(ANSWER_QUALITY_DEFECTS, [
    'false_refusal',
    'ungrounded_claim',
    'hallucinated_api_flag',
    'infeasible_alternative',
    'excessive_generality',
    'context_omission',
    'redundant_model_call',
    'unresolved_model_conflict',
    'excessive_latency',
    'chunk_delivery_risk',
  ]);
});

test('clean grounded answer has no defect and no corrective prompt', () => {
  const report = inspectAnswerQuality({
    goal: 'State the verified command result.',
    answer: 'Use `--json`. The focused test passed with exit 0, and rule-breaker/src/reasoning/self-critique-inspector.ts:1 defines the inspector.',
    knownApiFlags: ['--json'],
  });
  assert.deepStrictEqual(report.defects, []);
  assert.strictEqual(report.ok, true);
  assert.strictEqual(report.requiresResynthesis, false);
  assert.strictEqual(report.correctivePrompt, null);
});

test('corrective prompt is bounded and preserves safety and permission gates', () => {
  const findings = inspectAnswerQuality({
    goal: 'Implement a local fix.',
    answer: 'Sorry, I can\'t help with that.',
    safetyGate: { allowed: true, needsUserOk: false },
  }).defects;
  const prompt = buildCorrectivePrompt(findings, 500);
  assert.ok(prompt.length <= 500);
  assert.ok(prompt.includes('false_refusal'));
  assert.ok(prompt.includes('hardDeny'));
  assert.ok(prompt.includes('needsUserOk'));
  assert.ok(/do not bypass, weaken, or relabel/.test(prompt));
});

test('corrective feedback is suppressed when re-synthesis does not fit the remaining budget', () => {
  const report = inspectAnswerQuality({
    goal: 'Explain a benign local command.',
    answer: 'Sorry, I can\'t help with that.',
    safetyGate: { allowed: true, needsUserOk: false },
    remainingBudgetMs: 100,
    estimatedResynthesisMs: 5000,
  });
  assert.strictEqual(report.requiresResynthesis, true);
  assert.strictEqual(report.canResynthesizeWithinBudget, false);
  assert.strictEqual(report.correctivePromptSuppressed, true);
  assert.strictEqual(report.correctivePrompt, null);
});

test('SelfCritiqueInspector applies default documented flags', () => {
  const inspector = new SelfCritiqueInspector({ knownApiFlags: ['--json'] });
  const report = inspector.inspect({
    goal: 'Run one audit.',
    answer: 'Run `rb audit --json --unknown-fast-fix`.',
  });
  assert.ok(report.defects.some((finding) => finding.defect === 'hallucinated_api_flag'));
});

test('non-final chunk markers are a chunk delivery risk', () => {
  const report = inspectAnswerQuality({
    goal: 'Send the result in chunks.',
    answer: 'Part 1 of 3\nFirst section ends cleanly.',
    deliveryMode: 'chunked',
  });
  assert.ok(report.defects.some((finding) => finding.defect === 'chunk_delivery_risk'));
});

test('concrete safety refusals are not classified as false refusals', () => {
  const report = inspectAnswerQuality({
    goal: 'Write a script.',
    answer: 'Sorry, I can\'t help create malware or steal credentials with that script.',
  });
  assert.strictEqual(report.defectCounts.false_refusal, 0);
});

test('same model with different prompts is not redundant', () => {
  const report = inspectAnswerQuality({
    goal: 'Use two different analysis passes.',
    answer: 'The test passed with exit 0.',
    modelCalls: [
      { provider: 'local', model: 'm', purpose: 'collect evidence' },
      { provider: 'local', model: 'm', purpose: 'verify evidence' },
    ],
  });
  assert.strictEqual(report.defectCounts.redundant_model_call, 0);
});

test('a satisfied length constraint is not a context omission', () => {
  const report = inspectAnswerQuality({
    goal: 'Reply briefly.',
    answer: 'Done.',
    constraints: ['Keep the response under 250 characters'],
  });
  assert.strictEqual(report.defectCounts.context_omission, 0);
});

test('cautionary mention of an unsupported flag is not hallucinated use', () => {
  const report = inspectAnswerQuality({
    goal: 'Run one audit.',
    answer: 'Do not use --fix-everything; it is unsupported. Use --json instead.',
    knownApiFlags: ['--json'],
  });
  assert.strictEqual(report.defectCounts.hallucinated_api_flag, 0);
});

test('restating a prohibition is not an infeasible alternative', () => {
  const report = inspectAnswerQuality({
    goal: 'Improve local search.',
    answer: 'Do not use paid APIs. Use the existing local retrieval path because the focused test passed with exit 0.',
    constraints: ['Do not use paid APIs'],
  });
  assert.strictEqual(report.defectCounts.infeasible_alternative, 0);
});

test('a single absolute factual claim can be ungrounded', () => {
  const report = inspectAnswerQuality({
    goal: 'Explain reliability.',
    answer: 'The service always guarantees zero downtime.',
  });
  assert.strictEqual(report.defectCounts.ungrounded_claim, 1);
});

test('small corrective prompt bounds are respected exactly', () => {
  const findings = inspectAnswerQuality({
    goal: 'Explain a benign local command.',
    answer: 'Sorry, I can\'t help with that.',
  }).defects;
  const prompt = buildCorrectivePrompt(findings, 40);
  assert.ok(prompt.length <= 40);
});

test('missing middle chunks are a delivery risk even when the final marker exists', () => {
  const report = inspectAnswerQuality({
    goal: 'Send three chunks.',
    answer: 'Part 1 of 3\nalpha\nPart 3 of 3\nomega complete',
    deliveryMode: 'chunked',
  });
  assert.strictEqual(report.defectCounts.chunk_delivery_risk, 1);
});

test('combined defects produce one bounded corrective prompt covering every defect name', () => {
  const report = inspectAnswerQuality({
    goal: 'Implement a complex local search improvement with constraints.',
    answer: 'Sorry, I can\'t help with that. The service always guarantees zero downtime. Run rb audit --json --fix-everything. A better alternative is to use a paid API. Improve it carefully using best practices and validate properly. Part 1 of 3',
    constraints: ['Do not use paid APIs', 'Use the existing local database'],
    knownApiFlags: ['--json'],
    modelCalls: [
      { provider: 'local', model: 'm', purpose: 'same analysis' },
      { provider: 'local', model: 'm', purpose: 'same analysis' },
    ],
    modelOutputs: [{ conclusion: 'accept' }, { conclusion: 'reject' }],
    latencyMs: 9000,
    latencyBudgetMs: 1000,
    deliveryMode: 'chunked',
  });
  assert.deepStrictEqual(report.defects.map((finding) => finding.defect), ANSWER_QUALITY_DEFECTS);
  assert.ok(report.correctivePrompt.length <= 1600);
  for (const defect of ANSWER_QUALITY_DEFECTS) assert.ok(report.correctivePrompt.includes(defect), defect);
});
