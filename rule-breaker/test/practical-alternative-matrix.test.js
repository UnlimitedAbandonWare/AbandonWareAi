// node --test test/practical-alternative-matrix.test.js  (runs against dist/; `npm run build` first)
const test = require('node:test');
const assert = require('node:assert/strict');
const {
  PRACTICAL_ALTERNATIVE_MATRIX_SCHEMA_VERSION,
  PracticalAlternativeMatrix,
  PracticalAlternativeMatrixService,
  AlternativeMatrixBuilder,
  buildPracticalAlternativeMatrix,
  synthesizePracticalAlternatives,
  buildPracticalAlternatives,
  formatPracticalAlternativeMatrixKorean,
} = require('../dist/reasoning/practical-alternative-matrix');

function richInput() {
  return {
    goal: 'Implement citation-aware retrieval without a parallel stack',
    testCommand: 'node --test rule-breaker/test/practical-alternative-matrix.test.js',
    survivingHypotheses: [
      {
        id: 'H-reuse-hybrid',
        idea: 'Reuse the existing hybrid retrieval seam and add a narrow citation contract test.',
        evidence: ['main/java/com/example/lms/service/rag/HybridRetriever.java:1 existing owner seam'],
      },
      {
        id: 'H-remediate-refusal',
        hypothesis: 'Replace the blanket refusal with an official-scope limited answer and a bounded mock contract probe.',
        evidenceRefs: ['official API contract fixture declares read-only metadata scope'],
      },
    ],
    ecosystemAdvice: {
      recommendations: [
        {
          capabilityId: 'hybrid-retriever-rag',
          name: 'Hybrid retrieval RAG owner',
          confidence: 0.86,
          firstStep: 'Inspect HybridRetriever and extend the narrowest citation-aware retrieval path.',
          reusePlan: ['Reuse the handler chain', 'Add one focused contract test'],
          entryPoints: [{ type: 'java-class', name: 'HybridRetriever', reference: 'main/java/com/example/lms/service/rag/HybridRetriever.java', usage: 'owner seam' }],
          cautions: ['Do not bypass citation persistence or create a second retrieval stack.'],
          reasons: ['hybrid retrieval exact phrase match'],
        },
        {
          capabilityId: 'rule-breaker-mcp-stdio',
          name: 'Rule Breaker MCP stdio bridge',
          confidence: 0.72,
          firstStep: 'Use rb_run and rb_get only when MCP automation is part of the goal.',
          reusePlan: ['Confirm registered tool schemas before adding automation'],
          entryPoints: [{ type: 'mcp-tool', name: 'rb_run', reference: 'rb_run', usage: 'submit run' }],
          cautions: ['No 401/403/429 retries.'],
          reasons: ['mcp automation match'],
        },
      ],
    },
    refusalAnalysis: {
      verdict: 'over_conservative_refusal',
      domains: ['api_sdk_mcp'],
      factsToVerify: ['whether the official API exposes a read-only metadata endpoint'],
      separationRequirements: ['separate restricted API scope from lawful official alternatives'],
      recoverySteps: ['Build a redacted fixture and mock contract test before asking for broader scope.'],
      contrarianAlternatives: ['Invert the integration path: validate a read-only official metadata contract first.'],
      remediationPrompt: {
        hardBoundaries: ['Do not evade authorization, payment, platform, or terms-of-service controls.'],
        outputContract: ['restricted_part:', 'lawful_official_alternative:', 'final_answer:'],
      },
      checklists: [{
        id: 'api-sdk-mcp:minimum-scope',
        question: 'What is the minimum official scope?',
        evidenceRequired: ['official documentation or a redacted error payload'],
        separationRequired: ['permission_or_capability_gap vs impossible_task'],
        officialAlternatives: ['use an exported fixture or official sandbox'],
      }],
    },
  };
}

