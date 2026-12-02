// Offline contract test: pending-stop-before-token reconcile/release.
// Verbatim from main/resources/static/js/chat.js (extracted by brace-match):
//   reconcilePendingStopRequest, normalizeSessionIdValue, normalizeRunToken,
//   SERVER_CANCEL_TIMEOUT_MS. Stubbed: network/run-identity helpers only.
//
// Contract under test:
// - A pending stop that is already unresolved AND has no receipt.sessionId has
//   no lookup channel left (the request never registered a server session and
//   the transport is dead): it must be released so the composer unlocks.
// - A pending stop that is NOT yet unresolved keeps waiting (session event may
//   still complete it).
// - A pending stop WITH receipt.sessionId keeps the existing lookup path.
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

// pendingStopBeforeToken is module-scope in chat.js; the driver binds a mutable
// per-run value and reports it back so the release latch is observable.
// The extracted function resolves its free identifiers from script scope, so
// every stub must be bound as a global before the call (like chat.js module scope).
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

  // (a) unresolved pending stop, no receipt.sessionId (new-session/attach run):
  //     no lookup channel exists -> release the latch so the composer unlocks.
  let pending = { unresolved: true, assistant: {}, controller: {}, receipt: { sessionId: null, key: null } };
  let r = await sandbox.__drive(pending, deps());
  check('unresolved-no-receipt-session-released', r.pendingStopBeforeToken === null, JSON.stringify(r));

  // (b) pending stop not yet unresolved, same missing receipt: keep waiting --
  //     the session event can still complete it via completePendingStopBeforeToken.
  pending = { unresolved: false, assistant: {}, controller: {}, receipt: { sessionId: null, key: null } };
  r = await sandbox.__drive(pending, deps());
  check('pending-no-receipt-session-kept', r.pendingStopBeforeToken === pending && r.result === false, JSON.stringify(r));

  // (c) unresolved pending stop WITH receipt.sessionId: existing lookup path
  //     must run -> state fetch + completePendingStopBeforeToken.
  pending = { unresolved: true, assistant: {}, controller: {}, receipt: { sessionId: 7, key: 'k' } };
  let apiCalls = 0, completed = 0;
  r = await sandbox.__drive(pending, deps({
    currentSessionId: 7,
    apiCall: async () => { apiCalls++; return { json: async () => ({ runToken: 'tok-1' }) }; },
    completePendingStopBeforeToken: async () => { completed++; return true; }
  }));
  check('unresolved-with-receipt-lookup-runs', apiCalls === 1 && completed === 1 && r.result === true, JSON.stringify({ r, apiCalls, completed }));

  // (d) unresolved pending stop, lookup miss (no runToken yet): stays pending --
  //     the run may register later; this must NOT release the latch.
  pending = { unresolved: true, assistant: {}, controller: {}, receipt: { sessionId: 7, key: 'k' } };
  r = await sandbox.__drive(pending, deps({
    currentSessionId: 7,
    apiCall: async () => ({ json: async () => ({ runToken: null }) })
  }));
  check('unresolved-lookup-miss-kept', r.pendingStopBeforeToken === pending && r.result === false, JSON.stringify(r));

  let failed = 0;
  for (const res of results) {
    console.log((res.pass ? 'PASS' : 'FAIL') + ' ' + res.name + ' ' + res.detail);
    if (!res.pass) failed++;
  }
  console.log(failed === 0 ? 'PASS all ' + results.length + ' cases' : 'FAIL ' + failed + '/' + results.length + ' cases');
  process.exit(failed === 0 ? 0 : 1);
})().catch(e => { console.error('harness error: ' + (e && e.stack || e)); process.exit(2); });
