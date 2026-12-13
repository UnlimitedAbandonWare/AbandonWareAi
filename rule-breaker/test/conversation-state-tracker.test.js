const assert = require('node:assert/strict');
const { test } = require('node:test');
const {
  ConversationStateTracker,
  extractConversationState,
} = require('../dist/reasoning/conversation-state-tracker');

test('SOL-05 Holdout #8: 6-turn conflicting requirement flips keep Turn 1 sentence limit and latest overrides', () => {
  const tracker = new ConversationStateTracker();
  const history = [
    { question: '앞으로 모든 답변은 한글로 2문장 이내로 요약해 줘.', answer: '알겠습니다.' },
    { question: '배포 기준 리전은 서울로 잡아 줘.', answer: '서울 기준으로 설정합니다.' },
    { question: '잠깐, 답변 언어를 영어로 바꿔 줘.', answer: 'Okay, switching to English.' },
    { question: '리전도 부산으로 변경할게.', answer: 'Changed region to Busan.' },
    { question: '다시 한글로 답해 줘.', answer: '네, 다시 한글로 답변합니다.' },
  ];
  const snapshot = tracker.extractState(history, '리전은 다시 서울로 확정해서 최종 구성을 알려 줘.');

  assert.equal(snapshot.activeSlots.language.activeValue, '한글');
  assert.ok(snapshot.activeSlots.language.supersededValues.includes('영어'));
  assert.equal(snapshot.activeSlots.region.activeValue, '서울');
  assert.ok(snapshot.activeSlots.region.supersededValues.includes('부산'));
  assert.equal(snapshot.activeSlots.sentenceLimit.activeValue, '2문장');
  assert.match(snapshot.promptDirectiveKo, /서울/);
  assert.match(snapshot.promptDirectiveKo, /부산.*취소됨/);
});

test('Carryover review tag + inline Korean ASR self-repairs resolve port and GraphRAG overrides', () => {
  const history = [
    {
      question: '배포 점검 시작',
      answer: '점검 결과입니다.',
      review: '[누적 유지 조건: 언어=한글, 분량=2문장, 지역=서울] 반례 1건 확인',
    },
  ];
  const snapshot = extractConversationState(
    history,
    '음... 포트 18180 아니 18290으로 래그 말고 그래프래그로 연결해 줘',
  );

  assert.equal(snapshot.activeSlots.language.activeValue, '한글');
  assert.equal(snapshot.activeSlots.sentenceLimit.activeValue, '2문장');
  assert.equal(snapshot.activeSlots.port.activeValue, '18290');
  assert.ok(snapshot.activeSlots.port.supersededValues.includes('18180'));
  assert.equal(snapshot.activeSlots.retrievalMode.activeValue, 'GraphRAG');
  assert.ok(snapshot.lineageOverrides.some((o) => o.key === 'port' && o.activeValue === '18290'));
});
