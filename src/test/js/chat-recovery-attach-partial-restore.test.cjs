// Offline contract test: exact-run recovery must keep the partial answer the
// user was reading when the re-attach fails.
// Verbatim from main/resources/static/js/chat.js (extracted by brace-match):
//   recoverExactRunAfterTransportLoss, clearAssistantPendingPlaceholder,
//   sameActiveRunIdentity, normalizeSessionIdValue, normalizeRunToken.
// Stubbed: DOM/network/status helpers only.
//
// Contract under test (round6 rank2):
// - Before the re-attach attempt the bubble is wiped (replaceChildren +
//   ariaText reset). If the attach then fails, the failure path
//   (renderChatFailureNotice) only appends the notice after the kept partial
//   when dataset.ariaText is non-empty and pendingPlaceholder !==
//   'client-wait'. The pre-wipe partial must be snapshotted and restored on
//   attach failure.
// - An attach that re-rendered MORE content than the snapshot before dropping
//   keeps the longer replayed content.
// - A bubble with no prior partial keeps today's non-partial failure path.
// - A successful attach and a non-attachable state are untouched.
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const chatJsPath = path.resolve(process.env.CHAT_JS || path.join(__dirname, '..', '..', '..', 'main', 'resources', 'static', 'js', 'chat.js'));
const src = fs.readFileSync(chatJsPath, 'utf8');

function matchBrace(text, openIdx) {
  let depth = 0, i = openIdx, quote = null;
  while (i < text.length) {
    const ch = text[i];
    if (quote) {
      if (ch === '\\') { i += 2; continue; }
      if (ch === quote) quote = null;
      i++; continue;
    }
    if (ch === '"' || ch === "'" || ch === '`') { quote = ch; i++; continue; }
    if (ch === '/' && text[i + 1] === '/') { while (i < text.length && text[i] !== '\n') i++; continue; }
    if (ch === '/' && text[i + 1] === '*') { const e = text.indexOf('*/', i + 2); i = e < 0 ? text.length : e + 2; continue; }
    if (ch === '{') depth++;
    else if (ch === '}') { depth--; if (depth === 0) return i; }
    i++;
  }
  throw new Error('unbalanced braces from ' + openIdx);
}
function matchParen(text, openIdx) {
  let depth = 0, i = openIdx, quote = null;
  while (i < text.length) {
    const ch = text[i];
    if (quote) {
      if (ch === '\\') { i += 2; continue; }
      if (ch === quote) quote = null;
      i++; continue;
    }
    if (ch === '(') depth++;
    else if (ch === ')') { depth--; if (depth === 0) return i; }
    i++;
  }
  throw new Error('unbalanced parens from ' + openIdx);
}
function extractFunction(name) {
  let start = src.indexOf('async function ' + name + '(');
  if (start < 0) start = src.indexOf('function ' + name + '(');
  if (start < 0) throw new Error('missing function ' + name);
  const closeParen = matchParen(src, src.indexOf('(', start));
  const open = src.indexOf('{', closeParen);
  return src.slice(start, matchBrace(src, open) + 1);
}

const realCode = [
  extractFunction('normalizeSessionIdValue'),
  extractFunction('normalizeRunToken'),
  extractFunction('sameActiveRunIdentity'),
  extractFunction('clearAssistantPendingPlaceholder'),
  extractFunction('snapshotRecoveredAssistantPartial'),
  extractFunction('restoreRecoveredAssistantPartial'),
  extractFunction('recoverExactRunAfterTransportLoss')
].join('\n');

