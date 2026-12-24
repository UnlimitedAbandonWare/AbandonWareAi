const assert = require('node:assert/strict');
const fs = require('node:fs');
const { test } = require('node:test');
const vm = require('node:vm');

const css = fs.readFileSync('main/resources/static/css/chat-style.css', 'utf8');
const template = fs.readFileSync('main/resources/templates/chat-ui.html', 'utf8');

test('debug SSE does not announce search without a typed execution signal', () => {
  const controller = fs.readFileSync('main/java/com/example/lms/api/ChatApiController.java', 'utf8');
  assert.doesNotMatch(controller, /ChatStreamEvent\.(?:status|thought)\("Searching (?:knowledge base|external web)\.\.\."\)/);
  assert.match(controller, /"web", "web_search_running"/);
});

test('pending bubble has one compact waiting label and a decorative spinner', () => {
  assert.match(css, /content:\s*"Planning"/);
  assert.match(css, /\.message\.assistant\[data-state="pending"\]::after\s*\{[^}]*animation:/s);
  assert.doesNotMatch(css, /content:\s*"Assistant is preparing"/);
});

test('reduced motion stops the waiting animation', () => {
  assert.ok(/@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{[^}]*\.chat-wait-spinner\s*\{[^}]*animation:\s*none/s.test(css));
});

test('restored fusion is scoped to the saved turn and an explicit empty event wins', () => {
  let summary;
  const window = { AwxChatProgressView: { restore(_assistant, value) { summary = value; } } };
  const document = { querySelector() { return null; }, addEventListener() {} };
  vm.runInNewContext(fs.readFileSync('main/resources/static/js/chat-trace-ui.js', 'utf8'), { window, document });
  const saved = Object.freeze({ method: 'RRF', nonemptyInputs: 1, outputCount: 4 });
  const fields = Object.freeze({ executionTrace: { facts: { 'retrieval.fusion.completed.v1': saved } } });
  const upsert = window.AwxChatTraceUi.upsertSummary;
  const turn = {};
  upsert(turn, fields, { restored: true });
  assert.equal(summary.retrievalFusion, 'RRF · 입력 목록 1개 · 반환 4건');
  assert.equal(summary.scoreBreakdown, null);
  upsert(turn, { ...fields, retrievalFusion: null }, { restored: true });
  assert.equal(summary.retrievalFusion, null);
  upsert({}, { executionTrace: { facts: {} } }, { restored: true });
  assert.equal(summary.retrievalFusion, undefined);
});

test('the mechanism summary rejects conflicting vector receipts and impossible fusion counts', () => {
  let summary;
  const window = { AwxChatProgressView: { capture(_assistant, value) { summary = value; } } };
  const document = { querySelector() { return null; }, addEventListener() {} };
  vm.runInNewContext(fs.readFileSync('main/resources/static/js/chat-trace-ui.js', 'utf8'), { window, document });
  const id = '00000000-0000-4000-a000-000000000001';
  const zero = { executionId: id, outcome: 'ZERO', bindingVerified: true, storeAttempts: 1,
    storeResponses: 1, rawMatchCount: 0, keptCount: 0 };
  const ok = { ...zero, outcome: 'OK', rawMatchCount: 2, keptCount: 1 };
  window.AwxChatTraceUi.upsertSummary({}, { vectorRetrievals: [ok, ok],
    retrievalFusion: { method: 'RRF', nonemptyInputs: 2, outputCount: 1 } });
  assert.match(summary.vectorRetrieval, /^OK /);
  assert.equal(summary.vectorSearchOutcome, 'MATCHES');
  assert.match(summary.retrievalFusion, /^RRF /);
  window.AwxChatTraceUi.upsertSummary({}, { vectorRetrievals: [ok, zero, ok],
    retrievalFusion: { method: 'RRF', nonemptyInputs: 0, outputCount: 1 } });
  assert.equal(summary.vectorRetrieval, 'UNKNOWN (결과 미확인)');
  assert.equal(summary.vectorSearchOutcome, null);
  assert.equal(summary.retrievalFusion, null);
  window.AwxChatTraceUi.upsertSummary({}, { vectorRetrievals: [{ ...zero, outcome: 'NOT_RUN',
    storeAttempts: 0, storeResponses: 0, skipReason: 'rag_disabled' }] });
  assert.match(summary.vectorRetrieval, /^NOT_RUN .*RAG 꺼짐$/);
  assert.equal(summary.vectorSearchOutcome, null);
  const sameAnswer = {};
  window.AwxChatTraceUi.upsertSummary(sameAnswer, { vectorRetrievals: [zero] });
  assert.equal(summary.vectorSearchOutcome, 'EMPTY');
  window.AwxChatTraceUi.upsertSummary(sameAnswer, { vectorRetrievals: [{ ...ok, bindingVerified: false }] });
  assert.equal(summary.vectorSearchOutcome, null);
  const other = { ...ok, executionId: '00000000-0000-4000-a000-000000000002' };
  const error = { ...other, outcome: 'ERROR', storeResponses: 0 };
  window.AwxChatTraceUi.upsertSummary(sameAnswer, { vectorRetrievals: [zero, { ...other, bindingVerified: false }] });
  assert.equal(summary.vectorSearchOutcome, null);
  window.AwxChatTraceUi.upsertSummary(sameAnswer, { vectorRetrievals: [zero, error] });
  assert.equal(summary.vectorSearchOutcome, null);
  window.AwxChatTraceUi.upsertSummary(sameAnswer, { vectorRetrievals: [ok, error] });
  assert.equal(summary.vectorSearchOutcome, 'MATCHES');
});

