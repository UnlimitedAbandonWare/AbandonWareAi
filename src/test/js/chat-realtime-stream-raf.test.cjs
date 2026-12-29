const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');

const chatSource = fs.readFileSync('main/resources/static/js/chat.js', 'utf8');
const TOP_LEVEL_BOUNDARY = /\n(?:async\s+)?function\s|\n(?:const|let|var|class)\s|\n(?:if|for|while|switch|try|do)\b/;

function functionSource(name) {
  const decl = new RegExp('\\n(?:async\\s+)?function\\s+' + name + '\\s*\\(').exec(chatSource);
  assert.ok(decl, 'chat.js is missing function ' + name + '()');
  const rest = chatSource.slice(decl.index + 1);
  const next = TOP_LEVEL_BOUNDARY.exec(rest);
  return (next ? rest.slice(0, next.index) : rest).trimEnd() + '\n';
}

function loadFunctions(context, ...names) {
  for (const name of names) vm.runInContext(functionSource(name), context);
}

function makeBubble() {
  return {
    dataset: { speaker: 'assistant', state: 'pending' },
    attributes: {},
    children: [],
    querySelector() { return null; },
    appendChild(child) { this.children.push(child); return child; },
    setAttribute(name, value) { this.attributes[name] = String(value); }
  };
}

function createStreamHarness() {
  const scheduled = [];
  const cancels = [];
  const appended = [];
  const debugEvents = [];
  const scrolls = [];
  const evidenceRefreshes = [];
  const buffers = new WeakMap();
  const pendingFrames = new WeakMap();
  const renderState = new WeakMap();
  let nextFrameId = 0;
  let metricWrites = 0;

  const context = vm.createContext({
    streamController: new AbortController(),
    activeStreamAssistant: null,
    streamCancelRequested: false,
    streamRenderSuppressed: false,
    assistantStreamTextBuffers: buffers,
    pendingStreamRenderFrames: pendingFrames,
    assistantStreamRenderState: renderState,
    window: {},
    document: {},
    state: {},
    dom: {},
    filterAssistantReasoningChunk: text => String(text || ''),
    clearAssistantPendingPlaceholder() {},
    appendTextWithBreaks: (bubble, text) => { appended.push(String(text)); },
    scrollChatToBottom: (...args) => { scrolls.push(args); },
    refreshEvidenceRailFromAnswerText: (...args) => { evidenceRefreshes.push(args); },
    recordClientStreamMetric: () => { metricWrites += 1; },
    clearSelectionEntropyTrace() {},
    messageAriaLabel: (role, text) => role + ': ' + text,
    setMessageContent(node, role, text, stateName) {
      node.dataset.ariaText = String(text);
      node.dataset.state = stateName;
    },
    recordChatTransitionDebug: event => { debugEvents.push(event); },
    requestAnimationFrame(callback) {
      const frame = { id: ++nextFrameId, callback };
      scheduled.push(frame);
      return frame.id;
    },
    cancelAnimationFrame(id) { cancels.push(id); }
  });

  loadFunctions(
    context,
    'isAssistantStreamStopped',
    'isActiveStreamRenderTarget',
    'rememberAssistantStreamText',
    'cancelScheduledStreamRender',
    'flushScheduledStreamRender',
    'scheduleStreamRender',
    'markAssistantStreamStopped',
    'renderChatEvent'
  );

  return {
    context,
    scheduled,
    cancels,
    appended,
    debugEvents,
    scrolls,
    evidenceRefreshes,
    buffers,
    pendingFrames,
    renderState,
    metricWrites: () => metricWrites
  };
}

test('rememberAssistantStreamText delta mode preserves repeated Korean tokens', () => {
  const harness = createStreamHarness();
  const bubble = makeBubble();

  for (const token of ['안녕', '안녕', '하세요']) {
    harness.context.rememberAssistantStreamText(bubble, token, { delta: true });
  }

  assert.equal(harness.buffers.get(bubble), '안녕안녕하세요');
});

