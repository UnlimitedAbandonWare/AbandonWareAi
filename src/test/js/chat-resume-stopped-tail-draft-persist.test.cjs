// Offline contract test (round9): two user-visible defects on the round8 base.
// Verbatim from main/resources/static/js/chat.js (extracted by brace-match):
//   preserveComposerDraft, installComposerDraftPersistence,
//   isAssistantStreamStopped, normalizeSessionIdValue, resumeStoredRunIfNeeded.
// Stubbed: DOM/network/identity helpers only.
//
// Contract under test:
// rank1 - resumeStoredRunIfNeeded reusing a cancelled run's stopped transcript
//   tail must clear the stopped latch (dataset.streamCancelState / waitStopped /
//   state==="stopped") before attach. Otherwise isActiveStreamRenderTarget
//   (:7344-7346) rejects every SSE event as "late-event" (:7550-7553),
//   terminalEventSeen never latches, and the user keeps a stale "Response
//   stopped" bubble while the attach stream ends in a silent transport-drop.
// rank2 - installComposerDraftPersistence must register pagehide AND
//   beforeunload handlers that run the existing preserveComposerDraft, so a
//   typed-but-unsent draft survives F5/navigation (boot restore at :7994).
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
function tryExtractFunction(name) {
  try { return extractFunction(name); } catch { return ''; }
}

const realCode = [
  extractFunction('preserveComposerDraft'),
  tryExtractFunction('installComposerDraftPersistence'),
  extractFunction('normalizeSessionIdValue'),
  extractFunction('isAssistantStreamStopped'),
  extractFunction('resumeStoredRunIfNeeded')
].join('\n');

const driverSrc = realCode + '\n' +
'let restoredRunResumeInFlight = null;\n' +
'let activeStreamAssistant = null;\n' +
'let activeSessionId = null;\n' +
'let activeRunToken = null;\n' +
'let assistantMessageSequence = 0;\n' +
'let streamCancelRequested = false;\n' +
'const state = { currentSessionId: null };\n' +
'globalThis.__hasInstaller = typeof installComposerDraftPersistence === "function";\n' +
'globalThis.__driveInstall = function(){ if (typeof installComposerDraftPersistence === "function") installComposerDraftPersistence(); return globalThis.__hasInstaller; };\n' +
'globalThis.__stoppedCheck = function(node){ return isAssistantStreamStopped(node); };\n' +
'globalThis.__driveResume = async function(deps){\n' +
'  restoredRunResumeInFlight = null; activeStreamAssistant = null;\n' +
'  activeSessionId = deps.activeSessionId === undefined ? 7 : deps.activeSessionId;\n' +
'  activeRunToken = deps.activeRunToken === undefined ? "tok-1" : deps.activeRunToken;\n' +
'  globalThis.dom = deps.dom;\n' +
'  globalThis.apiCall = deps.apiCall;\n' +
'  globalThis.chatTraceRequestUrl = deps.chatTraceRequestUrl || ((u) => u);\n' +
'  globalThis.withChatCorrelationHeaders = deps.withChatCorrelationHeaders || ((h) => h || {});\n' +
'  globalThis.streamChat = deps.streamChat;\n' +
'  globalThis.appendMessage = deps.appendMessage;\n' +
'  globalThis.sameActiveRunIdentity = deps.sameActiveRunIdentity || (() => true);\n' +
'  globalThis.activeRunIdentitySnapshot = deps.activeRunIdentitySnapshot || (() => ({ sessionId: 7, runToken: "tok-1" }));\n' +
'  globalThis.restoreActiveRunIdentity = deps.restoreActiveRunIdentity || (() => null);\n' +
'  return resumeStoredRunIfNeeded(7);\n' +
'};\n';

const sandbox = { console, JSON, String, Number, Boolean, Object, Array, RegExp, Error, TypeError, Promise, Date, Math, Set, Map };
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(driverSrc, sandbox, { filename: 'chatjs-extracted.js' });

function baseDom() {
  return {
    messageInput: { value: 'typed draft', disabled: false },
    sendBtn: { disabled: false },
    stopBtn: { disabled: true },
    chatMessages: { children: { length: 0 }, lastElementChild: null }
  };
}

function resumeDeps(overrides) {
  const d = {
    dom: baseDom(),
    apiCall: async () => ({ json: async () => ({ persisted: false, attachable: true, runStatus: 'cancelled', terminal: true, currentRun: false }) }),
    appendMessage: () => ({ dataset: {} }),
    streamChat: async () => {},
    setComposerBusy: () => {},
    setCoreStatus: () => {},
    acknowledgeExactRun: async () => true,
    clearActiveRunIdentityIfMatch: () => {},
    clearActiveRunIdentity: () => {},
    invalidatePendingSessionSelectionForTranscriptOwnership: () => {},
    syncSessionSelectionCapability: () => {},
    renderChatFailureNotice: () => {},
    classifyChatFailure: (x) => x,
    markAssistantStreamStopped: () => {},
    setStatusRailValue: () => {},
    isHttp403: () => false
  };
  Object.assign(d, overrides || {});
  return d;
}