test('plan stage projection retains zero and does not infer execution from declaration', () => {
  const summaries = new Map();
  const window = { AwxChatProgressView: { capture(assistant, summary) { summaries.set(assistant, summary); } } };
  const document = { querySelector() { return null; }, addEventListener() {} };
  vm.runInNewContext(fs.readFileSync('main/resources/static/js/chat-trace-ui.js', 'utf8'), { window, document, WeakMap });
  const first = {}, second = {};
  const rows = [
    { stage: 'analyze.selfAsk', status: 'executed', count: 0, durationMs: 23, reason: 'marker' },
    { stage: 'expand.extremeZ', status: 'declared', reason: 'UNTRUSTED_REASON' },
    { stage: 'retrieve.dynamicChain', status: 'failed', count: -1 },
    { stage: 'UNTRUSTED_STAGE', status: 'executed', count: 100 },
  ];
  window.AwxChatTraceUi.upsertSummary(first, { planStages: rows });
  window.AwxChatTraceUi.upsertSummary(second, { planStages: [] });
  window.AwxChatTraceUi.upsertSummary(first, { observedModel: 'synthetic-model' });
  const firstRows = summaries.get(first).planStages;
  assert.equal(firstRows.length, 3);
  assert.equal(firstRows[0].count, 0);
  assert.equal(firstRows[0].durationMs, 23);
  assert.equal(firstRows[1].status, 'declared');
  assert.equal(firstRows[1].count, null);
  assert.equal(firstRows[1].reason, null);
  assert.equal(firstRows[2].count, null);
  assert.equal(summaries.get(second).planStages, undefined);
  assert.match(window.AwxChatTraceUi.planStageLines(firstRows)[0], /0건/);
  assert.match(window.AwxChatTraceUi.planStageLines(firstRows)[1], /계획됨/);
});

test('plan stage typed delivery isolates assistants and rewrites on re-delivery', () => {
  const summaries = new Map();
  const window = { AwxChatProgressView: { capture(assistant, summary) { summaries.set(assistant, summary); } } };
  const document = { querySelector() { return null; }, addEventListener() {} };
  vm.runInNewContext(fs.readFileSync('main/resources/static/js/chat-trace-ui.js', 'utf8'), { window, document, WeakMap });
  const planned = {}, silent = {};
  window.AwxChatTraceUi.upsertSummary(planned, { planStages: [
    { stage: 'prompt.build', status: 'declared', reason: 'planner_absent' },
    { stage: 'answer.generate', status: 'enabled', reason: 'FABRICATED' },
    { stage: 'rerank.crossEncoder.onnx', status: 'executed', count: 0, durationMs: 0, reason: 'marker' },
    { stage: 'fuse.rrf.weighted', status: 'running' }
  ]});
  window.AwxChatTraceUi.upsertSummary(silent, { observedModel: 'synthetic-model' });
  const rows = summaries.get(planned).planStages;
  assert.equal(rows.length, 3);
  assert.equal(rows[0].status, 'declared');
  assert.equal(rows[0].reason, 'planner_absent');
  assert.equal(rows[0].count, null);
  assert.equal(rows[1].status, 'enabled');
  assert.equal(rows[1].reason, null);
  assert.equal(rows[2].count, 0);
  assert.equal(rows[2].durationMs, 0);
  assert.equal('planStages' in summaries.get(silent), false);
  const lines = window.AwxChatTraceUi.planStageLines(rows);
  assert.match(lines[0], /계획됨 · 플래너 없음/);
  assert.match(lines[1], /활성화/);
  assert.match(lines[2], /실행 · 0건 · 0 ms/);
  window.AwxChatTraceUi.upsertSummary(planned, { observedModel: 'synthetic-model' });
  assert.equal(summaries.get(planned).planStages.length, 3);
  window.AwxChatTraceUi.upsertSummary(planned, { planStages: [
    { stage: 'retrieve.dynamicChain', status: 'skipped_flag_off', reason: 'no_retrieval_marker' }
  ]});
  const replaced = summaries.get(planned).planStages;
  assert.equal(replaced.length, 1);
  assert.match(window.AwxChatTraceUi.planStageLines(replaced)[0], /비활성으로 생략 · 검색 신호 미관측/);
});