test('rememberAssistantStreamText reconciles terminal prefixes without regressing or duplicating text', () => {
  const harness = createStreamHarness();
  const bubble = makeBubble();

  harness.context.rememberAssistantStreamText(bubble, '안녕', { delta: true });
  harness.context.rememberAssistantStreamText(bubble, '안녕', { delta: true });
  assert.equal(harness.buffers.get(bubble), '안녕안녕');

  harness.context.rememberAssistantStreamText(bubble, '안녕안녕하세요');
  assert.equal(harness.buffers.get(bubble), '안녕안녕하세요');

  harness.context.rememberAssistantStreamText(bubble, '안녕안녕');
  assert.equal(harness.buffers.get(bubble), '안녕안녕하세요');

  harness.context.rememberAssistantStreamText(bubble, '하세요!');
  assert.equal(harness.buffers.get(bubble), '안녕안녕하세요!');
});

test('renderChatEvent batches token deltas into one animation frame and renders only new text', () => {
  const harness = createStreamHarness();
  const bubble = makeBubble();
  harness.context.activeStreamAssistant = bubble;

  harness.context.renderChatEvent({ type: 'token', data: '안녕' }, bubble, 'token');
  harness.context.renderChatEvent({ type: 'token', data: '안녕' }, bubble, 'token');

  assert.equal(harness.scheduled.length, 1);
  assert.deepEqual(harness.appended, []);
  assert.equal(harness.buffers.get(bubble), '안녕안녕');

  harness.scheduled[0].callback();

  assert.deepEqual(harness.appended, ['안녕안녕']);
  assert.equal(harness.renderState.get(bubble).renderedLen, '안녕안녕'.length);
  assert.equal(harness.renderState.get(bubble).chunkCount, 2);
  assert.equal(harness.metricWrites(), 1);

  harness.context.renderChatEvent({ type: 'token', data: '하세요' }, bubble, 'token');
  assert.equal(harness.scheduled.length, 2);

  harness.scheduled[1].callback();

  assert.deepEqual(harness.appended, ['안녕안녕', '하세요']);
  assert.equal(harness.renderState.get(bubble).renderedLen, '안녕안녕하세요'.length);
  assert.equal(harness.renderState.get(bubble).chunkCount, 3);
  assert.equal(harness.metricWrites(), 2);
});

test('a queued frame cannot write into a replacement stream', () => {
  const harness = createStreamHarness();
  const bubble = makeBubble();
  harness.context.activeStreamAssistant = bubble;
  harness.context.renderChatEvent({ type: 'token', data: '이전' }, bubble, 'token');
  assert.equal(harness.scheduled.length, 1);
  harness.context.streamController = new AbortController();
  harness.scheduled[0].callback();
  assert.deepEqual(harness.appended, []);
  assert.equal(harness.pendingFrames.has(bubble), false);
});

test('stop latch cancels a pending animation frame and blocks late token and final events', () => {
  const harness = createStreamHarness();
  const bubble = makeBubble();
  harness.context.activeStreamAssistant = bubble;
  bubble.dataset.ariaText = '부분 답변';

  harness.context.renderChatEvent({ type: 'token', data: '부분' }, bubble, 'token');
  assert.equal(harness.scheduled.length, 1);
  assert.equal(harness.buffers.get(bubble), '부분');

  assert.equal(harness.context.markAssistantStreamStopped(bubble), true);
  assert.equal(bubble.dataset.streamCancelState, 'stopped');
  assert.deepEqual(harness.cancels, [harness.scheduled[0].id]);

  harness.scheduled[0].callback();
  assert.deepEqual(harness.appended, []);

  const bufferedBeforeLateEvents = harness.buffers.get(bubble);
  const debugCountBeforeLateEvents = harness.debugEvents.length;
  harness.context.renderChatEvent({ type: 'token', data: ' 늦은 토큰' }, bubble, 'token');
  harness.context.renderChatEvent({ type: 'final', data: '늦은 최종 답변' }, bubble, 'final');

  assert.equal(harness.buffers.get(bubble), bufferedBeforeLateEvents);
  assert.deepEqual(harness.appended, []);
  assert.equal(bubble.dataset.ariaText, '부분 답변');

  const lateEvents = harness.debugEvents.slice(debugCountBeforeLateEvents);
  assert.equal(lateEvents.length, 2);
  assert.ok(lateEvents.every(event => event.kind === 'late-event'
    && event.to === 'blocked'
    && event.reasonCode === 'terminal-latch'
    && event.terminalLatch === true
    && event.lateEventBlocked === true));
});
