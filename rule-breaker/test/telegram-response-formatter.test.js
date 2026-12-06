const assert = require('node:assert/strict');
const { test } = require('node:test');
const {
  formatTelegramResponse,
  inspectKoreanTelegramStructure,
  joinTelegramSections,
  splitUtf16Chunks,
  stripChainOfThought,
  stripChainOfThoughtDetailed,
} = require('../dist/reasoning/telegram-response-formatter');

function hasUnpairedSurrogate(text) {
  for (let index = 0; index < text.length; index++) {
    const code = text.charCodeAt(index);
    if (code >= 0xd800 && code <= 0xdbff) {
      if (index + 1 < text.length && text.charCodeAt(index + 1) >= 0xdc00 && text.charCodeAt(index + 1) <= 0xdfff) {
        index++;
      } else {
        return true;
      }
    } else if (code >= 0xdc00 && code <= 0xdfff) {
      return true;
    }
  }
  return false;
}

function assertChunkContract(chunks, fullText, maxUnits) {
  assert.equal(chunks.join(''), fullText);
  assert.ok(chunks.every(chunk => chunk.length <= maxUnits), chunks.map(chunk => chunk.length).join(','));
  assert.ok(chunks.every(chunk => !hasUnpairedSurrogate(chunk)));
}

test('chain-of-thought removal preserves conclusion-first Korean structure, feasible/restricted split, and citations', () => {
  const body = [
    '결론: 공식 API와 SDK로 연동할 수 있습니다.',
    '',
    '가능한 부분: 공식 SDK 설치, OAuth scope 확인, sandbox 호출입니다.',
    '제한되는 부분: 약관상 금지된 지역 우회나 결제 우회는 할 수 없습니다.',
    '근거: [1] 공식 API 문서, rule-breaker/src/example.ts:42',
  ].join('\n');
  const result = stripChainOfThoughtDetailed(`<think>사용자에게 보이면 안 되는 내부 추론입니다.</think>\n\n${body}`);
  assert.equal(result.text, body);
  assert.equal(result.removedBlocks, 1);
  assert.equal(result.truncated, false);
  assert.ok(result.text.indexOf('내부 추론') < 0);
  assert.ok(result.text.indexOf('결론:') < result.text.indexOf('가능한 부분:'));
  assert.ok(result.text.indexOf('가능한 부분:') < result.text.indexOf('제한되는 부분:'));
  assert.ok(result.text.indexOf('제한되는 부분:') < result.text.indexOf('근거:'));
  assert.deepEqual(inspectKoreanTelegramStructure(result.text), {
    conclusionFirst: true,
    distinguishesFeasibleRestricted: true,
    hasGroundedCitations: true,
  });
});

test('mixed case, nested, orphan, and unclosed reasoning markers are hidden without leaking content', () => {
  const unclosed = stripChainOfThoughtDetailed('앞 <THINK>hidden</THINK> 중간 <reasoning>hidden suffix');
  assert.equal(unclosed.text, '앞  중간');
  assert.equal(unclosed.truncated, true);
  assert.ok(!unclosed.text.includes('hidden'));
  assert.equal(stripChainOfThought('앞 </think> 뒤'), '앞  뒤');
  assert.equal(stripChainOfThought('a<THINK>one<reasoning>two</reasoning>three</THINK>b'), 'ab');
  assert.equal(stripChainOfThought('literal <thi'), 'literal <thi');
  assert.equal(stripChainOfThought('2 < 3; <thimble> text <b>bold</b>'), '2 < 3; <thimble> text <b>bold</b>');
});

test('literal inline and fenced code examples are preserved while active reasoning is stripped', () => {
  const inline = '코드 예시: `<think>literal</think>` 끝.';
  assert.equal(stripChainOfThought(inline), inline);
  const fenced = '```xml\n<think>example template</think>\n```';
  assert.equal(stripChainOfThought(fenced), fenced);
  const activeThenFence = stripChainOfThought(`<reasoning>secret</reasoning>결론: 유지\n\n${fenced}`);
  assert.equal(activeThenFence, `결론: 유지\n\n${fenced}`);
});

