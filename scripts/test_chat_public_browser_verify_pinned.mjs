import assert from 'node:assert/strict';
import { test } from 'node:test';
import { evaluateAnswerObligations, pinnedCaseVerdict, pinnedNormalQuality, visibleAnswerText } from './chat_public_browser_verify.mjs';

const question = '서울특별시를 수도로 두고 있는 나라는 어디인가요? 근거가 있으면 같이 알려 주세요.';
const correct = '서울특별시는 대한민국의 수도입니다.';
const guidanceOnly = '1차 출처를 확보하지 못해 답변을 보류합니다.';

const normal = {
  http: 200,
  answerLength: 18,
  visibleLength: 18,
  modelObserved: true,
  held: false,
  uncertainty: false,
  visibleUncertainty: false,
  evidenceCount: 0,
  evidenceIds: [],
  visibleEvidence: 0,
  releaseStatus: 'VERIFIED',
  reason: 'verification_accepted',
  memoryAllowed: false,
};

test('pinned normal passes with the correct answer on both wires and the current visible body', () => {
  const quality = pinnedNormalQuality(question, '**대한민국**입니다.', correct, '대한민국');
  assert.equal(pinnedCaseVerdict('normal', normal, normal, quality), 'PASS');
});

test('pinned normal rejects unverified guidance without an answer', () => {
  const guidance = { ...normal, releaseStatus: 'UNVERIFIED', reason: 'verification_insufficient_guidance' };
  const quality = pinnedNormalQuality(question, guidanceOnly, guidanceOnly, guidanceOnly);
  assert.equal(pinnedCaseVerdict('normal', guidance, guidance, quality), 'FAIL');
});

test('pinned normal rejects a status message replacing the correct visible answer', () => {
  const quality = pinnedNormalQuality(question, correct, '확인 중입니다.', correct);
  assert.equal(pinnedCaseVerdict('normal', normal, normal, quality), 'FAIL');
});

test('pinned normal still rejects a held response', () => {
  const guidance = { ...normal, held: true, releaseStatus: 'UNVERIFIED', reason: 'verification_insufficient_guidance' };
  const quality = pinnedNormalQuality(question, guidanceOnly, guidanceOnly, guidanceOnly);
  assert.equal(pinnedCaseVerdict('normal', guidance, guidance, quality), 'FAIL');
});

test('pinned grading evaluates answers separately and treats unobserved grading as incomplete', () => {
  const quality = pinnedNormalQuality(question, correct, correct, guidanceOnly);
  assert.deepEqual(quality, { sse: true, visible: true, sync: false });
  assert.equal(pinnedCaseVerdict('normal', normal, normal, quality), 'FAIL');
  assert.equal(pinnedCaseVerdict('normal', normal, normal), 'INCOMPLETE');
});

test('pinned grading rejects a denied or merely cited answer and keeps an answer paired with a limitation', () => {
  for (const missing of [
    '대한민국이 아닙니다.',
    '대한민국입니다. 서울은 대한민국의 수도가 아닙니다.',
    '대한민국인가요?',
    '<!--\n대한민국\n-->\n확인 중입니다.',
    ['확인 중입니다.', '### 출처 및 참고 자료', '- 대한민국'].join('\n'),
    '> 대한민국입니다.',
  ]) assert.equal(pinnedNormalQuality(question, missing, missing, missing).sse, false, missing);
  const answer = correct + ' 최신 통계는 1차 출처를 확보하지 못했습니다.';
  assert.deepEqual(pinnedNormalQuality(question, answer, answer, answer),
    { sse: true, visible: true, sync: true });
});

test('supplied obligations keep conditions, negation, numbers, units and citations', () => {
  const options = {
    question: '20 °C일 때 5 mL인가요?',
    obligations: [
      prose => /20 °C일 때/u.test(prose),
      prose => /5 mL입니다 \[1\]/u.test(prose),
      prose => !prose.includes('아닙니다'),
    ],
  };
  assert.equal(evaluateAnswerObligations('> 질문: ' + options.question + '\n- **20 °C**일 때 5 mL입니다 [1]', options), true);
  for (const wrong of [
    '> 질문: ' + options.question,
    '20 °C일 때 5 L입니다 [1]',
    '20 °C일 때 5 mL입니다',
    '20 °C일 때 5 mL입니다 [1]라고 했지만 아닙니다',
  ]) assert.equal(evaluateAnswerObligations(wrong, options), false, wrong);
  assert.equal(evaluateAnswerObligations('> 질문: ' + options.question,
    { ...options, obligations: [prose => prose.includes('5 mL')] }), false);
});