(async () => {
  const results = [];
  const check = (name, cond, detail) => { results.push({ name, pass: !!cond, detail }) };

  // rank1 (a): cancelled run + stopped transcript tail -> reused AND unlatched
  // so the attach stream can render into it (gate at :7344/:7550 must pass).
  {
    const tail = { dataset: { speaker: 'assistant', sessionId: '7', state: 'stopped', streamCancelState: 'stopped', waitStopped: 'true', ariaText: 'Response stopped' } };
    let appends = 0, attachedNode = null;
    const deps = resumeDeps({
      appendMessage: () => { appends++; return { dataset: {} }; },
      streamChat: async (payload, loaderId) => { attachedNode = deps.dom.chatMessages.lastElementChild; }
    });
    deps.dom.chatMessages.lastElementChild = tail;
    for (const k of Object.keys(deps)) sandbox[k] = deps[k];
    await sandbox.__driveResume(deps);
    const unlatched = tail.dataset.state !== 'stopped'
      && tail.dataset.streamCancelState !== 'stopped'
      && tail.dataset.waitStopped !== 'true';
    check('resume-cancelled-stopped-tail-unlatched',
      appends === 0 && attachedNode === tail && unlatched && !sandbox.__stoppedCheck(tail),
      JSON.stringify({ appends, same: attachedNode === tail, state: tail.dataset.state, cancelState: tail.dataset.streamCancelState, waitStopped: tail.dataset.waitStopped }));
  }

  // rank1 (b): cancelled run + tail that was never latched -> reused, still
  // renderable, no regression vs the round8 contract.
  {
    const tail = { dataset: { speaker: 'assistant', sessionId: '7', state: 'ready', ariaText: 'partial' } };
    let appends = 0, attachedNode = null;
    const deps = resumeDeps({
      appendMessage: () => { appends++; return { dataset: {} }; },
      streamChat: async (payload, loaderId) => { attachedNode = deps.dom.chatMessages.lastElementChild; }
    });
    deps.dom.chatMessages.lastElementChild = tail;
    for (const k of Object.keys(deps)) sandbox[k] = deps[k];
    await sandbox.__driveResume(deps);
    check('resume-cancelled-clean-tail-reused',
      appends === 0 && attachedNode === tail && !sandbox.__stoppedCheck(tail),
      JSON.stringify({ appends, same: attachedNode === tail, state: tail.dataset.state }));
  }

  // rank1 (c): non-cancelled status keeps the append path (round8 boundary).
  {
    const tail = { dataset: { speaker: 'assistant', sessionId: '7', state: 'stopped', streamCancelState: 'stopped' } };
    let appends = 0;
    const deps = resumeDeps({
      apiCall: async () => ({ json: async () => ({ persisted: false, attachable: true, runStatus: 'running', terminal: false, currentRun: true }) }),
      appendMessage: () => { appends++; return { dataset: {} }; }
    });
    deps.dom.chatMessages.lastElementChild = tail;
    for (const k of Object.keys(deps)) sandbox[k] = deps[k];
    await sandbox.__driveResume(deps);
    check('resume-running-still-appends', appends === 1 && tail.dataset.state === 'stopped',
      JSON.stringify({ appends, state: tail.dataset.state }));
  }

  // rank2 (d): installer exists and registers pagehide + beforeunload on window.
  {
    const registered = [];
    sandbox.window = { addEventListener: (name, fn) => registered.push(name) };
    sandbox.dom = { messageInput: { value: 'typed draft' } };
    const has = sandbox.__driveInstall();
    check('draft-persist-registers-unload-handlers',
      has && registered.includes('pagehide') && registered.includes('beforeunload'),
      JSON.stringify({ has, registered }));
  }

  // rank2 (e): firing the registered handler writes the live draft to
  // sessionStorage under the existing chat.recoveryDraft key.
  {
    const handlers = {};
    const store = {};
    sandbox.window = { addEventListener: (name, fn) => { handlers[name] = fn; } };
    sandbox.sessionStorage = { setItem: (k, v) => { store[k] = v; } };
    sandbox.dom = { messageInput: { value: 'follow-up draft' } };
    sandbox.__driveInstall();
    if (handlers.pagehide) handlers.pagehide();
    check('draft-persist-pagehide-saves-draft',
      store['chat.recoveryDraft'] === 'follow-up draft',
      JSON.stringify(store));
  }

  let failed = 0;
  for (const res of results) {
    console.log((res.pass ? 'PASS' : 'FAIL') + ' ' + res.name + ' ' + res.detail);
    if (!res.pass) failed++;
  }
  console.log(failed === 0 ? 'PASS all ' + results.length + ' cases' : 'FAIL ' + failed + '/' + results.length + ' cases');
  process.exit(failed === 0 ? 0 : 1);
})().catch(e => { console.error('harness error: ' + (e && e.stack || e)); process.exit(2); });
