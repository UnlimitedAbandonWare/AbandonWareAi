const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { performance } = require("node:perf_hooks");

const rendererPath = path.resolve(__dirname, "../../../main/resources/static/js/chat-answer-renderer.js");
const markedPath = path.resolve(__dirname, "../../../main/resources/static/js/vendor/chat/marked-18.0.14.min.js");
const rendererSource = fs.readFileSync(rendererPath, "utf8");
const marked = require(markedPath);

const VOID_TAGS = new Set(["br", "hr", "img", "input", "meta", "link"]);

function decodeEntities(value) {
  const named = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'" };
  return String(value).replace(/&(#x?[0-9a-fA-F]+|amp|lt|gt|quot|apos);/g, (entity, body) => {
    if (body[0] === "#") {
      const radix = body[1]?.toLowerCase() === "x" ? 16 : 10;
      const digits = radix === 16 ? body.slice(2) : body.slice(1);
      const codePoint = Number.parseInt(digits, radix);
      return Number.isFinite(codePoint) ? String.fromCodePoint(codePoint) : entity;
    }
    return named[body] ?? entity;
  });
}

function camelDataName(name) {
  return name.replace(/-([a-z])/g, (_, letter) => letter.toUpperCase());
}

function kebabDataName(name) {
  return name.replace(/[A-Z]/g, letter => "-" + letter.toLowerCase());
}

class MiniNode {
  constructor(ownerDocument, nodeType, tagName = "") {
    this.ownerDocument = ownerDocument;
    this.nodeType = nodeType;
    this.tagName = tagName;
    this.parentNode = null;
    this.childNodes = [];
  }

  get children() {
    return this.childNodes.filter(node => node.nodeType === 1);
  }

  isEqualNode(other) {
    if (!other || this.nodeType !== other.nodeType || this.tagName !== other.tagName) return false;
    if (this.nodeType === 3) return this.textContent === other.textContent;
    const attributes = Object.entries(this.attributes || {});
    return this.className === other.className
      && attributes.length === Object.keys(other.attributes || {}).length
      && attributes.every(([name, value]) => other.getAttribute(name) === value)
      && this.childNodes.length === other.childNodes.length
      && this.childNodes.every((child, index) => child.isEqualNode(other.childNodes[index]));
  }

  appendChild(node) {
    if (node.nodeType === 11) {
      for (const child of [...node.childNodes]) this.appendChild(child);
      return node;
    }
    if (node.parentNode) node.parentNode.removeChild(node);
    node.parentNode = this;
    this.childNodes.push(node);
    return node;
  }

  insertBefore(node, reference) {
    if (node.nodeType === 11) {
      for (const child of [...node.childNodes]) this.insertBefore(child, reference);
      return node;
    }
    if (node.parentNode) node.parentNode.removeChild(node);
    const index = reference ? this.childNodes.indexOf(reference) : -1;
    node.parentNode = this;
    if (index < 0) this.childNodes.push(node);
    else this.childNodes.splice(index, 0, node);
    return node;
  }

  removeChild(node) {
    const index = this.childNodes.indexOf(node);
    if (index >= 0) {
      this.childNodes.splice(index, 1);
      node.parentNode = null;
    }
    return node;
  }

  append(...nodes) {
    for (const node of nodes) this.appendChild(node);
  }

  prepend(...nodes) {
    const reference = this.childNodes[0] || null;
    for (const node of nodes) this.insertBefore(node, reference);
  }

  before(node) {
    if (!this.parentNode) return;
    this.parentNode.insertBefore(node, this);
  }

  remove() {
    if (this.parentNode) this.parentNode.removeChild(this);
  }

  replaceChildren(...nodes) {
    for (const child of [...this.childNodes]) this.removeChild(child);
    this.append(...nodes);
  }

  get firstElementChild() {
    return this.children[0] || null;
  }

  get nextElementSibling() {
    if (!this.parentNode) return null;
    const siblings = this.parentNode.children;
    const index = siblings.indexOf(this);
    return index >= 0 ? siblings[index + 1] || null : null;
  }

