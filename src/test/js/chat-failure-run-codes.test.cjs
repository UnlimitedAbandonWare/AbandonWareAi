// Offline contract test: chat failure classification for run-lifecycle codes.
// Verbatim from main/resources/static/js/chat.js (extracted by brace-match):
//   CHAT_FAILURE_BODY_CODES, CHAT_FAILURE_BODY_CODE_KEYS,
//   CHAT_FAILURE_STREAM_CODES, CHAT_FAILURE_PROTOCOL_CODES,
//   chatFailureMeta, boundedFailureCode, sseFailureCode, chatRetryAt,
//   classifyChatFailure.
//
// Contract under test (BT TOP3 rank2/rank3, FT follow-up):
// - SSE error codes run_active / run_not_found_or_replaced /
//   run_registry_unavailable / bad_request are recognized stream codes, not the
//   generic stream_failed notice.
// - run_active -> run_unresolved; run_not_found_or_replaced -> run_unresolved;
//   run_registry_unavailable -> service_unavailable; bad_request ->
//   admission_unknown (existing notice strings only).
// - sync 409 body reason/content "run_active" -> run_unresolved (body codes).
// - unknown codes still fall through to the generic notice (unchanged).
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

const realCode = [
  extractConst('CHAT_FAILURE_BODY_CODES'),
  extractConst('CHAT_FAILURE_BODY_CODE_KEYS'),
  extractConst('CHAT_FAILURE_STREAM_CODES'),
  extractConst('CHAT_FAILURE_PROTOCOL_CODES'),
  extractFunction('chatFailureMeta'),
  extractFunction('boundedFailureCode'),
  extractFunction('sseFailureCode'),
  extractFunction('chatRetryAt'),
  extractFunction('classifyChatFailure')
].join('\n');

const driverSrc = realCode + '\n' +
'globalThis.__classify = function(input){ return classifyChatFailure(input || {}); };\n' +
'globalThis.__sse = function(payload){ return sseFailureCode(payload); };\n' +
'globalThis.__body = function(input){ return boundedFailureCode(input || {}); };\n';

const sandbox = { console, JSON, String, Number, Boolean, Object, Array, RegExp, Error, TypeError, Promise, Date, Math, Set, Map };
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(driverSrc, sandbox, { filename: 'chatjs-extracted.js' });

const results = [];
const check = (name, cond, detail) => { results.push({ name, pass: !!cond, detail }); };

// (a) stream code run_active -> run_unresolved notice.
let meta = sandbox.__classify({ streamCode: sandbox.__sse({ code: 'run_active', data: 'run_active' }) });
check('stream-run_active-run_unresolved',
  meta && meta.failureKind === 'run_unresolved' && meta.serverCode === 'run_active',
  JSON.stringify(meta));

// (b) stream code run_not_found_or_replaced -> run_unresolved.
meta = sandbox.__classify({ streamCode: sandbox.__sse({ code: 'run_not_found_or_replaced', data: 'run_not_found_or_replaced' }) });
check('stream-run_not_found_or_replaced-run_unresolved',
  meta && meta.failureKind === 'run_unresolved' && meta.serverCode === 'run_not_found_or_replaced',
  JSON.stringify(meta));

// (c) stream code run_registry_unavailable -> service_unavailable.
meta = sandbox.__classify({ streamCode: sandbox.__sse({ code: 'run_registry_unavailable', data: 'run_registry_unavailable' }) });
check('stream-run_registry_unavailable-service_unavailable',
  meta && meta.failureKind === 'service_unavailable' && meta.serverCode === 'run_registry_unavailable',
  JSON.stringify(meta));

// (d) stream code bad_request -> admission_unknown (rejected, not generic).
meta = sandbox.__classify({ streamCode: sandbox.__sse({ code: 'bad_request', data: 'bad_request' }) });
check('stream-bad_request-admission_unknown',
  meta && meta.failureKind === 'admission_unknown' && meta.serverCode === 'bad_request',
  JSON.stringify(meta));

// (e) sync 409 body with reason/content run_active -> run_unresolved.
const body = JSON.stringify({ reason: 'run_active', content: 'run_active' });
const bodyCode = sandbox.__body({ boundedText: body, contentType: 'application/json' });
meta = sandbox.__classify({ status: 409, boundedText: body, contentType: 'application/json' });
check('sync-409-run_active-run_unresolved',
  bodyCode === 'run_active' && meta && meta.failureKind === 'run_unresolved' && meta.serverCode === 'run_active',
  JSON.stringify({ bodyCode, meta }));

// (f) unknown stream code -> still null from sseFailureCode, generic notice.
const rawUnknown = sandbox.__sse({ code: 'totally_new_code', data: 'totally_new_code' });
meta = sandbox.__classify({ streamCode: rawUnknown });
check('unknown-stream-code-generic',
  rawUnknown === null && meta && meta.failureKind === 'stream_failed',
  JSON.stringify({ rawUnknown, meta }));

// (g) existing code still maps (request_cancelled -> cancelled) unchanged.
meta = sandbox.__classify({ streamCode: sandbox.__sse({ code: 'request_cancelled', data: 'request_cancelled' }) });
check('request_cancelled-still-cancelled',
  meta && meta.failureKind === 'cancelled',
  JSON.stringify(meta));

let failed = 0;
for (const res of results) {
  console.log((res.pass ? 'PASS' : 'FAIL') + ' ' + res.name + ' ' + res.detail);
  if (!res.pass) failed++;
}
console.log(failed === 0 ? 'PASS all ' + results.length + ' cases' : 'FAIL ' + failed + '/' + results.length + ' cases');
process.exit(failed === 0 ? 0 : 1);