function element() {
  return { dataset: {}, children: [], attrs: {}, textContent: '', title: '',
    setAttribute(name, value) { this.attrs[name] = value; },
    appendChild(child) { this.children.push(child); child.parent = this; return child; },
    append(...nodes) { nodes.forEach(node => this.appendChild(node)); },
    remove() { if (this.parent) this.parent.children = this.parent.children.filter(n => n !== this); },
    querySelector(selector) {
      const key = selector.match(/^\[data-([\w-]+)\]$/)?.[1]?.replace(/-([a-z])/g, (_, c) => c.toUpperCase());
      for (const child of this.children) {
        if (key && Object.hasOwn(child.dataset, key)) return child;
        const found = child.querySelector?.(selector); if (found) return found;
      }
      return null;
    }
  };
}
function harness() {
  const source = fs.readFileSync('main/resources/static/js/chat.js', 'utf8');
  const context = vm.createContext({ document: { createElement: element },
    isAssistantStreamStopped: node => node.dataset.state === 'stopped', STREAM_STALE_WAIT_MS: 30000 });
  for (const name of ['assistantWaitLabel', 'markAssistantClientWait', 'updateAssistantWaitProgress', 'clearAssistantPendingPlaceholder']) {
    const start = source.indexOf('function ' + name + '(');
    if (start >= 0) vm.runInContext(source.slice(start, source.indexOf('\n}', start) + 2), context);
  }
  return context;
}
test('client wait is immediate and elapsed is excluded from live announcements', () => {
  const h = harness(), node = element(); node.dataset.state = 'pending';
  h.markAssistantClientWait(node, 0);
  const label = node.querySelector('[data-wait-label]');
  assert.ok(label, 'pending bubble needs a visible request-local status line');
  assert.equal(label.textContent, '요청을 준비하는 중');
  assert.equal(label.attrs['aria-live'], 'polite');
  h.markAssistantClientWait(node, 1250);
  assert.equal(label.textContent, '요청을 준비하는 중');
  assert.equal(node.querySelector('[data-wait-elapsed]').textContent, '대기 1초');
  assert.equal(node.querySelector('[data-wait-elapsed]').attrs['aria-hidden'], 'true');
});
test('wait distinguishes local retrieval, observed web work and later verification', () => {
  const h = harness(), node = element(); node.dataset.state = 'pending';
  h.markAssistantClientWait(node, 0);
  const label = () => node.querySelector('[data-wait-label]').textContent;
  assert.equal(typeof h.updateAssistantWaitProgress, 'function');
  h.updateAssistantWaitProgress(node, {code:'model_wait'});
  assert.equal(label(), '요청을 준비하는 중');
  h.updateAssistantWaitProgress(node, {code:'question_analysis_started'});
  assert.equal(label(), '질문 분석 중');
  h.updateAssistantWaitProgress(node, {code:'search_strategy_started'});
  assert.equal(label(), '검색 필요성 판단 중');
  h.updateAssistantWaitProgress(node, {code:'source_search_started'});
  assert.equal(label(), '참고자료 확인 중');
  h.updateAssistantWaitProgress(node, {code:'web_search_running'});
  assert.equal(label(), '관련 자료 탐색 중');
  h.updateAssistantWaitProgress(node, {code:'retrieval_completed_empty'});
  h.updateAssistantWaitProgress(node, {code:'search_expansion_started'});
  assert.equal(label(), '참고자료 미확보 · 추가 근거 검색 중');
  h.updateAssistantWaitProgress(node, {code:'answer_generation_started'});
  assert.equal(label(), '참고자료 미확보 · 답변 구성 중');
  h.updateAssistantWaitProgress(node, {code:'search_verification_started'});
  assert.equal(label(), '참고자료 미확보 · 검색 결과 교차검증 중');
});
test('terminal and first answer remove waiting DOM and late status never restarts it', () => {
  const h = harness(), node = element(); node.dataset.state = 'pending';
  h.markAssistantClientWait(node, 900);
  h.clearAssistantPendingPlaceholder(node);
  node.dataset.state = 'ready';
  h.markAssistantClientWait(node, 2000);
  assert.equal(node.querySelector('[data-wait-progress]'), null);
  assert.equal(node.dataset.waitMs, undefined);
  node.dataset.state = 'stopped'; h.markAssistantClientWait(node, 3000);
  assert.equal(node.querySelector('[data-wait-progress]'), null);
});

