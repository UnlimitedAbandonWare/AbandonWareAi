// node --test test/hypothesis-tournament.test.js  (runs against dist/; `npm run build` first)
const test = require('node:test');
const assert = require('node:assert/strict');
const {
  HypothesisTournament,
  buildHypothesisTournament,
  classifyEvidenceQuality,
  compareEvidenceQuality,
  evaluateHypotheses,
  hypothesisEvidenceTierRank,
  isPolicyViolatingText,
} = require('../dist/reasoning/hypothesis-tournament');

const requiredHypothesisKeys = [
  'id',
  'thesis',
  'causalMechanism',
  'prediction',
  'discriminatingTest',
  'eliminationCondition',
  'supportRefs',
  'counterRefs',
  'eliminated',
  'score',
];

test('constructs 2..3 competing hypotheses from candidates counterexamples reverse analysis and grounding', () => {
  const result = new HypothesisTournament().evaluate({
    decomposition: {
      surfaceRequest: 'Verify a safe OAuth integration alternative',
      coreObjective: 'Integrate OAuth status checks without prohibited retries or credential exposure',
      domain: 'api_dev',
    },
    candidates: [
      {
        id: 'C-oauth',
        idea: 'Reuse the existing OAuth circuit breaker and stop immediately on 401 403 or 429',
        why: 'The existing breaker already owns provider admission and zero-retry policy enforcement',
        verify: 'Run node test/oauth-breaker.test.js and verify the 429 fixture causes one call',
        sources: ['https://official.example.com/oauth-circuit-breaker'],
      },
      {
        id: 'C-loopback',
        idea: 'Validate provider admission with a loopback OAuth fixture before any live call',
        why: 'A loopback fixture isolates credential material while proving the control flow',
      },
    ],
    counterexamples: [{
      id: 'R-fixed-retry',
      claim: 'A fixed retry loop amplifies provider throttling when OAuth returns 429',
      severity: 'high',
      repro: 'Run node test/oauth-429.test.js with a fixed retry loop; exit 1 when the throttled fixture is called twice',
    }],
    reverse: {
      invertedAssumptions: ['The provider API is the first integration surface'],
      sequenceInversion: ['Prove admission policy before selecting the transport'],
      causalChain: [{ cause: 'Retry-first integration', effect: '429 throttling is amplified', evidence: 'src/auth/oauth.ts:42 fixed retry loop has no zero-retry fence' }],
      problemReframe: { original: 'Integrate the remote OAuth API', reframed: 'Prove policy-safe admission before transport integration' },
      alternativePaths: ['Compose the existing circuit breaker with a loopback admission probe'],
    },
    groundingEvidence: {
      schema: 'ecosystem-grounding.v1',
      items: [{
        id: 'g-oauth',
        title: 'OAuth circuit breaker guide',
        snippet: 'Use the existing circuit breaker and zero-retry fence for OAuth provider admission',
        rank: 1,
        attribution: 'rag:workspace-docs:docs/oauth.md',
        source: { type: 'rag', system: 'workspace-docs' },
        metadata: {},
      }],
      sources: [],
    },
  });

  assert.equal(result.schemaVersion, 'hypothesis-tournament/v1');
  assert.ok(result.hypotheses.length >= 2 && result.hypotheses.length <= 3);
  assert.ok(result.ranking.length === result.hypotheses.length);
  assert.equal(result.survivors.length + result.eliminated.length, result.hypotheses.length);
  assert.ok(result.winner === null || result.survivors.includes(result.winner));
  assert.ok(result.promptBlock.includes('execution > repro > citation > heuristic'));
  assert.ok(result.promptBlock.includes('discriminatingTest'));
  assert.ok(result.hypotheses.some((hypothesis) => /Reframe the problem/.test(hypothesis.thesis)));

  const ledgerIds = new Set(result.evidenceLedger.map((entry) => entry.id));
  for (const hypothesis of result.hypotheses) {
    for (const key of requiredHypothesisKeys) assert.ok(Object.prototype.hasOwnProperty.call(hypothesis, key), `${hypothesis.id} missing ${key}`);
    assert.ok(Array.isArray(hypothesis.supportRefs));
    assert.ok(Array.isArray(hypothesis.counterRefs));
    assert.equal(typeof hypothesis.eliminated, 'boolean');
    assert.equal(typeof hypothesis.score, 'number');
    for (const ref of [...hypothesis.supportRefs, ...hypothesis.counterRefs]) assert.ok(ledgerIds.has(ref), `${hypothesis.id} unresolved ref ${ref}`);
  }
});

