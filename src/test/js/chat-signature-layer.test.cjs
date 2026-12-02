"use strict";

const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { resolve } = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");

const assets = resolve(__dirname, "../../../main/resources/static");
const fxPath = resolve(assets, "js/chat-signature-fx.js");
const fxSource = readFileSync(fxPath, "utf8");
const css = readFileSync(resolve(assets, "css/chat-signature-layer.css"), "utf8");
const workspaceCss = readFileSync(resolve(assets, "css/chat-workspace.css"), "utf8");
const { tokenizeCodeLines, decorateAnswerCodeBlocks, enhanceCopyButtons } = require(fxPath);

test("workspace owns the local palette and reading measures used by the signature components", () => {
  assert.doesNotMatch(css + workspaceCss, /https?:\/\//i);
  assert.doesNotMatch(css, /--(?:page|surface|ink|accent|action)\s*:/);
  assert.match(workspaceCss, /:root body\.chat-app\.chat-workspace\s*\{[^}]*--page:\s*#[a-f\d]{6}/i);
  assert.match(workspaceCss, /@media \(prefers-color-scheme: dark\)[^]*--page:/);
  assert.match(workspaceCss, /\.message\.assistant\s*\{[^}]*font-size:\s*17px; line-height:\s*1\.7/);
  assert.match(workspaceCss, /@media \(max-width: 520px\)[^]*\.message\.assistant\s*\{[^}]*font-size:\s*16px; line-height:\s*1\.7/);
  assert.match(workspaceCss, /@media \(prefers-reduced-motion: no-preference\)[^]*animation: chat-content-enter \.18s/);
  assert.match(css, /font-variant-numeric:\s*tabular-nums/);
  assert.match(css, /@media \(prefers-reduced-motion: no-preference\) \{\s*[^]*@starting-style/);
  assert.match(css, /@media \(prefers-color-scheme: dark\)[^]*\.awx-trace-overview, \[data-trace-dock\]/);
});

test("CSS addresses mobile controls, empty-state and model dialog sizing", () => {
  assert.match(css, /@media \(max-width: 520px\)\s*\{\s*[^}]*\.top-utility-bar[^}]*minmax\(44px, 1fr\)/);
  assert.match(css, /\.brand-name\s*\{[^}]*white-space:\s*nowrap/);
  assert.match(css, /#chatEmptyState:not\(\[hidden\]\)[^}]*radial-gradient/);
  assert.match(css, /@media \(pointer: coarse\), \(max-width: 640px\)\s*\{\s*[^}]*\.composer-hint[^}]*display:\s*none/);
  assert.match(css, /#modelBrowser\s*\{[^}]*overflow:\s*hidden/);
  assert.match(css, /\[data-model-results\]\s*\{[^}]*max-height:\s*min\(420px, 52dvh\)[^}]*overflow:\s*auto/);
  assert.match(css, /\[data-model-favorite\]\s*\{[^}]*min-width:\s*44px[^}]*min-height:\s*44px[^}]*border-radius:\s*999px/);
  assert.match(css, /\.awx-code-copy\s*\{[^}]*min-width:\s*44px[^}]*min-height:\s*44px/);
});

class Element {
  constructor(doc, tag, nodeType = 1, text = "") {
    this.ownerDocument = doc;
    this.localName = tag;
    this.nodeType = nodeType;
    this.text = text;
    this.children = [];
    this.dataset = {};
    this.attributes = {};
    this.events = {};
    this.className = "";
    this.classList = { add: name => { this.className = (this.className + " " + name).trim(); } };
  }