  get textContent() {
    if (this.nodeType === 3) return this._text;
    return this.childNodes.map(node => node.textContent).join("");
  }

  set textContent(value) {
    if (this.nodeType === 3) {
      this._text = String(value ?? "");
      return;
    }
    this.replaceChildren();
    const text = String(value ?? "");
    if (text) this.appendChild(this.ownerDocument.createTextNode(text));
  }

  querySelectorAll(selector) {
    const selectors = String(selector).split(",").map(part => part.trim()).filter(Boolean);
    const matches = [];
    const visit = node => {
      for (const child of node.childNodes) {
        if (child.nodeType !== 1) continue;
        if (selectors.some(part => matchesSimpleSelector(child, part))) matches.push(child);
        visit(child);
      }
    };
    visit(this);
    return matches;
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }
}

class MiniText extends MiniNode {
  constructor(ownerDocument, text) {
    super(ownerDocument, 3);
    this._text = String(text ?? "");
  }
}

class MiniFragment extends MiniNode {
  constructor(ownerDocument) {
    super(ownerDocument, 11, "#document-fragment");
  }
}

class MiniElement extends MiniNode {
  constructor(ownerDocument, tagName) {
    super(ownerDocument, 1, String(tagName).toLowerCase());
    this.attributes = Object.create(null);
    this._classes = new Set();
    this._listeners = Object.create(null);
    this._datasetStore = Object.create(null);
    this.dataset = new Proxy(this._datasetStore, {
      set: (target, property, value) => {
        const stringValue = String(value);
        target[property] = stringValue;
        this.setAttribute("data-" + kebabDataName(String(property)), stringValue);
        return true;
      }
    });
    this.style = {
      setProperty: (name, value) => { this.style[name] = String(value); }
    };
    this.classList = {
      add: (...names) => {
        for (const name of names.flatMap(value => String(value).split(/\s+/))) {
          if (name) this._classes.add(name);
        }
      },
      contains: name => this._classes.has(String(name)),
      remove: (...names) => {
        for (const name of names) this._classes.delete(String(name));
      }
    };
  }

  get className() {
    return [...this._classes].join(" ");
  }

  set className(value) {
    this._classes = new Set(String(value).split(/\s+/).filter(Boolean));
  }

  setAttribute(name, value) {
    const attribute = String(name);
    const stringValue = String(value);
    this.attributes[attribute] = stringValue;
    if (attribute === "class") this.className = stringValue;
    if (attribute.startsWith("data-")) this._datasetStore[camelDataName(attribute.slice(5))] = stringValue;
  }

  getAttribute(name) {
    const attribute = String(name);
    return Object.prototype.hasOwnProperty.call(this.attributes, attribute) ? this.attributes[attribute] : null;
  }

  hasAttribute(name) {
    return Object.prototype.hasOwnProperty.call(this.attributes, String(name));
  }

  removeAttribute(name) {
    const attribute = String(name);
    delete this.attributes[attribute];
    if (attribute === "class") this._classes.clear();
    if (attribute.startsWith("data-")) delete this._datasetStore[camelDataName(attribute.slice(5))];
  }

  addEventListener(type, listener) {
    const eventType = String(type);
    if (!this._listeners[eventType]) this._listeners[eventType] = [];
    this._listeners[eventType].push(listener);
  }

  click() {
    const results = [];
    for (const listener of this._listeners.click || []) {
      results.push(listener.call(this, { type: "click", target: this }));
    }
    return Promise.all(results);
  }

  matches(selector) {
    return String(selector).split(",").map(part => part.trim()).filter(Boolean)
      .some(part => matchesSimpleSelector(this, part));
  }
}

class MiniDocument {
  constructor(baseURI) {
    this.baseURI = baseURI;
    this.ownerDocument = this;
  }

  createElement(tagName) {
    return new MiniElement(this, tagName);
  }

  createTextNode(text) {
    return new MiniText(this, text);
  }

  createDocumentFragment() {
    return new MiniFragment(this);
  }
}

