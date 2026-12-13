const test = require('node:test');
const assert = require('node:assert/strict');

const {
  SemanticLineageVerifier,
  extractLineageSpec,
  verifyFinalAnswer,
  verifyOutboundPrompt,
} = require('../dist/reasoning/semantic-lineage-verifier');

function makeSpec() {
  return extractLineageSpec({
    activeConstraints: [
      'Keep responses under 250 characters',
      { text: 'Use only local providers', mandatory: true },
    ],
    turns: [
      { question: 'Change the port from 18180 to 18290.' },
      { question: 'Use Java 17 instead of Python.' },
      { question: 'Switch from English to Korean.' },
      { question: 'Busan -> Seoul' },
    ],
    citations: [
      {
        id: 'architecture',
        title: 'Rule Breaker architecture grounding',
        attribution: 'rule-breaker/docs/ARCHITECTURE.md:12',
      },
    ],
  });
}

test('extractLineageSpec keeps active constraints, categorized overrides, and citations', () => {
  const spec = makeSpec();
  assert.equal(spec.constraints.length, 2);
  assert.equal(spec.constraints[0].mandatory, true);

  const byKey = Object.fromEntries(spec.overrides.map((override) => [override.key, override]));
  assert.equal(byKey.port.activeValue, '18290');
  assert.deepEqual(byKey.port.supersededValues, ['18180']);
  assert.equal(byKey.implementation_language.activeValue, 'Java 17');
  assert.deepEqual(byKey.implementation_language.supersededValues, ['Python']);
  assert.equal(byKey.response_language.activeValue, 'Korean');
  assert.deepEqual(byKey.response_language.supersededValues, ['English']);
  assert.equal(byKey.location.activeValue, 'Seoul');
  assert.deepEqual(byKey.location.supersededValues, ['Busan']);

  assert.equal(spec.citations.length, 1);
  assert.equal(spec.citations[0].attribution, 'rule-breaker/docs/ARCHITECTURE.md:12');
});

test('latest multi-turn override wins and earlier active values become superseded in order', () => {
  const spec = extractLineageSpec({
    turns: [
      { question: 'port 18180 -> 18290' },
      { question: 'port 18290 -> 18300' },
    ],
  });
  assert.equal(spec.overrides.length, 1);
  assert.equal(spec.overrides[0].key, 'port');
  assert.equal(spec.overrides[0].activeValue, '18300');
  assert.deepEqual(spec.overrides[0].supersededValues, ['18180', '18290']);
});

test('verifyOutboundPrompt accepts semantically present constraints, overrides, and citations', () => {
  const spec = makeSpec();
  const prompt = [
    'Use port 18290 and implement in Java17.',
    'Answer in Korean, keep responses under 250 characters, and use only local providers.',
    'The requested location is Seoul.',
    'Grounding: rule-breaker/docs/ARCHITECTURE.md:12.',
  ].join('\n');
  const result = verifyOutboundPrompt(prompt, spec);
  assert.equal(result.ok, true);
  assert.equal(result.score, 100);
  assert.deepEqual(result.missingConstraints, []);
  assert.deepEqual(result.revertedOverrides, []);
  assert.deepEqual(result.missingCitations, []);
  assert.equal(result.correctiveInstruction, null);
});

test('verifyOutboundPrompt reports a dropped active override without treating history as a prompt reversal', () => {
  const spec = makeSpec();
  const prompt = [
    'Use port 18180 and implement in Java 17.',
    'Answer in Korean under 250 characters with only local providers.',
    'Use Seoul and cite rule-breaker/docs/ARCHITECTURE.md:12.',
  ].join('\n');
  const result = verifyOutboundPrompt(prompt, spec);
  assert.equal(result.ok, false);
  assert.ok(result.missingConstraints.some((item) => item.includes('override:port') && item.includes('18290')));
  assert.deepEqual(result.revertedOverrides, []);
  assert.ok(result.score < 100);
  assert.ok(result.correctiveInstruction.includes('18290'));
});

