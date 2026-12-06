// node --test test/arbiter.test.js  (runs against dist/; `npm run build` first)
// oa-02 lane: sol-01 ARCH-01/02/03 — arbiter evidence-interpretation verdicts.
const test = require('node:test');
const assert = require('node:assert');
const { ArbiterService } = require('../dist/arbiter/arbiter.service');

const arb = new ArbiterService();
const base = {
  iteration: 1, maxIterations: 3, acceptScore: 0.75,
  parseErrors: [], hasTest: false, evidence: [],
  pos: { candidates: [{ id: 'P1', idea: 'x' }] },
  neu: { chosen: ['P1'], plan: 'do x', files: [{ path: 'a', content: 'b' }] },
  neg: { risks: [] },
};
const J = (patch) => arb.judge({ ...base, ...patch });
const metaOf = (v) => v.rationale.find((r) => r.startsWith('meta:')) || '';

// --- ARCH-01: branch failure / parse error / finalVerify must never approve ---
test('arbiter oa-02: negative branch failure never approves', () => {
  const v = J({ neg: null, parseErrors: ['negative_parse:empty'] });
  assert.notStrictEqual(v.decision, 'accept');
});
test('arbiter oa-02: neutral parse error never approves even with green tests', () => {
  const v = J({ hasTest: true, neu: null, parseErrors: ['neutral_parse:bad json'],
    evidence: [{ kind: 'test', ok: true, exitCode: 0, summary: 'ok' }] });
  assert.notStrictEqual(v.decision, 'accept');
});
test('arbiter oa-02: finalVerify failure never approves', () => {
  const v = J({ finalVerify: { ok: false, parseError: 'sol_final_verify:empty' } });
  assert.notStrictEqual(v.decision, 'accept');
});
test('arbiter oa-02: finalVerify missing never approves', () => {
  const v = J({ finalVerify: null });
  assert.notStrictEqual(v.decision, 'accept');
});

// --- ARCH-02: addressedRisks self-declaration does not clear a re-raised critical risk ---
test('arbiter oa-02: re-raised critical risk stays blocked despite addressedRisks claim', () => {
  const v = J({ neu: { ...base.neu, addressedRisks: ['N1'] },
    neg: { risks: [{ id: 'N1', claim: 'sql injection persists', severity: 'critical',
      evidence: 'src/db/q.ts:88 string concat in query', repro: 'run seed.sql then query q=1 OR 1=1' }] } });
  assert.ok(v.confirmedRisks.includes('N1'));
  assert.notStrictEqual(v.decision, 'accept');
});

// --- ARCH-03: evidence quality gate (discount stays; vacuous strings get no veto) ---
test('arbiter oa-02: one-char evidence has no veto power', () => {
  const v = J({ neg: { risks: [{ id: 'N1', claim: 'x', severity: 'critical', evidence: 'x' }] } });
  assert.deepStrictEqual(v.confirmedRisks, []);
  assert.ok(v.discountedRisks.includes('N1'));
  assert.strictEqual(v.decision, 'accept');
});
test('arbiter oa-02: file:line evidence blocks', () => {
  const v = J({ neg: { risks: [{ id: 'N2', claim: 'accept ignores parse errors', severity: 'high',
    evidence: 'src/arbiter/arbiter.service.ts:53 decision path ignores parseErrors' }] } });
  assert.ok(v.confirmedRisks.includes('N2'));
  assert.notStrictEqual(v.decision, 'accept');
});

// --- meta: blockingCount / overGuard for next SOL-arbiter calibration ---
test('arbiter oa-02: verdict meta records blockingCount and overGuard', () => {
  const v = J({ neg: { risks: [
    { id: 'N1', claim: 'real', severity: 'critical', evidence: 'src/a.ts:1 broken invariant' },
    { id: 'N2', claim: 'vacuous veto', severity: 'high', evidence: 'no' },
    { id: 'N3', claim: 'minor', severity: 'low', evidence: null }] } });
  const m = metaOf(v);
  assert.ok(/blockingCount=1/.test(m), `meta line: ${m}`);
  assert.ok(/overGuard=1/.test(m), `meta line: ${m}`);
});

test('arbiter S3: malformed parsed branch shapes cannot approve or throw', () => {
  for (const patch of [
    { neg: {} }, { neg: { risks: 'unknown' } }, { neg: { risks: [null] } },
    { pos: { candidates: 'unknown' } },
    { neu: {}, hasTest: true, evidence: [{ kind: 'test', ok: true, exitCode: 0, summary: 'ok' }] },
  ]) {
    const v = J(patch);
    assert.notStrictEqual(v.decision, 'accept');
    assert.ok(v.failureCauses.some((c) => c.startsWith('branch_invalid:')));
  }
});

