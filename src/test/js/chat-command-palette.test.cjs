"use strict";

const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { resolve } = require("node:path");
const { test } = require("node:test");

const assets = resolve(__dirname, "../../../main/resources/static");
const palettePath = resolve(assets, "js/chat-command-palette.js");
const paletteSource = readFileSync(palettePath, "utf8");
const css = readFileSync(resolve(assets, "css/chat-command-palette.css"), "utf8");
const {
  DESIGN_LAB_SELECTORS,
  STORAGE_KEY,
  THEME_ATTRIBUTE,
  applyTheme,
  buildDefaultCommands,
  createCommandPalette,
  filterCommands,
  normalizeQuery,
  normalizeThemeName,
  scoreCommand,
  withViewTransition
} = require(palettePath);

class FakeEvent {
  constructor(type = "", options = {}) {
    this.type = type;
    this.bubbles = options.bubbles !== false;
    this.cancelable = options.cancelable !== false;
    this.defaultPrevented = false;
    this.target = null;
    this.key = "";
    this.ctrlKey = false;
    this.metaKey = false;
    this.altKey = false;
    this.shiftKey = false;
  }

  initEvent(type, bubbles, cancelable) {
    this.type = type;
    this.bubbles = bubbles !== false;
    this.cancelable = cancelable !== false;
  }

  preventDefault() {
    if (this.cancelable) this.defaultPrevented = true;
  }
}

function dataProperty(name) {
  return name.replace(/^data-/, "").replace(/-([a-z])/g, (_, letter) => letter.toUpperCase());
}

class FakeElement {
  constructor(doc, tag, nodeType = 1, text = "") {
    this.ownerDocument = doc;
    this.localName = String(tag).toLowerCase();
    this.nodeType = nodeType;
    this.text = text;
    this.children = [];
    this.parentElement = null;
    this.attributes = {};
    this.listeners = {};
    this.dataset = {};
    this.className = "";
    this.hidden = false;
    this.disabled = false;
    this.value = "";
    this.checked = false;
    this.type = "";
    this.options = [];
    this.style = {};
    const element = this;
    this.classList = {
      add(...names) {
        const tokens = new Set(element.className.split(/\s+/).filter(Boolean));
        for (const name of names) tokens.add(name);
        element.className = [...tokens].join(" ");
      },
      remove(...names) {
        const remove = new Set(names);
        element.className = element.className.split(/\s+/).filter(name => name && !remove.has(name)).join(" ");
      },
      contains(name) {
        return element.className.split(/\s+/).includes(name);
      }
    };
  }

  get id() { return this.attributes.id || ""; }
  set id(value) { this.setAttribute("id", value); }

  get textContent() {
    if (this.nodeType === 3) return this.text;
    return this.text + this.children.map(child => child.textContent).join("");
  }

  set textContent(value) {
    this.text = String(value ?? "");
    this.children = [];
  }

  appendChild(node) {
    if (node.nodeType === 11) {
      for (const child of node.children.slice()) this.appendChild(child);
      node.children = [];
      return node;
    }
    node.parentElement = this;
    this.children.push(node);
    if (this.localName === "select" && node.localName === "option" && !this.options.includes(node)) {
      this.options.push(node);
    }
    return node;
  }

  append(...nodes) {
    for (const node of nodes) {
      this.appendChild(typeof node === "string" ? this.ownerDocument.createTextNode(node) : node);
    }
  }

  replaceChildren(...nodes) {
    this.children = [];
    this.text = "";
    for (const node of nodes) this.appendChild(node);
  }

  remove() {
    if (!this.parentElement) return;
    const siblings = this.parentElement.children;
    siblings.splice(siblings.indexOf(this), 1);
    this.parentElement = null;
  }

  setAttribute(name, value) {
    const text = String(value);
    this.attributes[name] = text;
    if (name === "class") this.className = text;
    if (name.startsWith("data-")) this.dataset[dataProperty(name)] = text;
  }

  getAttribute(name) {
    return Object.hasOwn(this.attributes, name) ? this.attributes[name] : null;
  }

  removeAttribute(name) {
    delete this.attributes[name];
    if (name === "class") this.className = "";
    if (name.startsWith("data-")) delete this.dataset[dataProperty(name)];
  }

  addEventListener(type, listener) {
    (this.listeners[type] ||= []).push(listener);
  }

