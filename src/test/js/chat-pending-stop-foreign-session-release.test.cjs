// Offline contract test: pending-stop-before-token foreign-session release.
// Verbatim from main/resources/static/js/chat.js (extracted by brace-match):
//   reconcilePendingStopRequest, normalizeSessionIdValue, normalizeRunToken,
//   SERVER_CANCEL_TIMEOUT_MS. Stubbed: network/run-identity/UI helpers only.
//
// Contract under test (round5 rank1):
// - An UNRESOLVED pending stop whose receipt.sessionId can no longer match the
//   current session (session switched/forbidden/forgotten) has no reconcile
//   channel left: reconcile's own guard requires currentSessionId ===
//   receipt.sessionId, and the stream transport is already dead. sendMessage,
//   syncSendButtonState, sessionSelectionBusy and startNewChatSession all key
//   off the same latch -> permanent composer+nav lock. It must be released.
// - An unresolved pending stop in the SAME session keeps the lookup path.
// - A NON-unresolved pending stop keeps waiting even across sessions (the
//   session event may still complete it via completePendingStopBeforeToken).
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
  extractConst('SERVER_CANCEL_TIMEOUT_MS'),
  extractFunction('normalizeSessionIdValue'),
  extractFunction('normalizeRunToken'),
  extractFunction('reconcilePendingStopRequest')
].join('\n');

const driverSrc = realCode + '\n' +
'let pendingStopBeforeToken = null;\n' +
'const state = { currentSessionId: null };\n' +
'globalThis.__drive = async function(pending, deps){\n' +
'  pendingStopBeforeToken = deps.initialPending === undefined ? pending : deps.initialPending;\n' +
'  state.currentSessionId = deps.currentSessionId === undefined ? null : deps.currentSessionId;\n' +
'  globalThis.apiCall = deps.apiCall;\n' +
'  globalThis.chatTraceRequestUrl = deps.chatTraceRequestUrl || ((u) => u);\n' +
'  globalThis.withChatCorrelationHeaders = deps.withChatCorrelationHeaders || ((h) => h || {});\n' +
'  globalThis.window = deps.window;\n' +
'  globalThis.activeRunIdentitySnapshot = deps.activeRunIdentitySnapshot || (() => null);\n' +
'  globalThis.rememberActiveRunIdentity = deps.rememberActiveRunIdentity || (() => false);\n' +
'  globalThis.completePendingStopBeforeToken = deps.completePendingStopBeforeToken;\n' +
'  globalThis.syncSendButtonState = deps.syncSendButtonState || (() => {});\n' +
'  globalThis.syncSessionSelectionCapability = deps.syncSessionSelectionCapability || (() => {});\n' +
'  const result = await reconcilePendingStopRequest(pending);\n' +
'  return { result, pendingStopBeforeToken, requireTerminal: pending ? pending.requireTerminal : undefined };\n' +
'};\n';

const sandbox = { console, JSON, String, Number, Boolean, Object, Array, RegExp, Error, TypeError, Promise, Date, Math, Set, Map };
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(driverSrc, sandbox, { filename: 'chatjs-extracted.js' });

const win = { setTimeout: (fn, ms) => setTimeout(fn, ms), clearTimeout: (id) => clearTimeout(id) };

function deps(overrides) {
  const d = {
    window: win,
    apiCall: async () => ({ json: async () => ({ runToken: 'tok-1' }) }),
    activeRunIdentitySnapshot: () => null,
    rememberActiveRunIdentity: () => true,
    completePendingStopBeforeToken: async () => true
  };
  Object.assign(d, overrides || {});
  return d;
}

(async () => {
  const results = [];
  const check = (name, cond, detail) => { results.push({ name, pass: !!cond, detail }); };

  // (a) unresolved pending stop, receipt.sessionId=7 but the current session
  //     moved on (switch/forbidden/session event re-map): reconcile can never
  //     pass its own session guard, the transport is dead, and every
  //     send/switch/new-chat gate keys off this latch -> must be released.
  let pending = { unresolved: true, assistant: {}, controller: {}, receipt: { sessionId: 7, key: 'k' } };
  let apiCalls = 0;
  let r = await sandbox.__drive(pending, deps({
    currentSessionId: 9,
    apiCall: async () => { apiCalls++; return { json: async () => ({}) }; }
  }));
  check('unresolved-foreign-session-released',
    r.pendingStopBeforeToken === null && r.result === false && apiCalls === 0,
    JSON.stringify({ r, apiCalls }));

  // (b) unresolved pending stop, session forgotten entirely (session_forbidden
  //     path -> forgetCurrentSessionId -> currentSessionId null): same dead
  //     channel -> release.
  pending = { unresolved: true, assistant: {}, controller: {}, receipt: { sessionId: 7, key: 'k' } };
  r = await sandbox.__drive(pending, deps({ currentSessionId: null }));
  check('unresolved-forgotten-session-released',
    r.pendingStopBeforeToken === null && r.result === false, JSON.stringify(r));

  // (c) unresolved pending stop in the SAME session keeps the existing lookup
  //     path -> state fetch + completePendingStopBeforeToken.
  pending = { unresolved: true, assistant: {}, controller: {}, receipt: { sessionId: 7, key: 'k' } };
  apiCalls = 0; let completed = 0;
  r = await sandbox.__drive(pending, deps({
    currentSessionId: 7,
    apiCall: async () => { apiCalls++; return { json: async () => ({ runToken: 'tok-1' }) }; },
    completePendingStopBeforeToken: async () => { completed++; return true; }
  }));
  check('unresolved-same-session-lookup-runs',
    apiCalls === 1 && completed === 1 && r.result === true,
    JSON.stringify({ r, apiCalls, completed }));

  // (d) NON-unresolved pending stop with a foreign receipt session: the session
  //     event on its still-live stream can still complete it -> keep waiting.
  pending = { unresolved: false, assistant: {}, controller: {}, receipt: { sessionId: 7, key: 'k' } };
  r = await sandbox.__drive(pending, deps({ currentSessionId: 9 }));
  check('pending-foreign-session-kept',
    r.pendingStopBeforeToken === pending && r.result === false, JSON.stringify(r));

  // (e) unresolved pending stop, same-session lookup miss (no runToken yet):
  //     stays pending -- the run may still register; latch must NOT release.
  pending = { unresolved: true, assistant: {}, controller: {}, receipt: { sessionId: 7, key: 'k' } };
  r = await sandbox.__drive(pending, deps({
    currentSessionId: 7,
    apiCall: async () => ({ json: async () => ({ runToken: null }) })
  }));
  check('unresolved-same-session-miss-kept',
    r.pendingStopBeforeToken === pending && r.result === false, JSON.stringify(r));

  // (f) unresolved pending stop, receipt-less (new-session first message):
  //     existing release path stays intact.
  pending = { unresolved: true, assistant: {}, controller: {}, receipt: { sessionId: null, key: 'k' } };
  r = await sandbox.__drive(pending, deps({ currentSessionId: 7 }));
  check('unresolved-no-receipt-session-released',
    r.pendingStopBeforeToken === null && r.result === false, JSON.stringify(r));

  let failed = 0;
  for (const res of results) {
    console.log((res.pass ? 'PASS' : 'FAIL') + ' ' + res.name + ' ' + res.detail);
    if (!res.pass) failed++;
  }
  console.log(failed === 0 ? 'PASS all ' + results.length + ' cases' : 'FAIL ' + failed + '/' + results.length + ' cases');
  process.exit(failed === 0 ? 0 : 1);
})().catch(e => { console.error('harness error: ' + (e && e.stack || e)); process.exit(2); });
