'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('main/resources/static/js/chat.js', 'utf8');
const start = source.indexOf('function renderGoogleSearchRescue(');
const end = source.indexOf('\nfunction renderChatEvent(', start);
assert(start >= 0 && end > start);
function harness() {
  const element = () => ({ dataset: {}, style: {}, children: [], textContent: '',
    append(...nodes) { this.children.push(...nodes); },
    appendChild(node) { this.children.push(node); },
    querySelector() { return null; },
    content: { querySelectorAll() { return []; } },
    attachShadow() { return {}; } });
  const ctx = { document: { createElement: element }, URL, Set };
  vm.createContext(ctx);
  vm.runInContext(source.slice(start, end) + '\nthis.render = renderGoogleSearchRescue;', ctx);
  const bubble = element(); bubble.textContent = '기존 내부 RAG 답변';
  return { render: ctx.render, bubble };
}
for (const code of ['TIMEOUT', 'HTTP_400', 'HTTP_404', 'HTTP_429', 'PROVIDER_UNAVAILABLE', 'EMPTY_RESPONSE']) {
  test(code + ' keeps main answer and displays one failure notice without sources', () => {
    const { render, bubble } = harness();
    render({ reasonCode: code, allowed: true, attempted: true }, bubble);
    assert.equal(bubble.textContent, '기존 내부 RAG 답변');
    assert.equal(bubble.children.length, 1);
    assert.match(bubble.children[0].textContent, /웹 보강 실패/);
    assert.equal(bubble.children[0].children.length, 0);
  });
}
test('zero grounding explicitly reports no evidence', () => {
  const { render, bubble } = harness();
  render({ reasonCode: 'SEARCH_NOT_OBSERVED', allowed: true, attempted: true }, bubble);
  assert.match(bubble.children[0]?.textContent || '', /근거 없음/);
});
test('opt-out and sufficient evidence stay quiet', () => {
  const { render, bubble } = harness();
  for (const reasonCode of ['OPT_OUT', 'EVIDENCE_SUFFICIENT']) render({ reasonCode }, bubble);
  assert.equal(bubble.children.length, 0);
});
test('unknown provider text is never echoed', () => {
  const { render, bubble } = harness();
  render({ reasonCode: '<img src=x onerror=alert(1)>', allowed: true, attempted: true }, bubble);
  assert(!bubble.children.some(n => n.textContent.includes('<img')));
});
test('normal projection uses only native supported URL and preserves answer', () => {
  const { render, bubble } = harness();
  render({ reasonCode: 'READY_FOR_DISPLAY', attributionValid: true, answer: {
    originalText: '별도 보강 답변', metadata: {
      searchEntryPoint: { renderedContent: '<div>Search suggestions</div>' },
      groundingChunks: [{ web: { uri: 'https://example.org/actual', title: 'Actual' } }],
      groundingSupports: [{ groundingChunkIndices: [0] }]
    } } }, bubble);
  assert.equal(bubble.textContent, '기존 내부 RAG 답변');
  assert.equal(bubble.children.length, 1);
  assert.equal(bubble.children[0].children[2].children[0].href, 'https://example.org/actual');
});