test('UTF-16 chunks never split a surrogate pair at the hard unit boundary', () => {
  const maxUnits = 20;
  const fullText = '가'.repeat(maxUnits - 1) + '💡' + '단'.repeat(50);
  const chunks = splitUtf16Chunks(fullText, maxUnits);
  assertChunkContract(chunks, fullText, maxUnits);
  assert.equal(chunks[0].length, maxUnits - 1);
  assert.ok(chunks[1].startsWith('💡'));
});

test('paragraph, newline, then sentence boundaries are preferred before hard splitting', () => {
  const paragraph = splitUtf16Chunks('one\n\ntwo three. four five', 12);
  assert.equal(paragraph[0], 'one\n\n');
  assertChunkContract(paragraph, 'one\n\ntwo three. four five', 12);

  const newlineSource = 'intro\n' + 'x'.repeat(20) + '. end';
  const newline = splitUtf16Chunks(newlineSource, 12);
  assert.equal(newline[0], 'intro\n');
  assertChunkContract(newline, newlineSource, 12);

  const sentenceSource = 'alpha beta. gamma delta';
  const sentence = splitUtf16Chunks(sentenceSource, 16);
  assert.equal(sentence[0], 'alpha beta. ');
  assertChunkContract(sentence, sentenceSource, 16);
});

test('boundaries outside code fences win, and oversized fences fall back to fence newline boundaries', () => {
  const outsideSource = '밖 문장입니다.\n```js\n' + 'x'.repeat(80) + '\n```\n끝.';
  const outside = splitUtf16Chunks(outsideSource, 30);
  assert.equal(outside[0], '밖 문장입니다.\n');
  assertChunkContract(outside, outsideSource, 30);

  const firstCodeLine = '```js\n' + 'a'.repeat(35) + '\n';
  const fencedSource = firstCodeLine + 'b'.repeat(35) + '\n```';
  const fenced = splitUtf16Chunks(fencedSource, 45);
  assert.equal(fenced[0], firstCodeLine);
  assertChunkContract(fenced, fencedSource, 45);
});

test('formatted Telegram sections satisfy the exact join and 3000 UTF-16 unit invariant', () => {
  const answer = `${'x'.repeat(2996)}💡${'y'.repeat(3400)}`;
  const review = '근거: [1] 검토 근거가 유지됩니다.';
  const output = formatTelegramResponse(answer, review);
  assert.deepEqual(output.sections.map(section => [section.kind, section.title]), [
    ['answer', '답변'],
    ['review', '검토 요약'],
  ]);
  assert.equal(output.sections[0].text, answer);
  assert.equal(output.sections[1].text, review);
  const fullText = joinTelegramSections(output.sections);
  assert.ok(output.chunks.length > 1);
  assertChunkContract(output.chunks, fullText, 3000);
});

test('object formatting sanitizes answer and review before chunking', () => {
  const output = formatTelegramResponse({
    answer: '<reasoning>secret</reasoning>결론: 유지됩니다.',
    review: '<think>hidden</think>제한되는 부분만 짧게 검토했습니다.',
    maxUnits: 80,
  });
  assert.equal(output.sections[0].text, '결론: 유지됩니다.');
  assert.equal(output.sections[1].text, '제한되는 부분만 짧게 검토했습니다.');
  assert.ok(!joinTelegramSections(output.sections).includes('secret'));
  assertChunkContract(output.chunks, joinTelegramSections(output.sections), 80);
});

test('deterministic Unicode property check preserves exact text across chunk boundaries', () => {
  let seed = 42;
  const pieces = ['a', '가', '💡', '\n', '. ', '? ', '희', '🚀', ' '];
  for (let round = 0; round < 100; round++) {
    let fullText = '';
    for (let index = 0; index < 90; index++) {
      seed = (seed * 1664525 + 1013904223) >>> 0;
      fullText += pieces[seed % pieces.length];
    }
    assertChunkContract(splitUtf16Chunks(fullText, 37), fullText, 37);
  }
});

test('empty, short, and invalid inputs have explicit chunk behavior', () => {
  assert.deepEqual(splitUtf16Chunks(''), []);
  assert.deepEqual(splitUtf16Chunks('abc', 3), ['abc']);
  assert.throws(() => splitUtf16Chunks('abc', 1), RangeError);
});