const driverSrc = realCode + '\n' +
'let activeSessionId = null;\n' +
'let activeRunToken = null;\n' +
'let activeRunGeneration = 0;\n' +
'globalThis.__drive = async function(deps){\n' +
'  activeSessionId = deps.activeSessionId;\n' +
'  activeRunToken = deps.activeRunToken;\n' +
'  activeRunGeneration = deps.activeRunGeneration === undefined ? 1 : deps.activeRunGeneration;\n' +
'  globalThis.document = deps.document;\n' +
'  globalThis.window = deps.window || {};\n' +
'  globalThis.apiCall = deps.apiCall;\n' +
'  globalThis.chatTraceRequestUrl = deps.chatTraceRequestUrl || ((u) => u);\n' +
'  globalThis.withChatCorrelationHeaders = deps.withChatCorrelationHeaders || ((h) => h || {});\n' +
'  globalThis.setCoreStatus = deps.setCoreStatus || (() => {});\n' +
'  globalThis.streamChat = deps.streamChat;\n' +
'  globalThis.acknowledgeExactRun = deps.acknowledgeExactRun || (async () => true);\n' +
'  globalThis.clearActiveRunIdentityIfMatch = deps.clearActiveRunIdentityIfMatch || (() => true);\n' +
'  globalThis.setMessageContent = deps.setMessageContent || (() => {});\n' +
'  return recoverExactRunAfterTransportLoss(deps.expectedRun, deps.loaderId);\n' +
'};\n';

const sandbox = { console, JSON, String, Number, Boolean, Object, Array, RegExp, Error, TypeError, Promise, Date, Math, Set, Map };
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(driverSrc, sandbox, { filename: 'chatjs-extracted.js' });

class FakeNode {
  constructor(text) {
    this.childNodes = [];
    this.dataset = {};
    this.attributes = {};
    this._text = text === undefined ? '' : String(text);
    this.parentNode = null;
  }
  get textContent() {
    return this._text + this.childNodes.map((c) => c.textContent).join('');
  }
  set textContent(v) { this._text = String(v); this.childNodes = []; }
  appendChild(child) { child.parentNode = this; this.childNodes.push(child); return child; }
  append(...children) { children.forEach((c) => this.appendChild(c)); }
  replaceChildren(...children) {
    this.childNodes.forEach((c) => { c.parentNode = null; });
    this.childNodes = [];
    children.forEach((c) => this.appendChild(c));
  }
  remove() {
    if (this.parentNode) {
      const i = this.parentNode.childNodes.indexOf(this);
      if (i >= 0) this.parentNode.childNodes.splice(i, 1);
      this.parentNode = null;
    }
  }
  querySelector(sel) {
    if (sel === '[data-wait-progress]') {
      return this.childNodes.find((c) => c && c.dataset && c.dataset.waitProgress === 'true') || null;
    }
    return null;
  }
  setAttribute(k, v) { this.attributes[k] = String(v); }
}

function makeBubble(text) {
  const bubble = new FakeNode('');
  if (text) {
    bubble.appendChild(new FakeNode(text));
    bubble.dataset.ariaText = text;
  }
  bubble.dataset.speaker = 'assistant';
  return bubble;
}

// Simulates markAssistantClientWait marking the wiped bubble during attach.
function markClientWait(bubble) {
  const row = new FakeNode('이전 응답에 다시 연결 중');
  row.dataset.waitProgress = 'true';
  bubble.appendChild(row);
  bubble.dataset.waitProgress = 'true';
  bubble.dataset.pendingPlaceholder = 'client-wait';
}

const LOADER = 'assistant-1';

function deps(bubble, overrides) {
  const d = {
    activeSessionId: 7,
    activeRunToken: 'tok-1',
    activeRunGeneration: 3,
    expectedRun: { sessionId: 7, runToken: 'tok-1', generation: 3 },
    loaderId: LOADER,
    document: { getElementById: (id) => (id === LOADER ? bubble : null) },
    apiCall: async () => ({ json: async () => ({ attachable: true, runStatus: 'running' }) }),
    streamChat: async () => { throw new TypeError('attach transport lost'); }
  };
  Object.assign(d, overrides || {});
  return d;
}