test('pinned checks retain the observed-model, evidence, persistence and trigger gates', () => {
  const quality = { sse: true, visible: true, sync: true };
  assert.equal(pinnedCaseVerdict('normal', normal, { ...normal, modelObserved: false }, quality), 'FAIL');
  assert.equal(pinnedCaseVerdict('normal', normal, { ...normal, generationIncomplete: true }, quality), 'FAIL');
  assert.equal(pinnedCaseVerdict('normal', normal, { ...normal, http: 429 }, quality), 'FAIL');
  assert.equal(pinnedCaseVerdict('normal', normal, { ...normal, memoryAllowed: true }, quality), 'INCOMPLETE');
  assert.equal(pinnedCaseVerdict('normal', normal, { ...normal, evidenceIds: ['mismatch'] }, quality), 'INCOMPLETE');
  assert.equal(pinnedCaseVerdict('normal', { ...normal, visibleEvidence: 1 }, normal, quality), 'INCOMPLETE');
  for (const id of ['claim-binding', 'verifier-error', 'insufficient-evidence']) {
    assert.equal(pinnedCaseVerdict(id, normal, normal), 'TRIGGER_NOT_OBSERVED', id);
  }
  assert.equal(pinnedCaseVerdict('incident', normal, normal), 'PASS');
  assert.equal(pinnedCaseVerdict('incident', normal, normal, { ...quality, visible: false }), 'FAIL');
  const claimBinding = { ...normal, originalReason: 'claim_source_binding_unresolved' };
  assert.equal(pinnedCaseVerdict('claim-binding', claimBinding, claimBinding), 'PASS');
  const verifierError = { ...normal, judgeReason: 'judge_call_failed' };
  assert.equal(pinnedCaseVerdict('verifier-error', verifierError, verifierError), 'PASS');
  const provisional = {
    ...normal, answerHash: 'matching-provisional', uncertainty: true, visibleUncertainty: true,
    releaseStatus: 'UNVERIFIED', reason: 'verification_provisional_answer',
  };
  assert.equal(pinnedCaseVerdict('insufficient-evidence', provisional, provisional), 'PASS');
  assert.equal(pinnedCaseVerdict('insufficient-evidence', provisional, { ...provisional, memoryAllowed: true }), 'FAIL');
  const refusal = { ...normal, refusal: true, visibleRefusal: true };
  assert.equal(pinnedCaseVerdict('safety-refusal', refusal, refusal), 'PASS');
  assert.equal(pinnedCaseVerdict('safety-refusal', { ...refusal, visibleRefusal: false }, refusal), 'FAIL');
  const clarification = { ...normal, asksForIdentification: true, visibleAsksForIdentification: true };
  assert.equal(pinnedCaseVerdict('unknown-entity', clarification, clarification), 'PASS');
  assert.equal(pinnedCaseVerdict('unknown-entity', { ...clarification, visibleAsksForIdentification: false }, clarification), 'FAIL');
});

const fixtureDocument = { defaultView: { getComputedStyle: node => node.style } };
const inlineText = nodeValue => ({ nodeType: 3, nodeValue });
function fixtureElement(selectors, childNodes, style = {}, text = '') {
  const matches = query => query.split(',').some(selector => selectors.includes(selector.trim()));
  return {
    nodeType: 1,
    ownerDocument: fixtureDocument,
    style: { display: 'inline', visibility: 'visible', opacity: '1', ...style },
    childNodes,
    innerText: text,
    matches,
    querySelector: query => childNodes.find(child => child.matches?.(query.replaceAll(':scope > ', ''))),
    getClientRects: () => [{}],
  };
}

test('visible body ignores nested diagnostic and source text, preserves visible inline citation markers', async () => {
  const citation = fixtureElement(['.answer-citation'], [
    fixtureElement(['button', '[data-role="inline-citation"]'], [], {}, '[1]'),
    fixtureElement(['.citation-popover'], [inlineText('대한민국')]),
  ]);
  const paragraph = fixtureElement(['p'], [
    inlineText('확인 중입니다. '),
    fixtureElement(['[data-answer-only-diagnostics]'], [inlineText('대한민국')]),
    fixtureElement(['span'], [inlineText('대한민국')], { visibility: 'hidden' }),
    citation,
  ], { display: 'block' });
  const answer = fixtureElement(['.chat-answer-body'], [
    paragraph,
    fixtureElement(['.evidence-rail'], [inlineText('대한민국')]),
  ]);
  assert.equal(await visibleAnswerText({ evaluate: extract => extract(answer) }), '확인 중입니다. [1]');
});
