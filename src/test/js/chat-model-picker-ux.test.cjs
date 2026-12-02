"use strict";

const assert = require("node:assert/strict");
const { createPicker } = require("../../../main/resources/static/js/chat-model-picker.js");

const tests = [];
const check = (name, run) => tests.push({ name, run });

function element(tag) {
  const node = {
    tag,
    tagName: String(tag).toUpperCase(),
    children: [],
    className: "",
    textContent: "",
    type: "",
    value: "",
    label: "",
    disabled: false,
    selected: false,
    hidden: false,
    open: false,
    attrs: {},
    listeners: {},
    dataset: {}
  };
  // DOM back-references are accessors, so Node's assertion formatter should not walk them.
  Object.defineProperties(node, {
    parent: { value: null, writable: true },
    parentElement: { value: null, writable: true },
    owner: { value: null, writable: true }
  });
  node.classList = {
    contains(name) {
      return String(node.className || "").split(/\s+/).includes(name);
    }
  };
  node.setAttribute = (key, value) => {
    node.attrs[key] = String(value);
    if (key === "id") node.id = String(value);
  };
  node.getAttribute = (key) => (Object.prototype.hasOwnProperty.call(node.attrs, key) ? node.attrs[key] : null);
  node.append = (...kids) => {
    for (const kid of kids) {
      kid.parent = node;
      kid.parentElement = node;
      node.children.push(kid);
    }
  };
  node.appendChild = (kid) => {
    node.append(kid);
    return kid;
  };
  node.prepend = (...kids) => {
    for (const kid of kids) {
      kid.parent = node;
      kid.parentElement = node;
    }
    node.children.unshift(...kids);
  };
  node.replaceChildren = (...kids) => {
    node.children = [];
    if (kids.length) node.append(...kids);
  };
  node.addEventListener = (type, fn) => {
    (node.listeners[type] ||= []).push(fn);
  };
  node.dispatchEvent = (event) => {
    const ev = event || {};
    if (!ev.target) Object.defineProperty(ev, "target", { value: node, configurable: true });
    for (const fn of [...(node.listeners[ev.type] || [])]) fn(ev);
    if (ev.bubbles && node.parent) node.parent.dispatchEvent(ev);
    return true;
  };
  node.focus = () => {
    node.owner.activeElement = node;
  };
  node.contains = (other) => {
    let current = other;
    while (current) {
      if (current === node) return true;
      current = current.parent;
    }
    return false;
  };
  node.getClientRects = () => [{}];
  node.querySelectorAll = (sel) => queryAll(node, sel);
  node.querySelector = (sel) => queryAll(node, sel)[0] || null;
  return node;
}

