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
