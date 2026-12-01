const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');

const chatSource = fs.readFileSync('main/resources/static/js/chat.js', 'utf8');
const rendererSource = fs.readFileSync('main/resources/static/js/chat-answer-renderer.js', 'utf8');
const TOP_LEVEL_BOUNDARY = /\n(?:async\s+)?function\s|\n(?:const|let|var|class)\s|\n(?:if|for|while|switch|try|do)\b/;

function functionSource(source, name) {
  const decl = new RegExp('\\n[ \\t]*(?:async\\s+)?function\\s+' + name + '\\s*\\(').exec(source);
  assert.ok(decl, 'missing function ' + name);
  const rest = source.slice(decl.index + 1);
  const next = TOP_LEVEL_BOUNDARY.exec(rest);
  return (next ? rest.slice(0, next.index) : rest).trimEnd() + '\n';
}

test('SSE token deltas preserve repeated characters and snapshots remain idempotent', () => {
  const buffers = new WeakMap();
  const context = vm.createContext({ assistantStreamTextBuffers: buffers });
  vm.runInContext(functionSource(chatSource, 'rememberAssistantStreamText'), context);

  const deltaBubble = {};
  for (const tok of ['**', '핵', '심', '*', '*', ' 10', '0', '0%']) {
    context.rememberAssistantStreamText(deltaBubble, tok, { delta: true });
  }
  assert.equal(buffers.get(deltaBubble), '**핵심** 1000%');

  const splitBoldBubble = {};
  for (const tok of ['*', '*', 'A', '*', '*']) {
    context.rememberAssistantStreamText(splitBoldBubble, tok, { delta: true });
  }
  assert.equal(buffers.get(splitBoldBubble), '**A**');

  const snapshotBubble = {};
  context.rememberAssistantStreamText(snapshotBubble, '안녕');
  context.rememberAssistantStreamText(snapshotBubble, '안녕하세요');
  context.rememberAssistantStreamText(snapshotBubble, '하세요!');
  assert.equal(buffers.get(snapshotBubble), '안녕하세요!');
});

test('image markdown fallback executes safeLink and blocks unsafe schemes', () => {
  const escapeMatch = /const escapeHtml =[\s\S]*?;\s*\n/.exec(rendererSource);
  assert.ok(escapeMatch, 'chat-answer-renderer.js missing escapeHtml');
  const safeLinkMatch = /function safeLink\([\s\S]*?\n  \}/.exec(rendererSource);
  assert.ok(safeLinkMatch, 'chat-answer-renderer.js missing safeLink');
  const imgMatch = /image\(token\)\s*\{[\s\S]*?\n          \}/.exec(rendererSource);
  assert.ok(imgMatch, 'chat-answer-renderer.js missing renderer.image(token)');

  const context = vm.createContext({
    URL,
    doc: { baseURI: 'https://abandonwareai.kro.kr/chat' },
  });
  vm.runInContext(
    escapeMatch[0].trim() + '\n' + safeLinkMatch[0] + '\nvar renderer = { ' + imgMatch[0] + ' };',
    context
  );

  assert.equal(
    context.renderer.image({ text: 'xss', href: 'javascript:alert(1)' }),
    '이미지: xss'
  );
  assert.equal(
    context.renderer.image({ text: 'inline', href: 'data:text/html,<script>1</script>' }),
    '이미지: inline'
  );
  assert.equal(
    context.renderer.image({ text: 'diagram', href: 'https://example.org/a.png' }),
    '<a href="https://example.org/a.png">이미지: diagram</a>'
  );
});
