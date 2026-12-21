"use strict";

const assert = require("node:assert/strict");
const { resolve } = require("node:path");
const test = require("node:test");

const graphPath = resolve(__dirname, "../../../main/resources/static/js/chat-evidence-graph.js");
const { create } = require(graphPath);
const marked = require("../../../main/resources/static/js/vendor/chat/marked-18.0.14.min.js");

function camelDataName(name) {
  return name.replace(/-([a-z])/g, (_, letter) => letter.toUpperCase());
}

function attributeValue(node, name) {
  if (name === "class") return node.className;
  if (Object.hasOwn(node.attributes, name)) return node.attributes[name];
  if (name.startsWith("data-")) {
    const key = camelDataName(name.slice(5));
    return node.dataset[key];
  }
  if (name === "hidden") return node.hidden ? "" : undefined;
  return undefined;
}

function matchesOne(node, selector) {
  if (!node || node.nodeType !== 1) return false;
  selector = selector.trim();
  if (!selector) return false;
  let base = selector;
  let attrName = "";
  let attrExpected;
  const attrStart = selector.indexOf("[");
  if (attrStart >= 0) {
    base = selector.slice(0, attrStart);
    const attrText = selector.slice(attrStart + 1, selector.indexOf("]", attrStart));
    const equal = attrText.indexOf("=");
    attrName = equal >= 0 ? attrText.slice(0, equal).trim() : attrText.trim();
    if (equal >= 0) attrExpected = attrText.slice(equal + 1).trim().replace(/^['"]|['"]$/g, "");
  }
  if (base) {
    if (base.startsWith(".")) {
      if (!node.classList.contains(base.slice(1))) return false;
    } else if (node.localName !== base.toLowerCase()) return false;
  }
  if (!attrName) return true;
  const actual = attributeValue(node, attrName);
  if (attrExpected === undefined) return actual !== undefined && actual !== null;
  return String(actual) === attrExpected;
}

function matchesSelector(node, selector) {
  return selector.split(",").some(part => matchesOne(node, part));
}

class FakeNode {
  constructor(doc, tag, nodeType = 1, text = "") {
    this.ownerDocument = doc;
    this.nodeType = nodeType;
    this.localName = tag.toLowerCase();
    this.tagName = nodeType === 1 ? tag.toUpperCase() : undefined;
    this.nodeValue = nodeType === 3 ? String(text) : null;
    this.parentNode = null;
    this.childNodes = [];
    if (nodeType !== 1) return;
    this.dataset = {};
    this.attributes = {};
    this.listeners = {};
    this.className = "";
    this.hidden = false;
    this.disabled = false;
    this.tabIndex = 0;
    this.rect = { left: 0, top: 0, width: 0, height: 0, right: 0, bottom: 0 };
    this.style = {
      setProperty: (name, value) => { this.style[name] = String(value); },
      removeProperty: name => {
        const key = name.replace(/-([a-z])/g, (_, letter) => letter.toUpperCase());
        const previous = this.style[key] || "";
        delete this.style[key];
        return previous;
      }
    };
    this.classList = {
      add: name => {
        const parts = new Set(this.className.split(/\s+/).filter(Boolean));
        parts.add(name);
        this.className = [...parts].join(" ");
      },
      remove: name => {
        this.className = this.className.split(/\s+/).filter(part => part && part !== name).join(" ");
      },
      contains: name => this.className.split(/\s+/).includes(name)
    };
  }

  get parentElement() {
    return this.parentNode?.nodeType === 1 ? this.parentNode : null;
  }

  get children() {
    return this.childNodes.filter(node => node.nodeType === 1);
  }

  get childElementCount() {
    return this.children.length;
  }

  get nextSibling() {
    if (!this.parentNode) return null;
    return this.parentNode.childNodes[this.parentNode.childNodes.indexOf(this) + 1] || null;
  }

  get nextElementSibling() {
    if (!this.parentNode) return null;
    const siblings = this.parentNode.children;
    return siblings[siblings.indexOf(this) + 1] || null;
  }

  get previousElementSibling() {
    if (!this.parentNode) return null;
    const siblings = this.parentNode.children;
    return siblings[siblings.indexOf(this) - 1] || null;
  }

  get isConnected() {
    for (let node = this; node; node = node.parentNode) {
      if (node === this.ownerDocument.documentElement) return true;
    }
    return false;
  }

  get textContent() {
    if (this.nodeType === 3) return this.nodeValue;
    return this.childNodes.map(node => node.textContent).join("");
  }

  set textContent(value) {
    if (this.nodeType === 3) {
      this.nodeValue = String(value ?? "");
      return;
    }
    this.replaceChildren();
    if (String(value ?? "")) this.appendChild(this.ownerDocument.createTextNode(value));
  }

  normalize(node) {
    if (typeof node === "string") return this.ownerDocument.createTextNode(node);
    return node;
  }

  detach(node) {
    if (node?.parentNode) {
      const index = node.parentNode.childNodes.indexOf(node);
      if (index >= 0) node.parentNode.childNodes.splice(index, 1);
      node.parentNode = null;
    }
  }

  appendChild(node) {
    node = this.normalize(node);
    if (!node) return node;
    if (node.nodeType === 11) {
      while (node.childNodes.length) this.appendChild(node.childNodes[0]);
      return node;
    }
    this.detach(node);
    node.parentNode = this;
    this.childNodes.push(node);
    return node;
  }

  append(...nodes) {
    for (const node of nodes) this.appendChild(node);
  }

  replaceChildren(...nodes) {
    for (const child of this.childNodes) child.parentNode = null;
    this.childNodes = [];
    this.append(...nodes);
  }

  insertBefore(node, reference) {
    node = this.normalize(node);
    if (!node) return node;
    if (node.nodeType === 11) {
      while (node.childNodes.length) this.insertBefore(node.childNodes[0], reference);
      return node;
    }
    this.detach(node);
    const index = reference ? this.childNodes.indexOf(reference) : -1;
    node.parentNode = this;
    if (index < 0) this.childNodes.push(node);
    else this.childNodes.splice(index, 0, node);
    return node;
  }

  replaceWith(...nodes) {
    const parent = this.parentNode;
    if (!parent) return;
    const index = parent.childNodes.indexOf(this);
    if (index < 0) return;
    const replacement = [];
    for (const item of nodes) {
      const node = this.normalize(item);
      if (!node) continue;
      if (node.nodeType === 11) {
        while (node.childNodes.length) replacement.push(node.childNodes.shift());
      } else replacement.push(node);
    }
    parent.childNodes.splice(index, 1);
    this.parentNode = null;
    for (const node of replacement) {
      parent.detach(node);
      node.parentNode = parent;
    }
    parent.childNodes.splice(index, 0, ...replacement);
  }

  remove() {
    this.parentNode?.removeChild(this);
  }

  removeChild(node) {
    const index = this.childNodes.indexOf(node);
    if (index >= 0) this.childNodes.splice(index, 1);
    if (node) node.parentNode = null;
    return node;
  }

  matches(selector) {
    return matchesSelector(this, selector);
  }

  closest(selector) {
    for (let node = this.nodeType === 1 ? this : this.parentElement; node; node = node.parentElement) {
      if (node.matches(selector)) return node;
    }
    return null;
  }

  contains(node) {
    if (node === this) return true;
    return this.childNodes.some(child => child.contains?.(node));
  }

  querySelectorAll(selector) {
    const matches = [];
    const visit = node => {
      for (const child of node.childNodes || []) {
        if (child.nodeType === 1 && child.matches(selector)) matches.push(child);
        visit(child);
      }
    };
    visit(this);
    return matches;
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }

  setAttribute(name, value) {
    const text = String(value);
    if (name === "class") this.className = text;
    else this.attributes[name] = text;
    if (name.startsWith("data-")) this.dataset[camelDataName(name.slice(5))] = text;
  }

  getAttribute(name) {
    const value = attributeValue(this, name);
    return value === undefined || value === null ? null : String(value);
  }

  hasAttribute(name) {
    return attributeValue(this, name) !== undefined;
  }

  removeAttribute(name) {
    delete this.attributes[name];
    if (name.startsWith("data-")) delete this.dataset[camelDataName(name.slice(5))];
  }

  addEventListener(type, handler) {
    (this.listeners[type] ||= []).push(handler);
  }

  focus() {
    this.ownerDocument.activeElement = this;
  }

  getBoundingClientRect() {
    const rect = { ...this.rect };
    if (!rect.width && rect.right) rect.width = rect.right - rect.left;
    if (!rect.height && rect.bottom) rect.height = rect.bottom - rect.top;
    rect.right = rect.left + rect.width;
    rect.bottom = rect.top + rect.height;
    return rect;
  }

  get offsetWidth() {
    return this.getBoundingClientRect().width;
  }

  get offsetHeight() {
    return this.getBoundingClientRect().height;
  }

  showPopover() {}
  hidePopover() {}
}

function textNodes(root) {
  const out = [];
  const visit = node => {
    for (const child of node.childNodes || []) {
      if (child.nodeType === 3) out.push(child);
      else visit(child);
    }
  };
  visit(root);
  return out;
}

function textBefore(root, target, offset) {
  let out = "";
  let found = false;
  const visit = node => {
    if (found) return;
    if (node === target) {
      if (target.nodeType === 3) out += target.nodeValue.slice(0, offset);
      found = true;
      return;
    }
    for (const child of node.childNodes || []) {
      visit(child);
      if (found) return;
    }
  };
  visit(root);
  return out;
}

function createDocument(width = 600, height = 480) {
  const doc = {
    activeElement: null,
    createElement: tag => new FakeNode(doc, tag, 1),
    createTextNode: text => new FakeNode(doc, "#text", 3, text),
    createDocumentFragment: () => new FakeNode(doc, "#fragment", 11),
    createTreeWalker(root) {
      const nodes = textNodes(root);
      return {
        currentNode: null,
        index: -1,
        nextNode() {
          this.index += 1;
          this.currentNode = nodes[this.index] || null;
          return Boolean(this.currentNode);
        }
      };
    },
    createRange() {
      return {
        root: null,
        target: null,
        offset: 0,
        selectNodeContents(node) { this.root = node; },
        setEnd(node, offset) { this.target = node; this.offset = offset; },
        setEndBefore(node) { this.target = node; this.offset = 0; },
        toString() { return this.root && this.target ? textBefore(this.root, this.target, this.offset) : ""; }
      };
    }
  };
  doc.documentElement = doc.createElement("html");
  doc.documentElement.clientWidth = width;
  doc.documentElement.clientHeight = height;
  doc.body = doc.createElement("body");
  doc.documentElement.appendChild(doc.body);
  doc.defaultView = {
    innerWidth: width,
    innerHeight: height,
    visualViewport: { width, height }
  };
  return doc;
}

function addAnswer(doc, answerText) {
  const wrapper = doc.createElement("div");
  const answer = doc.createElement("article");
  const body = doc.createElement("div");
  body.className = "chat-answer-body";
  body.textContent = answerText;
  answer.appendChild(body);
  wrapper.appendChild(answer);
  doc.body.appendChild(wrapper);
  return { wrapper, answer, body };
}

function dispatch(node, type, init = {}) {
  const event = {
    target: node,
    currentTarget: node,
    defaultPrevented: false,
    preventDefault() { this.defaultPrevented = true; },
    ...init
  };
  for (const handler of node.listeners?.[type] || []) handler(event);
  return event;
}

function finalizeEvidence(graph, answer, evidence, answerText, runToken = "secret-run-token") {
  const identity = { sessionId: 44, runToken, generation: 1 };
  assert.equal(graph.begin(answer, identity, () => true), true);
  assert.equal(graph.finalize(answer, {
    identity,
    sessionId: 44,
    traceTurnId: 901,
    evidence,
    answerText
  }), true);
  return graph.view(answer);
}

function uxEvidence() {
  return [
    { marker: "W1", kind: "WEB", title: "Example Docs", source: "https://docs.example.com/guide", rank: 1,
      confidence: 0.92, excerpt: "Unapproved source excerpt fixture" },
    { marker: "W2", kind: "WEB", title: "Repository", source: "https://github.com/example/project", rank: 2, confidence: 0.42 },
    { marker: "L1", kind: "LOCAL_DOC", title: "Local Notes", rank: 3, confidence: null,
      attachment: { filename: "notes.pdf", revision: 2, locator: "page 1" } }
  ];
}

function attributeTrail(node) {
  const rows = [];
  const visit = current => {
    if (current.nodeType === 1) rows.push(JSON.stringify([current.attributes, current.dataset]));
    for (const child of current.childNodes || []) visit(child);
  };
  visit(node);
  return rows.join("\n");
}

test("linked markers bind to a document, never to a different hash-routed document", () => {
  const source = "https://docs.example.org/guide";
  for (const [suffix, cited] of [["#overview", true], ["#/other", false], ["#!other", false], ["#%2Fother", false]]) {
    const doc = createDocument();
    const graph = create({ document: doc });
    const { answer, body } = addAnswer(doc, "");
    const anchor = doc.createElement("a");
    anchor.textContent = "W1";
    anchor.setAttribute("href", source + suffix);
    body.appendChild(anchor);
    const [row] = finalizeEvidence(graph, answer, [{ marker: "W1", title: "Guide", source }], "").sources;
    assert.equal(row.cited, cited, suffix);
    assert.equal(row.url, source);
  }
});

test("plain-render fallback counts unambiguous prose and excludes ambiguous syntax", async t => {
  for (const mode of ["no-body", "text-body", "no-walker"]) {
    await t.test(mode, () => {
      for (const [raw, cited] of [["A claim [W1].", true], ["See [W1](https://docs.example.org/other).", false],
        ["A literal `[W1]`.", false], ["    [W1]\n", false], ["\\[W1]", false],
        ["Formula $[W1]$.", false], ["$$\n[W1]\n$$", false],
        ["Formula \\([W1]\\).", false], ["\\[\n[W1]\n\\]", false]]) {
        const doc = createDocument();
        const graph = create({ document: doc });
        const { answer, body } = addAnswer(doc, raw);
        if (mode === "no-body") body.className = "";
        if (mode === "no-walker") {
          const paragraph = doc.createElement("p");
          paragraph.textContent = raw;
          body.replaceChildren(paragraph);
          doc.createTreeWalker = undefined;
        }
        const [row] = finalizeEvidence(graph, answer, [{ marker: "W1", title: "Guide", source: "https://docs.example.org/guide" }], raw).sources;
        assert.equal(row.cited, cited, raw);
        assert.equal(row.use, cited ? "BODY_MARKER" : "UNKNOWN", raw);
        assert.equal(row.verifiedSupport, null, raw);
        if (!cited) assert.equal(body.querySelector('[data-role="inline-citation"]'), null, raw);
      }
    });
  }
});

test("projection preserves source identity and citation semantics without pseudo-probabilities", () => {
  const doc = createDocument();
  const graph = create({ document: doc });
  const answerText = "First claim [W1]. Second claim [W2].";
  const { answer } = addAnswer(doc, answerText);
  const view = finalizeEvidence(graph, answer, uxEvidence(), answerText);
  assert.equal(view.status, "ready");
  assert.equal(view.graphKind, "source-only");
  const [docs, repo, local] = view.sources;
  assert.equal(docs.marker, "W1");
  assert.equal(docs.cited, true);
  assert.equal(docs.use, "BODY_MARKER");
  assert.equal(docs.verifiedSupport, null);
  assert.equal(docs.domainLabel, "docs.example.com");
  assert.equal(docs.sourceType, "documentation");
  assert.equal(docs.sourceTypeLabel, "웹 문서");
  assert.equal(docs.confidencePercent, undefined);
  assert.equal(docs.linkStrength, undefined);
  assert.equal(repo.sourceType, "code-repository");
  assert.equal(local.sourceType, "attachment");
  assert.equal(local.domainLabel, "로컬 첨부");
  assert.equal(local.cited, false);
  assert.equal(Object.isFrozen(view.sources), true);
  assert.equal(Object.isFrozen(docs), true);
});

test("rendered evidence appendix rows stay distinct from body citations", async t => {
  for (const [heading, depth, separatorShown, secondCited, variant] of [
    ["Evidence", 3, true, false], ["References", 3, false, false],
    ["Citations", 3, true, false], ["sOuRcEs \t", 3, true, false],
    ["Sources", 2, true, true],
    ["References", 3, false, false, "no-preface"],
    ["References", 3, false, false, "code-preface"],
    ["References", 3, true, false, "trailing-prose"],
    ["Sources", 3, true, true, "closing-hashes"],
    ["Sources", 3, true, true, "extra-space"]
  ]) {
    await t.test(variant || heading.trim(), () => {
      const doc = createDocument();
      const graph = create({ document: doc, marked });
      const { answer, body } = addAnswer(doc, "");
      const claim = doc.createElement("p");
      claim.textContent = "First claim [W1].";
      const separator = doc.createElement("hr");
      const appendixHeading = doc.createElement("h" + depth);
      appendixHeading.textContent = heading;
      const list = doc.createElement("ul");
      const row = doc.createElement("li");
      row.textContent = "[W2] Repository";
      list.appendChild(row);
      let prefix = claim.textContent + "\n\n";
      if (variant !== "no-preface") body.append(claim);
      else prefix = "";
      if (variant === "code-preface") {
        const code = doc.createElement("pre");
        code.textContent = "### Sources";
        body.append(code);
        prefix += "~~~\n### Sources\n~~~\n\n";
      }
      if (separatorShown) body.append(separator);
      body.append(appendixHeading, list);
      let answerText = prefix + (separatorShown ? "---\n" : "") +
        "#".repeat(depth) + (variant === "extra-space" ? "  " : " ") + heading +
        (variant === "closing-hashes" ? " ###" : "") + "\n- [W2] Repository";
      let trailing;
      if (variant === "trailing-prose") {
        trailing = doc.createElement("p");
        trailing.textContent = "Appendix commentary [W1].";
        body.append(trailing);
        answerText += "\n\n" + trailing.textContent;
      }
      const { sources } = finalizeEvidence(graph, answer, uxEvidence(), answerText);
      const first = sources.find(source => source.marker === "W1");
      const second = sources.find(source => source.marker === "W2");
      assert.equal(first.use, variant === "no-preface" ? "UNKNOWN" : "BODY_MARKER", variant || heading);
      assert.equal(first.verifiedSupport, null);
      assert.equal(second.cited, secondCited, variant || heading);
      assert.equal(second.use, secondCited ? "BODY_MARKER" : "UNKNOWN");
      assert.equal(list.hidden, false);
      assert.equal(Boolean(row.querySelector('[data-role="inline-citation"]')), secondCited);
      if (trailing) {
        assert.equal(trailing.hidden, false);
        assert.equal(trailing.querySelector('[data-role="inline-citation"]'), null);
        assert.deepEqual(first.citationLocations, ["First claim."]);
      }
    });
  }
});

test("prose is cited while matching math, code and duplicate appendix markers stay references", () => {
  const doc = createDocument();
  const graph = create({ document: doc, marked });
  const { answer, body } = addAnswer(doc, "");
  const claim = doc.createElement("p");
  const math = doc.createElement("span");
  math.className = "answer-math-inline";
  math.textContent = "x_{[W2]}";
  const inlineCode = doc.createElement("code");
  inlineCode.textContent = 'const x = "[W2]"';
  claim.append("본문 주장 [W1]. 수식 ", math, ". ", inlineCode);
  const fence = doc.createElement("pre");
  const code = doc.createElement("code");
  code.textContent = "// [W2]";
  fence.append(code);
  const heading = doc.createElement("h3");
  heading.textContent = "Sources";
  const appendix = doc.createElement("ul");
  for (const title of ["Document 2", "Document 2"]) {
    const row = doc.createElement("li");
    row.textContent = "[W2] " + title;
    appendix.append(row);
  }
  body.append(claim, fence, doc.createElement("hr"), heading, appendix);
  const source = '본문 주장 [W1]. 수식 $x_{[W2]}$. `const x = "[W2]"`\n\n'
    + "```js\n// [W2]\n```\n\n---\n### Sources\n- [W2] Document 2\n- [W2] Document 2";
  const evidence = [{ marker: "W1", title: "Document 1" }, { marker: "W2", title: "Document 2" }];
  const { sources } = finalizeEvidence(graph, answer, evidence, source);
  assert.deepEqual(sources.map(row => [row.marker, row.use, row.verifiedSupport]), [
    ["W1", "BODY_MARKER", null], ["W2", "UNKNOWN", null]
  ]);
  assert.equal(body.querySelectorAll('[data-role="inline-citation"]').length, 1);
  assert.equal(claim.querySelector('[data-role="inline-citation"]').textContent, "[W1]");
  assert.deepEqual(sources[1].citationLocations, []);
});

test("source pagination makes every source reachable exactly once across graph and list", () => {
  for (const count of [23, 28]) {
    const doc = createDocument();
    const graph = create({ document: doc });
    const evidence = Array.from({ length: count }, (_, i) => ({
      title: "Document " + (i + 1), marker: "W" + (i + 1)
    }));
    const answerText = evidence.map(row => "[" + row.marker + "]").join(" ");
    const { answer, wrapper } = addAnswer(doc, answerText);
    finalizeEvidence(graph, answer, evidence, answerText);
    const panel = wrapper.querySelector("[data-answer-provenance]");
    const expand = panel.querySelector('[data-role="expand"]');
    expand.focus();
    dispatch(expand, "click");
    assert.strictEqual(doc.activeElement, expand);
    const visible = panel.querySelectorAll('[data-role="source-node"]');
    assert.equal(visible.length, 11);
    const names = [];
    for (const node of visible) {
      dispatch(node, "click");
      names.push(panel.querySelector('[data-role="selected-source"]').textContent);
    }
    const next = panel.querySelector('[data-role="next-page"]');
    const previous = panel.querySelector('[data-role="previous-page"]');
    const pageLengths = [];
    for (let page = 0; page < 2; page++) {
      const listed = panel.querySelectorAll('[data-role="list-source"]');
      pageLengths.push(listed.length);
      for (const node of listed) {
        dispatch(node, "click");
        names.push(panel.querySelector('[data-role="selected-source"]').textContent);
      }
      if (next.disabled) break;
      next.focus();
      dispatch(next, "click");
      const first = panel.querySelector('[data-role="list-source"]');
      assert.equal(first.textContent, "Document 28");
      assert.equal(doc.activeElement.textContent, first.textContent, "focus moves to the first source on the next page");
    }
    assert.deepEqual(pageLengths, count === 23 ? [12] : [16, 1]);
    assert.equal(next.disabled, true);
    assert.deepEqual(names, evidence.map(row => row.title));
    if (count === 28) {
      previous.focus();
      dispatch(previous, "click");
      assert.equal(previous.disabled, true);
      assert.equal(panel.querySelectorAll('[data-role="list-source"]').length, 16);
      const first = panel.querySelector('[data-role="list-source"]');
      assert.equal(first.textContent, "Document 12");
      assert.equal(doc.activeElement.textContent, first.textContent, "focus moves to the first source on the previous page");
    }
    dispatch(panel, "keydown", { key: "Escape" });
    assert.equal(expand.getAttribute("aria-expanded"), "false");
    assert.strictEqual(doc.activeElement, expand);
  }
});

test("fallback source details preserve allowed attachment pages and revisions only", () => {
  const doc = createDocument();
  const graph = create({ document: doc });
  const { answer, wrapper } = addAnswer(doc, "Claim [W1].");
  const createElement = doc.createElement;
  let failed = false;
  doc.createElement = tag => {
    if (tag === "div" && !failed) {
      failed = true;
      throw new Error("simulated graph layout failure");
    }
    return createElement.call(doc, tag);
  };
  const evidence = [
    { marker: "W1", title: "Book extract", attachment: {
      filename: "sample.pdf", locator: "page 8", revision: 9, sourceId: "private-source"
    } },
    { marker: "W2", title: "Unavailable location", attachment: {
      filename: "sample.pdf", locator: "C:/private/internal.txt", revision: -1
    } }
  ];
  finalizeEvidence(graph, answer, evidence, "Claim [W1].");
  const panel = wrapper.querySelector("[data-answer-provenance]");
  const choices = panel.querySelectorAll('[data-role="list-source"]');
  assert.equal(choices.length, 2);
  const inspector = panel.querySelector('[data-role="inspector"]');
  dispatch(choices[0], "click");
  assert.equal(inspector.querySelector('[data-role="citation-source-location"]')?.textContent, "page 8");
  assert.match(inspector.querySelector('[data-role="citation-source-revision"]').textContent, /9$/);
  assert.equal(inspector.querySelector('[data-role="citation-excerpt-note"]').textContent, "원문 발췌 미제공");
  dispatch(choices[1], "click");
  assert.equal(inspector.querySelector('[data-role="citation-source-location"]'), null);
  assert.equal(inspector.querySelector('[data-role="citation-source-revision"]'), null);
  assert.doesNotMatch(inspector.textContent + attributeTrail(inspector), /private|internal[.]txt/);
});

test("restored references and empty evidence remain answer-owned and unverified", () => {
  const doc = createDocument();
  const graph = create({ document: doc });
  const rows = uxEvidence().slice(0, 2);
  const restore = (turnId, answerText, evidence) => {
    const nodes = addAnswer(doc, answerText);
    nodes.answer.dataset.sessionId = "44";
    nodes.answer.dataset.turnId = String(turnId);
    const view = graph.restore(nodes.answer, { sessionId: 44, turnId, answerText, evidence });
    return { view, panel: nodes.wrapper.querySelector("[data-answer-provenance]") };
  };
  const { view, panel } = restore(901, "Claim [W1]. Repository is available.", rows);
  assert.equal(view.status, "ready");
  assert.equal(view.graphKind, "source-only");
  assert.deepEqual(view.sources.map(row => [row.marker, row.cited, row.use, row.verifiedSupport]),
    [["W1", true, "BODY_MARKER", null], ["W2", false, "UNKNOWN", null]]);
  assert.equal(panel.querySelector('[data-role="source-summary"]').textContent, "본문 인용 1 · 참고 자료 1");
  const expand = panel.querySelector('[data-role="expand"]');
  dispatch(expand, "click");
  const reference = panel.querySelector('[data-source-use="reference"]');
  dispatch(reference.querySelector('[data-role="relation"]'), "click");
  const inspector = panel.querySelector('[data-role="inspector"]');
  assert.equal(inspector.querySelector('[data-role="selected-source"]').textContent, "Repository");
  assert.equal(inspector.querySelector('[data-role="citation-location"]'), null);
  assert.equal(inspector.querySelector('[data-role="citation-excerpt-note"]').textContent, "원문 발췌 미제공");
  assert.match(inspector.textContent, /본문 인용 위치 미확인/);
  assert.equal(inspector.querySelector('[data-role="source-original"]').getAttribute("href"), rows[1].source);
  dispatch(panel, "keydown", { key: "Escape" });
  assert.strictEqual(doc.activeElement, expand);
  assert.equal(expand.getAttribute("aria-expanded"), "false");

  const empty = restore(902, "Next answer [W1].", []);
  assert.equal(empty.view.sources.length, 0);
  assert.equal(empty.panel.hidden, true);
  assert.equal(empty.panel.getAttribute("aria-hidden"), "true");
  assert.doesNotMatch(empty.panel.textContent, /Example Docs|Repository/);
  assert.equal(view.sources[0].url, rows[0].source);
});

test("graph distinguishes actual body links and reference sources, with a selected citation inspector", () => {
  const doc = createDocument();
  const graph = create({ document: doc });
  const answerText = "First claim [W1]. Second claim [W2].";
  const { wrapper, answer } = addAnswer(doc, answerText);
  finalizeEvidence(graph, answer, uxEvidence(), answerText);
  const panel = wrapper.querySelector("[data-answer-provenance]");
  assert.ok(panel);
  const rows = panel.querySelectorAll(".answer-provenance-connection");
  assert.equal(rows.length, 2);
  const first = rows[0];
  assert.equal(first.dataset.sourceUse, "citation");
  assert.equal(panel.querySelector("[data-role=\"question-anchor\"]").textContent, "답변");
  assert.equal(panel.querySelector("[data-role=\"source-summary\"]").textContent, "본문 인용 2 · 참고 자료 1");
  const badges = first.querySelector("[data-role=\"source-badges\"]");
  assert.ok(badges);
  assert.equal(badges.querySelector("[data-role=\"domain-badge\"]").textContent, "docs.example.com");
  assert.equal(badges.querySelector("[data-role=\"source-type-badge\"]").textContent, "웹 문서");
  const relation = first.querySelector("[data-role=\"relation\"]");
  assert.equal(relation.textContent, "W1");
  assert.equal(relation.getAttribute("aria-label"), "Example Docs · 본문 인용 위치");
  dispatch(panel.querySelector("[data-role=\"expand\"]"), "click");
  assert.equal(panel.dataset.expanded, "true");
  assert.equal(panel.querySelector("[data-role=\"selected-source\"]").textContent, "Example Docs");
  assert.equal(panel.querySelector("[data-role=\"citation-location\"]").textContent, "First claim.");
  const referenceRow = panel.querySelector('[data-source-use="reference"]');
  assert.equal(referenceRow.querySelector('[data-role="relation"]').textContent, "참고");
  assert.equal(panel.querySelector("[data-role=\"confidence-badge\"]"), null);
  assert.equal(panel.querySelector("[data-role=\"link-strength-label\"]"), null);
});

test("arrow keys traverse cited source nodes accessibly with a roving tab stop", () => {
  const doc = createDocument();
  const graph = create({ document: doc });
  const answerText = "First claim [W1]. Second claim [W2].";
  const { wrapper, answer } = addAnswer(doc, answerText);
  finalizeEvidence(graph, answer, uxEvidence(), answerText);
  const panel = wrapper.querySelector("[data-answer-provenance]");
  const nodes = panel.querySelectorAll("[data-role=\"source-node\"]").filter(node => node.__source?.cited);
  assert.equal(nodes.length, 2);
  assert.equal(nodes[0].tabIndex, 0);
  assert.equal(nodes[1].tabIndex, -1);
  assert.equal(nodes[0].getAttribute("aria-keyshortcuts"), "ArrowLeft ArrowRight ArrowUp ArrowDown Home End");
  const right = dispatch(panel, "keydown", { key: "ArrowRight", target: nodes[0] });
  assert.equal(right.defaultPrevented, true);
  assert.equal(doc.activeElement, nodes[1]);
  assert.equal(nodes[0].tabIndex, -1);
  assert.equal(nodes[1].tabIndex, 0);
  const left = dispatch(panel, "keydown", { key: "ArrowLeft", target: nodes[1] });
  assert.equal(left.defaultPrevented, true);
  assert.equal(doc.activeElement, nodes[0]);
  const end = dispatch(panel, "keydown", { key: "End", target: nodes[0] });
  assert.equal(end.defaultPrevented, true);
  assert.equal(doc.activeElement, nodes[1]);
  const home = dispatch(panel, "keydown", { key: "Home", target: nodes[1] });
  assert.equal(home.defaultPrevented, true);
  assert.equal(doc.activeElement, nodes[0]);
  assert.equal(nodes[0].dataset.navigationCurrent, "true");
  assert.equal(nodes[1].dataset.navigationCurrent, "false");
});

test("selecting a reference preserves keyboard re-entry to cited source nodes", () => {
  const doc = createDocument();
  const graph = create({ document: doc });
  const answerText = "First claim [W1]. Second claim [W2].";
  const { wrapper, answer } = addAnswer(doc, answerText);
  finalizeEvidence(graph, answer, uxEvidence(), answerText);
  const panel = wrapper.querySelector("[data-answer-provenance]");
  const toggle = panel.querySelector('[data-role="expand"]');
  dispatch(toggle, "click");
  const nodes = panel.querySelectorAll('[data-role="source-node"]');
  const cited = nodes.filter(node => node.__source?.cited);
  const reference = nodes.find(node => node.__source && !node.__source.cited);
  assert.equal(cited.length, 2);
  assert.ok(reference);
  dispatch(panel, "keydown", { key: "End", target: cited[0] });
  assert.equal(doc.activeElement, cited[1]);
  assert.deepEqual(cited.map(node => node.tabIndex), [-1, 0]);

  dispatch(reference, "click");
  assert.equal(doc.activeElement, reference);
  assert.equal(reference.getAttribute("aria-pressed"), "true");
  assert.equal(reference.tabIndex, 0);
  assert.equal(panel.querySelector('[data-role="selected-source"]').textContent, reference.textContent);
  assert.deepEqual(cited.map(node => node.tabIndex), [-1, 0]);
  assert.deepEqual(cited.map(node => node.dataset.navigationCurrent), ["false", "true"]);

  cited[1].focus();
  const left = dispatch(panel, "keydown", { key: "ArrowLeft", target: cited[1] });
  assert.equal(left.defaultPrevented, true);
  assert.equal(doc.activeElement, cited[0]);
  assert.deepEqual(cited.map(node => node.tabIndex), [0, -1]);
  const escape = dispatch(panel, "keydown", { key: "Escape", target: cited[0] });
  assert.equal(escape.defaultPrevented, true);
  assert.equal(doc.activeElement, toggle);
  assert.equal(toggle.getAttribute("aria-expanded"), "false");
});

test("inline citation popovers frame answer excerpts and clamp their measured position in the viewport", () => {
  const doc = createDocument(600, 480);
  const graph = create({ document: doc });
  const answerText = "First claim [W1]. Second claim [W2].";
  const { body, answer } = addAnswer(doc, answerText);
  finalizeEvidence(graph, answer, uxEvidence(), answerText);
  const chips = body.querySelectorAll(".answer-citation");
  assert.equal(chips.length, 2);
  const control = chips[0].querySelector("[data-role=\"inline-citation\"]");
  const popover = chips[0].querySelector(".citation-popover");
  assert.ok(control);
  assert.ok(popover);
  assert.equal(popover.dataset.placement, undefined);
  const frame = popover.querySelector("[data-role=\"citation-excerpt-frame\"]");
  assert.ok(frame);
  assert.equal(frame.getAttribute("aria-label"), "답변 문맥 발췌");
  assert.equal(frame.querySelector("[data-role=\"citation-context-label\"]").textContent, "답변에서 이 출처를 인용한 문장");
  assert.equal(frame.querySelector("[data-role=\"citation-location\"]").localName, "blockquote");
  assert.equal(frame.querySelector("[data-role=\"citation-location\"]").textContent, "First claim.");
  const excerptNote = popover.querySelector("[data-role=\"citation-excerpt-note\"]");
  assert.ok(excerptNote);
  assert.equal(excerptNote.textContent, "원문 발췌 미제공");
  assert.equal(frame.querySelector("[data-role=\"citation-excerpt-note\"]"), null);
  assert.doesNotMatch(popover.textContent, /Unapproved source excerpt fixture/);
  control.rect = { left: 290, top: 430, width: 24, height: 20, right: 314, bottom: 450 };
  popover.rect = { left: 0, top: 0, width: 280, height: 180, right: 280, bottom: 180 };
  dispatch(popover, "toggle", { newState: "open" });
  assert.equal(control.getAttribute("aria-expanded"), "true");
  assert.equal(popover.dataset.positioned, "true");
  assert.equal(popover.dataset.placement, "top");
  assert.equal(popover.style.top, "242px");
  assert.equal(popover.style.left, "162px");
  assert.equal(popover.style.maxWidth, "320px");
  assert.equal(popover.style["--citation-anchor-x"], "140px");
});

test("graph attachment citations show the same source location after restoration", () => {
  const answerText = "The relay feeds the controller [V1].";
  const evidence = [{ marker: "V1", kind: "KG", title: "relations.txt", attachment: {
    sourceId: "attachment:aa2f3f20-09a2-41af-a154-097704ee2950", filename: "relations.txt", revision: 2,
    role: "DATA_ONLY", locator: "L2-3:10-48"
  } }];

  for (const restored of [false, true]) {
    const doc = createDocument();
    const graph = create({ document: doc });
    const { answer, body } = addAnswer(doc, answerText);
    if (restored) {
      answer.dataset.sessionId = "44";
      answer.dataset.turnId = "901";
      assert.equal(graph.restore(answer, { sessionId: 44, turnId: 901, evidence, answerText }).status, "ready");
    } else {
      finalizeEvidence(graph, answer, evidence, answerText);
    }
    const control = body.querySelector('[data-role="inline-citation"]');
    const popover = body.querySelector('.citation-popover');
    assert.equal(control.localName, "button");
    assert.equal(control.getAttribute("popovertarget"), popover.id);
    assert.match(popover.getAttribute("aria-label"), /relations\.txt/);
    const location = popover.querySelector('[data-role="citation-source-location"]');
    assert.equal(location?.textContent, "L2-3:10-48");
    assert.equal(popover.querySelector("a"), null);
    assert.doesNotMatch(attributeTrail(popover), /aa2f3f20/);
  }
});

test("WeakMap ownership keeps answer evidence isolated and raw run identity out of the DOM", () => {
  const doc = createDocument();
  const graph = create({ document: doc });
  const firstText = "Alpha answer [W1].";
  const secondText = "Beta answer [W2].";
  const first = addAnswer(doc, firstText);
  const second = addAnswer(doc, secondText);
  const firstView = finalizeEvidence(graph, first.answer, [
    { marker: "W1", kind: "WEB", title: "ALPHA_ONLY", source: "https://alpha.example.com/", rank: 1, confidence: 0.8 }
  ], firstText, "alpha-secret-token");
  const secondView = finalizeEvidence(graph, second.answer, [
    { marker: "W2", kind: "WEB", title: "BETA_ONLY", source: "https://beta.example.com/", rank: 1, confidence: 0.7 }
  ], secondText, "beta-secret-token");
  assert.equal(firstView.sources[0].title, "ALPHA_ONLY");
  assert.equal(secondView.sources[0].title, "BETA_ONLY");
  assert.equal(graph.view(first.answer).sources[0].title, "ALPHA_ONLY");
  assert.equal(graph.invalidate(first.answer, "cancelled"), true);
  assert.equal(graph.view(first.answer).status, "unavailable");
  assert.equal(graph.view(second.answer).status, "ready");
  assert.equal(graph.view(second.answer).sources[0].title, "BETA_ONLY");
  const exposed = doc.body.textContent + "\n" + attributeTrail(doc.body);
  assert.equal(exposed.includes("alpha-secret-token"), false);
  assert.equal(exposed.includes("beta-secret-token"), false);
});
