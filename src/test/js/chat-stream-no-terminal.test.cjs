// Offline contract test: /chat SSE reader with no terminal event.
// Verbatim from main/resources/static/js/chat.js (extracted by brace-match):
//   sseFieldValue, streamProtocolError, createSseEventParser, decodeSseEvent,
//   sseFailureCode, the reader onEvent(event){...} body, the while-read block
//   (done/catch paths incl. the abort check), and streamAbortOrTransportDropError
//   when present. Stubbed: DOM/network/run-identity helpers only.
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
    if (ch === '"' || ch === "'" || ch === '`') { quote = ch; i++; continue; }
    if (ch === '(') depth++;
    else if (ch === ')') { depth--; if (depth === 0) return i; }
    i++;
  }
  throw new Error('unbalanced parens from ' + openIdx);
}
function extractFunction(name) {
  const start = src.indexOf('function ' + name + '(');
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

// Real reader onEvent body (object-literal method syntax, verbatim).
const onEventMark = 'onEvent(event) {';
const onEventIdx = src.indexOf(onEventMark, src.indexOf('terminalEventSeen = false'));
if (onEventIdx < 0) throw new Error('missing reader onEvent');
const onEventSrc = src.slice(onEventIdx, matchBrace(src, src.indexOf('{', onEventIdx)) + 1);

// Real reader block: while-read loop through the !terminalEventSeen guard.
const readerMark = 'const reader = response.body.getReader();';
const whileIdx = src.indexOf('while (true) {', src.indexOf(readerMark));
const guardMark = 'if (!terminalEventSeen) {';
const guardIdx = src.indexOf(guardMark, whileIdx);
if (whileIdx < 0 || guardIdx < 0) throw new Error('missing reader block');
const readerBlock = src.slice(whileIdx, matchBrace(src, src.indexOf('{', guardIdx)) + 1);

// Real helper once patched; on the unpatched base the block calls streamAbortError().
const helperMark = 'streamAbortOrTransportDropError';
let helperSrc = '';
const helperIdx = src.indexOf(helperMark);
if (helperIdx >= 0) {
  const cIdx = src.lastIndexOf('const ', helperIdx);
  const end = src.indexOf('};', helperIdx);
  helperSrc = src.slice(cIdx, end + 2);
}
if (readerBlock.includes(helperMark) || onEventSrc.includes(helperMark)) {
  if (!helperSrc) throw new Error('reader references ' + helperMark + ' but helper not found');
}

const realCode = [
  'const MAX_SSE_EVENT_UTF8_BYTES = 131072;',
  extractConst('CHAT_FAILURE_BODY_CODES'),
  'const CHAT_FAILURE_STREAM_CODES = new Set(CHAT_FAILURE_BODY_CODES);',
  extractFunction('sseFieldValue'),
  extractFunction('streamProtocolError'),
  extractFunction('createSseEventParser'),
  extractFunction('decodeSseEvent'),
  extractFunction('sseFailureCode'),
  'function chatFailureError(meta){const e=new Error("chat_failure");e.chatFailure=meta;return e;}',
  'function classifyChatFailure(input){input=input||{};return {failureKind:"stream_failed",serverCode:input.streamCode||input.protocolCode||null,retryable:false,status:null,nextAction:"check_run"};}'
].join('\n');

// Driver injects deps and runs the REAL reader block verbatim. The helper is
// injected inside __drive so its terminalEventSeen/streamCancelRequested guard
// closes over the real per-run locals, exactly as in streamChat.
const driverSrc = realCode + '\n' +
'globalThis.__drive = async function(items, deps){\n' +
'  const assistant = deps.assistant, currentStreamController = deps.currentStreamController, response = deps.response;\n' +
'  const {isActiveStreamRenderTarget, recordChatTransitionDebug, renderChatEvent, streamAbortRequested, streamAbortError,\n' +
'    acknowledgeExactRun, clearActiveRunIdentity, clearActiveRunIdentityIfMatch, activeRunIdentitySnapshot,\n' +
'    isAssistantStreamStopped, responseHeader, streamWaitMs, nowMs} = deps;\n' +
'  let terminalEventSeen = false, terminalFailureMeta = null, finalAckPromise = null, firstAnswerSeen = false;\n' +
'  let streamRenderSuppressed = false;\n' +
'  let streamCancelRequested = deps.streamCancelRequested === true;\n' +
'  let lastTransportProgressAt = 0;\n' +
'  const clientDeadlinePromise = null;\n' +
(helperSrc ? '  ' + helperSrc.replace(/\n/g, '\n  ') + '\n' : '') +
'  const reader = {\n' +
'    q: items.slice(),\n' +
'    read() {\n' +
'      const it = this.q.length ? this.q.shift() : { done: true };\n' +
'      if (it && it.throw) return Promise.reject(it.throw);\n' +
'      if (it && it.done) return Promise.resolve({ value: undefined, done: true });\n' +
'      return Promise.resolve({ value: it, done: false });\n' +
'    }\n' +
'  };\n' +
'  const parser = createSseEventParser({\n' + onEventSrc + '\n  });\n' +
'  try {\n' + readerBlock + '\n' +
'  } catch (e) { return { thrown: e, terminalEventSeen }; }\n' +
'  return { thrown: null, terminalEventSeen };\n' +
'};\n';

const sandbox = { TextDecoder, TextEncoder, console, JSON, String, Number, Boolean, Object, Array, RegExp, Error, TypeError, Promise, Date, Math, Set, Map };
vm.createContext(sandbox);
vm.runInContext(driverSrc, sandbox, { filename: 'chatjs-extracted.js' });

const enc = new TextEncoder();
const evt = (type, obj) => enc.encode('event: ' + type + '\ndata: ' + JSON.stringify(obj) + '\n\n');
const EV = {
  token: evt('token', { type: 'token', data: 'partial answer' }),
  error: evt('error', { type: 'error', data: 'stream_failed' }),
  final: evt('final', { type: 'final', data: 'done text', sessionId: 1 })
};

// Caller-catch semantics mirror sendMessageUnlocked (~chat.js:7180-7244):
// silent only for AbortError / streamCancelRequested / already-stopped bubble;
// every other surfaced error renders the existing failure notice exactly once.
function callerOutcome(thrown, ctx) {
  if (!thrown) return { notices: 0, silent: false, done: true };
  if (thrown.name === 'AbortError' || ctx.streamCancelRequested || ctx.assistantStopped) {
    return { notices: 0, silent: true };
  }
  return { notices: 1, silent: false, code: thrown.chatFailure ? (thrown.chatFailure.serverCode || 'typed') : thrown.name };
}

function runCase(name, items, depOverrides) {
  const bubble = { dataset: {}, textContent: '' };
  const deps = {
    assistant: bubble,
    currentStreamController: { signal: { aborted: false } },
    response: {},
    isActiveStreamRenderTarget: () => true,
    recordChatTransitionDebug: () => {},
    renderChatEvent: (payload, b, type) => {
      if (type === 'final' || type === 'token') {
        const t = String((payload && payload.data) || '');
        if (t) { b.textContent += t; b.dataset.ariaText = b.textContent; }
      }
    },
    streamAbortRequested: () => deps.currentStreamController.signal.aborted,
    streamAbortError: () => { const e = new Error('aborted'); e.name = 'AbortError'; return e; },
    acknowledgeExactRun: () => Promise.resolve(true),
    clearActiveRunIdentity: () => {},
    clearActiveRunIdentityIfMatch: () => {},
    activeRunIdentitySnapshot: () => null,
    isAssistantStreamStopped: () => false,
    responseHeader: () => '',
    streamWaitMs: () => 0,
    nowMs: () => Date.now(),
    streamCancelRequested: false
  };
  Object.assign(deps, depOverrides || {});
  return sandbox.__drive(items, deps).then(res => {
    const out = callerOutcome(res.thrown, { streamCancelRequested: deps.streamCancelRequested, assistantStopped: false });
    return { name, out, thrown: res.thrown ? (res.thrown.chatFailure ? 'chat_failure:' + res.thrown.chatFailure.serverCode : res.thrown.name) : null };
  });
}

(async () => {
  const results = [];
  const check = (name, cond, detail) => { results.push({ name, pass: !!cond, detail }); };

  // (a) body ends after tokens, no terminal event -> one failure notice.
  let r = await runCase('eof-no-terminal', [EV.token, { done: true }]);
  check('eof-no-terminal', r.out.notices === 1 && !r.out.silent, JSON.stringify(r));

  // (b) body throws mid-stream -> one failure notice.
  const netErr = new TypeError('network error');
  r = await runCase('body-throw', [EV.token, { throw: netErr }]);
  check('body-throw', r.out.notices === 1 && !r.out.silent, JSON.stringify(r));

  // (c) error then final -> exactly one notice, never two.
  r = await runCase('error-then-final', [EV.error, EV.final, { done: true }]);
  check('error-then-final', r.out.notices === 1, JSON.stringify(r));

  // (d) user-initiated cancel -> stays silent.
  r = await runCase('user-cancel', [EV.token, { done: true }], {
    streamCancelRequested: true,
    currentStreamController: { signal: { aborted: true } }
  });
  check('user-cancel', r.out.notices === 0 && r.out.silent, JSON.stringify(r));

  // (e) non-user abort (transport/proxy cut, deadline-driven abort) before any
  // terminal event -> must NOT be silent; renders the existing failure notice.
  r = await runCase('foreign-abort', [EV.token, { done: true }], {
    currentStreamController: { signal: { aborted: true } }
  });
  check('foreign-abort', r.out.notices === 1 && !r.out.silent, JSON.stringify(r));

  // (f) foreign abort racing an unparsed final chunk: the final is already lost
  // to the transport cut -> still a drop, so exactly one failure notice.
  r = await runCase('foreign-abort-pending-final', [EV.final, { done: true }], {
    currentStreamController: { signal: { aborted: true } }
  });
  check('foreign-abort-pending-final', r.out.notices === 1 && !r.out.silent, JSON.stringify(r));

  let failed = 0;
  for (const res of results) {
    console.log((res.pass ? 'PASS' : 'FAIL') + ' ' + res.name + ' ' + res.detail);
    if (!res.pass) failed++;
  }
  console.log(failed === 0 ? 'PASS all ' + results.length + ' cases' : 'FAIL ' + failed + '/' + results.length + ' cases');
  process.exit(failed === 0 ? 0 : 1);
})().catch(e => { console.error('harness error: ' + (e && e.stack || e)); process.exit(2); });