function matches(node, sel) {
  const attr = sel.match(/^\[([a-zA-Z0-9_-]+)(?:="([^"]*)")?\]$/);
  if (attr) {
    const value = node.getAttribute(attr[1]);
    return value !== null && (attr[2] === undefined || value === attr[2]);
  }
  const dot = sel.indexOf(".");
  if (dot >= 0) {
    const tag = sel.slice(0, dot);
    const cls = sel.slice(dot + 1);
    return node.classList.contains(cls) && (!tag || node.tag === tag);
  }
  if (sel.startsWith(".")) return node.classList.contains(sel.slice(1));
  return node.tag === sel;
}

function queryAll(node, sel) {
  const out = [];
  for (const child of node.children || []) {
    if (matches(child, sel)) out.push(child);
    out.push(...queryAll(child, sel));
  }
  return out;
}

function walk(node, acc = []) {
  acc.push(node);
  for (const child of node.children || []) walk(child, acc);
  return acc;
}

function harness() {
  const doc = element("document");
  doc.owner = doc;
  doc.activeElement = null;
  doc.getElementById = (id) => walk(doc).find(node => node.attrs.id === id) || null;
  doc.createElement = (tag) => {
    const node = element(tag);
    node.owner = doc;
    return node;
  };
  const select = element("select");
  select.owner = doc;
  select.setAttribute("id", "modelSelect");
  Object.defineProperty(select, "value", {
    get() {
      const options = walk(select).filter(node => node.tag === "option");
      const selected = options.find(node => node.selected) || options.find(node => !node.disabled);
      return selected ? selected.value : "";
    },
    set(value) {
      for (const option of walk(select).filter(node => node.tag === "option")) {
        option.selected = option.value === value;
      }
    }
  });
  const trigger = element("button");
  trigger.owner = doc;
  trigger.setAttribute("id", "modelBrowserTrigger");
  const panel = element("dialog");
  panel.owner = doc;
  panel.setAttribute("id", "modelBrowser");
  panel.showModal = () => { panel.open = true; };
  panel.close = () => { panel.open = false; };
  const closer = element("button");
  closer.owner = doc;
  closer.setAttribute("data-model-close", "");
  const search = element("input");
  search.owner = doc;
  search.setAttribute("data-model-search", "");
  const filter = element("select");
  filter.owner = doc;
  filter.setAttribute("data-model-filter", "");
  filter.value = "available";
  const status = element("p");
  status.owner = doc;
  status.setAttribute("data-model-catalog-status", "");
  const count = element("p");
  count.owner = doc;
  count.setAttribute("data-model-count", "");
  const list = element("div");
  list.owner = doc;
  list.setAttribute("data-model-results", "");
  const more = element("button");
  more.owner = doc;
  more.hidden = true;
  more.setAttribute("data-model-more", "");
  const refresh = element("button");
  refresh.owner = doc;
  refresh.setAttribute("data-model-refresh", "");
  panel.append(closer, search, filter, status, count, list, more, refresh);
  doc.append(select, trigger, panel);
  const store = new Map();
  const storage = {
    getItem: (key) => (store.has(key) ? store.get(key) : null),
    setItem: (key, value) => store.set(key, String(value))
  };
  return { doc, select, trigger, panel, closer, search, filter, status, count, list, more, refresh, storage };
}

function row(id, extra = {}) {
  return {
    id,
    modelId: id,
    provider: "public",
    selectable: true,
    status: "installed",
    release: "stable",
    ...extra
  };
}

function catalogRows() {
  return [
    row("chatgpt-oauth:gpt-6.2-sol", {
      provider: "chatgpt_oauth", endpointId: "chatgpt-oauth", modelId: "gpt-6.2-sol"
    }),
    row("llmrouter.gemini", {
      provider: "Gemini", endpointId: "gemini", modelId: "gemini-2.5-pro", evidence: "server_catalog"
    }),
    row("llama3.1", {
      provider: "Ollama", endpointId: "local-default", modelId: "llama3.1"
    }),
    row("llmrouter.registered", {
      provider: "Custom", endpointId: "unconfigured", modelId: "registered-model", evidence: "server_catalog"
    })
  ];
}

function jsonResponse(rows) {
  return {
    ok: true,
    redirected: false,
    headers: { get: (name) => String(name).toLowerCase() === "content-type" ? "application/json" : null },
    json: async () => rows
  };
}

function choiceButtons(list) {
  return list.querySelectorAll("button.model-choice-select").filter(button => button.getAttribute("data-model-more") !== "1");
}

function keydown(target, key) {
  const event = {
    type: "keydown",
    key,
    target,
    bubbles: true,
    cancelable: true,
    defaultPrevented: false,
    preventDefault() { this.defaultPrevented = true; },
    stopPropagation() { this.stopped = true; }
  };
  target.dispatchEvent(event);
  return event;
}

async function pickerFor(ui, rows, extraEnv = {}) {
  const picker = createPicker(ui.doc, {
    fetch: async () => jsonResponse(rows),
    storage: ui.storage,
    autostart: false,
    ...extraEnv
  });
  await picker.refresh(false);
  return picker;
}

check("provider lane badges are explicit while existing catalog status copy stays intact", async () => {
  const ui = harness();
  await pickerFor(ui, catalogRows());
  const buttons = choiceButtons(ui.list);
  assert.equal(buttons.length, 4);
  assert.deepEqual(buttons.map(button => {
    const badge = button.querySelector("[data-provider-lane]");
    return badge && [badge.getAttribute("data-provider-lane"), badge.textContent];
  }), [
    ["oauth", "OAuth"],
    ["api", "API"],
    ["registered", "Registered"],
    ["local", "Local"]
  ]);
  for (const button of buttons) {
    const badge = button.querySelector("[data-provider-lane]");
    assert.ok(badge.classList.contains("model-provider-badge"));
  }
  assert.match(ui.status.textContent, /4개 선택 가능/);
  assert.match(buttons[0].querySelector("small").textContent, /설치됨 · 생성 미검증/);
  assert.equal(ui.list.querySelector("[role=listbox]"), null);
});

check("ArrowDown and ArrowUp move result focus from search, through rows, and wrap", async () => {
  const ui = harness();
  await pickerFor(ui, [row("alpha"), row("beta"), row("gamma")]);
  ui.trigger.dispatchEvent({ type: "click", target: ui.trigger });
  assert.equal(ui.panel.open, true);
  const buttons = choiceButtons(ui.list);
  ui.search.focus();
  let event = keydown(ui.search, "ArrowDown");
  assert.equal(event.defaultPrevented, true);
  assert.equal(ui.doc.activeElement, buttons[0]);
  keydown(buttons[0], "ArrowDown");
  assert.equal(ui.doc.activeElement, buttons[1]);
  keydown(buttons[1], "ArrowUp");
  assert.equal(ui.doc.activeElement, buttons[0]);
  keydown(buttons[0], "ArrowUp");
  assert.equal(ui.doc.activeElement, buttons[2]);
  event = keydown(buttons[2], "ArrowDown");
  assert.equal(event.defaultPrevented, true);
  assert.equal(ui.doc.activeElement, buttons[0]);
});

check("arrow navigation skips unavailable rows and reports concise position feedback", async () => {
  const ui = harness();
  const timers = [];
  const env = {
    setTimeout: (fn, ms) => {
      timers.push({ fn, ms });
      return timers.length;
    },
    clearTimeout: () => {}
  };
  await pickerFor(ui, [row("first"), row("blocked", { selectable: false, reason: "route_not_configured" }), row("second")], env);
  ui.trigger.dispatchEvent({ type: "click", target: ui.trigger });
  const buttons = choiceButtons(ui.list);
  const first = buttons.find(button => button.getAttribute("data-model-id") === "first");
  const second = buttons.find(button => button.getAttribute("data-model-id") === "second");
  first.focus();
  keydown(first, "ArrowDown");
  assert.equal(ui.doc.activeElement, second);
  const feedback = ui.panel.querySelector("[data-model-micro-feedback]");
  assert.ok(feedback, "micro-feedback node exists");
  assert.equal(feedback.hidden, false);
  assert.equal(feedback.getAttribute("role"), "status");
  assert.equal(feedback.getAttribute("aria-live"), "polite");
  assert.equal(feedback.textContent, "2/2 · second · Registered");
  assert.match(ui.status.textContent, /2개 선택 가능/, "catalog status is not overwritten by navigation feedback");
  assert.equal(timers.length, 1);
  assert.equal(timers[0].ms, 1600);
  timers[0].fn();
  assert.equal(feedback.hidden, true);
  assert.equal(feedback.textContent, "");
});

check("Enter chooses the focused result through the existing explicit selection path", async () => {
  const ui = harness();
  await pickerFor(ui, catalogRows());
  ui.trigger.dispatchEvent({ type: "click", target: ui.trigger });
  const target = choiceButtons(ui.list).find(button => button.getAttribute("data-model-id") === "llmrouter.gemini");
  target.focus();
  const event = keydown(target, "Enter");
  assert.equal(event.defaultPrevented, true);
  assert.equal(ui.select.value, "llmrouter.gemini");
  assert.equal(ui.panel.open, false);
  assert.equal(ui.doc.activeElement, ui.trigger);
  assert.equal(JSON.parse(ui.storage.getItem("chat.recentModels"))[0], "llmrouter.gemini");
  assert.equal(target.getAttribute("aria-pressed"), "true");
  assert.match(ui.status.textContent, /4개 선택 가능/, "selection feedback must not replace catalog status");
});

async function main() {
  let passed = 0;
  for (const { name, run } of tests) {
    try {
      await run();
      passed++;
    } catch (error) {
      console.error("FAIL " + name + "\n" + (error && error.stack || error));
    }
  }
  const count = passed + "/" + tests.length;
  if (passed === tests.length) console.log("PASS " + count + " model picker UX checks");
  else {
    console.error("FAIL " + count + " model picker UX checks");
    process.exitCode = 1;
  }
}

void main();