test('arbiter S3: supplied final verification requires an explicit successful outcome', () => {
  for (const finalVerify of [{}, { criticalIds: [] }]) {
    const v = J({ finalVerify });
    assert.notStrictEqual(v.decision, 'accept');
    assert.ok(v.failureCauses.some((c) => c.startsWith('final_verify_failed:')));
  }
  assert.strictEqual(J({ finalVerify: { ok: true } }).decision, 'accept');
});

test('arbiter S3: repeated placeholder reproduction text has no veto', () => {
  const v = J({ neg: { risks: [{ id: 'N-placeholder', claim: 'might fail', severity: 'critical',
    evidence: null, repro: 'unknown unknown' }] } });
  assert.strictEqual(v.decision, 'accept');
  assert.deepStrictEqual(v.discountedRisks, ['N-placeholder']);
});

test('arbiter S3: test exit failure cannot be hidden by ok=true', () => {
  const v = J({ hasTest: true, evidence: [{ kind: 'test', ok: true, exitCode: 1, summary: 'failed' }] });
  assert.notStrictEqual(v.decision, 'accept');
});

test('d10: lightweight lookups and Korean/English tradeoffs choose different axes', () => {
  const { selectAxes, selectAxisPlan } = require('../dist/branches/branches.service');
  for (const goal of ['안녕', 'What is HTTP 200?']) {
    assert.deepStrictEqual(selectAxes(goal), ['positive']);
    assert.strictEqual(selectAxisPlan(goal).modelTier, 'local');
  }
  for (const goal of ['캐시 설계의 트레이드오프와 대안을 비교해 줘.', 'Compare the tradeoffs and alternatives for cache design.']) {
    const plan = selectAxisPlan(goal);
    assert.deepStrictEqual(plan.axes, ['positive', 'negative', 'counterexample', 'alternative', 'synthesis']);
    assert.strictEqual(plan.modelTier, 'mid');
  }
  const failing = selectAxisPlan('The result is uncertain and ambiguous. Why does the cache still fail?', 2, 2);
  assert.deepStrictEqual(failing.axes, ['positive', 'negative', 'counterexample', 'reverse', 'causal', 'alternative', 'cross_verify', 'synthesis']);
  assert.strictEqual(failing.modelTier, 'high');
});

test('d10: repeated failure across distinct iterations marks verdict for problem redefinition', () => {
  const { failureReframeAssessment } = require('../dist/loop/ledger');
  const cause = 'test_failed:exit=1';
  const previous = [{ n: 1, verdict: { failureCauses: [cause, cause] } }];
  assert.strictEqual(failureReframeAssessment(previous).reframeRequired, false);
  const assessment = failureReframeAssessment(previous, [` ${cause.toUpperCase()} `]);
  assert.strictEqual(assessment.reframeRequired, true);
  assert.deepStrictEqual(assessment.occurrences, { [cause]: 2 });
  const v = J({ iteration: 2, priorIterations: previous, parseErrors: [cause] });
  assert.strictEqual(v.reframeRequired, true);
  assert.deepStrictEqual(v.repeatedFailureCauses, [cause]);
  assert.match(v.reframeGuidance.join(' '), /redefine the problem.*falsifiable check/i);
  assert.notStrictEqual(v.decision, 'accept');
});

test('d10: green executed tests outrank placeholder repro while invalid reverse and evidenced risks still block', () => {
  const green = { hasTest: true, evidence: [{ kind: 'test', ok: true, exitCode: 0, summary: 'fixture passed' }] };
  const invalid = J({ ...green, reverse: {} });
  assert.ok(invalid.failureCauses.includes('branch_invalid:reverse'));
  assert.notStrictEqual(invalid.decision, 'accept');
  const placeholder = { id: 'placeholder', claim: 'May drop a value', severity: 'critical', repro: 'unknown unknown' };
  const speculative = J({ ...green, neg: { risks: [placeholder] } });
  assert.strictEqual(speculative.decision, 'accept');
  assert.deepStrictEqual(speculative.discountedRisks, ['placeholder']);
  for (const risk of [
    { id: 'location', claim: 'Missing empty-input case', severity: 'high', evidence: 'src/cache.ts:42 ignores empty input' },
    { id: 'repro', claim: 'Cache drops empty input', severity: 'critical', repro: 'Run node test/cache.test.js with an empty input' },
  ]) {
    const v = J({ ...green, neg: { risks: [placeholder, risk] } });
    assert.deepStrictEqual(v.confirmedRisks, [risk.id]);
    assert.notStrictEqual(v.decision, 'accept');
  }
});
