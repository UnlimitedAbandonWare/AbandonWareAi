// Offline contract test: /chat SSE ordering around terminal events (model_unavailable).
// Verbatim from main/resources/static/js/chat.js (extracted by brace-match):
//   sseFieldValue, streamProtocolError, createSseEventParser, decodeSseEvent, sseFailureCode,
//   CHAT_FAILURE_BODY_CODES/STREAM_CODES, and the stream-reader onEvent(event){...} body.
// Stubbed (DOM/network only): renderChatEvent bubble effect, failure-notice render,
// run-identity/ack helpers. All code deciding WHICH events reach the renderer is real.
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const argv = {};
for (const a of process.argv.slice(2)) {
  const m = a.match(/^--([^=]+)(?:=(.*))?$/);
  if (m) argv[m[1]] = m[2] === undefined ? true : m[2];
}
const chatJsPath = path.resolve(argv['chat-js'] || path.join(__dirname, '..', 'main', 'resources', 'static', 'js', 'chat.js'));
const msePath = path.resolve(argv.mse || path.join(__dirname, '..', 'main', 'java', 'com', 'example', 'lms', 'llm', 'ModelSelectionException.java'));
const order = String(argv.order || 'final-first');
const src = fs.readFileSync(chatJsPath, 'utf8');

// Brace matcher that skips string/comment literals (template literals handled as strings).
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
// Match the parameter-list parens first so a destructured `({` signature is skipped.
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
// The real reader-loop onEvent body (object-literal method syntax, verbatim).
const onEventMark = 'onEvent(event) {';
const onEventIdx = src.indexOf(onEventMark, src.indexOf('terminalEventSeen = false'));
if (onEventIdx < 0) throw new Error('missing reader onEvent');
const onEventSrc = src.slice(onEventIdx, matchBrace(src, src.indexOf('{', onEventIdx)) + 1);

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
  // Real classifyChatFailure only shapes thrown meta; the renderer decision never reads it.
  'function classifyChatFailure(input){input=input||{};return {failureKind:"stream_failed",serverCode:input.streamCode||input.protocolCode||null,retryable:false,status:null,nextAction:"check_run"};}'
].join('\n');

// Driver mirrors the chat.js reader loop (parser.push -> throw meta -> break on terminal).
const driverSrc = realCode + '\n' +
'globalThis.__drive = async function(chunks, deps){\n' +
'  const assistant = deps.assistant, currentStreamController = deps.currentStreamController, response = deps.response;\n' +
'  const {isActiveStreamRenderTarget, recordChatTransitionDebug, renderChatEvent, streamAbortRequested, streamAbortError,\n' +
'    acknowledgeExactRun, clearActiveRunIdentity, clearActiveRunIdentityIfMatch, activeRunIdentitySnapshot,\n' +
'    isAssistantStreamStopped, responseHeader} = deps;\n' +
'  let terminalEventSeen = false, terminalFailureMeta = null, finalAckPromise = null, firstAnswerSeen = false;\n' +
'  let streamRenderSuppressed = false, streamCancelRequested = false;\n' +
'  const parser = createSseEventParser({\n' + onEventSrc + '\n  });\n' +
'  try {\n' +
'    for (const chunk of chunks) {\n' +
'      parser.push(chunk);\n' +
'      if (terminalFailureMeta) throw chatFailureError(terminalFailureMeta);\n' +
'      if (terminalEventSeen) break;\n' +
'    }\n' +
'    parser.finish();\n' +
'    if (terminalFailureMeta) throw chatFailureError(terminalFailureMeta);\n' +
'    if (finalAckPromise) await finalAckPromise;\n' +
'  } catch (e) { return { thrown: e, terminalEventSeen }; }\n' +
'  return { thrown: null, terminalEventSeen };\n' +
'};\n';

const sandbox = { TextDecoder, TextEncoder, console, JSON, String, Number, Boolean, Object, Array, RegExp, Error, Promise, Date, Math, Set, Map };
vm.createContext(sandbox);
vm.runInContext(driverSrc, sandbox, { filename: 'chatjs-extracted.js' });

// Korean user line: byte-exact SSOT = ModelSelectionException.userMessage default arm.
const mse = fs.readFileSync(msePath, 'utf8');
const km = mse.match(/default -> "([^"]+)"/);
const koreanLine = km ? km[1] : '';
const finalText = koreanLine + ' [model_unavailable]';

const enc = new TextEncoder();
const evt = (type, obj) => enc.encode('event: ' + type + '\ndata: ' + JSON.stringify(obj) + '\n\n');
const EV = {
  error: evt('error', { type: 'error', data: 'model_unavailable' }),
  final: evt('final', { type: 'final', data: finalText, sessionId: 1 }),
  status: evt('status', { type: 'status', statusSignal: { code: 'stream', phase: 'error' } })
};
const ORDERS = {
  'error-first': [EV.error, EV.final],
  'final-first': [EV.final, EV.error],
  'final-only': [EV.final],
  'error-only': [EV.error],
  'full-reorder': [EV.status, EV.final, EV.error]
};
const chunks = ORDERS[order];
if (!chunks) { console.error('unknown order ' + order); process.exit(2); }

const dispatched = [];
const bubble = { dataset: {}, textContent: '' };
const deps = {
  assistant: bubble,
  currentStreamController: { signal: { aborted: false } },
  response: {},
  isActiveStreamRenderTarget: () => true,
  recordChatTransitionDebug: () => {},
  // Mirrors renderChatEvent branches: "final" renders payload.data into the bubble;
  // "error" writes the literal message_failed.
  renderChatEvent: (payload, b, type) => {
    dispatched.push(type);
    if (type === 'final') {
      const t = String((payload && payload.data) || '');
      if (t) { b.textContent = t; b.dataset.ariaText = t; }
    } else if (type === 'error') { b.textContent = 'message_failed'; b.dataset.ariaText = 'message_failed'; }
  },
  streamAbortRequested: () => false,
  streamAbortError: () => new Error('stream_abort'),
  acknowledgeExactRun: () => Promise.resolve(true),
  clearActiveRunIdentity: () => {},
  clearActiveRunIdentityIfMatch: () => {},
  activeRunIdentitySnapshot: () => null,
  isAssistantStreamStopped: () => false,
  responseHeader: () => ''
};

(async () => {
  const res = await sandbox.__drive(chunks, deps);
  // Outer catch path (chat.js catch -> renderChatFailureNotice + applyChatFailureState).
  let failureRendered = false;
  if (res.thrown && res.thrown.chatFailure) {
    failureRendered = true;
    if (!String(bubble.textContent || '').trim()) bubble.textContent = 'message_failed';
    bubble.dataset.failureCode = res.thrown.chatFailure.serverCode || '';
  }
  const koreanShown = /[가-힣]/.test(bubble.textContent) && bubble.textContent.includes('[model_unavailable]');
  const report = {
    order, dispatched, failureRendered,
    thrownCode: res.thrown && res.thrown.chatFailure ? res.thrown.chatFailure.serverCode : null,
    terminalEventSeen: res.terminalEventSeen,
    bubble: bubble.textContent, koreanShown
  };
  console.log(JSON.stringify(report));
  const pass = koreanShown && dispatched.includes('final');
  console.log(pass ? 'PASS bubble shows Korean line + [model_unavailable]' : 'FAIL bubble lacks Korean line');
  process.exit(pass ? 0 : 1);
})().catch(e => { console.error('harness error: ' + (e && e.stack || e)); process.exit(2); });