  get textContent() { return this.text + this.children.map(node => node.textContent).join(""); }
  set textContent(text) { this.text = text; this.children = []; }
  set innerHTML(_) { throw new Error("HTML insertion is forbidden"); }
  get previousElementSibling() {
    const siblings = this.parentElement?.children.filter(node => node.nodeType === 1) || [];
    return siblings[siblings.indexOf(this) - 1];
  }
  setAttribute(name, value) {
    if (name === "class") this.className = value;
    else this.attributes[name] = value;
  }
  getAttribute(name) { return name === "class" ? this.className : this.attributes[name]; }
  addEventListener(name, fn) { this.events[name] = fn; }
  appendChild(node) {
    if (node.nodeType === 11) {
      node.children.forEach(child => this.appendChild(child));
      return;
    }
    node.parentElement = this;
    this.children.push(node);
  }
  replaceChildren(fragment) { this.textContent = ""; this.appendChild(fragment); }
  before(node) {
    node.parentElement = this.parentElement;
    this.parentElement.children.splice(this.parentElement.children.indexOf(this), 0, node);
  }
  matches(selector) {
    const classes = this.className.split(" ");
    switch (selector) {
      case ".message.assistant": return classes.includes("message") && classes.includes("assistant");
      case '.message.assistant[data-state="ready"]': return this.matches(".message.assistant") && this.dataset.state === "ready";
      case "pre > code": return this.localName === "code" && this.parentElement?.localName === "pre";
      case ".awx-code-copy": return classes.includes("awx-code-copy");
      case 'input[type="button"][data-tts-ignore]:not([data-answer-copy])':
        return this.localName === "input" && this.type === "button"
          && Object.hasOwn(this.attributes, "data-tts-ignore") && !Object.hasOwn(this.attributes, "data-answer-copy");
      default: throw new Error("Unexpected selector " + selector);
    }
  }
  closest(selector) { return this.matches(selector) ? this : this.parentElement?.closest(selector); }
  querySelectorAll(selector) {
    return this.children.flatMap(child => [
      ...(child.nodeType === 1 && child.matches(selector) ? [child] : []),
      ...child.querySelectorAll(selector)
    ]);
  }
  contains(node) { return node === this || this.children.some(child => child.contains(node)); }
}

function fixture(source, language, state = "ready") {
  const writes = [];
  const doc = {
    createElement: tag => new Element(doc, tag),
    createTextNode: text => new Element(doc, "#text", 3, text),
    createDocumentFragment: () => new Element(doc, "#fragment", 11),
    defaultView: { navigator: { clipboard: { writeText: async text => { writes.push(text); } } } }
  };
  const log = doc.createElement("div");
  const answer = doc.createElement("article");
  const pre = doc.createElement("pre");
  const code = doc.createElement("code");
  const trace = doc.createElement("details");
  trace.setAttribute("data-chat-mechanism", "");
  answer.className = "message assistant";
  answer.dataset.state = state;
  code.className = language;
  code.textContent = source;
  pre.appendChild(code);
  answer.appendChild(pre);
  log.appendChild(answer);
  log.appendChild(trace);
  return { doc, log, answer, pre, code, trace, writes };
}

const snippets = [
  ["javascript", 'const size = Number("4") + 1; // size\n', ["const", "Number", '"4"', "// size"]],
  ["py", 'return int("5") + 2 # count\r\n', ["return", "int", '"5"', "# count"]],
  ["java", 'final String name = "joe"; /* count\r\nstill a comment */ int n = 7;', ["final", "String", '"joe"', "/* count"]],
  ["SQL", "SELECT CAST('it''s fine' AS INTEGER), 7 -- count\n", ["SELECT", "INTEGER", "'it''s fine'", "-- count"]]
];

for (const [language, snippet, [keyword, type, string, comment]] of snippets) {
  test(language + " token kinds are deterministic and preserve source and line endings", () => {
    const lines = tokenizeCodeLines(snippet, language);
    const tokens = lines.flat();
    assert.equal(tokens.map(token => token.text).join(""), snippet);
    assert.equal(lines.length, snippet.split(/\r\n|[\r\n]/).length);
    for (const [kind, text] of [["keyword", keyword], ["type", type], ["string", string], ["comment", comment]]) {
      assert.ok(tokens.some(token => token.kind === kind && token.text === text));
    }
    assert.ok(tokens.some(token => token.kind === "number"));
    const { answer, code } = fixture(snippet, "language-" + language);
    decorateAnswerCodeBlocks(answer);
    assert.equal(code.textContent, snippet);
    for (const kind of ["keyword", "type", "string", "comment", "number"]) {
      assert.ok(code.children.some(node => node.className === "awx-code-" + kind));
    }
  });
}

