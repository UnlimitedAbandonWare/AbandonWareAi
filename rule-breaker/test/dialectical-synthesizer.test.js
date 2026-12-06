// node --test test/dialectical-synthesizer.test.js  (runs against dist/; `npm run build` first)
const test = require('node:test');
const assert = require('node:assert');
const {
  DIALECTICAL_PERSPECTIVES,
  DialecticalSynthesizer,
  buildDialecticalSynthesisBrief,
  crossCheckModelOutputs,
  dialecticalEvidenceTier,
  isConcreteAlternative,
  isEvidenceBackedRisk,
  normalizeModelOutput,
  organizeDialecticalPerspectives,
  rescueEvidenceBackedFindings,
  stanceOfText,
} = require('../dist/reasoning/dialectical-synthesizer');

const reverseFixture = {
  invertedAssumptions: ['Input is never empty'],
  sequenceInversion: ['Validate before writing'],
  causalChain: [{ cause: 'Empty input', effect: 'Rows are skipped', evidence: 'src/cache.ts:42 empty input path skips rows' }],
  problemReframe: { original: 'Increase retries', reframed: 'Preserve the empty-input invariant' },
  alternativePaths: ['Validate and persist an empty-input sentinel before queueing writes'],
};

const counterexampleFixture = {
  id: 'C-empty',
  condition: 'When input is empty the writer drops rows',
  consequence: 'the final answer is incomplete',
  severity: 'critical',
  repro: 'Run node test/cache.test.js with empty input',
};

test('dialectical organizer emits the six explicit perspectives in canonical order', () => {
  const sections = organizeDialecticalPerspectives({
    positive: { candidates: [{ id: 'P1', idea: 'Use a durable queue', sources: ['https://example.com/durable-queue'] }] },
    negative: { risks: [{ id: 'N1', claim: 'A queue write can be duplicated', severity: 'high', evidence: 'src/queue.ts:87 missing idempotency key' }] },
    counterexamples: [counterexampleFixture],
    reverse: reverseFixture,
    verification: [{ kind: 'test', ok: true, exitCode: 0, summary: 'node test/cache.test.js passed with empty input' }],
  });

  assert.deepStrictEqual(sections.map((section) => section.perspective), [...DIALECTICAL_PERSPECTIVES]);
  assert.strictEqual(sections.length, 6);
  const byName = Object.fromEntries(sections.map((section) => [section.perspective, section]));
  assert.strictEqual(byName.positive.items[0].id, 'P1');
  assert.strictEqual(byName.negative.items[0].id, 'N1');
  assert.match(byName.counterexample.items[0].text, /input is empty.*drops rows/);
  assert.ok(byName.alternative.items.some((item) => item.concrete && /empty-input sentinel/.test(item.text)));
  assert.ok(byName.verification.items.some((item) => item.verified && /passed with empty input/.test(item.text)));
});

test('single-model and multi-model cross-check finds verdict, counterexample, alternative, and verification contradictions', () => {
  const single = {
    answer: 'The cache fix passes and is safe.',
    counterexamples: [{ id: 'C-shared', claim: 'A shared lock can serialize writers', severity: 'high', evidence: 'src/cache.ts:10 shared lock ordering' }],
    alternatives: ['Use the existing retry queue'],
    evidence: [{ kind: 'test', ok: true, exitCode: 0, summary: 'node test/shared.test.js passed' }],
  };
  const multi = [{
    answer: 'The cache fix fails when input is empty and is unsafe.',
    counterexamples: [counterexampleFixture],
    alternatives: ['Validate and persist an empty-input sentinel before queueing writes'],
    evidence: [{ kind: 'test', ok: false, exitCode: 1, summary: 'node test/cache.test.js failed with empty input' }],
  }];

  const cross = crossCheckModelOutputs(single, multi);
  assert.ok(cross.hasContradictions);
  assert.ok(cross.directConflicts.some((item) => item.topic === 'verdict'));
  assert.ok(cross.missingInSingleModel.some((item) => item.topic === 'counterexample' && /empty/.test(item.multiModel)));
  assert.ok(cross.missingInSingleModel.some((item) => item.topic === 'alternative' && /empty-input sentinel/.test(item.multiModel)));
  assert.ok(cross.missingInSingleModel.some((item) => item.topic === 'verification' && /failed with empty input/.test(item.multiModel)));
  assert.ok(cross.contradictions.every((item) => item.resolution.length > 0));
});