  removeEventListener(type, listener) {
    this.listeners[type] = (this.listeners[type] || []).filter(candidate => candidate !== listener);
  }

  dispatchEvent(event) {
    if (!event?.type) return true;
    if (!event.target) event.target = this;
    const invoke = (node, type) => {
      for (const listener of (node.listeners?.[type] || []).slice()) {
        event.currentTarget = node;
        listener.call(node, event);
      }
    };
    let node = this;
    for (;;) {
      invoke(node, event.type);
      if (!event.bubbles || !node.parentElement) break;
      node = node.parentElement;
    }
    if (event.bubbles && this.ownerDocument) invoke(this.ownerDocument, event.type);
    return !event.defaultPrevented;
  }

  click() {
    if (this.disabled) return;
    if (this.localName === "input" && this.type === "checkbox") this.checked = !this.checked;
    const event = this.ownerDocument.createEvent("Event");
    event.initEvent("click", true, true);
    this.dispatchEvent(event);
  }

  focus() {
    this.ownerDocument.activeElement = this;
    this.focused = true;
  }

  select() {
    this.selected = true;
  }

  scrollIntoView() {
    this.scrolledIntoView = true;
  }

  matches(selector) {
    let rest = String(selector || "").trim();
    if (!rest) return false;
    if (rest.includes(",")) return rest.split(",").some(part => this.matches(part));
    const tag = rest.match(/^[a-zA-Z][a-zA-Z0-9-]*/);
    if (tag) {
      if (this.localName !== tag[0].toLowerCase()) return false;
      rest = rest.slice(tag[0].length);
    }
    while (rest) {
      let match = rest.match(/^#([a-zA-Z0-9_-]+)/);
      if (match) {
        if (this.id !== match[1]) return false;
        rest = rest.slice(match[0].length);
        continue;
      }
      match = rest.match(/^\.([a-zA-Z0-9_-]+)/);
      if (match) {
        if (!this.classList.contains(match[1])) return false;
        rest = rest.slice(match[0].length);
        continue;
      }
      match = rest.match(/^\[([^\]=*^$\s]+)(?:((?:\*|\^|\$)?=)["']?([^"'\]]+)["']?)?\]/);
      if (match) {
        const [, name, operator, expected] = match;
        const actual = this.getAttribute(name);
        if (actual == null) return false;
        if (operator) {
          if (operator === "=" && actual !== expected) return false;
          if (operator === "*=" && !actual.includes(expected)) return false;
          if (operator === "^=" && !actual.startsWith(expected)) return false;
          if (operator === "$=" && !actual.endsWith(expected)) return false;
        }
        rest = rest.slice(match[0].length);
        continue;
      }
      return false;
    }
    return true;
  }

  closest(selector) {
    let node = this;
    while (node) {
      if (node.nodeType === 1 && node.matches(selector)) return node;
      node = node.parentElement;
    }
    return null;
  }

  querySelectorAll(selector) {
    const rows = [];
    const walk = node => {
      for (const child of node.children) {
        if (child.nodeType === 1 && child.matches(selector)) rows.push(child);
        walk(child);
      }
    };
    walk(this);
    return rows;
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }

  contains(node) {
    return node === this || this.children.some(child => child.contains(node));
  }
}

function memoryStorage() {
  const values = new Map();
  return {
    getItem: key => values.has(key) ? values.get(key) : null,
    setItem: (key, value) => { values.set(String(key), String(value)); },
    removeItem: key => { values.delete(String(key)); },
    clear: () => values.clear()
  };
}

function createDocument() {
  const listeners = {};
  const doc = {
    readyState: "complete",
    listeners,
    activeElement: null,
    createElement: tag => new FakeElement(doc, tag),
    createTextNode: text => new FakeElement(doc, "#text", 3, text),
    createDocumentFragment: () => new FakeElement(doc, "#fragment", 11),
    createEvent: () => new FakeEvent(),
    addEventListener(type, listener) {
      (listeners[type] ||= []).push(listener);
    },
    removeEventListener(type, listener) {
      listeners[type] = (listeners[type] || []).filter(candidate => candidate !== listener);
    },
    dispatchEvent(event) {
      if (!event.target) event.target = doc;
      for (const listener of (listeners[event.type] || []).slice()) {
        event.currentTarget = doc;
        listener.call(doc, event);
      }
      return !event.defaultPrevented;
    }
  };
  doc.documentElement = new FakeElement(doc, "html");
  doc.body = new FakeElement(doc, "body");
  doc.documentElement.appendChild(doc.body);
  doc.activeElement = doc.body;
  const walk = (node, rows = []) => {
    rows.push(node);
    for (const child of node.children) walk(child, rows);
    return rows;
  };
  doc.querySelectorAll = selector => walk(doc.documentElement).filter(node => node.nodeType === 1 && node.matches(selector));
  doc.querySelector = selector => doc.querySelectorAll(selector)[0] || null;
  doc.getElementById = id => doc.querySelector("#" + id);
  doc.defaultView = {
    document: doc,
    localStorage: memoryStorage(),
    matchMedia: query => ({ media: query, matches: false }),
    Event: FakeEvent
  };
  return doc;
}

