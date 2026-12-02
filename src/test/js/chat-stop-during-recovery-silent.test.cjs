// Offline contract test: a user Stop that lands while exact-run recovery is
// attaching must keep the stopped-answer silent — the send catch must not fall
// through into renderChatFailureNotice/applyChatFailureState.
// Verbatim from main/resources/static/js/chat.js (extracted by brace-match):
//   sendMessageUnlocked.
// Stubbed: DOM/network/status helpers only.
//
// Contract under test (round7 rank1):
// - Original stream error is a transport TypeError; recovery is attempted;
//   while recoverExactRunAfterTransportLoss is awaiting the attach the user
//   presses Stop (streamCancelRequested + stopped latch set by
//   applySuccessfulStreamCancel) and the attach aborts. The catch must treat
//   this as the AbortError branch (silent stop), not as a failure notice.
// - Control: identical recovery failure WITHOUT a user stop still renders the
//   failure notice exactly once (regression guard).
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

const realCode = [extractFunction('sendMessageUnlocked')].join('\n');

const driverSrc = realCode + '\n' +
'let streamCancelRequested = false;\n' +
'let streamRenderSuppressed = false;\n' +
'let activeStreamAssistant = null;\n' +
'let assistantMessageSequence = 0;\n' +
'let pendingStopBeforeToken = null;\n' +
'let restoredRunResumeInFlight = null;\n' +
'let latestStreamQueryRewriteHeartbeat = null;\n' +
'let currentTurnHealthOverlay = null;\n' +
'let sendMessageInFlight = false;\n' +
'globalThis.__simulateUserStop = function(){ streamCancelRequested = true; streamRenderSuppressed = true; };\n' +
'globalThis.__drive = async function(deps){\n' +
'  const g = globalThis;\n' +
'  Object.keys(deps.globals).forEach(function(k){ g[k] = deps.globals[k]; });\n' +
'  streamCancelRequested = false; streamRenderSuppressed = false;\n' +
'  activeStreamAssistant = null; assistantMessageSequence = 0;\n' +
'  pendingStopBeforeToken = null; restoredRunResumeInFlight = null;\n' +
'  latestStreamQueryRewriteHeartbeat = null; currentTurnHealthOverlay = null;\n' +
'  sendMessageInFlight = false;\n' +
'  return sendMessageUnlocked(deps.text);\n' +
'};\n';

const sandbox = { console, JSON, String, Number, Boolean, Object, Array, RegExp, Error, TypeError, Promise, Date, Math, Set, Map };
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(driverSrc, sandbox, { filename: 'chatjs-extracted.js' });

function makeAssistant() {
  return { id: '', dataset: {}, childNodes: [], appendChild(c) { this.childNodes.push(c); } };
}
function makeDeps(overrides) {
  const assistant = makeAssistant();
  const calls = { notice: 0, failureState: 0, errorStatus: 0, failedDiag: 0 };
  const input = { value: '', disabled: false, focus() {} };
  const globals = {
    dom: {
      messageInput: input, sendBtn: { disabled: false },
      stopBtn: { disabled: false, hidden: false, style: {} },
      useRag: { checked: true }, searchModeSelect: { value: 'AUTO' },
      modelSelect: { value: 'm' }, modelSelectionMode: { value: 'strict' },
      executionMode: { value: 'AUTO' },
      traceStatus: {}, searchStatus: {}, ragStatus: {}, chatMessages: {}
    },
    state: { currentSessionId: 7, latestVisibleTurnEvidence: null, responseModelUsed: null },
    pendingAttachments: [],
    MAX_PENDING_ATTACHMENTS: 4,
    $: () => null,
    sessionIdFromPayload: (p) => (p && p.sessionId != null ? p.sessionId : null),
    modelSelectionPayload: () => ({ model: 'm', strictModelSelection: true }),
    currentControlSettings: () => ({}),
    waitForPendingStreamCancel: async () => {},
    clearSelectionEntropyTrace: () => {},
    clearDirectLiteralDiagnosticsSuppression: () => {},
    clearActiveRunIdentity: () => {},
    appendMessage: (role) => (role === 'assistant' ? assistant : { dataset: {} }),
    beginChatTransitionDebugTurn: () => {},
    suppressAnswerOnlyDiagnostics: () => {},
    invalidatePendingSessionSelectionForTranscriptOwnership: () => {},
    syncSessionSelectionCapability: () => {},
    updateOrchestrationSignalBar: () => {},
    setStatusRailValue: () => {},
    searchModeRailValue: (v) => String(v || ''),
    renderPrimaryDiagnostic: () => {},
    selectPrimaryDiagnostic: () => ({}),
    setCoreStatus: (status) => { if (status === 'error') calls.errorStatus += 1; },
    isImagineCommand: () => null,
    submitImageJob: async () => {},
    streamChat: async () => { throw new TypeError('stream dropped before terminal event'); },
    isAssistantStreamStopped: (node) => node && node.dataset && node.dataset.stopped === 'true',
    markAssistantStreamStopped: (node) => { if (node && node.dataset) node.dataset.stopped = 'true'; },
    markActiveStreamStoppedRail: () => {},
    forgetCurrentSessionId: () => {},
    activeRunIdentitySnapshot: () => ({ sessionId: 7, runToken: 'tok-1', generation: 1 }),
    recoverExactRunAfterTransportLoss: async () => { throw new TypeError('attach transport lost'); },
    renderMessageFailedDiagnostic: () => { calls.failedDiag += 1; },
    classifyChatFailure: () => ({ failureKind: 'network_error', serverCode: null }),
    chatFailureError: (meta) => Object.assign(new Error('cf'), { chatFailure: meta }),
    renderChatFailureNotice: () => { calls.notice += 1; },
    applyChatFailureState: () => { calls.failureState += 1; },
    imageJobHandledStatus: (r) => String(r || ''),
    safeDebugCockpitDetail: (d) => String(d || ''),
    showRetryableCancelOutcome: () => {},
    renderAttachChips: () => {},
    syncSendButtonState: () => {},
    setComposerBusy: () => {},
    cancelActiveStream: async () => {}
  };
  Object.assign(globals, (overrides && overrides.globals) || {});
  return { assistant, calls, input, globals };
}