test('practical alternative matrix synthesizes 2..4 complete actionable alternatives', () => {
  const matrix = buildPracticalAlternativeMatrix(richInput());
  assert.equal(matrix.schemaVersion, PRACTICAL_ALTERNATIVE_MATRIX_SCHEMA_VERSION);
  assert.ok(matrix.alternatives.length >= 2, 'at least two alternatives');
  assert.ok(matrix.alternatives.length <= 4, 'at most four alternatives');
  assert.equal(matrix.inputCoverage.survivingHypotheses, 2);
  assert.equal(matrix.inputCoverage.ecosystemRecommendations, 2);
  assert.ok(matrix.inputCoverage.remediationPlaybookSignals >= 5);

  for (const alternative of matrix.alternatives) {
    for (const kind of ['technical', 'auth', 'policy', 'env']) {
      assert.ok(Array.isArray(alternative.preconditions[kind]), `${alternative.id}.${kind} is an array`);
      assert.ok(alternative.preconditions[kind].length > 0, `${alternative.id}.${kind} must be explicit`);
    }
    assert.ok(alternative.actionPlan.length >= 5, 'step-by-step action plan');
    assert.ok(alternative.actionPlan.every((step) => step.order && step.action && step.verification && step.rollback));
    assert.ok(alternative.pros.length > 0);
    assert.ok(alternative.cons.length > 0);
    assert.ok(alternative.failureConditions.length > 0);
    assert.ok(alternative.abortConditions.length > 0);
    assert.ok(alternative.promptKo.includes('전제:'));
    assert.ok(alternative.promptKo.includes('중단:'));
  }
});

test('matrix carries hypothesis, ecosystem, and remediation evidence into source-shaped plans', () => {
  const matrix = buildPracticalAlternativeMatrix(richInput());
  const serialized = JSON.stringify(matrix.alternatives);
  assert.match(serialized, /HybridRetriever/);
  assert.match(serialized, /hybrid-retriever-rag/);
  assert.match(serialized, /read-only metadata endpoint|minimum official scope/);
  assert.match(serialized, /401, 403, or 429/);
  const withHypothesis = matrix.alternatives.find((item) => item.sourceRefs.hypothesisRefs.some((ref) => /H-reuse-hybrid/.test(ref)));
  assert.ok(withHypothesis, 'surviving hypothesis source reference is preserved');
  assert.ok(withHypothesis.evidenceRefs.some((ref) => /HybridRetriever\.java/.test(ref)));
  assert.ok(withHypothesis.recommendedTools.some((tool) => tool.capabilityId === 'hybrid-retriever-rag'));
  assert.ok(matrix.selectedAlternativeIds.length >= 1);
  assert.ok(matrix.recommendedAlternativeId);
});

test('Korean matrix prompt is compact, bounded, and includes the required decision fields', () => {
  const matrix = buildPracticalAlternativeMatrix(richInput(), { maxPromptChars: 1800 });
  assert.ok(matrix.promptKo.length <= 1800);
  for (const required of ['실행 대안 매트릭스', '목표:', '전제:', '실행:', '장점:', '비용:', '실패:', '중단:']) {
    assert.ok(matrix.promptKo.includes(required), `missing ${required}`);
  }
  const again = formatPracticalAlternativeMatrixKorean(matrix, { maxChars: 900 });
  assert.ok(again.length <= 900);
  assert.ok(again.includes('실행 대안 매트릭스'));
});

test('empty or partial input still returns two low-information fallback alternatives without inventing proof', () => {
  const matrix = buildPracticalAlternativeMatrix({ goal: 'Unspecified integration' });
  assert.equal(matrix.alternatives.length, 2);
  assert.equal(matrix.inputCoverage.fallbackAlternatives, 2);
  assert.equal(matrix.insufficientEvidence, true);
  assert.ok(matrix.warnings.some((warning) => /fallback/.test(warning)));
  assert.ok(matrix.alternatives.every((alternative) => alternative.fallback));
  assert.ok(matrix.alternatives.every((alternative) => alternative.confidence < 0.5));
  assert.ok(matrix.alternatives.every((alternative) => alternative.abortConditions.some((condition) => /secrets|401, 403, or 429/.test(condition))));
});