function keyEvent(doc, key, options = {}) {
  const event = doc.createEvent("Event");
  event.initEvent("keydown", true, true);
  event.key = key;
  Object.assign(event, options);
  return event;
}

function appendControl(doc, id, tag = "button") {
  const element = doc.createElement(tag);
  element.id = id;
  doc.body.appendChild(element);
  return element;
}

test("palette CSS is local, motion-safe, and defines command themes", () => {
  assert.doesNotMatch(css, /https?:\/\//i);
  assert.match(css, /\.chat-command-palette\s*\{/);
  assert.match(css, /\.chat-command-palette\[hidden\]\s*\{\s*display:\s*none/);
  assert.match(css, /prefers-reduced-motion:\s*reduce/);
  assert.match(css, /::view-transition-old\(root\)/);
  assert.match(css, /\[data-chat-command-theme="light"\]/);
  assert.match(css, /\[data-chat-command-theme="dark"\]/);
  assert.match(css, /\[data-chat-command-theme="contrast"\]/);
});

test("query helpers preserve order, rank prefixes and reject unrelated commands", () => {
  const commands = [
    { id: "new-chat", title: "새 대화", keywords: "new chat reset" },
    { id: "open-history", title: "대화 기록 열기", keywords: "history sessions" },
    { id: "theme-dark", title: "테마: 다크", keywords: "theme dark 어두운" }
  ];
  assert.equal(normalizeQuery("  Ctrl   K  "), "ctrl k");
  assert.deepEqual(filterCommands(commands, "").map(command => command.id), commands.map(command => command.id));
  assert.deepEqual(filterCommands(commands, "new").map(command => command.id), ["new-chat"]);
  assert.deepEqual(filterCommands(commands, "다크").map(command => command.id), ["theme-dark"]);
  assert.equal(scoreCommand(commands[0], "새") > scoreCommand(commands[1], "새"), true);
  assert.equal(scoreCommand(commands[0], "unrelated-query"), -1);
});

test("view transitions run only when available and not reduced-motion", () => {
  const token = { finished: Promise.resolve() };
  let transitionCalls = 0;
  let updates = 0;
  const doc = {
    startViewTransition(update) {
      transitionCalls += 1;
      update();
      return token;
    }
  };
  const win = { matchMedia: query => ({ media: query, matches: false }) };
  assert.equal(withViewTransition({ document: doc, window: win }, () => {
    updates += 1;
    return "updated";
  }), token);
  assert.equal(transitionCalls, 1);
  assert.equal(updates, 1);

  const reduced = { matchMedia: query => ({ media: query, matches: true }) };
  assert.equal(withViewTransition({ document: doc, window: reduced }, () => {
    updates += 1;
    return "direct";
  }), "direct");
  assert.equal(transitionCalls, 1);
  assert.equal(updates, 2);

  doc.startViewTransition = () => { throw new Error("unsupported state"); };
  assert.equal(withViewTransition({ document: doc, window: win }, () => "fallback"), "fallback");
});

test("only executable search modes are offered and disabled options stay inert", () => {
  const doc = createDocument();
  const modes = () => buildDefaultCommands({ document: doc }).filter(c => c.id.startsWith("search-"));
  assert.deepEqual(modes(), []);
  const select = appendControl(doc, "searchModeSelect", "select");
  assert.deepEqual(modes(), []);
  const option = doc.createElement("option");
  option.value = "OFF";
  select.appendChild(option);
  assert.deepEqual(modes().map(c => c.id), ["search-off"]);
  const off = modes()[0];
  option.disabled = true;
  assert.deepEqual(modes(), []);
  assert.equal(off.run(), false);
  option.disabled = false;
  select.disabled = true;
  assert.deepEqual(modes(), []);
});

test("default commands activate existing chat hooks and search state", () => {
  const doc = createDocument();
  const win = doc.defaultView;
  const history = appendControl(doc, "historyTrigger");
  const model = appendControl(doc, "modelBrowserTrigger");
  const fresh = appendControl(doc, "newChatBtn");
  const message = appendControl(doc, "messageInput", "textarea");
  const rag = appendControl(doc, "useRagToggle", "input");
  rag.type = "checkbox";
  rag.checked = true;
  const search = appendControl(doc, "searchModeSelect", "select");
  for (const value of ["AUTO", "OFF", "FORCE_LIGHT", "FORCE_DEEP"]) {
    const option = doc.createElement("option");
    option.value = value;
    option.textContent = value;
    search.appendChild(option);
  }
  const design = appendControl(doc, "design-link", "a");
  design.setAttribute("href", "/assets/chat-lab/observatory/index.html");

  const clicks = new Map();
  for (const [name, element] of Object.entries({ history, model, fresh, design })) {
    clicks.set(name, 0);
    element.addEventListener("click", () => clicks.set(name, clicks.get(name) + 1));
  }
  const changes = [];
  search.addEventListener("change", () => changes.push(search.value));

  const commands = buildDefaultCommands({ document: doc, window: win });
  const byId = Object.fromEntries(commands.map(command => [command.id, command]));
  for (const id of ["new-chat", "open-history", "focus-composer", "open-model-browser", "toggle-rag", "search-force-deep", "open-design-lab", "theme-dark"]) {
    assert.ok(byId[id], id);
  }
  assert.equal(byId["open-history"].run(), true);
  assert.equal(byId["open-model-browser"].run(), true);
  assert.equal(byId["new-chat"].run(), true);
  assert.equal(byId["toggle-rag"].run(), true);
  assert.equal(byId["search-force-deep"].run(), true);
  assert.equal(byId["open-design-lab"].run(), true);
  assert.equal(byId["focus-composer"].run(), true);

  assert.deepEqual([...clicks.entries()], [["history", 1], ["model", 1], ["fresh", 1], ["design", 1]]);
  assert.equal(rag.checked, false);
  assert.equal(search.value, "FORCE_DEEP");
  assert.deepEqual(changes, ["FORCE_DEEP"]);
  assert.equal(doc.activeElement, message);
  assert.ok(DESIGN_LAB_SELECTORS.includes('a[href*="/assets/chat-lab/"]'));
});

test("theme commands set local attributes, persist choice and clear with system", () => {
  const doc = createDocument();
  const win = doc.defaultView;
  let transitions = 0;
  doc.startViewTransition = update => {
    transitions += 1;
    update();
    return { finished: Promise.resolve() };
  };

  assert.equal(normalizeThemeName(" DARK "), "dark");
  assert.equal(applyTheme(doc, "dark", { window: win }), "dark");
  assert.equal(doc.body.getAttribute(THEME_ATTRIBUTE), "dark");
  assert.equal(doc.documentElement.getAttribute(THEME_ATTRIBUTE), "dark");
  assert.equal(win.localStorage.getItem(STORAGE_KEY), "dark");
  assert.equal(transitions, 1);

  assert.equal(applyTheme(doc, "system", { window: win }), "system");
  assert.equal(doc.body.getAttribute(THEME_ATTRIBUTE), null);
  assert.equal(doc.documentElement.getAttribute(THEME_ATTRIBUTE), null);
  assert.equal(win.localStorage.getItem(STORAGE_KEY), "system");

  win.matchMedia = query => ({ media: query, matches: true });
  applyTheme(doc, "contrast", { window: win });
  assert.equal(doc.body.getAttribute(THEME_ATTRIBUTE), "contrast");
  assert.equal(transitions, 2);
});

test("palette opens with Ctrl+K, filters commands and Enter executes the active row", () => {
  const doc = createDocument();
  let alphaRuns = 0;
  let betaRuns = 0;
  const palette = createCommandPalette(doc, {
    window: doc.defaultView,
    commands: [
      { id: "alpha", group: "Test", title: "Alpha action", subtitle: "first", run: () => { alphaRuns += 1; return true; } },
      { id: "beta", group: "Test", title: "Beta action", subtitle: "second", run: () => { betaRuns += 1; return true; } }
    ]
  });

  assert.ok(doc.body.querySelector("[data-chat-command-palette]"));
  assert.equal(palette.isOpen(), false);
  const shortcut = keyEvent(doc, "k", { ctrlKey: true });
  doc.dispatchEvent(shortcut);
  assert.equal(shortcut.defaultPrevented, true);
  assert.equal(palette.isOpen(), true);
  assert.equal(doc.activeElement, palette.input);

  palette.setQuery("alpha");
  assert.deepEqual(palette.visibleCommands().map(command => command.id), ["alpha"]);
  palette.input.dispatchEvent(keyEvent(doc, "Enter"));
  assert.equal(alphaRuns, 1);
  assert.equal(betaRuns, 0);
  assert.equal(palette.isOpen(), false);

  palette.open();
  doc.dispatchEvent(keyEvent(doc, "Escape"));
  assert.equal(palette.isOpen(), false);
  palette.destroy();
  assert.equal(doc.body.querySelector("[data-chat-command-palette]"), null);
});

test("menu opens the palette, skips IME Enter, restores focus and unbinds", () => {
  const doc = createDocument();
  const trigger = appendControl(doc, "commandPaletteTrigger");
  const composer = appendControl(doc, "messageInput", "textarea");
  const palette = createCommandPalette(doc, { window: doc.defaultView });
  trigger.click();
  assert.equal(palette.isOpen(), true);
  palette.setQuery("focus");
  palette.input.dispatchEvent(keyEvent(doc, "Enter", { isComposing: true }));
  assert.equal(palette.isOpen(), true);
  doc.dispatchEvent(keyEvent(doc, "Escape"));
  assert.equal(doc.activeElement, composer);
  palette.destroy();
  trigger.click();
  assert.equal(palette.isOpen(), false);
});

test("palette uses the enabled chat strategy and the normal request snapshot", () => {
  const html = readFileSync(resolve(assets, "../templates/chat-ui.html"), "utf8");
  const js = readFileSync(resolve(assets, "js/chat.js"), "utf8");
  const select = html.match(/<select id="executionModeSelect"[^>]*>([\s\S]*?)<\/select>/);
  assert.ok(select);
  const snapshot = js.slice(js.indexOf("function snapshotChatSubmission("), js.indexOf("async function sendMessageUnlocked("));
  const submit = new Function("dom", "modelSelectionPayload", snapshot + "\nreturn snapshotChatSubmission('draft');");
  const doc = createDocument();
  const control = appendControl(doc, "executionModeSelect", "select");
  for (const [, value, label] of select[1].matchAll(/<option value="([^"]+)"[^>]*>([^<]+)</g)) {
    const option = doc.createElement("option");
    option.value = value;
    option.textContent = label;
    control.appendChild(option);
  }
  control.disabled = true;
  const palette = createCommandPalette(doc, { window: doc.defaultView });
  const modes = () => palette.visibleCommands().filter(cmd => cmd.id.startsWith("strategy-"));
  assert.deepEqual(modes(), []);
  control.disabled = false;
  palette.open();
  let changes = 0;
  control.addEventListener("change", () => { changes++; });
  assert.deepEqual(modes().map(c => c.id), ["strategy-auto", "strategy-strike", "strategy-self_ask"]);
  for (const cmd of modes()) {
    assert.equal(cmd.run(), true);
    const payload = submit({ executionMode: control }, () => ({}));
    assert.equal(payload.executionMode, cmd.id.slice(9).toUpperCase());
    assert.equal(payload.searchMode, undefined);
    assert.equal(payload.useWebSearch, undefined);
  }
  assert.equal(changes, 3);
  palette.destroy();
});

test("drop-in source is dependency-free and initializes on DOMContentLoaded without HTML injection", () => {
  assert.doesNotMatch(paletteSource, /\.innerHTML\s*=/);
  assert.doesNotMatch(paletteSource, /https?:\/\//i);
  assert.match(paletteSource, /DOMContentLoaded/);
  assert.match(paletteSource, /module\.exports\s*=\s*helpers/);
  assert.match(paletteSource, /#historyTrigger/);
  assert.match(paletteSource, /#modelBrowserTrigger/);
  assert.match(paletteSource, /#newChatBtn/);
  assert.match(paletteSource, /#useRagToggle/);
  assert.match(paletteSource, /#searchModeSelect/);
});