(async () => {
  const results = [];
  const check = (name, cond, detail) => { results.push({ name, pass: !!cond, detail }); };

  // (a) attach fails after the pre-wipe: the partial the user was reading is
  //     restored, pendingPlaceholder cleared -> the existing partial-failure
  //     path appends the notice after the kept partial.
  let bubble = makeBubble('이어지던 부분 답변');
  const keptNode = bubble.childNodes[0];
  let threw = null;
  try {
    await sandbox.__drive(deps(bubble, {
      streamChat: async () => { markClientWait(bubble); throw new TypeError('attach transport lost'); }
    }));
  } catch (e) { threw = e; }
  check('attach-failure-rethrows', threw && threw.name === 'TypeError', String(threw && threw.name));
  check('partial-content-restored',
    bubble.childNodes.length === 1 && bubble.childNodes[0] === keptNode
      && bubble.textContent.includes('이어지던 부분 답변'),
    JSON.stringify({ len: bubble.childNodes.length, text: bubble.textContent }));
  check('partial-ariatext-restored', bubble.dataset.ariaText === '이어지던 부분 답변', String(bubble.dataset.ariaText));
  check('partial-failure-path-eligible',
    bubble.dataset.pendingPlaceholder !== 'client-wait' && Boolean(String(bubble.dataset.ariaText || '').trim()),
    JSON.stringify(bubble.dataset));

  // (b) no prior partial -> nothing to restore; today's non-partial failure
  //     path stays (notice replaces the wait row).
  bubble = makeBubble('');
  threw = null;
  try {
    await sandbox.__drive(deps(bubble, {
      streamChat: async () => { markClientWait(bubble); throw new TypeError('attach transport lost'); }
    }));
  } catch (e) { threw = e; }
  check('no-partial-still-throws', threw && threw.name === 'TypeError', String(threw && threw.name));
  check('no-partial-nonpartial-path',
    !String(bubble.dataset.ariaText || '').trim(), String(bubble.dataset.ariaText));

  // (c) attach succeeds -> recover returns true and the wiped/re-rendered
  //     bubble is untouched by any restore.
  bubble = makeBubble('이어지던 부분 답변');
  let ret = await sandbox.__drive(deps(bubble, {
    streamChat: async () => {
      bubble.replaceChildren(new FakeNode('완성된 전체 답변'));
      bubble.dataset.ariaText = '완성된 전체 답변';
    }
  }));
  check('attach-success-returns-true', ret === true, String(ret));
  check('attach-success-keeps-new-content', bubble.textContent === '완성된 전체 답변', bubble.textContent);

  // (d) attach re-rendered MORE content than the snapshot, then dropped ->
  //     keep the longer replayed content (the run kept writing server-side).
  bubble = makeBubble('짧은 부분');
  threw = null;
  try {
    await sandbox.__drive(deps(bubble, {
      streamChat: async () => {
        markClientWait(bubble);
        bubble.replaceChildren(new FakeNode('짧은 부분 그리고 서버에서 더 진행된 답변'));
        bubble.dataset.ariaText = '짧은 부분 그리고 서버에서 더 진행된 답변';
        throw new TypeError('attach transport lost');
      }
    }));
  } catch (e) { threw = e; }
  check('longer-replay-kept',
    threw && threw.name === 'TypeError' && bubble.textContent.includes('더 진행된 답변')
      && bubble.dataset.pendingPlaceholder !== 'client-wait',
    JSON.stringify({ text: bubble.textContent, ds: bubble.dataset }));

  // (e) run not attachable -> early false return, bubble never wiped.
  bubble = makeBubble('이어지던 부분 답변');
  ret = await sandbox.__drive(deps(bubble, {
    apiCall: async () => ({ json: async () => ({ attachable: false, runStatus: 'running' }) }),
    streamChat: async () => { throw new Error('must not be called'); }
  }));
  check('not-attachable-returns-false', ret === false, String(ret));
  check('not-attachable-bubble-untouched',
    bubble.textContent === '이어지던 부분 답변' && bubble.dataset.ariaText === '이어지던 부분 답변',
    bubble.textContent);

  let failed = 0;
  for (const res of results) {
    console.log((res.pass ? 'PASS' : 'FAIL') + ' ' + res.name + ' ' + res.detail);
    if (!res.pass) failed++;
  }
  console.log(failed === 0 ? 'PASS all ' + results.length + ' cases' : 'FAIL ' + failed + '/' + results.length + ' cases');
  process.exit(failed === 0 ? 0 : 1);
})().catch(e => { console.error('harness error: ' + (e && e.stack || e)); process.exit(2); });
