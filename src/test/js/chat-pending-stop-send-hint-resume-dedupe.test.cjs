// Offline contract test (round8): two LISTED round7 items on the live base.
// Verbatim from main/resources/static/js/chat.js (extracted by brace-match):
//   sendMessage, sendMessageUnlocked, resumeStoredRunIfNeeded,
//   isAssistantStreamStopped, normalizeSessionIdValue.
// Stubbed: DOM/network/identity helpers only.
//
// Contract under test:
// rank2 - While pendingStopBeforeToken.unresolved blocks a Send, the client must
//   re-emit the EXISTING "request outcome unknown; retry Stop" outcome line via
//   showRetryableCancelOutcome instead of returning dead-silent. Both gates are
//   covered: the sendMessage guard and the sendMessageUnlocked early return
//   after waitForPendingStreamCancel.
// rank3 - resumeStoredRunIfNeeded must NOT append a second assistant bubble when
//   the restored transcript already ends with this session's assistant row for a
//   run whose server status is "cancelled" (the /cancel endpoint already
//   persisted the "Response stopped" marker row). The existing node is reused as
//   the attach target instead.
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

function extractConst(name) {
  const start = src.indexOf('const ' + name);
  if (start < 0) throw new Error('missing const ' + name);
  const end = src.indexOf(';', start);
  return src.slice(start, end + 1);
}

const realCode = [
  extractConst('MAX_PENDING_ATTACHMENTS'),
  extractFunction('normalizeSessionIdValue'),
  extractFunction('isAssistantStreamStopped'),
  extractFunction('sendMessage'),
  extractFunction('sendMessageUnlocked'),
  extractFunction('resumeStoredRunIfNeeded')
].join('\n');

// Module-scope identifiers of chat.js become sandbox globals. __drive* bind the
// mutable state per run and return observability counters.
const driverSrc = realCode + '\n' +
'let pendingStopBeforeToken = null;\n' +
'let sendMessageInFlight = false;\n' +
'let restoredRunResumeInFlight = null;\n' +
'let chatModelCatalogReady = true;\n' +
'let chatAccessState = "ok";\n' +
'let streamCancelRequested = false;\n' +
'let streamRenderSuppressed = false;\n' +
'let activeStreamAssistant = null;\n' +
'let activeSessionId = null;\n' +
'let activeRunToken = null;\n' +
'let assistantMessageSequence = 0;\n' +
'const pendingAttachments = [];\n' +
'const state = { currentSessionId: null, latestVisibleTurnEvidence: null };\n' +
'globalThis.__setPendingStop = function(v){ pendingStopBeforeToken = v; };\n' +
'globalThis.__driveSend = async function(deps){\n' +
'  pendingStopBeforeToken = deps.pendingStopBeforeToken === undefined ? null : deps.pendingStopBeforeToken;\n' +
'  sendMessageInFlight = !!deps.sendMessageInFlight;\n' +
'  restoredRunResumeInFlight = deps.restoredRunResumeInFlight || null;\n' +
'  globalThis.dom = deps.dom;\n' +
'  globalThis.chatModelCatalogReady = deps.chatModelCatalogReady !== false;\n' +
'  globalThis.chatAccessState = deps.chatAccessState || "ok";\n' +
'  return sendMessage();\n' +
'};\n' +
'globalThis.__driveUnlocked = async function(deps){\n' +
'  pendingStopBeforeToken = deps.pendingStopBeforeToken === undefined ? null : deps.pendingStopBeforeToken;\n' +
'  streamCancelRequested = false; streamRenderSuppressed = false; activeStreamAssistant = null;\n' +
'  globalThis.dom = deps.dom;\n' +
'  globalThis.waitForPendingStreamCancel = deps.waitForPendingStreamCancel;\n' +
'  return sendMessageUnlocked("draft text");\n' +
'};\n' +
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
    messageInput: { value: 'draft text', disabled: false },
    traceStatus: {},
    sendBtn: { disabled: false },
    stopBtn: { disabled: true },
    chatMessages: { children: { length: 0 }, lastElementChild: null },
    modelSelectionMode: { value: 'strict' },
    modelSelect: { value: 'm1' },
    useRag: { checked: true },
    searchModeSelect: { value: 'AUTO' },
    executionMode: { value: 'AUTO' },
    googleSearchRescue: { dataset: {} }
  };
}

function sendDeps(overrides) {
  const d = {
    dom: baseDom(),
    clearBlankComposerDraft: () => {},
    setStatusRailValue: () => {},
    showRetryableCancelOutcome: () => {},
    waitForPendingStreamCancel: async () => {},
    sessionIdFromPayload: (p) => p && p.sessionId ? String(p.sessionId) : null,
    modelSelectionPayload: () => ({}),
    currentControlSettings: () => ({}),
    $: () => null,
    clearSelectionEntropyTrace: () => {},
    clearDirectLiteralDiagnosticsSuppression: () => {},
    clearActiveRunIdentity: () => {},
    appendMessage: () => ({ dataset: {} }),
    beginChatTransitionDebugTurn: () => {},
    suppressAnswerOnlyDiagnostics: () => {},
    invalidatePendingSessionSelectionForTranscriptOwnership: () => {},
    syncSessionSelectionCapability: () => {},
    window: { sessionStorage: { getItem: () => null } }
  };
  Object.assign(d, overrides || {});
  return d;
}

