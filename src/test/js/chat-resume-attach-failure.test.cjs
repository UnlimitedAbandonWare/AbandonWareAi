// Offline contract test: exact-run resume (attach) catch guard.
// Verbatim from main/resources/static/js/chat.js (extracted by brace-match):
//   the `catch (error) { ... }` block of resumeTask inside the exact-run
//   restore routine. Stubbed: DOM/status/network helpers only.
//
// Contract under test (FT TOP3 rank 3):
// - A resumed/attach run that fails AFTER tokens rendered (bubble state
//   "ready", not "pending") must still get the existing failure notice once
//   and an error core status -- not stay silent with coreStatus stuck on
//   "attaching exact run"/streaming.
// - A still-pending bubble keeps the existing notice path.
// - An already-stopped bubble stays silent (Stop stays silent).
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

// The resume catch block: located right after the attach streamChat call.
const attachMark = 'runToken: expectedRun.runToken';
const attachIdx = src.indexOf(attachMark);
if (attachIdx < 0) throw new Error('missing attach streamChat call');
const catchIdx = src.indexOf('catch (error) {', attachIdx);
if (catchIdx < 0) throw new Error('missing resume catch block');
const catchSrc = src.slice(catchIdx, matchBrace(src, src.indexOf('{', catchIdx)) + 1);

const driverSrc =
'globalThis.__drive = function(deps){\n' +
'  const activeStreamAssistant = deps.activeStreamAssistant;\n' +
'  const resumeAssistant = deps.resumeAssistant;\n' +
'  const expectedRun = deps.expectedRun;\n' +
'  const dom = deps.dom;\n' +
'  const streamCancelRequested = deps.streamCancelRequested === true;\n' +
'  const isAssistantStreamStopped = deps.isAssistantStreamStopped;\n' +
'  const markAssistantStreamStopped = deps.markAssistantStreamStopped;\n' +
'  const renderChatFailureNotice = deps.renderChatFailureNotice;\n' +
'  const classifyChatFailure = deps.classifyChatFailure;\n' +
'  const sameActiveRunIdentity = deps.sameActiveRunIdentity;\n' +
'  const setStatusRailValue = deps.setStatusRailValue;\n' +
'  const setCoreStatus = deps.setCoreStatus || (() => {});\n' +
'  try { throw deps.error; }\n' +
'  ' + catchSrc.replace(/\n/g, '\n  ') + '\n' +
'};\n';

const sandbox = { console, JSON, String, Number, Boolean, Object, Array, RegExp, Error, TypeError, Promise, Date, Math, Set, Map };
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(driverSrc, sandbox, { filename: 'chatjs-extracted.js' });

function runCase(name, opts) {
  const o = opts || {};
  const bubble = { dataset: Object.assign({ speaker: 'assistant', state: 'ready', ariaText: 'partial answer' }, o.dataset || {}) };
  const calls = { notice: 0, meta: null, stopped: 0, core: [], rail: [] };
  const deps = {
    activeStreamAssistant: o.activeIsResume === false ? {} : bubble,
    resumeAssistant: bubble,
    expectedRun: { sessionId: 1, runToken: 'tok' },
    dom: { traceStatus: {} },
    streamCancelRequested: o.streamCancelRequested === true,
    error: o.error || new Error('attach stream failed'),
    isAssistantStreamStopped: (node) => !!node && (node.dataset.streamCancelState === 'stopped' || node.dataset.state === 'stopped'),
    markAssistantStreamStopped: (node) => { calls.stopped++; node.dataset.state = 'stopped'; return true; },
    renderChatFailureNotice: (node, meta) => { calls.notice++; calls.meta = meta; },
    classifyChatFailure: (input) => ({ failureKind: 'stream_failed', serverCode: null, retryable: false, status: null, nextAction: 'check_run', input }),
    sameActiveRunIdentity: () => o.sameRun !== false,
    setStatusRailValue: (el, v) => { calls.rail.push(v); },
    setCoreStatus: (s, d) => { calls.core.push(s + ':' + d); }
  };
  sandbox.__drive(deps);
  return { name, calls };
}

const results = [];
const check = (name, cond, detail) => { results.push({ name, pass: !!cond, detail }); };

// (a) ready-state bubble (tokens already rendered), stream throws -> notice
//     once + error core status. RED on base (pending-only guard: silent).
let r = runCase('ready-bubble-failure');
check('ready-bubble-gets-notice', r.calls.notice === 1, JSON.stringify(r.calls));
check('ready-bubble-error-status',
  r.calls.core.some(c => c.startsWith('error')), JSON.stringify(r.calls.core));

// (b) pending bubble keeps existing notice path.
r = runCase('pending-bubble-failure', { dataset: { state: 'pending', ariaText: '' } });
check('pending-bubble-notice', r.calls.notice === 1, JSON.stringify(r.calls));

// (c) already-stopped bubble stays silent (no notice, no error status).
r = runCase('stopped-bubble-silent', { dataset: { state: 'stopped' } });
check('stopped-bubble-silent', r.calls.notice === 0 && !r.calls.core.some(c => c.startsWith('error')), JSON.stringify(r.calls));

// (d) user abort on pending bubble -> mark stopped, no notice.
const abortErr = new Error('aborted'); abortErr.name = 'AbortError';
r = runCase('abort-marks-stopped', { error: abortErr, streamCancelRequested: true, dataset: { state: 'pending', ariaText: '' } });
check('abort-marks-stopped-no-notice', r.calls.stopped === 1 && r.calls.notice === 0, JSON.stringify(r.calls));

// (e) user abort on ready bubble -> mark stopped, no notice (Stop stays silent).
r = runCase('abort-ready-stopped', { error: abortErr, streamCancelRequested: true });
check('abort-ready-marks-stopped', r.calls.stopped === 1 && r.calls.notice === 0, JSON.stringify(r.calls));

let failed = 0;
for (const res of results) {
  console.log((res.pass ? 'PASS' : 'FAIL') + ' ' + res.name + ' ' + res.detail);
  if (!res.pass) failed++;
}
console.log(failed === 0 ? 'PASS all ' + results.length + ' cases' : 'FAIL ' + failed + '/' + results.length + ' cases');
process.exit(failed === 0 ? 0 : 1);
