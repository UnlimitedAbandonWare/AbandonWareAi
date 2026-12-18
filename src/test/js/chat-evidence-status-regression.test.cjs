const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const chat = fs.readFileSync('main/resources/static/js/chat.js', 'utf8');
const progress = fs.readFileSync('main/resources/static/js/chat-progress-view.js', 'utf8');
const topLevel = /\n(?:async\s+)?function\s|\n(?:const|let|var|class)\s|\n(?:if|for|while|switch|try|do)\b/;

function declaration(name) {
  const start = new RegExp('\n(?:function|const) ' + name + '\\b').exec(chat);
  assert.ok(start, 'chat.js declaration missing: ' + name);
  const rest = chat.slice(start.index + 1);
  const next = topLevel.exec(rest);
  return next ? rest.slice(0, next.index) : rest;
}

// Only the DOM operations used by the two render paths are needed in this VM.
class Element {
  dataset = {};
  children = [];
  classList = { toggle() {} };
  ownText = '';

  get textContent() {
    return this.ownText + this.children.map(child => child.textContent).join('');
  }

  set textContent(value) {
    this.ownText = value;
    this.children = [];
  }

  get childElementCount() { return this.children.length; }
  get lastElementChild() { return this.children.at(-1); }

  append(...nodes) { this.children.push(...nodes); }
  appendChild(node) { this.append(node); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute() {}
  addEventListener() {}
  querySelector() { return null; }
  matches(selector) { return selector.includes('evidence-rail') && this.className === 'evidence-rail' && this.dataset.role === 'evidence'; }
  contains(node) { return this.children.includes(node); }
}

function loadEvidenceRail() {
  const noop = () => {};
  const context = vm.createContext({
    window: {},
    document: { createElement: () => new Element() },
    Set,
    state: {},
    dom: {},
    currentTurnHealthOverlay: { kind: 'ready' },
    currentTurnRecoveryState: {},
    UNKNOWN_ANSWER_MODES: new Set(),
    shouldSuppressMessageDiagnostics: () => false,
    citedEvidenceMarkersFromText: () => new Set(),
    isRenderableEvidenceItem: () => false,
    markChatDiagnosticNode: noop,
    recordChatTransitionDebug: noop,
    selectPrimaryDiagnostic: noop,
    renderPrimaryDiagnostic: noop,
    presentObservedDecision: noop,
    renderDecisionRibbon: noop,
    rememberVisibleTurnEvidence: noop,
    mountEvidenceRail: holder => holder
  });
  const functions = [
    'normalizedAnswerMode', 'finalAnswerMode', 'projectExecutionTraceForEvidence',
    'evidenceTraceFacts', 'boundedEvidenceCount', 'hasPositiveEvidenceCount',
    'successfulRetrievalCount', 'evidenceRetrievalRows', 'allExecutedRetrievalsZero',
    'webRetrievalReturnedHits', 'finalVerificationIncompleteWithZeroPublicCitations',
    'emptyEvidenceState', 'prioritizedEvidenceItems', 'evidenceCitationState',
    'presentEvidenceQuality', 'hasExplicitExternalUnavailable', 'appendEvidenceQualityBadge',
    'evidenceRailSignature', 'latestEvidenceRail', 'mountEvidenceRail', 'renderEvidenceRail',
    'appendRestoredTranscriptMessage'
  ];
  Object.assign(context, {
    appendMessage: () => new Element(),
    restoredMessageRenderState: () => ({}),
    enhanceAnswerPresentation: noop,
    renderExecutionModeReceipt: noop,
    renderRestoredTurnTrace: noop,
    scrollChatToLatestAssistant: noop,
    executionModeReceipts: new WeakMap(),
    evidenceTitle: item => item?.title || '',
    evidenceHost: () => '',
    evidenceValue: () => ''
  });
  context.mountEvidenceRail = (holder, target, items) => {
    target?.appendChild?.(holder);
    return holder;
  };
  vm.runInContext(functions.map(declaration).join('\n'), context);
  return context;
}

function observedRetrieval(outcome, returnedCount, facts = {}) {
  return {
    answerMode: 'RAG',
    pipeline: { vectorRetrievals: [{ outcome: 'ZERO', returnedCount: 0 }] },
    executionTrace: { facts, searches: [{ provider: 'Brave', outcome, returnedCount }] },
    citedMarkers: new Set()
  };
}

test('the rail attributes a body marker to one document in the same answer', async t => {
  const window = { ChatEvidenceGraph: require('../../../main/resources/static/js/chat-evidence-graph.js').create({}) };
  const context = vm.createContext({ window, URL, Set, safeDebugCockpitDetail: String });
  vm.runInContext(fs.readFileSync('main/resources/static/js/vendor/chat/marked-18.0.14.min.js', 'utf8'), context);
  window.marked = context.marked;
  vm.runInContext(fs.readFileSync('main/resources/static/js/chat-answer-renderer.js', 'utf8'), context);
  window.ChatAnswerRenderer = context.ChatAnswerRenderer;
  vm.runInContext(['evidenceValue', 'evidenceMarker', 'evidenceUrl', 'citedEvidenceMarkersFromText',
    'evidenceCitationState'].map(declaration).join('\n'), context);
  const source = 'https://docs.example.org/guide';
  const guide = { marker: 'W1', title: 'Guide', source };
  const other = { ...guide, source: 'https://docs.example.org/other' };
  const state = (items, answerText) => context.evidenceCitationState(items, { answerText });
  assert.equal(state([guide], `See [W1](${source}#overview).`), 'cited');
  assert.equal(state([guide], `See [[W1]](${source}).`), 'cited');
  assert.equal(context.citedEvidenceMarkersFromText(`See [W1](${source}).`, [guide], false).size, 0);
  assert.equal(state([guide], `See [W1](${source}#/other).`), 'searched-but-uncited');
  assert.equal(state([guide], 'See [W1](https://docs.example.org/other).'), 'searched-but-uncited');
  assert.equal(state([guide, other], 'See [W1].'), 'searched-but-uncited');
  assert.equal(state([guide, other], `See [W1](${other.source}).`), 'searched-but-uncited');
  assert.equal(state([guide, { ...other, marker: 'W2' }], 'See [W1].'), 'partially-cited');
  const both = [guide, { ...other, marker: 'W2' }];
  const readMarkers = (answerText, items = both, renderedMarkdown = true) =>
    [...context.citedEvidenceMarkersFromText(answerText, items, renderedMarkdown)];
  const mixed = 'See [W1].\n\n' + String.fromCharCode(96).repeat(3) +
    '\n[W2]\n' + String.fromCharCode(96).repeat(3);
  assert.deepEqual(readMarkers(mixed), ['W1']);
  assert.equal(state(both, mixed), 'partially-cited');
  assert.equal(state([guide], mixed), 'cited');
  for (const block of ['$$\n### Sources\n[W2]\n$$', '\\[\n### Sources\n[W2]\n\\]']) {
    const mathBeforeClaim = block + '\n\nSee [W1].\n\n### References\n- [W2] Repository';
    assert.deepEqual(readMarkers(mathBeforeClaim), ['W1'], block);
    assert.equal(state(both, mathBeforeClaim), 'partially-cited', block);
  }
  assert.deepEqual(readMarkers('See $[W2]$ and \\([W2]\\), then [W1].'), ['W1']);
  await t.test('code fences and currency cannot act as math delimiters', () => {
    for (const [open, close] of [['$$', '$$'], ['\\[', '\\]']]) {
      for (const fence of ['~~~', String.fromCharCode(96).repeat(3)]) {
        const example = fence + 'txt\n' + close + '\n[W2]\n' + fence;
        const prose = 'See [W1].\n\n';
        assert.deepEqual(readMarkers(open + '\n\n' + prose + example), ['W1']);
        assert.deepEqual(readMarkers(open + '\n[W2]\n' + close + '\n\n' + prose + example), ['W1']);
      }
    }
    assert.deepEqual(readMarkers('The estimate is $5 then claim [W1].'), ['W1']);
    assert.deepEqual(readMarkers('The estimate is $5 [W1] and the upper price is $10.'), ['W1']);
  });
  for (const heading of ['Sources', 'Evidence', 'References', 'Citations', 'cItAtIoNs']) {
    const appendixOnly = 'An answer.\n\n---\n  ### ' + heading + ' \t\n- [W1]';
    assert.deepEqual(readMarkers(appendixOnly), [], heading);
    assert.equal(state([guide], appendixOnly), 'searched-but-uncited', heading);
  }
  for (const body of ['## Sources\n\nSee [W1].', '> ### Sources\n>\n> See [W1].',
    '- ### Sources\n\n  See [W1].', '### Sources ###\n\nSee [W1].']) {
    assert.deepEqual(readMarkers(body), ['W1'], body);
    assert.equal(state([guide], body), 'cited', body);
  }
  assert.deepEqual(readMarkers('No markers.'), []);
  assert.deepEqual(readMarkers('See [W1].\n\n### References\n- [W2]\n' + 'x'.repeat(200000)), []);
  const mathExamples = ['See $[W2]$.', '$$\n[W2]\n$$', 'See \\([W2]\\).', '\\[\n[W2]\n\\]'];
  const prose = 'See [W1].';
  await t.test('plain rendering and oversized answers keep only unambiguous citation inputs', () => {
    const long = 'x'.repeat(200000);
    for (const text of mathExamples) {
      assert.deepEqual(readMarkers(text, both, false), [], text);
      assert.deepEqual(readMarkers(text + '\n\n' + long), [], text);
    }
    assert.deepEqual(readMarkers(prose, both, false), ['W1']);
    assert.deepEqual(readMarkers(prose + '\n\n' + long), ['W1']);
  });
  await t.test('raw Marked cannot classify math as citable prose', () => {
    delete window.ChatAnswerRenderer;
    for (const text of mathExamples) assert.deepEqual(readMarkers(text), [], text);
    assert.deepEqual(readMarkers(prose), ['W1']);
  });
  await t.test('no lexer keeps the plain prose fallback without promoting math', () => {
    delete window.marked;
    for (const text of mathExamples) assert.deepEqual(readMarkers(text), [], text);
    assert.deepEqual(readMarkers('An answer.\n\n### Evidence\n- [W1]'), []);
    assert.equal(state([guide, other], prose), 'searched-but-uncited');
    assert.equal(state([guide], '    [W1]\n'), 'searched-but-uncited');
    assert.equal(state([guide], '\\[W1]'), 'searched-but-uncited');
    assert.equal(state([guide], prose), 'cited');
  });
  await t.test('lexer failure never promotes ambiguous math but keeps plain prose', () => {
    window.ChatAnswerRenderer = { lex() { throw new Error('lexer fixture error'); } };
    for (const text of mathExamples) assert.deepEqual(readMarkers(text), [], text);
    assert.deepEqual(readMarkers(prose), ['W1']);
  });
});

test('the empty rail shows retrieved evidence with an unverified answer', () => {
  const { emptyEvidenceState, renderEvidenceRail } = loadEvidenceRail();
  const observed = observedRetrieval('OK', 8, {
    'prompt.citableEvidenceCount': 5,
    'finalAnswer.publicEvidenceCount': 0,
    'finalAnswer.releaseStatus': 'UNVERIFIED',
    'factVerifier.terminalReason': 'insufficient'
  });
  const expected = '검색 자료 확보 · 답변 검증 미완료';

  assert.equal(emptyEvidenceState(observed).badgeLabel, expected);
  assert.equal(emptyEvidenceState(observed).text, expected);
  const rail = renderEvidenceRail([], null, observed);
  assert.equal(rail.children.find(el => el.dataset.role === 'evidence-quality').textContent, expected);
  assert.equal(rail.children.find(el => el.className === 'evidence-more').textContent.trim(), expected);
  assert.doesNotMatch(rail.textContent, /외부 검색 근거 없음/);
});

test('search zero requires all executed retrievals to return zero', () => {
  const { allExecutedRetrievalsZero, emptyEvidenceState } = loadEvidenceRail();
  const hits = observedRetrieval('OK', 8);
  const empty = observedRetrieval('TRUE_ZERO', 0);

  assert.equal(allExecutedRetrievalsZero(hits), false);
  assert.notEqual(emptyEvidenceState(hits).badgeLabel, '검색 결과 없음');
  assert.equal(allExecutedRetrievalsZero(empty), true);
  assert.equal(emptyEvidenceState(empty).badgeLabel, '검색 결과 없음');
});

test('restored trace distinguishes skipped correction from terminal verification', () => {
  const transcript = new Element();
  const assistant = new Element();
  assistant.dataset.state = 'ready';
  assistant.matches = selector => selector === '.message.assistant';
  assistant.after = panel => transcript.append(panel);
  transcript.append(assistant);

  const window = {};
  vm.runInNewContext(progress, {
    window,
    document: {
      getElementById: id => id === 'chatWindow' ? transcript : null,
      createElement: () => new Element(),
      addEventListener() {}
    },
    MutationObserver: class { observe() {} }
  });
  window.AwxChatProgressView.restore(assistant, {
    executionTrace: { facts: {
      'factVerifier.corrective.attempts': 0,
      'factVerifier.corrective.firstStage': 'not_run',
      'factVerifier.corrective.firstReason': 'not_run',
      'factVerifier.terminalStage': 'meta_check',
      'factVerifier.terminalReason': 'insufficient',
      'rag.dynamic.agentCalls': 1,
      'chat.agentOrch.executedAgents': 'nova-core',
      'chat.agentOrch.stage': 'defense_verify',
      'chat.agentOrch.verifyVerdict': 'PARTIAL',
      'chat.agentOrch.synergyApplied': true
    } }
  });

  const trace = transcript.lastElementChild.textContent;
  assert.match(trace, /교정 시작 단계 미실행/);
  assert.match(trace, /교정 시작 사유 미실행/);
  assert.match(trace, /검증 종료 단계 meta_check/);
  assert.match(trace, /검증 종료 결과 insufficient/);
  assert.match(trace, /nova-core/);
  assert.match(trace, /defense_verify/);
  assert.match(trace, /PARTIAL/);
  assert.doesNotMatch(trace, /첫 검증 문제 단계 not_run/);
});

test('transcript restore renders retrieved-unverified rail even when evidence array is empty', () => {
  const { appendRestoredTranscriptMessage, latestEvidenceRail } = loadEvidenceRail();
  const node = appendRestoredTranscriptMessage({
    role: 'assistant',
    content: '검증 미완료 안내',
    turnId: 42,
    evidence: [],
    executionTrace: {
      facts: {
        'prompt.webCount': 5,
        'prompt.citableEvidenceCount': 5,
        'finalAnswer.publicEvidenceCount': 0,
        'finalAnswer.releaseStatus': 'UNVERIFIED',
        'finalAnswer.releaseReason': 'verification_insufficient_guidance',
        'factVerifier.terminalReason': 'insufficient'
      },
      searches: [{ provider: 'Brave', outcome: 'OK', returnedCount: 8, afterFilterCount: 8 }]
    }
  }, 1, new Map());
  const rail = latestEvidenceRail(node);
  assert.ok(rail, 'restored message with empty evidence array should mount retrieved-unverified rail');
  assert.equal(rail.dataset.explicitEmpty, 'true');
  assert.match(rail.textContent, /검색 자료 확보 · 답변 검증 미완료/);
});

test('positive pipeline.webCount without provider rows does not report zero search results', () => {
  const { allExecutedRetrievalsZero, renderEvidenceRail } = loadEvidenceRail();
  const ctx = {
    answerMode: 'RAG',
    pipeline: { webCount: 5, vectorRetrievals: [{ outcome: 'ZERO', keptCount: 0 }] },
    executionTrace: { facts: { 'prompt.webCount': 5, 'finalAnswer.publicEvidenceCount': 0 } },
    citedMarkers: new Set()
  };
  assert.equal(allExecutedRetrievalsZero(ctx), false);
  const rail = renderEvidenceRail([], null, ctx);
  assert.doesNotMatch(rail.textContent, /검색 결과 없음/);
});

test('restored evidence and progress agree for rejected and passed answers with zero public citations', () => {
  const { emptyEvidenceState } = loadEvidenceRail();
  for (const [verification, release, expected, other] of [
    ['rejected', 'REJECT', '답변 검증 미완료', '출처 연결 미완료'],
    ['pass', 'UNVERIFIED', '출처 연결 미완료', '답변 검증 미완료'],
    ['pass', 'HOLD', '출처 연결 미완료', '답변 검증 미완료']
  ]) {
    const context = observedRetrieval('OK', 8, {
      'prompt.webCount': 3,
      'finalAnswer.publicEvidenceCount': 0,
      'finalAnswer.verificationStatus': verification,
      'finalAnswer.releaseStatus': release,
      'finalAnswer.evidenceReleaseState': 'metadata_incomplete',
      'factVerifier.corrective.stopReason': verification === 'rejected' ? 'reverification_unknown' : 'not_run'
    });
    const transcript = new Element();
    const assistant = new Element();
    assistant.dataset.state = 'ready';
    assistant.matches = selector => selector === '.message.assistant';
    assistant.after = panel => transcript.append(panel);
    transcript.append(assistant);
    const window = {};
    vm.runInNewContext(progress, {
      window,
      document: {
        getElementById: id => id === 'chatWindow' ? transcript : null,
        createElement: () => new Element(),
        addEventListener() {}
      },
      MutationObserver: class { observe() {} }
    });
    window.AwxChatProgressView.restore(assistant, context);

    assert.equal(emptyEvidenceState(context).badgeLabel, '검색 자료 확보 · ' + expected);
    assert.match(transcript.lastElementChild.textContent, new RegExp('검색 자료 확보 · ' + expected));
    assert.doesNotMatch(transcript.lastElementChild.textContent, new RegExp('검색 자료 확보 · ' + other));
  }
});
