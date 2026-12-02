// Offline contract test: absolute stream ceiling vs clamped client deadline.
// Verbatim from main/resources/static/js/chat.js (extracted):
//   streamClientDeadlineMs, streamServerBudgetMs, and the real
//   `const streamAbsoluteCeilingMs = ...;` statement.
//
// Contract under test (FT TOP3 rank 2):
// - The never-idle absolute ceiling must be 4x the UNCLAMPED server budget
//   (default 600000 ms -> 2400000 ms = 40 min), not 4x the 30 s-clamped
//   clientDeadlineMs (120 s). Healthy streams longer than 2 min must not
//   detach at the ceiling.
// - clientDeadlineMs itself keeps its existing clamp (unchanged knob).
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

// The real ceiling statement (single const line inside streamChat).
const ceilingMark = 'const streamAbsoluteCeilingMs';
const ceilingIdx = src.indexOf(ceilingMark);
if (ceilingIdx < 0) throw new Error('missing streamAbsoluteCeilingMs');
const ceilingStmt = src.slice(ceilingIdx, src.indexOf(';', ceilingIdx) + 1);

const realCode = [
  extractFunction('streamClientDeadlineMs'),
  extractFunction('streamServerBudgetMs')
].join('\n');

const driverSrc = realCode + '\n' +
'globalThis.__drive = function(metaContent){\n' +
'  globalThis.document = { querySelector: () => metaContent == null ? null : ({ getAttribute: () => String(metaContent) }) };\n' +
'  const payload = {};\n' +
'  const clientDeadlineMs = streamClientDeadlineMs(payload);\n' +
'  ' + ceilingStmt + '\n' +
'  return { clientDeadlineMs, streamAbsoluteCeilingMs, serverBudgetMs: streamServerBudgetMs(payload) };\n' +
'};\n';

const sandbox = { console, JSON, String, Number, Boolean, Object, Array, RegExp, Error, TypeError, Promise, Date, Math, Set, Map };
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(driverSrc, sandbox, { filename: 'chatjs-extracted.js' });

const results = [];
const check = (name, cond, detail) => { results.push({ name, pass: !!cond, detail }); };

// (a) default budget (no meta -> 600000): ceiling must be 2400000 (40 min),
//     not 120000 (2 min). A healthy 130 s stream stays under the ceiling.
let r = sandbox.__drive(null);
check('default-ceiling-40min', r.streamAbsoluteCeilingMs === 2400000, JSON.stringify(r));
check('healthy-130s-under-ceiling', r.streamAbsoluteCeilingMs > 130000, JSON.stringify(r));

// (b) clientDeadlineMs keeps the 30 s clamp (unchanged behavior).
check('client-deadline-still-30s', r.clientDeadlineMs === 30000, JSON.stringify(r));

// (c) configured budget honored: meta 900000 -> ceiling 3600000.
r = sandbox.__drive(900000);
check('configured-budget-ceiling', r.streamAbsoluteCeilingMs === 3600000 && r.clientDeadlineMs === 30000, JSON.stringify(r));

let failed = 0;
for (const res of results) {
  console.log((res.pass ? 'PASS' : 'FAIL') + ' ' + res.name + ' ' + res.detail);
  if (!res.pass) failed++;
}
console.log(failed === 0 ? 'PASS all ' + results.length + ' cases' : 'FAIL ' + failed + '/' + results.length + ' cases');
process.exit(failed === 0 ? 0 : 1);