(async () => {
  const results = [];
  const check = (name, cond, detail) => { results.push({ name, pass: !!cond, detail }); };

  // rank2 (a): Send pressed while pending stop unresolved -> existing outcome
  // line re-shown; unlocked send never runs; composer draft untouched.
  {
    let outcomeCalls = [], unlockedRan = false;
    const deps = sendDeps({
      pendingStopBeforeToken: { unresolved: true },
      showRetryableCancelOutcome: (r) => outcomeCalls.push(r)
    });
    for (const k of Object.keys(deps)) sandbox[k] = deps[k];
    await sandbox.__driveSend(deps);
    check('send-unresolved-reemits-outcome',
      outcomeCalls.length === 1 && outcomeCalls[0] === 'request outcome unknown; retry Stop',
      JSON.stringify(outcomeCalls));
    check('send-unresolved-keeps-draft', deps.dom.messageInput.value === 'draft text', deps.dom.messageInput.value);
  }

  // rank2 (b): in-flight send gate stays silent (unchanged behavior).
  {
    let outcomeCalls = [];
    const deps = sendDeps({
      sendMessageInFlight: true,
      showRetryableCancelOutcome: (r) => outcomeCalls.push(r)
    });
    for (const k of Object.keys(deps)) sandbox[k] = deps[k];
    await sandbox.__driveSend(deps);
    check('send-inflight-stays-silent', outcomeCalls.length === 0, JSON.stringify(outcomeCalls));
  }

  // rank2 (c): unresolved appears during waitForPendingStreamCancel -> the
  // sendMessageUnlocked early return also re-emits the same outcome line.
  {
    let outcomeCalls = [], appended = [];
    const deps = sendDeps({
      pendingStopBeforeToken: null,
      showRetryableCancelOutcome: (r) => outcomeCalls.push(r),
      waitForPendingStreamCancel: async () => { sandbox.__setPendingStop({ unresolved: true }); },
      appendMessage: (role, text) => { appended.push(role); return { dataset: {} }; }
    });
    for (const k of Object.keys(deps)) sandbox[k] = deps[k];
    await sandbox.__driveUnlocked(deps);
    check('unlocked-unresolved-reemits-outcome',
      outcomeCalls.length === 1 && outcomeCalls[0] === 'request outcome unknown; retry Stop',
      JSON.stringify(outcomeCalls));
    check('unlocked-unresolved-no-bubbles', appended.length === 0, JSON.stringify(appended));
  }

  // rank3 (d): cancelled run + transcript already ends with this session's
  // assistant row ("Response stopped" marker) -> reuse that node, no new bubble.
  {
    const tail = { dataset: { speaker: 'assistant', sessionId: '7', state: 'stopped', streamCancelState: 'stopped' } };
    let appends = 0, attachedLoader = null;
    const deps = {
      dom: baseDom(),
      apiCall: async () => ({ json: async () => ({ persisted: false, attachable: true, runStatus: 'cancelled', terminal: true, currentRun: false }) }),
      appendMessage: () => { appends++; return { dataset: {} }; },
      streamChat: async (payload, loaderId) => { attachedLoader = loaderId; },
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
      isHttp403: () => false
    };
    deps.dom.chatMessages.lastElementChild = tail;
    for (const k of Object.keys(deps)) sandbox[k] = deps[k];
    await sandbox.__driveResume(deps);
    check('resume-cancelled-reuses-tail-bubble', appends === 0 && attachedLoader === tail.id,
      JSON.stringify({ appends, attachedLoader, tailId: tail.id }));
  }

  // rank3 (e): cancelled run + transcript tail is NOT an assistant row for this
  // session -> a fresh resume bubble is still appended (unchanged behavior).
  {
    const tail = { dataset: { speaker: 'user' } };
    let appends = 0, attachedLoader = null;
    const deps = {
      dom: baseDom(),
      apiCall: async () => ({ json: async () => ({ persisted: false, attachable: true, runStatus: 'cancelled', terminal: true, currentRun: false }) }),
      appendMessage: () => { appends++; return { dataset: {} }; },
      streamChat: async (payload, loaderId) => { attachedLoader = loaderId; },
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
      isHttp403: () => false
    };
    deps.dom.chatMessages.lastElementChild = tail;
    for (const k of Object.keys(deps)) sandbox[k] = deps[k];
    await sandbox.__driveResume(deps);
    check('resume-cancelled-user-tail-appends', appends === 1 && typeof attachedLoader === 'string' && attachedLoader.startsWith('assistant-resume-'),
      JSON.stringify({ appends, attachedLoader }));
  }

  // rank3 (f): running (non-terminal) run keeps the append path even when an
  // assistant tail exists for the session (proven scope is cancelled only).
  {
    const tail = { dataset: { speaker: 'assistant', sessionId: '7' } };
    let appends = 0;
    const deps = {
      dom: baseDom(),
      apiCall: async () => ({ json: async () => ({ persisted: false, attachable: true, runStatus: 'running', terminal: false, currentRun: true }) }),
      appendMessage: () => { appends++; return { dataset: {} }; },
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
      isHttp403: () => false
    };
    deps.dom.chatMessages.lastElementChild = tail;
    for (const k of Object.keys(deps)) sandbox[k] = deps[k];
    await sandbox.__driveResume(deps);
    check('resume-running-still-appends', appends === 1, JSON.stringify({ appends }));
  }

  let failed = 0;
  for (const res of results) {
    console.log((res.pass ? 'PASS' : 'FAIL') + ' ' + res.name + ' ' + res.detail);
    if (!res.pass) failed++;
  }
  console.log(failed === 0 ? 'PASS all ' + results.length + ' cases' : 'FAIL ' + failed + '/' + results.length + ' cases');
  process.exit(failed === 0 ? 0 : 1);
})().catch(e => { console.error('harness error: ' + (e && e.stack || e)); process.exit(2); });