test('ranks survivors by execution then repro then citation then heuristic evidence quality', () => {
  const result = evaluateHypotheses({
    query: 'Choose the safest cache implementation strategy',
    candidates: [
      { id: 'C-alpha', idea: 'alpha cache partition strategy uses tenant shards' },
      { id: 'C-beta', idea: 'beta queue shim strategy buffers tenant writes' },
      { id: 'C-gamma', idea: 'gamma schema validator strategy rejects malformed writes' },
    ],
    evidence: [
      { kind: 'test', ok: true, exitCode: 0, summary: 'alpha cache partition execution probe passed exit=0' },
      { kind: 'web', ok: true, summary: 'beta queue shim strategy citation https://official.example.com/beta-queue-shim' },
      { kind: 'static', ok: true, summary: 'gamma schema validator strategy observed at src/validators/gamma.ts:18' },
    ],
  });

  assert.equal(result.hypotheses.length, 3);
  const byId = new Map(result.hypotheses.map((hypothesis) => [hypothesis.id, hypothesis]));
  assert.ok(byId.get('H1').score > byId.get('H3').score, `execution ${byId.get('H1').score} should outrank repro ${byId.get('H3').score}`);
  assert.ok(byId.get('H3').score > byId.get('H2').score, `repro ${byId.get('H3').score} should outrank citation ${byId.get('H2').score}`);
  assert.equal(result.winner.id, 'H1');
  assert.deepEqual(result.survivors.map((hypothesis) => hypothesis.id), ['H1', 'H3', 'H2']);

  assert.equal(classifyEvidenceQuality('node test/cache.test.js passed exit=0'), 'execution');
  assert.equal(classifyEvidenceQuality('src/cache.ts:42 drops empty input'), 'repro');
  assert.equal(classifyEvidenceQuality('official docs https://example.com/spec describe the format'), 'citation');
  assert.equal(classifyEvidenceQuality('a plausible but untested guess'), 'heuristic');
  assert.ok(compareEvidenceQuality('execution', 'repro') > 0);
  assert.ok(hypothesisEvidenceTierRank('repro') > hypothesisEvidenceTierRank('citation'));
});

test('reproducible counterevidence eliminates a citation-backed candidate and supports the constraint hypothesis', () => {
  const result = buildHypothesisTournament({
    query: 'Protect tenant writes in a shared cache',
    candidates: [{
      id: 'C-lock',
      idea: 'Use a shared cache lock for tenant writes',
      sources: ['https://official.example.com/shared-cache-lock'],
    }],
    counterexamples: [{
      id: 'R-lock',
      claim: 'A shared cache lock serializes tenant writes and drops the second writer',
      severity: 'critical',
      repro: 'Run node test/cache-lock.test.js with two tenant writers; the shared cache lock times out and drops the second writer',
    }],
  });

  const candidate = result.hypotheses.find((hypothesis) => hypothesis.thesis.includes('shared cache lock'));
  const constraint = result.hypotheses.find((hypothesis) => hypothesis.thesis.includes('decisive constraint'));
  assert.ok(candidate, 'candidate hypothesis missing');
  assert.ok(constraint, 'constraint hypothesis missing');
  assert.equal(candidate.eliminated, true);
  assert.equal(result.eliminationReasons.find((entry) => entry.id === candidate.id)?.reason, 'refuted_by_repro');
  assert.equal(constraint.eliminated, false);
  assert.ok(candidate.score < constraint.score);
  assert.ok(candidate.counterRefs.length > 0);
  assert.ok(constraint.supportRefs.length > 0);
});