test('tournament-shaped surviving hypotheses carry thesis, discriminating tests, and elimination conditions', () => {
  const matrix = buildPracticalAlternativeMatrix({
    goal: 'Diagnose distributed cache stale reads',
    survivingHypotheses: [
      {
        id: 'H-ordering',
        thesis: 'Ordering inversion causes stale reads.',
        causalMechanism: 'The invalidation is emitted after the replica read window opens.',
        prediction: 'Reordering invalidation before the read window removes the stale-read fixture failure.',
        discriminatingTest: 'node --test test/cache-order.test.js',
        eliminationCondition: 'the stale-read fixture still fails after invalidation ordering is corrected',
        supportRefs: ['src/cache.ts:42 invalidation is emitted after the replica read window opens'],
        counterRefs: ['clock skew remains a secondary unverified hypothesis'],
        eliminated: false,
        score: 0.82,
      },
      {
        id: 'H-eliminated',
        thesis: 'A policy-violating credential copy explains the failure.',
        eliminated: true,
      },
    ],
  });
  assert.equal(matrix.inputCoverage.survivingHypotheses, 1, 'eliminated hypotheses must not survive');
  const alternative = matrix.alternatives.find((item) => item.sourceKind === 'hypothesis');
  assert.ok(alternative, 'expected one tournament-backed alternative');
  assert.match(alternative.hypothesis, /Ordering inversion causes stale reads/);
  assert.match(alternative.hypothesis, /Causal mechanism:/);
  assert.match(alternative.hypothesis, /Prediction:/);
  assert.ok(alternative.evidenceRefs.some((ref) => /src\/cache\.ts:42/.test(ref)));
  assert.ok(alternative.evidenceRefs.some((ref) => /^counter: /.test(ref)));
  assert.match(JSON.stringify(alternative.actionPlan), /cache-order\.test\.js/);
  assert.ok(alternative.failureConditions.some((condition) => /stale-read fixture still fails/.test(condition)));
});

test('secret-shaped input is redacted before alternatives and Korean prompts are formatted', () => {
  const matrix = buildPracticalAlternativeMatrix({
    goal: 'Redaction check',
    survivingHypotheses: ['Use a redacted mock credential fixture token=placeholder and Bearer placeholder before any official contract probe.'],
  });
  const serialized = JSON.stringify(matrix);
  assert.equal(serialized.includes('token=placeholder'), false);
  assert.equal(serialized.includes('Bearer placeholder'), false);
  assert.ok(serialized.includes('[REDACTED]') || serialized.includes('[REDACTED_KEY]'));
});

test('builder is deterministic, bounded at four, and exposes class plus compatibility aliases', () => {
  const input = richInput();
  input.survivingHypotheses = input.survivingHypotheses.concat([
    { id: 'H3', idea: 'Validate the smallest read-only official sandbox path before implementation.' },
    { id: 'H4', idea: 'Record the exact failure artifact and stop if ownership is unproven.' },
    { id: 'H5', idea: 'A fifth duplicate-looking path must be bounded out of the matrix.' },
  ]);
  const first = buildPracticalAlternativeMatrix(input);
  const second = buildPracticalAlternativeMatrix(input);
  assert.deepEqual(second, first);
  assert.ok(first.alternatives.length <= 4);
  assert.equal(synthesizePracticalAlternatives, buildPracticalAlternativeMatrix);
  assert.equal(buildPracticalAlternatives, buildPracticalAlternativeMatrix);
  assert.equal(PracticalAlternativeMatrixService, PracticalAlternativeMatrix);
  assert.equal(AlternativeMatrixBuilder, PracticalAlternativeMatrix);
  const builder = new PracticalAlternativeMatrix();
  const built = builder.synthesize(richInput());
  assert.equal(built.schemaVersion, PRACTICAL_ALTERNATIVE_MATRIX_SCHEMA_VERSION);
  assert.ok(builder.formatKorean(built, 700).length <= 700);
});