test('controller warm-up does not report a model wait during observed web search', () => {
  const source = fs.readFileSync('main/resources/static/js/chat-progress-view.js', 'utf8');
  const start = source.indexOf('  function observe(bubble, code)');
  assert.ok(start >= 0);
  const calls = [];
  const view = { phase: 'searching', observed: new Set() };
  const scope = vm.createContext({
    transcript: { contains: () => true },
    observedPhases: new Map([['answer_generation_started', 'generating']]),
    pendingView: () => view,
    recordStep: (_view, label) => calls.push(['history', label]),
    show: (_view, phase) => { view.phase = phase; calls.push(['phase', phase]); },
    updateStatus: (_view, label) => calls.push(['status', label]),
    phases: { request: [0, '', '요청'], searching: [1, '', '검색'], generating: [2, '', '답변'] }
  });
  vm.runInContext(source.slice(start, source.indexOf('\n  }', start) + 4), scope);
  const bubble = { dataset: { state: 'pending' } };
  scope.observe(bubble, 'waiting_for_default_model');
  assert.equal(view.phase, 'searching');
  assert.deepEqual(calls, [['status', '검색']]);
  scope.observe(bubble, 'answer_generation_started');
  assert.deepEqual(calls.slice(1), [['phase', 'generating'], ['status', '답변']]);
  assert.deepEqual([...view.observed], ['generating']);
});

test('automatic web search leaves the RAG default available', () => {
  assert.doesNotMatch(template, /class="composer-search"|id="(?:searchModeSelect|alwaysSearchNaverBraveToggle)"/);
  assert.doesNotMatch(template, /<input\b[^>]*id="googleSearchRescueToggle"/);
  assert.match(template, /id="useRagToggle"[^>]*\bchecked\b/);
});

test('observed search failure opens only the live trace and preserves manual disclosure', async t => {
  const source = fs.readFileSync('main/resources/static/js/chat-progress-view.js', 'utf8');
  const context = vm.createContext({ document: { createElement: element } });
  const budgetNotices = source.match(/^  const SERVER_BUDGET_NOTICES = Object\.freeze\(\{[\s\S]*?^  \}\);/m);
  assert.ok(budgetNotices, 'expected the production server budget notices declaration');
  vm.runInContext(budgetNotices[0], context);
  for (const name of ['safeReceiptToken', 'receiptCount', 'firstReceiptCount', 'receiptScope', 'updateSummaryBadges']) {
    const start = source.indexOf('  function ' + name + '(');
    assert.ok(start >= 0);
    vm.runInContext(source.slice(start, source.indexOf('\n  }', start) + 4), context);
  }
  const newView = restored => ({
    restored, badges: {
      children: [], replaceChildren() { this.children = []; }, append(child) { this.children.push(child); }
    },
    panel: { open: false, classList: { toggle() {} } }
  });
  const display = (view, outcome, facts = {}, receipt = {}) => context.updateSummaryBadges(view, {
    executionTrace: { facts, searches: [{ provider: 'brave', outcome, ...receipt }] }
  });
  for (const outcome of ['ZERO', 'NOT_RUN', 'DISABLED', 'HTTP_200', 'HTTP_429', 'HTTP_503_extra', 'HTTP_ERROR_extra', 'EXCEPTION_extra']) {
    const view = newView(false);
    display(view, outcome);
    assert.equal(view.panel.open, false);
    assert.equal(view.badges.children.length, 0);
  }
  const live = newView(false);
  display(live, 'HTTP_503');
  assert.equal(live.panel.open, true);
  assert.deepEqual(live.badges.children.map(badge => [badge.textContent, badge.dataset.traceTone]),
    [['검색 호출 실패', 'bypass']]);
  live.panel.open = false;
  display(live, 'HTTP_503');
  assert.equal(live.panel.open, false);
  for (const outcome of ['HTTP_ERROR', 'EXCEPTION']) {
    await t.test(outcome + ' shows the provider failure badge only in provider and unknown scopes', () => {
      const wireReceipt = { clientAttemptObserved: true, providerReceiptObserved: outcome === 'HTTP_ERROR' };
      for (const receipt of [{}, wireReceipt]) {
        const view = newView(false);
        display(view, outcome, {}, receipt);
        assert.deepEqual(view.badges.children.map(badge => badge.textContent),
          ['검색 호출 실패']);
      }
      const method = newView(false);
      display(method, outcome, {}, { receiptKind: 'provider_search_method' });
      assert.equal(method.badges.children.length, 0);
    });
  }
  const restored = newView(true);
  display(restored, 'TIMEOUT', { 'finalAnswer.presentationHeld': true });
  assert.equal(restored.panel.open, false);
  assert.deepEqual(restored.badges.children.map(badge => badge.dataset.traceTone), ['strike', 'bypass']);
});