test('synthesis brief rescues evidence-backed counterexamples and concrete alternatives without losing verified evidence', () => {
  const single = { answer: 'The cache fix passes and is safe.' };
  const multi = [{
    answer: 'The cache fix fails when input is empty and is unsafe.',
    counterexamples: [counterexampleFixture],
    reverse: reverseFixture,
    verification: [{ kind: 'test', ok: false, exitCode: 1, summary: 'node test/cache.test.js failed with empty input' }],
  }];
  const brief = buildDialecticalSynthesisBrief({
    goal: 'Preserve empty-input rows',
    counterexamples: [counterexampleFixture],
    reverse: reverseFixture,
    verification: [{ kind: 'test', ok: false, exitCode: 1, summary: 'node test/cache.test.js failed with empty input' }],
    singleModel: single,
    multiModel: multi,
  });

  assert.strictEqual(brief.schemaVersion, 'dialectical-synthesis/v1');
  assert.strictEqual(brief.perspectives.length, 6);
  assert.ok(brief.rescued.some((item) => item.kind === 'counterexample' && /drops rows/.test(item.text)));
  assert.ok(brief.rescued.some((item) => item.kind === 'alternative' && /empty-input sentinel/.test(item.text)));
  assert.ok(brief.verifiedEvidence.some((item) => /failed with empty input/.test(item.text)));
  assert.ok(brief.mustInclude.some((item) => /counterexample/.test(item) && /drops rows/.test(item)));
  assert.ok(brief.synthesis.items.some((item) => item.id === 'SYNTHESIS-GUARD'));
  assert.ok(brief.finalAnswerGuardrails.some((item) => /Do not drop verified evidence/.test(item)));
  for (const atom of brief.verifiedEvidence) assert.ok(brief.briefText.includes(atom.text), `brief lost ${atom.id}`);
  for (const heading of ['Positive', 'Negative', 'Counterexample', 'Alternative', 'Verification', 'Synthesis']) {
    assert.ok(brief.briefText.includes(`## ${['Positive', 'Negative', 'Counterexample', 'Alternative', 'Verification', 'Synthesis'].indexOf(heading) + 1}. ${heading}`));
  }
});

test('speculative counterexamples and vague alternatives are not rescued as evidence-backed findings', () => {
  const brief = buildDialecticalSynthesisBrief({
    counterexamples: [{ id: 'C-spec', claim: 'Maybe the cache fails in production', severity: 'critical', evidence: 'unverified speculation' }],
    alternatives: ['use a different approach'],
  });
  const rescued = rescueEvidenceBackedFindings(brief);
  assert.ok(!rescued.some((item) => item.kind === 'counterexample' && /Maybe the cache fails/.test(item.text)));
  assert.ok(!rescued.some((item) => item.kind === 'alternative' && /different approach/.test(item.text)));
  assert.strictEqual(isConcreteAlternative('use a different approach'), false);
  assert.strictEqual(isEvidenceBackedRisk({ id: 'C-spec', claim: 'Maybe the cache fails', severity: 'critical', evidence: 'unverified speculation' }), false);
});

test('branch-output shaped multi-model input is normalized across positive negative reverse and verification lanes', () => {
  const normalized = normalizeModelOutput({
    positive: { parsed: { candidates: [{ id: 'P1', idea: 'Partition writes by tenant', sources: ['https://example.com/partitioning'] }] } },
    negative: { parsed: { risks: [{ id: 'N1', claim: 'A hot tenant can monopolize the queue', severity: 'high', evidence: 'src/queue.ts:114 single FIFO consumer' }] } },
    reverse: { parsed: reverseFixture },
    verification: { evidence: [{ kind: 'test', ok: true, exitCode: 0, summary: 'node test/queue.test.js passed' }] },
  }, 'multi_model');

  assert.strictEqual(normalized.candidates[0].candidate.id, 'P1');
  assert.strictEqual(normalized.negativeRisks[0].risk.id, 'N1');
  assert.ok(normalized.alternatives.some((entry) => /empty-input sentinel/.test(entry.alternative.text)));
  assert.ok(normalized.evidence.some((atom) => atom.verified && /empty input path/.test(atom.text)));
  assert.ok(normalized.evidence.some((atom) => atom.tier === 'executed_test' && /queue\.test\.js passed/.test(atom.text)));
});

test('same output id with conflicting content is a direct contradiction and single/multi aliases are accepted', () => {
  const single = {
    counterexamples: [{ id: 'C1', claim: 'When one writer stalls the cache read succeeds', severity: 'high', evidence: 'src/cache.ts:10 single writer path' }],
  };
  const multi = {
    counterexamples: [{ id: 'C1', claim: 'When two writers race the cache read fails', severity: 'critical', evidence: 'src/cache.ts:20 concurrent writer path' }],
  };
  const cross = crossCheckModelOutputs(single, multi);
  assert.ok(cross.directConflicts.some((item) => item.topic === 'counterexample' && /C1/.test(item.summary)));
  const brief = buildDialecticalSynthesisBrief({ single, multi });
  assert.ok(brief.contradictions.some((item) => item.topic === 'counterexample' && item.kind === 'direct_conflict'));
});

test('small helpers expose evidence tiers stance and class facade', () => {
  assert.strictEqual(dialecticalEvidenceTier({ kind: 'test', ok: true, exitCode: 0, summary: 'node test/a.test.js passed' }), 'executed_test');
  assert.strictEqual(dialecticalEvidenceTier('src/cache.ts:42 empty input path skips rows'), 'reproducible_counterexample');
  assert.strictEqual(dialecticalEvidenceTier('According to official docs https://example.com/spec the format is stable'), 'sourced_claim');
  assert.strictEqual(dialecticalEvidenceTier('unknown'), 'speculation');
  assert.strictEqual(stanceOfText('The change passes and is safe'), 'affirmative');
  assert.strictEqual(stanceOfText('The change fails and is unsafe'), 'negative');
  const synthesizer = new DialecticalSynthesizer();
  const brief = synthesizer.synthesize({ counterexamples: [counterexampleFixture], reverse: reverseFixture });
  assert.strictEqual(brief.schemaVersion, 'dialectical-synthesis/v1');
  assert.deepStrictEqual(synthesizer.organize({}).map((section) => section.perspective), [...DIALECTICAL_PERSPECTIVES]);
});