test("decoration preserves hostile-looking code as text, trace siblings and source on copy", async () => {
  const source = 'const x = "<script>alert(1)</script>";\n';
  const { log, answer, pre, code, trace, writes } = fixture(source, "");
  pre.className = "lang-js";
  assert.doesNotMatch(fxSource, /\binnerHTML\b/);
  decorateAnswerCodeBlocks(answer);
  assert.equal(code.textContent, source);
  assert.equal(code.children.find(node => node.className === "awx-code-string").textContent, '"<script>alert(1)</script>"');
  assert.ok(code.children.every(node => node.nodeType === 3 || node.localName === "span"));
  assert.deepEqual(log.children, [answer, trace]);
  const copy = pre.previousElementSibling;
  assert.equal(copy.type, "button");
  assert.equal(copy.value, "코드 복사");
  assert.equal(copy.getAttribute("aria-live"), "polite");
  await copy.events.click();
  assert.deepEqual(writes, [source]);
  assert.equal(copy.value, "복사됨");
  const child = code.children[0];
  decorateAnswerCodeBlocks(answer);
  enhanceCopyButtons(answer);
  assert.equal(answer.dataset.awxFxApplied, "true");
  assert.equal(code.children[0], child);
  assert.deepEqual(answer.children, [copy, pre]);
});

test("copy uses the renderer's existing action and does not add a second button", async () => {
  const { doc, answer, pre, code } = fixture("some untyped code", "");
  const existing = doc.createElement("input");
  existing.type = "button";
  existing.setAttribute("data-tts-ignore", "");
  let copies = 0;
  existing.addEventListener("click", () => { copies++; });
  pre.before(existing);
  decorateAnswerCodeBlocks(answer);
  assert.equal(existing.className, "awx-code-copy");
  assert.deepEqual(answer.children, [existing, pre]);
  assert.equal(code.textContent, "some untyped code");
  await existing.events.click();
  assert.equal(copies, 1);
});

test("pending and incomplete messages are left unchanged", () => {
  const { answer, pre, code } = fixture("const n = 5", "language-js", "pending");
  for (const state of ["pending", "streaming", "incomplete"]) {
    answer.dataset.state = state;
    decorateAnswerCodeBlocks(answer);
    enhanceCopyButtons(answer);
    assert.deepEqual(answer.children, [pre]);
    assert.deepEqual(code.children, []);
    assert.equal(answer.dataset.awxFxApplied, undefined);
  }
  answer.dataset.state = "ready";
  decorateAnswerCodeBlocks(answer);
  assert.ok(code.children.length > 0);
  assert.equal(answer.dataset.awxFxApplied, "true");
});

test("browser installs the narrow sanitizer hook once and batches ready messages", () => {
  const { doc, log, answer, code } = fixture("const n = 5", "language-js", "streaming");
  const hooks = [];
  const timers = [];
  let onReady;
  let notifyObserver;
  doc.readyState = "loading";
  doc.getElementById = id => id === "chatWindow" ? log : null;
  doc.addEventListener = (event, fn, options) => {
    assert.equal(event, "DOMContentLoaded");
    assert.equal(options.once, true);
    onReady = fn;
  };
  const renderer = { render() {} };
  const window = {
    document: doc,
    ChatAnswerRenderer: renderer,
    DOMPurify: { addHook(name, callback) { hooks.push({ name, callback }); } },
    setTimeout(callback) { timers.push(callback); },
    MutationObserver: class {
      constructor(callback) { notifyObserver = callback; }
      observe(node, options) {
        assert.equal(node, log);
        assert.equal(options.attributeFilter.join(), "data-state");
      }
    }
  };
  vm.runInNewContext(fxSource, { window });
  assert.equal(hooks[0].name, "uponSanitizeAttribute");
  const applyHook = (tag, raw) => {
    const node = doc.createElement(tag);
    node.className = raw;
    const data = { attrName: "class", attrValue: raw, keepAttr: true };
    hooks[0].callback(node, data);
    return { node, data };
  };
  for (const tag of ["pre", "code"]) {
    const { node, data } = applyHook(tag, "layout language-js lang-py lang-<tag>");
    assert.equal(node.className, "language-js lang-py");
    assert.equal(data.forceKeepAttr, true);
    assert.equal(applyHook(tag, "arbitrary").data.keepAttr, false);
  }
  const unrelated = applyHook("span", "layout language-js");
  assert.equal(unrelated.node.className, "layout language-js");
  assert.equal(unrelated.data.forceKeepAttr, undefined);
  assert.equal(window.ChatAnswerRenderer, renderer);
  onReady();
  assert.equal(hooks.length, 1);

  notifyObserver([{ type: "childList", target: code, addedNodes: [] }]);
  assert.equal(timers.length, 0);
  answer.dataset.state = "ready";
  const ready = { type: "attributes", target: answer };
  notifyObserver([ready, ready]);
  assert.equal(timers.length, 1);
  timers.shift()();
  assert.equal(answer.dataset.awxFxApplied, "true");
  notifyObserver([ready]);
  assert.equal(timers.length, 0);
});