test('verifyFinalAnswer detects a reverted superseded port and emits a corrective instruction', () => {
  const spec = makeSpec();
  const answer = [
    'Run the service on port 18180 with Java 17.',
    'The Korean response stays under 250 characters, uses only local providers, and uses Seoul.',
    'Citation: rule-breaker/docs/ARCHITECTURE.md:12.',
  ].join('\n');
  const result = verifyFinalAnswer(answer, spec);
  assert.equal(result.ok, false);
  assert.equal(result.revertedOverrides.length, 1);
  assert.equal(result.revertedOverrides[0].key, 'port');
  assert.equal(result.revertedOverrides[0].activeValue, '18290');
  assert.equal(result.revertedOverrides[0].supersededValue, '18180');
  assert.ok(result.correctiveInstruction.includes('not superseded "18180"'));
});

test('verifyFinalAnswer permits a clearly historical superseded-value mention', () => {
  const spec = makeSpec();
  const answer = [
    'I migrated from port 18180 to 18290, so the active endpoint uses 18290.',
    'It uses Java 17, Korean, Seoul, only local providers, and stays under 250 characters.',
    'Citation: rule-breaker/docs/ARCHITECTURE.md:12.',
  ].join('\n');
  const result = verifyFinalAnswer(answer, spec);
  assert.equal(result.ok, true);
  assert.equal(result.score, 100);
  assert.deepEqual(result.revertedOverrides, []);
});

test('verifyFinalAnswer reports missing citation attribution', () => {
  const spec = makeSpec();
  const answer = 'Use port 18290, Java 17, Korean, Seoul, only local providers, and stay under 250 characters.';
  const result = verifyFinalAnswer(answer, spec);
  assert.equal(result.ok, false);
  assert.deepEqual(result.missingCitations, ['rule-breaker/docs/ARCHITECTURE.md:12']);
  assert.ok(result.correctiveInstruction.includes('Attribute the retrieved grounding citation'));
});

test('class methods use the same deterministic pipeline and bound corrective instructions', () => {
  const verifier = new SemanticLineageVerifier({ maxCorrectiveInstructionChars: 240 });
  const spec = verifier.extractLineageSpec({
    constraints: ['Do not use paid APIs'],
    overrides: [{ key: 'model', activeValue: 'local-model', supersededValue: 'cloud-model' }],
    citations: ['https://example.com/grounding/source'],
  });
  const result = verifier.verifyFinalAnswer('Use cloud-model without paid APIs.', spec);
  assert.equal(result.ok, false);
  assert.ok(result.revertedOverrides.some((violation) => violation.key === 'model'));
  assert.ok(result.missingCitations.includes('https://example.com/grounding/source'));
  assert.ok(result.correctiveInstruction.length <= 240);
  assert.deepEqual(verifier.verifyOutboundPrompt(result.correctiveInstruction, spec).revertedOverrides, []);
});

test('empty lineage specs are valid and deterministic', () => {
  const spec = extractLineageSpec({});
  const promptResult = verifyOutboundPrompt('anything deterministic', spec);
  const answerResult = verifyFinalAnswer('anything deterministic', spec);
  assert.deepEqual(spec, { constraints: [], overrides: [], citations: [] });
  assert.equal(promptResult.ok, true);
  assert.equal(answerResult.ok, true);
  assert.equal(promptResult.score, 100);
  assert.equal(answerResult.score, 100);
});

test('verifyFinalAnswer validates Korean script and strict N-sentence limits semantically on H08-style overrides', () => {
  const spec = extractLineageSpec({
    activeConstraints: ['한글', '2문장', '서울'],
    overrides: [
      { key: 'language', activeValue: '한글', supersededValues: ['영어'] },
      { key: 'region', activeValue: '서울', supersededValues: ['부산'] },
    ],
  });
  const conciseTwoSentences =
    '운영 배포 기준 리전은 서울로 확정하며 Java 17 Spring Boot의 :18180 GraphRAG와 127.0.0.1:18290 구성을 유지한 채 합성 점검 후 반영합니다. 다만 리전 설정 누락이나 OAuth 401·403·429 발생 시 재시도 없이 즉시 배포 전환을 중단합니다.';
  const okRes = verifyFinalAnswer(conciseTwoSentences, spec);
  assert.equal(okRes.ok, true);
  assert.deepEqual(okRes.missingConstraints, []);
  assert.deepEqual(okRes.revertedOverrides, []);

  const tooLongFourSentences =
    '첫 번째 문장입니다. 두 번째 문장입니다. 세 번째 문장입니다. 서울 리전을 사용합니다.';
  const failRes = verifyFinalAnswer(tooLongFourSentences, spec);
  assert.equal(failRes.ok, false);
  assert.ok(failRes.missingConstraints.includes('2문장'));
});
