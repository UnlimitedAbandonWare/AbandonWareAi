// Offline contract test (round10): duplicate evidence rails on one message.
// Verbatim from main/resources/static/js/chat.js (extracted by brace-match):
//   mountEvidenceRail, latestEvidenceRail, evidenceRailSignature,
//   renderEvidenceRail.
// Stubbed: evidence presentation + DOM/document + diagnostic helpers only.
//
// Contract under test (rank1, TRACE.md):
// The evidence rail is a singleton per assistant message target
// (latestEvidenceRail only ever returns the LAST matching child). When a
// streamed `evidence` event and a later `final` event (or a per-token
// refreshEvidenceRailFromAnswerText re-render after citation order changes)
// produce a rail with a DIFFERENT signature, mountEvidenceRail must REPLACE
// the existing rail, not append a second one. Before the fix the user saw two
// stacked "Evidence N:" panels on the same assistant message.
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const test = require('node:test');
const assert = require('node:assert/strict');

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

const realCode = [
  'mountEvidenceRail', 'latestEvidenceRail', 'evidenceRailSignature', 'renderEvidenceRail'
].map(extractFunction).join('\n');

const driverSrc = realCode + '\n' +
'function safeDebugCockpitDetail(v){ return String(v == null ? "" : v); }\n' +
'function evidenceTitle(item, index){ return String(item && item.title || ("item" + (index + 1))); }\n' +
'function evidenceHost(){ return ""; }\n' +
'function evidenceValue(item, keys){ for (const k of keys) { if (item && item[k] != null) return String(item[k]); } return ""; }\n' +
'function evidenceSnippet(){ return ""; }\n' +
'function isPlaceholderEvidenceText(){ return false; }\n' +
'function evidenceUrl(){ return ""; }\n' +
'function prioritizedEvidenceItems(items){ return items; }\n' +
'function isRenderableEvidenceItem(item){ return item != null; }\n' +
'function emptyEvidenceState(){ return { context: "empty", label: "none", text: "none" }; }\n' +
'function evidenceCitationState(){ return ""; }\n' +
'function hasExplicitExternalUnavailable(){ return false; }\n' +
'function presentEvidenceQuality(){ return { code: "ok" }; }\n' +
'function recordChatTransitionDebug(){}\n' +
'function selectPrimaryDiagnostic(){ return {}; }\n' +
'function renderPrimaryDiagnostic(){}\n' +
'function presentObservedDecision(){ return {}; }\n' +
'function renderDecisionRibbon(){}\n' +
'function rememberVisibleTurnEvidence(){}\n' +
'function markChatDiagnosticNode(){}\n' +
'function appendEvidenceQualityBadge(){}\n' +
'function shouldSuppressMessageDiagnostics(){ return false; }\n' +
'function scrollChatToLatestAssistant(){}\n' +
'const state = { latestEvidenceRailItems: [] };\n' +
'const dom = {};\n' +
'let currentTurnHealthOverlay = {};\n' +
'let currentTurnRecoveryState = "";\n' +
'function __makeEl(tag){\n' +
'  const el = {\n' +
'    tagName: String(tag || "div").toUpperCase(),\n' +
'    className: "", dataset: {}, children: [], parentElement: null,\n' +
'    attrs: {}, style: {}, title: "", textContent: "", href: "", target: "", rel: "",\n' +
'    appendChild(c){ this.children.push(c); c.parentElement = this; return c; },\n' +
'    replaceWith(n){ const p = this.parentElement; if (!p) return; const i = p.children.indexOf(this); if (i >= 0) p.children[i] = n; n.parentElement = p; this.parentElement = null; },\n' +
'    matches(sel){ return sel === ".evidence-rail[data-role=\\"evidence\\"]" && String(this.className).split(/\\s+/).includes("evidence-rail") && this.dataset.role === "evidence"; },\n' +
'    setAttribute(k, v){ this.attrs[k] = String(v); },\n' +
'    getAttribute(k){ return this.attrs[k]; },\n' +
'    querySelector(){ return null; }, querySelectorAll(){ return []; }\n' +
'  };\n' +
'  return el;\n' +
'}\n' +
'const document = { createElement: (tag) => __makeEl(tag) };\n' +
'globalThis.__makeEl = __makeEl;\n' +
'globalThis.__rails = (target) => target.children.filter(c => c.className === "evidence-rail");\n' +
'globalThis.__mount = (target, sig, count) => {\n' +
'  const holder = __makeEl("div");\n' +
'  holder.className = "evidence-rail"; holder.dataset.role = "evidence";\n' +
'  holder.dataset.signature = sig; holder.dataset.count = String(count);\n' +
'  return mountEvidenceRail(holder, target, count > 0 ? [{ title: "x" }] : []);\n' +
'};\n' +
'globalThis.__render = (target, items) => renderEvidenceRail(items, target, { answerMode: "streamed", model: "m" });\n';

function setup() {
  const context = vm.createContext({ console, Set, Array, Number, String, Boolean, Object, Math, JSON });
  vm.runInContext(driverSrc, context);
  return context;
}
const call = (c, code, arg) => vm.runInContext('(x) => (' + code + ')', c)(arg);

test('a: different-signature rail replaces the singleton instead of stacking a second panel', () => {
  const c = setup();
  const target = call(c, '__makeEl("div")');
  call(c, '__render(x, [{ title: "A" }, { title: "B" }, { title: "C" }])', target);
  assert.equal(call(c, '__rails(x).length', target), 1);
  call(c, '__render(x, [{ title: "A" }, { title: "B" }, { title: "C" }, { title: "D" }])', target);
  const rails = call(c, '__rails(x)', target);
  assert.equal(rails.length, 1, 'evidence rail must stay a singleton per message target');
  assert.equal(rails[0].dataset.count, '4');
});

test('b: same items re-render keeps a single rail', () => {
  const c = setup();
  const target = call(c, '__makeEl("div")');
  call(c, '__render(x, [{ title: "A" }])', target);
  call(c, '__render(x, [{ title: "A" }])', target);
  assert.equal(call(c, '__rails(x).length', target), 1);
});

test('c: empty incoming keeps the existing non-empty rail', () => {
  const c = setup();
  const target = call(c, '__makeEl("div")');
  const first = call(c, '__mount(x, "sig-1", 3)', target);
  const kept = call(c, '__mount(x, "sig-empty", 0)', target);
  assert.equal(kept, first);
  const rails = call(c, '__rails(x)', target);
  assert.equal(rails.length, 1);
  assert.equal(rails[0].dataset.signature, 'sig-1');
});

test('d: rails on different message targets stay independent', () => {
  const c = setup();
  const t1 = call(c, '__makeEl("div")');
  const t2 = call(c, '__makeEl("div")');
  call(c, '__mount(x, "sig-1", 1)', t1);
  call(c, '__mount(x, "sig-2", 2)', t2);
  assert.equal(call(c, '__rails(x).length', t1), 1);
  assert.equal(call(c, '__rails(x).length', t2), 1);
});

test('e: an empty-state rail is replaced when real items arrive', () => {
  const c = setup();
  const target = call(c, '__makeEl("div")');
  call(c, '__mount(x, "sig-empty", 0)', target);
  call(c, '__mount(x, "sig-1", 2)', target);
  const rails = call(c, '__rails(x)', target);
  assert.equal(rails.length, 1);
  assert.equal(rails[0].dataset.signature, 'sig-1');
});