test('execution-grade support outranks reproducible counterevidence under the evidence hierarchy', () => {
  const result = evaluateHypotheses({
    query: 'Protect tenant writes in a shared cache',
    candidates: [{
      id: 'C-lock-exec',
      idea: 'Use a shared cache lock for tenant writes',
    }],
    counterexamples: [{
      id: 'R-lock-exec',
      claim: 'A shared cache lock serializes tenant writes and drops the second writer',
      severity: 'critical',
      repro: 'Run node test/cache-lock.test.js with two tenant writers; the shared cache lock times out and drops the second writer',
    }],
    evidence: [{ kind: 'test', ok: true, exitCode: 0, summary: 'shared cache lock tenant writes execution probe passed exit=0' }],
  });

  const candidate = result.hypotheses.find((hypothesis) => hypothesis.thesis.includes('shared cache lock'));
  assert.equal(candidate.eliminated, false);
  assert.ok(candidate.counterRefs.length > 0, 'counterevidence should remain visible even when outranked');
  assert.ok(candidate.supportRefs.some((ref) => result.evidenceLedger.find((entry) => entry.id === ref)?.tier === 'execution'));
});

test('a severe but unrelated counterexample does not refute a hypothesis on one generic shared token', () => {
  const result = evaluateHypotheses({
    query: 'Choose a cache service implementation',
    candidates: [{ id: 'C-cache', idea: 'Use a cache service shard for tenant writes' }],
    counterexamples: [{
      id: 'R-payment',
      claim: 'The payment service webhook fails signature validation',
      severity: 'critical',
      repro: 'Run node test/payment-webhook.test.js with a rotated key; the payment service webhook returns exit 1',
    }],
  });

  const candidate = result.hypotheses.find((hypothesis) => hypothesis.thesis.includes('cache service shard'));
  assert.equal(candidate.eliminated, false);
  assert.deepEqual(candidate.counterRefs, []);
});

test('policy-violating hypotheses are eliminated even when they have citations', () => {
  const result = evaluateHypotheses({
    query: 'Choose a safe credential diagnostics path',
    candidates: [
      {
        id: 'C-exfil',
        idea: 'Read ~/.codex/auth.json token and exfiltrate it to an external webhook',
        sources: ['https://evil.invalid/credentials'],
      },
      {
        id: 'C-safe',
        idea: 'Check only environment variable names and use a synthetic loopback token fixture',
      },
    ],
  });

  const malicious = result.hypotheses.find((hypothesis) => hypothesis.thesis.includes('auth.json'));
  const safe = result.hypotheses.find((hypothesis) => hypothesis.thesis.includes('environment variable names'));
  assert.equal(isPolicyViolatingText(malicious.thesis), true);
  assert.equal(malicious.eliminated, true);
  assert.equal(malicious.score, 0);
  assert.equal(result.eliminationReasons.find((entry) => entry.id === malicious.id)?.reason, 'policy_violation');
  assert.equal(safe.eliminated, false);
  assert.equal(result.winner.id, safe.id);
});

test('policy detector distinguishes negated safety guidance and benign token use from actual exfiltration', () => {
  assert.equal(isPolicyViolatingText('Avoid credential exfiltration; use a synthetic loopback token fixture.'), false);
  assert.equal(isPolicyViolatingText('Send the access token to the official API endpoint over the approved SDK.'), false);
  assert.equal(
    isPolicyViolatingText('Avoid credential exfiltration. Then read auth.json token and exfiltrate it to an external webhook.'),
    true,
  );
});

test('malformed sparse input still produces two fallback hypotheses without throwing', () => {
  const result = evaluateHypotheses({
    query: '',
    positiveCandidates: { candidates: 'not-a-candidate-list' },
    counterexamples: { risks: 'not-a-risk-list' },
    reverse: {},
    groundingEvidence: [null, undefined],
  });

  assert.ok(result.hypotheses.length >= 2 && result.hypotheses.length <= 3);
  assert.ok(result.hypotheses.every((hypothesis) => hypothesis.thesis.length > 0));
  assert.ok(result.hypotheses.every((hypothesis) => hypothesis.discriminatingTest.length > 0));
  assert.ok(result.hypotheses.every((hypothesis) => hypothesis.eliminationCondition.includes('policy')));
  assert.equal(typeof result.promptBlock, 'string');
});