function matchesSimpleSelector(element, selector) {
  if (!selector || element.nodeType !== 1 || selector.startsWith(":scope")) return false;
  let rest = selector;
  let tag = null;
  const tagMatch = /^[a-zA-Z][\w-]*/.exec(rest);
  if (tagMatch) {
    tag = tagMatch[0].toLowerCase();
    rest = rest.slice(tagMatch[0].length);
    if (element.tagName !== tag) return false;
  }
  if (!rest) return Boolean(tag);
  while (rest) {
    if (rest.startsWith(".")) {
      const match = /^\.([\w-]+)/.exec(rest);
      if (!match || !element.classList.contains(match[1])) return false;
      rest = rest.slice(match[0].length);
      continue;
    }
    if (rest.startsWith("[")) {
      const match = /^\[([\w-]+)(?:([|^$*]?=)(?:"([^"]*)"|'([^']*)'|([^\]]+)))?\]/.exec(rest);
      if (!match) return false;
      const [, name, operator, doubleQuoted, singleQuoted, bare] = match;
      const actual = element.getAttribute(name);
      if (actual === null) return false;
      if (operator) {
        const expected = doubleQuoted ?? singleQuoted ?? bare ?? "";
        if (operator === "=" && actual !== expected) return false;
        if (operator === "^=" && !actual.startsWith(expected)) return false;
        if (!["=", "^="].includes(operator)) return false;
      }
      rest = rest.slice(match[0].length);
      continue;
    }
    return false;
  }
  return true;
}

function parseAttributes(source, element) {
  const attributePattern = /([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?/g;
  let match;
  while ((match = attributePattern.exec(source))) {
    const value = match[2] ?? match[3] ?? match[4] ?? "";
    element.setAttribute(match[1], decodeEntities(value));
  }
}

function parseHtml(html, document) {
  const root = document.createDocumentFragment();
  const stack = [root];
  const tokenPattern = /<!--[\s\S]*?-->|<[^>]+>|[^<]+/g;
  let token;
  while ((token = tokenPattern.exec(html))) {
    const raw = token[0];
    if (raw.startsWith("<!--")) continue;
    if (!raw.startsWith("<")) {
      stack[stack.length - 1].appendChild(document.createTextNode(decodeEntities(raw)));
      continue;
    }
    if (/^<\//.test(raw)) {
      const closingTag = raw.slice(2, -1).trim().toLowerCase();
      for (let index = stack.length - 1; index > 0; index -= 1) {
        if (stack[index].tagName === closingTag) {
          stack.length = index;
          break;
        }
      }
      continue;
    }
    const opening = /^<\s*([a-zA-Z][\w-]*)([\s\S]*?)(\/?)>$/.exec(raw);
    if (!opening) {
      stack[stack.length - 1].appendChild(document.createTextNode(decodeEntities(raw)));
      continue;
    }
    const element = document.createElement(opening[1]);
    parseAttributes(opening[2], element);
    stack[stack.length - 1].appendChild(element);
    if (!VOID_TAGS.has(element.tagName) && opening[3] !== "/") stack.push(element);
  }
  return root;
}

function sanitizeHtml(html, config, document) {
  const allowedTags = new Set((config?.ALLOWED_TAGS || []).map(tag => String(tag).toLowerCase()));
  const allowedAttributes = new Set((config?.ALLOWED_ATTR || []).map(attribute => String(attribute).toLowerCase()));
  const parsed = parseHtml(html, document);
  const output = document.createDocumentFragment();

  const cleanNode = node => {
    if (node.nodeType === 3) return node;
    if (!allowedTags.has(node.tagName)) return null;
    for (const name of Object.keys(node.attributes)) {
      if (!allowedAttributes.has(name.toLowerCase())) node.removeAttribute(name);
    }
    const originalChildren = [...node.childNodes];
    node.replaceChildren();
    for (const child of originalChildren) {
      const cleanChild = cleanNode(child);
      if (cleanChild) node.appendChild(cleanChild);
    }
    return node;
  };

  for (const child of [...parsed.childNodes]) {
    if (child.nodeType === 3) {
      output.appendChild(child);
      continue;
    }
    const cleanChild = cleanNode(child);
    if (cleanChild) output.appendChild(cleanChild);
  }
  return output;
}

function createRendererHarness() {
  const document = new MiniDocument("https://abandonwareai.kro.kr/chat");
  const clipboardWrites = [];
  const sandbox = {
    URL,
    marked,
    navigator: {
      clipboard: {
        writeText: value => {
          clipboardWrites.push(String(value));
          return Promise.resolve();
        }
      }
    },
    DOMPurify: {
      sanitize: (html, config) => sanitizeHtml(html, config, document)
    }
  };
  const context = vm.createContext(sandbox);
  vm.runInContext(rendererSource, context, { filename: rendererPath });
  return { renderer: context.ChatAnswerRenderer, document, clipboardWrites };
}

function makeTarget(document) {
  const target = document.createElement("div");
  target.classList.add("chat-answer-body");
  return target;
}

function buildMultiBlockMarkdown(blockCount = 18, linesPerBlock = 28) {
  const parts = [];
  for (let block = 0; block < blockCount; block += 1) {
    const lines = [];
    for (let line = 0; line < linesPerBlock; line += 1) {
      lines.push("const value" + block + "_" + line + " = \"<tag>&'useful'\"; // 라인 " + line);
    }
    parts.push("## 섹션 " + block + "\n\n설명 **강조** [근거](https://example.org/evidence/" + block + ")\n\n"
      + "```js\n" + lines.join("\n") + "\n```");
  }
  return parts.join("\n\n");
}

function inputsWithValue(target, value) {
  return target.querySelectorAll("input").filter(input => input.value === value);
}

test("incremental streaming renders multi-block markdown and final render preserves code copy buttons", async () => {
  const harness = createRendererHarness();
  const source = buildMultiBlockMarkdown(6, 12);
  const target = makeTarget(harness.document);
  const firstFence = source.indexOf("```js\n");
  const streamingSteps = [
    source.slice(0, firstFence + 5),
    source.slice(0, firstFence + 80),
    source
  ];

  let firstHeading;
  for (const chunk of streamingSteps) {
    const result = harness.renderer.renderStreaming(target, chunk);
    assert.equal(result.mode, "markdown-streaming");
    const heading = target.querySelector("h2");
    assert.ok(heading);
    if (firstHeading) assert.equal(heading, firstHeading, "a completed heading retains its DOM identity");
    firstHeading = heading;
    assert.equal(target.querySelectorAll("input").length, 0, "streaming renders must not add copy controls");
  }

  const finalResult = harness.renderer.render(target, source);
  assert.equal(finalResult.mode, "markdown");
  const blocks = target.querySelectorAll("pre");
  assert.equal(blocks.length, 6);
  const codeButtons = inputsWithValue(target, "코드 복사");
  assert.equal(codeButtons.length, blocks.length, "every rendered code block keeps one code-copy button");
  for (let index = 0; index < blocks.length; index += 1) {
    assert.equal(codeButtons[index].nextElementSibling, blocks[index], "code-copy button stays immediately before its pre block");
  }

  const expectedFirstCode = blocks[0].querySelector("code").textContent;
  assert.ok(expectedFirstCode.includes("<tag>&'useful'"), "code text is entity-decoded for clipboard copying");
  await codeButtons[0].click();
  assert.equal(harness.clipboardWrites[0], expectedFirstCode);
  assert.equal(codeButtons[0].value, "복사됨");

  const answerCopy = target.querySelector("[data-answer-copy]");
  assert.ok(answerCopy, "final render keeps the whole-answer copy button");
  await answerCopy.click();
  assert.equal(harness.clipboardWrites[1], source);

  harness.renderer.render(target, source);
  assert.equal(target.querySelectorAll("pre").length, 6);
  assert.equal(target.querySelectorAll("input").length, 7, "re-render replaces controls instead of duplicating them");
});

test("strong inline code before a Korean particle preserves literals and answer copy", async () => {
  const { renderer, document, clipboardWrites } = createRendererHarness();
  const target = makeTarget(document);
  const source = "호출하면 **`IllegalArgumentException`**이 발생합니다. `**literal**`";
  assert.equal(renderer.render(target, source).mode, "markdown");
  assert.equal(target.querySelector("strong")?.querySelector("code")?.textContent, "IllegalArgumentException");
  assert.equal(target.querySelectorAll("code")[1].textContent, "**literal**");
  await inputsWithValue(target, "답변 복사")[0].click();
  assert.equal(clipboardWrites[0], source);
});

test("markdown render strips javascript and credential links while preserving safe https links", () => {
  const harness = createRendererHarness();
  const target = makeTarget(harness.document);
  const source = "안전 [good](https://example.org/path?q=1) 위험 [bad](javascript:alert(1)) "
    + "[mixed](JaVaScRiPt:alert(2)) [credential](https://user:pass@example.org/private)\n\n"
    + "<script>alert(3)</script>\n\n"
    + "![bad image](javascript:alert(4)) ![good image](https://example.org/image.png)";

  const result = harness.renderer.render(target, source);
  assert.equal(result.mode, "markdown");
  assert.equal(target.querySelectorAll("script").length, 0);
  assert.ok(target.textContent.includes("<script>alert(3)</script>"), "raw HTML is rendered as literal text");

  const anchors = target.querySelectorAll("a");
  const byText = new Map(anchors.map(anchor => [anchor.textContent, anchor]));
  assert.equal(byText.get("good")?.getAttribute("href"), "https://example.org/path?q=1");
  assert.equal(byText.get("good")?.getAttribute("rel"), "noopener noreferrer");
  assert.equal(byText.get("good")?.getAttribute("target"), "_blank");
  for (const label of ["bad", "mixed", "credential"]) {
    assert.ok(byText.has(label), label + " link label remains visible");
    assert.equal(byText.get(label).getAttribute("href"), null, label + " must lose its unsafe href");
  }
  assert.equal(byText.has("이미지: bad image"), false, "javascript image URL must not become a link");
  assert.equal(byText.get("이미지: good image")?.getAttribute("href"), "https://example.org/image.png");
  assert.equal(anchors.filter(anchor => (anchor.getAttribute("href") || "").toLowerCase().startsWith("javascript:")).length, 0);
});

test("render keeps HTML examples visible without attributing their literal marker to a claim", () => {
  const harness = createRendererHarness();
  const target = makeTarget(harness.document);
  const example = "<div>[W1]</div>";
  harness.renderer.render(target, example + "\n\nActual claim [W1].");
  const literals = target.querySelectorAll("[data-chat-citation-literal]");
  assert.equal(literals.length, 1);
  assert.equal(literals[0].textContent.trim(), example);
  assert.equal(target.querySelector("p").textContent, "Actual claim [W1].");
});

test("large multi-block markdown render timing stays within the smoke budget", t => {
  const harness = createRendererHarness();
  const source = buildMultiBlockMarkdown(18, 28);
  assert.ok(source.length < 100000, "fixture remains inside the streaming markdown limit");

  const streamingTarget = makeTarget(harness.document);
  const streamingStart = performance.now();
  const streamingResult = harness.renderer.renderStreaming(streamingTarget, source);
  const streamingElapsed = performance.now() - streamingStart;
  assert.equal(streamingResult.mode, "markdown-streaming");
  assert.equal(streamingTarget.querySelectorAll("pre").length, 18);

  const finalTarget = makeTarget(harness.document);
  const finalStart = performance.now();
  const finalResult = harness.renderer.render(finalTarget, source);
  const finalElapsed = performance.now() - finalStart;
  assert.equal(finalResult.mode, "markdown");
  assert.equal(finalTarget.querySelectorAll("pre").length, 18);
  assert.equal(inputsWithValue(finalTarget, "코드 복사").length, 18);

  t.diagnostic("renderStreaming elapsed " + streamingElapsed.toFixed(1) + "ms; render elapsed " + finalElapsed.toFixed(1)
    + "ms for " + source.length + " chars");
  assert.ok(streamingElapsed < 2000, "streaming render exceeded the 2000ms smoke budget");
  assert.ok(finalElapsed < 2000, "final render exceeded the 2000ms smoke budget");
});