(async () => {
  const results = [];
  const check = (name, cond, detail) => { results.push({ name, pass: !!cond, detail }); };

  // (a) user Stop lands while the recovery attach is in flight -> silent stop:
  //     no failure notice, no failure state, no error status, draft cleared.
  let d = makeDeps({
    globals: {
      recoverExactRunAfterTransportLoss: async () => {
        sandbox.__simulateUserStop();
        d.assistant.dataset.stopped = 'true';
        const e = new Error('aborted'); e.name = 'AbortError';
        throw e;
      }
    }
  });
  await sandbox.__drive({ text: '질문 본문', globals: d.globals });
  check('stop-during-recovery-no-notice', d.calls.notice === 0, 'notice=' + d.calls.notice);
  check('stop-during-recovery-no-failure-state', d.calls.failureState === 0, 'failureState=' + d.calls.failureState);
  check('stop-during-recovery-no-error-status', d.calls.errorStatus === 0, 'errorStatus=' + d.calls.errorStatus);
  check('stop-during-recovery-draft-cleared', d.input.value === '', JSON.stringify(d.input.value));

  // (b) control: same recovery failure WITHOUT a user stop -> the existing
  //     failure path still renders the notice exactly once and keeps the draft.
  d = makeDeps();
  await sandbox.__drive({ text: '질문 본문', globals: d.globals });
  check('no-stop-notice-rendered', d.calls.notice === 1, 'notice=' + d.calls.notice);
  check('no-stop-failure-state', d.calls.failureState === 1, 'failureState=' + d.calls.failureState);
  check('no-stop-draft-kept', d.input.value === '질문 본문', JSON.stringify(d.input.value));

  // (c) user Stop lands but recovery had already succeeded -> early return,
  //     still no failure notice (regression guard for the new early check).
  d = makeDeps({
    globals: {
      recoverExactRunAfterTransportLoss: async () => {
        sandbox.__simulateUserStop();
        d.assistant.dataset.stopped = 'true';
        return true;
      }
    }
  });
  await sandbox.__drive({ text: '질문 본문', globals: d.globals });
  check('stop-after-recovered-no-notice', d.calls.notice === 0, 'notice=' + d.calls.notice);
  check('stop-after-recovered-draft-cleared', d.input.value === '', JSON.stringify(d.input.value));

  let failed = 0;
  for (const res of results) {
    console.log((res.pass ? 'PASS' : 'FAIL') + ' ' + res.name + ' ' + res.detail);
    if (!res.pass) failed++;
  }
  console.log(failed === 0 ? 'PASS all ' + results.length + ' cases' : 'FAIL ' + failed + '/' + results.length + ' cases');
  process.exit(failed === 0 ? 0 : 1);
})().catch(e => { console.error('harness error: ' + (e && e.stack || e)); process.exit(2); });
