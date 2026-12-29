const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const { createPicker } = require("../main/resources/static/js/chat-model-picker.js");
const { installBridge } = require("../main/resources/static/js/chat-settings-bridge.js");

function element(tag) {
  const node = {
    tag,
    children: [],
    className: "",
    textContent: "",
    type: "",
    value: "",
    label: "",
    disabled: false,
    selected: false,
    open: false,
    parent: null,
    attrs: {},
    listeners: {},
    dataset: {}
  };
  node.classList = {
    contains(name) {
      return String(node.className || "").split(/\s+/).includes(name);
    }
  };
  node.setAttribute = (key, value) => {
    node.attrs[key] = String(value);
  };
  node.getAttribute = (key) => (Object.prototype.hasOwnProperty.call(node.attrs, key) ? node.attrs[key] : null);
  node.append = (...kids) => {
    for (const kid of kids) {
      kid.parent = node;
      node.children.push(kid);
    }
  };
  node.appendChild = (kid) => {
    node.append(kid);
    return kid;
  };
  node.prepend = (kid) => {
    kid.parent = node;
    node.children.unshift(kid);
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
    if (!ev.target) ev.target = node;
    for (const fn of node.listeners[ev.type] || []) fn(ev);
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
  node.querySelectorAll = (sel) => queryAll(node, sel);
  node.querySelector = (sel) => queryAll(node, sel)[0] || null;
  return node;
}

function matches(node, sel) {
  if (sel.startsWith("[") && sel.endsWith("]")) return Object.prototype.hasOwnProperty.call(node.attrs, sel.slice(1, -1));
  const dot = sel.indexOf(".");
  if (dot >= 0) {
    const tag = sel.slice(0, dot);
    const cls = sel.slice(dot + 1);
    return node.classList.contains(cls) && (!tag || node.tag === tag);
  }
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
  panel.tagName = "DIALOG";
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
  return { doc, select, panel, trigger, closer, search, filter, status, count, list, more, storage };
}

function row(index, extra = {}) {
  return {
    id: "id-" + index,
    modelId: "model-" + index,
    provider: index % 2 ? "ollama" : "public",
    selectable: true,
    status: "installed",
    release: "stable",
    ...extra
  };
}

function jsonResponse(rows) {
  return {
    ok: true,
    redirected: false,
    headers: { get: (name) => String(name).toLowerCase() === "content-type" ? "application/json" : null },
    json: async () => rows
  };
}

for (const stalledStage of ["headers", "body"]) {
  test(`catalog ${stalledStage} timeout allows manual refresh without auto retry`, async (t) => {
    t.mock.timers.enable({ apis: ["setTimeout"] });
    const ui = harness();
    const rows = [row(1)];
    let calls = 0;
    let signal;
    const picker = createPicker(ui.doc, {
      storage: ui.storage,
      autostart: false,
      fetch: async (_url, options) => {
        if (++calls > 1) return jsonResponse(rows);
        signal = options.signal;
        const abortableWait = () => new Promise((resolve, reject) => {
          signal?.addEventListener("abort", () => reject(signal.reason), { once: true });
        });
        return stalledStage === "headers" ? abortableWait() : { ...jsonResponse(rows), json: abortableWait };
      }
    });

    const pending = picker.refresh(false);
    await Promise.resolve();
    assert.ok(signal, "catalog fetch must be abortable");
    t.mock.timers.tick(7999);
    assert.equal(signal.aborted, false);
    t.mock.timers.tick(1);
    assert.equal((await pending).ok, false);
    assert.equal(ui.select.dataset.awxModelCatalogHydrated, "false");
    assert.match(ui.status.textContent, /다시 확인/);
    assert.equal(calls, 1);

    assert.equal((await picker.refresh(false)).ok, true);
    assert.equal(ui.select.dataset.awxModelCatalogHydrated, "true");
    assert.equal(calls, 2);
  });
}

function choiceButtons(list) {
  return list.querySelectorAll("button.model-choice-select").filter(button => button.getAttribute("data-model-more") !== "1");
}

const firstSessionCandidates = fs.readFileSync(require.resolve("../main/resources/templates/chat-ui.html"), "utf8")
  .match(/data-first-session-model="([^"]+)"/)?.[1] || "first-session-candidate";
const firstSessionModel = firstSessionCandidates.split(",")[0].trim();
const chatSource = fs.readFileSync(require.resolve("../main/resources/static/js/chat.js"), "utf8");

function firstSessionHarness(settings = { source: "factory" }) {
  const ui = harness();
  ui.select.dataset.firstSessionModel = firstSessionModel;
  const option = ui.doc.createElement("option"); option.value = "id-2"; option.selected = true;
  ui.select.appendChild(option);
  const mode = ui.doc.createElement("select"); mode.setAttribute("id", "modelSelectionMode"); mode.value = "strict";
  ui.doc.append(mode);
  const values = new Map(settings ? [["chat.controlSettings", JSON.stringify(settings)]] : []);
  const session = { getItem: key => values.get(key) ?? null, setItem: (key, value) => values.set(key, value) };
  const context = vm.createContext({
    Event,
    dom: { modelSelect: ui.select, modelSelectionMode: mode }, window: { sessionStorage: session },
    CONTROL_SETTINGS_STORAGE_KEY: "chat.controlSettings", CURRENT_SESSION_STORAGE_KEY: "chat.currentSessionId",
    controlHydrationPhase: "READY",
    ControlHydrationPhase: { READY: "READY" }, localControlOverrideActive: false,
    setStatusRailValue() {}, setCurrentModelBadge() {}, clearPendingRestoredModelRoute() {},
    searchModeRailValue: value => value
  });
  vm.runInContext(chatSource.slice(chatSource.indexOf("function currentControlSettings("), chatSource.indexOf("function storedControlSettings("))
    + chatSource.slice(chatSource.indexOf("function requestedModelLabel("), chatSource.indexOf("function syncSendButtonState(")), context);
  ui.select.addEventListener("change", context.handleControlChange);
  mode.addEventListener("change", context.handleControlChange);
  return { ...ui, mode, session, context };
}

function measuredCatalog(t, ui, rows) {
  const catalog = [...rows, ...Array.from({ length: 100 - rows.length }, (_, index) => row(100 + index))];
  const fetch = t.mock.fn(async () => jsonResponse(catalog));
  const rebuild = t.mock.method(ui.list, "replaceChildren");
  const append = t.mock.method(ui.list, "appendChild");
  const picker = createPicker(ui.doc, { fetch, storage: ui.storage, sessionStorage: ui.session, autostart: false });
  return {
    picker,
    assertInitialWork() {
      assert.deepEqual({ requests: fetch.mock.callCount(), rebuilds: rebuild.mock.callCount(),
        rowsAdded: append.mock.callCount() }, { requests: 1, rebuilds: 1, rowsAdded: 80 });
      assert.equal(choiceButtons(ui.list).length, 80);
    }
  };
}

test("first-session model applies once when only factory init settings exist", async (t) => {
  const ui = firstSessionHarness();
  const { picker, assertInitialWork } = measuredCatalog(t, ui, [
    row(1, { id: firstSessionModel }), row(2), row(3, { defaultChoice: true })
  ]);
  let catalogReady;
  ui.doc.addEventListener("chat:model-catalog", event => { catalogReady = event.detail; });
  assert.equal((await picker.refresh(false)).ok, true);
  assert.deepEqual(catalogReady, { ready: true, hydrated: true });
  assert.equal(ui.select.value, firstSessionModel);
  assert.equal(ui.mode.value, "preferred");
  const saved = JSON.parse(ui.session.getItem("chat.controlSettings"));
  assert.equal(saved.model, firstSessionModel);
  assert.equal(saved.modelSelectionMode, "preferred");
  assert.notEqual(saved.source, "user");
  assert.notEqual(saved.source, "factory");
  assert.equal(ui.context.localControlOverrideActive, false);
  assertInitialWork();
  await picker.refresh(false);
  assert.equal(ui.select.value, firstSessionModel);
});

for (const defaultSource of ["first session", "server catalog"]) {
  test(defaultSource + " automatic selection does not add a recent model", async () => {
    const ui = firstSessionHarness();
    if (defaultSource === "server catalog") ui.select.dataset.firstSessionModel = "";
    ui.storage.setItem("chat.recentModels", JSON.stringify(["id-4"]));
    const rows = [row(1, { id: firstSessionModel }), row(2),
      row(3, { defaultChoice: true }), row(4)];
    const picker = createPicker(ui.doc, { fetch: async () => jsonResponse(rows),
      storage: ui.storage, sessionStorage: ui.session, autostart: false });
    await picker.refresh(false);
    assert.equal(ui.select.value, defaultSource === "first session" ? firstSessionModel : "id-3");
    assert.deepEqual(JSON.parse(ui.storage.getItem("chat.recentModels")), ["id-4"]);
    ui.select.value = "id-2";
    ui.select.dispatchEvent(new Event("change", { bubbles: true }));
    assert.deepEqual(JSON.parse(ui.storage.getItem("chat.recentModels")), ["id-2", "id-4"]);
  });
}

test("verified successor applies to a fresh picker and retains the conversation choice after rollback", async () => {
  const ui = firstSessionHarness();
  ui.select.dataset.firstSessionModel = firstSessionCandidates;
  const candidate = "chatgpt-oauth:role-fixture-next";
  const old = "chatgpt-oauth:gpt-6.2-sol";
  const baseline = row(1, { id: old });
  let rows = [baseline, row(2, { id: candidate, defaultChoice: true, metadata: { verifiedSuccessor: true } })];
  const picker = createPicker(ui.doc, { fetch: async () => jsonResponse(rows),
    storage: ui.storage, sessionStorage: ui.session, autostart: false });
  await picker.refresh(false);
  assert.equal(ui.select.value, candidate);
  assert.equal(ui.mode.value, "strict");
  rows = [{ ...baseline, defaultChoice: true }, row(2, { id: candidate })];
  await picker.refresh(false, { preserveSelection: true });
  assert.equal(ui.select.value, candidate);
});

test("first-session defaults to exact registered Sol 6.2 and preserves the server fallback", async () => {
  for (const solState of ["selectable", "disabled", "absent"]) {
    const ui = firstSessionHarness();
    ui.select.dataset.firstSessionModel = firstSessionCandidates;
    const rows = [row(1, { id: "chatgpt-oauth:gpt-5.6-sol" }), row(2),
      row(3, { defaultChoice: true }), row(4, { id: "gpt-6.2-sol" })];
    if (solState !== "absent") rows.push(row(5, {
      id: "chatgpt-oauth:gpt-6.2-sol", selectable: solState === "selectable"
    }));
    const picker = createPicker(ui.doc, { fetch: async () => jsonResponse(rows),
      storage: ui.storage, sessionStorage: ui.session, autostart: false });
    await picker.refresh(false);
    assert.equal(ui.select.value, solState === "selectable"
      ? "chatgpt-oauth:gpt-6.2-sol" : "id-3", solState);
    assert.equal(ui.mode.value, solState === "selectable" ? "preferred" : "auto");
    assert.equal(JSON.parse(ui.session.getItem("chat.controlSettings")).source, "catalog-default");
  }
});

test("first-session list picks the first selectable candidate", async () => {
  const ui = firstSessionHarness();
  ui.select.dataset.firstSessionModel = " chatgpt-oauth:gpt-5.6-sol , chatgpt-oauth:gpt-5.5 ";
  const picker = createPicker(ui.doc, { fetch: async () => jsonResponse([
    row(1, { id: "chatgpt-oauth:gpt-5.5" }), row(2), row(3, { defaultChoice: true }),
    row(4, { id: "chatgpt-oauth:gpt-5.6-sol" })
  ]), storage: ui.storage, sessionStorage: ui.session, autostart: false });
  await picker.refresh(false);
  assert.equal(ui.select.value, "chatgpt-oauth:gpt-5.6-sol");
  assert.equal(ui.mode.value, "preferred");
  const saved = JSON.parse(ui.session.getItem("chat.controlSettings"));
  assert.equal(saved.model, "chatgpt-oauth:gpt-5.6-sol");
  assert.equal(saved.modelSelectionMode, "preferred");
  assert.equal(saved.source, "catalog-default");
});

test("first-session list falls through to 5.5", async () => {
  for (const solPresent of [false, true]) {
    const ui = firstSessionHarness();
    ui.select.dataset.firstSessionModel = "chatgpt-oauth:gpt-5.6-sol,chatgpt-oauth:gpt-5.5";
    const rows = [row(1, { id: "chatgpt-oauth:gpt-5.5" }), row(2), row(3, { defaultChoice: true })];
    if (solPresent) rows.push(row(4, { id: "chatgpt-oauth:gpt-5.6-sol", selectable: false }));
    const picker = createPicker(ui.doc, { fetch: async () => jsonResponse(rows),
      storage: ui.storage, sessionStorage: ui.session, autostart: false });
    await picker.refresh(false);
    assert.equal(ui.select.value, "chatgpt-oauth:gpt-5.5", String(solPresent));
    assert.equal(ui.mode.value, "preferred");
    assert.equal(JSON.parse(ui.session.getItem("chat.controlSettings")).source, "catalog-default");
  }
});

test("first-session list with no candidate keeps server default", async (t) => {
  for (const serverDefault of [false, true]) {
    const ui = firstSessionHarness();
    ui.select.dataset.firstSessionModel = "chatgpt-oauth:gpt-5.6-sol,chatgpt-oauth:gpt-5.5";
    const { picker, assertInitialWork } = measuredCatalog(t, ui, [
      row(2), row(3, { defaultChoice: serverDefault }), row(4, { id: "gpt-5.6-sol" }),
      row(5, { id: "chatgpt-oauth:gpt-5.5-extra" })
    ]);
    await picker.refresh(false);
    assert.equal(ui.select.value, serverDefault ? "id-3" : "id-2");
    assert.equal(ui.mode.value, serverDefault ? "auto" : "strict");
    assertInitialWork();
  }
});

test("first-session list survives factory preferences arriving before catalog", async (t) => {
  const ui = firstSessionHarness();
  ui.select.dataset.firstSessionModel = "chatgpt-oauth:gpt-5.6-sol,chatgpt-oauth:gpt-5.5";
  Object.defineProperty(ui.select, "options", { get: () => walk(ui.select).filter(node => node.tag === "option") });
  ui.mode.options = ["auto", "strict", "preferred"].map(value => ({ value }));
  const search = ui.doc.createElement("select"); search.setAttribute("id", "searchModeSelect"); search.options = [{ value: "OFF" }];
  const execution = ui.doc.createElement("select"); execution.setAttribute("id", "executionModeSelect");
  execution.options = [{ value: "AUTO" }];
  const rag = ui.doc.createElement("input"); rag.setAttribute("id", "useRagToggle");
  rag.type = "checkbox"; rag.checked = false;
  rag.addEventListener("change", ui.context.handleControlChange);
  const rescue = ui.doc.createElement("input"); rescue.setAttribute("id", "googleSearchRescueToggle");
  rescue.type = "checkbox"; rescue.checked = false;
  ui.doc.append(search, execution, rag, rescue);
  assert.equal(ui.doc.getElementById("googleSearchRescueToggle"), rescue, "required bridge control must exist before installation");
  const picker = createPicker(ui.doc, { fetch: async () => jsonResponse([
    row(1, { id: "chatgpt-oauth:gpt-5.5" }), row(2), row(3, { id: "chatgpt-oauth:gpt-5.6-sol" })
  ]), storage: ui.storage, sessionStorage: ui.session, autostart: false });
  let preferenceReads = 0;
  installBridge({ document: ui.doc, sessionStorage: ui.session, localStorage: ui.storage,
    Event, CustomEvent, addEventListener() {}, fetch: async () => (preferenceReads++, { ok: true, redirected: false,
      json: async () => ({ revision: 0, hash: null, defaultsVersion: "test", overrides: {},
        effective: { model: "chatgpt-oauth:gpt-5.5", modelSelectionMode: "preferred", useRag: true },
        factoryDefaults: {}, sources: { model: "FACTORY", modelSelectionMode: "FACTORY", useRag: "FACTORY" } }) }) });
  assert.equal(ui.select.dataset.awxSettingsBridge, "bound", "bridge must install with all required controls");
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(preferenceReads, 1, "installed bridge must read the preference endpoint once");
  t.diagnostic("B5 bridge installed and preference read completed: first-session list survives factory preferences arriving before catalog");
  await picker.refresh(false);
  assert.equal(ui.select.value, "chatgpt-oauth:gpt-5.6-sol");
  assert.equal(ui.mode.value, "preferred");
  assert.equal(JSON.parse(ui.session.getItem("chat.controlSettings")).model, "chatgpt-oauth:gpt-5.6-sol");
  assert.equal(JSON.parse(ui.session.getItem("chat.controlSettings")).source, "catalog-default");
  assert.equal(rag.checked, true);
  assert.equal(ui.select.dataset.awxSettingsReady, "ready");
});

test("chat initializes factory controls without stamping or restoring an unverified draft", () => {
  const start = chatSource.search(/initializeContextSummary\(\);\r?\nresetControlSettingsToDefaults\(\);/);
  assert.ok(start >= 0);
  const init = chatSource.slice(start, chatSource.indexOf("setComposerBusy(false);", start));
  for (const hasDraft of [false, true]) {
    const calls = [];
    vm.runInNewContext(init, { initializeContextSummary() {}, resetControlSettingsToDefaults() {},
      storedControlSettings: () => hasDraft ? { source: "user" } : null,
      restoreStoredControlSettings() { assert.fail("startup restored a draft before owner verification"); },
      syncControlStatus: options => calls.push(options) });
    assert.equal(calls.length, 1);
    assert.equal(calls[0].source, "factory");
    assert.equal(calls[0].persist, !hasDraft);
  }
});

test("first-session model never overrides saved selections or existing sessions", async (t) => {
  for (const scenario of ["user", "", "missing-source", "malformed", "chat.currentSessionId", "chat.activeRun"]) {
    const ui = firstSessionHarness(["user", ""].includes(scenario) ? { source: scenario } : scenario === "missing-source" ? {} : { source: "factory" });
    if (scenario.startsWith("chat.")) ui.session.setItem(scenario, "present");
    if (scenario === "malformed") ui.session.setItem("chat.controlSettings", "present");
    const { picker, assertInitialWork } = measuredCatalog(t, ui, [row(1, { id: firstSessionModel, defaultChoice: true }), row(2)]);
    await picker.refresh(false);
    assert.equal(ui.select.value, "id-2", scenario);
    assert.equal(ui.mode.value, "strict", scenario);
    assertInitialWork();
  }
});

test("first-session model skipped when missing or unselectable with existing default fallback", async () => {
  for (const present of [false, true]) for (const serverDefault of [false, true]) {
    const ui = firstSessionHarness();
    const rows = [row(2), row(3, { defaultChoice: serverDefault })];
    if (present) rows.push(row(1, { id: firstSessionModel, selectable: false }));
    const picker = createPicker(ui.doc, { fetch: async () => jsonResponse(rows), storage: ui.storage, sessionStorage: ui.session, autostart: false });
    await picker.refresh(false);
    assert.equal(ui.select.value, serverDefault ? "id-3" : "id-2");
    assert.equal(ui.mode.value, serverDefault ? "auto" : "strict");
  }
});

test("user change during catalog fetch wins", async () => {
  const ui = firstSessionHarness();
  const option = ui.doc.createElement("option"); option.value = "id-4"; ui.select.appendChild(option);
  let resolve;
  const picker = createPicker(ui.doc, { fetch: () => new Promise(done => { resolve = done; }), storage: ui.storage, sessionStorage: ui.session, autostart: false });
  const pending = picker.refresh(false);
  ui.select.value = "id-4"; ui.select.dispatchEvent({ type: "change" });
  resolve(jsonResponse([row(1, { id: firstSessionModel }), row(2), row(4)]));
  await pending;
  assert.equal(ui.select.value, "id-4");
  assert.equal(JSON.parse(ui.session.getItem("chat.controlSettings")).source, "user");
});

test("stored personal default blocks first-session model", async () => {
  const ui = firstSessionHarness();
  const oldCore = globalThis.AwxSettingsCore;
  globalThis.AwxSettingsCore = { readSettings: () => ({ model: "id-2" }) };
  try {
    const picker = createPicker(ui.doc, { fetch: async () => jsonResponse([row(1, { id: firstSessionModel }), row(2)]), storage: ui.storage, sessionStorage: ui.session, autostart: false });
    await picker.refresh(false);
    assert.equal(ui.select.value, "id-2");
  } finally { globalThis.AwxSettingsCore = oldCore; }
});

for (const transition of ["rollback", "promotion"]) {
test("new chat after successor " + transition + " reads a new factory model in the same tab", async () => {
  const ui = firstSessionHarness();
  Object.defineProperty(ui.select, "options", { get: () => walk(ui.select).filter(node => node.tag === "option") });
  ui.mode.options = ["auto", "strict", "preferred"].map(value => ({ value }));
  const search = ui.doc.createElement("select");
  search.setAttribute("id", "searchModeSelect");
  search.options = [{ value: "OFF" }];
  const execution = ui.doc.createElement("select");
  execution.setAttribute("id", "executionModeSelect");
  execution.options = [{ value: "AUTO" }];
  const rag = ui.doc.createElement("input");
  rag.setAttribute("id", "useRagToggle");
  ui.doc.append(search, execution, rag);
  const baseline = "chatgpt-oauth:gpt-6.2-sol";
  const candidate = "chatgpt-oauth:role-fixture-next";
  const rollingBack = transition === "rollback";
  let serverModel = rollingBack ? candidate : baseline;
  let serverMode = rollingBack ? "strict" : "preferred";
  let catalogReads = 0;
  const picker = createPicker(ui.doc, { fetch: async () => {
    catalogReads++;
    return jsonResponse(serverModel === candidate
      ? [row(1, { id: baseline }), row(2, { id: candidate, defaultChoice: true, metadata: { verifiedSuccessor: true } })]
      : [row(1, { id: baseline, defaultChoice: true })]);
  }, storage: ui.storage, sessionStorage: ui.session, autostart: false });
  installBridge({ document: ui.doc, sessionStorage: ui.session, localStorage: ui.storage,
    Event, CustomEvent, addEventListener() {}, fetch: async () => ({ ok: true, redirected: false,
      json: async () => ({ revision: 0, hash: null, defaultsVersion: "test", overrides: {},
        effective: { model: serverModel, modelSelectionMode: serverMode }, factoryDefaults: {},
        sources: { model: "FACTORY", modelSelectionMode: "FACTORY" } }) }) });
  assert.equal(ui.select.dataset.awxSettingsBridge, "bound");
  const tick = () => new Promise(resolve => setImmediate(resolve));
  await picker.refresh(false);
  await tick();
  assert.equal(ui.select.value, serverModel);
  ui.session.setItem("chat.currentSessionId", "7");
  ui.doc.dispatchEvent({ type: "brain-state:session", detail: { sessionId: 7 } });
  await tick();
  serverModel = rollingBack ? baseline : candidate;
  serverMode = rollingBack ? "preferred" : "strict";
  ui.session.setItem("chat.currentSessionId", null);
  ui.session.setItem("chat.controlSettings", null);
  ui.doc.dispatchEvent({ type: "brain-state:session", detail: {} });
  await tick();
  assert.equal(ui.select.value, serverModel);
  assert.equal(ui.mode.value, serverMode);
  assert.equal(catalogReads, rollingBack ? 1 : 2);
});
}

test("new chat keeps explicit selection through server preference reapplication", async () => {
  const ui = firstSessionHarness();
  const option = ui.doc.createElement("option"); option.value = "id-1"; ui.select.appendChild(option);
  Object.defineProperty(ui.select, "options", { get: () => walk(ui.select).filter(node => node.tag === "option") });
  ui.mode.options = ["auto", "strict", "preferred"].map(value => ({ value }));
  const search = ui.doc.createElement("select"); search.setAttribute("id", "searchModeSelect"); search.options = [{ value: "OFF" }];
  const rag = ui.doc.createElement("input"); rag.setAttribute("id", "useRagToggle");
  ui.doc.append(search, rag);
  installBridge({ document: ui.doc, sessionStorage: ui.session, localStorage: ui.storage,
    Event, CustomEvent, addEventListener() {}, fetch: async () => ({ ok: true, redirected: false,
      json: async () => ({ revision: 0, hash: null, defaultsVersion: "test", overrides: {},
        ownerScopeId: verifiedPreferenceOwner,
        effective: { model: "id-1", modelSelectionMode: "auto" }, factoryDefaults: {}, sources: {} }) }) });
  ui.doc.dispatchEvent({ type: "chat:model-catalog", detail: { ready: true } });
  await new Promise(resolve => setImmediate(resolve));
  ui.select.value = "id-2"; ui.select.dispatchEvent({ type: "change" });
  ui.mode.value = "strict"; ui.mode.dispatchEvent({ type: "change" });
  ui.doc.dispatchEvent({ type: "brain-state:session", detail: {} });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(ui.select.value, "id-2");
  assert.equal(ui.mode.value, "strict");
});

test("stored user search OFF and RAG false survive late server defaults", async (t) => {
  const stored = { model: "id-2", modelSelectionMode: "strict", executionMode: "AUTO",
    searchMode: "OFF", useRag: false, source: "user", ownerScopeId: verifiedPreferenceOwner, sessionId: null };
  const ui = firstSessionHarness(stored);
  Object.defineProperty(ui.select, "options", { get: () => walk(ui.select).filter(node => node.tag === "option") });
  ui.mode.options = ["auto", "strict", "preferred"].map(value => ({ value }));
  ui.select.value = stored.model;
  const search = ui.doc.createElement("select"); search.setAttribute("id", "searchModeSelect");
  search.options = ["OFF", "AUTO"].map(value => ({ value })); search.value = "OFF";
  const execution = ui.doc.createElement("select"); execution.setAttribute("id", "executionModeSelect");
  execution.options = [{ value: "AUTO" }]; execution.value = "AUTO";
  const rag = ui.doc.createElement("input"); rag.setAttribute("id", "useRagToggle"); rag.type = "checkbox"; rag.checked = false;
  const rescue = ui.doc.createElement("input"); rescue.setAttribute("id", "googleSearchRescueToggle");
  rescue.type = "checkbox"; rescue.checked = false;
  ui.doc.append(search, execution, rag, rescue);
  assert.equal(ui.doc.getElementById("googleSearchRescueToggle"), rescue, "required bridge control must exist before installation");
  const picker = createPicker(ui.doc, { fetch: async () => jsonResponse([row(1), row(2)]),
    storage: ui.storage, sessionStorage: ui.session, autostart: false });
  await picker.refresh(false);
  let preferenceReads = 0;
  installBridge({ document: ui.doc, sessionStorage: ui.session, localStorage: ui.storage,
    Event, CustomEvent, addEventListener() {}, fetch: async () => (preferenceReads++, { ok: true, redirected: false,
      json: async () => ({ revision: 0, hash: null, defaultsVersion: "test", overrides: {},
        ownerScopeId: verifiedPreferenceOwner,
        effective: { model: "id-1", modelSelectionMode: "preferred", executionMode: "AUTO", searchMode: "AUTO", useRag: true },
        factoryDefaults: {}, sources: {} }) }) });
  ui.doc.dispatchEvent({ type: "chat:model-catalog", detail: { ready: true } });
  assert.equal(ui.select.dataset.awxSettingsBridge, "bound", "bridge must install with all required controls");
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(preferenceReads, 1, "installed bridge must read the preference endpoint once");
  t.diagnostic("B5 bridge installed and preference read completed: stored user search OFF and RAG false survive late server defaults");
  assert.equal(ui.select.value, "id-2"); assert.equal(ui.mode.value, "strict");
  assert.equal(search.value, "OFF"); assert.equal(rag.checked, false);
  assert.equal(ui.select.dataset.awxSettingsReady, "ready");
});

test("server cloud default applies once to an untouched fresh chat", async () => {
  const ui=harness();
  const mode=ui.doc.createElement("select"); mode.setAttribute("id","modelSelectionMode"); mode.value="strict";
  ui.doc.append(mode);
  const picker=createPicker(ui.doc,{fetch:async()=>jsonResponse([row(1,{defaultChoice:true,provider:"gemini"}),row(2)]),storage:ui.storage,autostart:false});
  await picker.refresh(false);
  assert.equal(ui.select.value,"id-1");
  assert.equal(mode.value,"auto");
  ui.select.value="id-2"; ui.select.dispatchEvent({type:"change"});
  assert.equal(mode.value,"strict");
  await picker.refresh(false);
  assert.equal(ui.select.value,"id-2");
});

test("server default preserves restored controls and explicit mode", async () => {
  const ui=harness();
  const opt=ui.doc.createElement("option"); opt.value="id-2"; opt.selected=true; ui.select.appendChild(opt);
  const session={getItem:key=>key === "chat.controlSettings" ? "present" : null};
  const picker=createPicker(ui.doc,{fetch:async()=>jsonResponse([row(1,{defaultChoice:true,provider:"gemini"}),row(2)]),
    storage:ui.storage,sessionStorage:session,autostart:false});
  await picker.refresh(false); assert.equal(ui.select.value,"id-2");
});

test("picking a model replaces restored automatic routing for the next request", async () => {
  const ui = firstSessionHarness({ source: "user", model: "id-2", modelSelectionMode: "auto" });
  ui.mode.value = "auto";
  const picker = createPicker(ui.doc, { fetch: async () => jsonResponse([row(2), row(3)]),
    storage: ui.storage, sessionStorage: ui.session, autostart: false });
  await picker.refresh(false);
  vm.runInContext(chatSource.slice(chatSource.indexOf("function modelSelectionPayload()"),
    chatSource.indexOf("function snapshotChatSubmission(")), ui.context);
  const payload = () => JSON.parse(JSON.stringify(ui.context.modelSelectionPayload()));
  assert.equal(payload().model, "llmrouter.auto");
  const choice = choiceButtons(ui.list).find(button => button.getAttribute("data-model-id") === "id-3");
  choice.dispatchEvent({ type: "click" });
  assert.deepEqual(payload(), { model: "id-3", modelSelectionMode: "strict", strictModelSelection: true });
  const selected = choiceButtons(ui.list).find(button => button.getAttribute("aria-pressed") === "true");
  assert.equal(selected?.getAttribute("data-model-id"), "id-3");
});

test("explicit routing preference survives catalog default and manual model choice", async () => {
  for (const selectedMode of ["preferred", "oauth_api"]) {
    const ui = firstSessionHarness();
    const picker = createPicker(ui.doc, { fetch: async () => jsonResponse([row(1, { defaultChoice: true }), row(2)]),
      storage: ui.storage, sessionStorage: ui.session, autostart: false });
    await picker.refresh(false);
    assert.equal(ui.mode.value, "auto");
    ui.mode.value = selectedMode;
    ui.mode.dispatchEvent({ type: "change", isTrusted: true });
    const choice = choiceButtons(ui.list).find(button => button.getAttribute("data-model-id") === "id-2");
    choice.dispatchEvent({ type: "click" });
    assert.equal(ui.mode.value, selectedMode);
  }
});

test("shows 80 rows and expands the rest without a listbox role", async () => {
  const ui = harness();
  const rows = Array.from({ length: 100 }, (_, index) => row(index));
  const picker = createPicker(ui.doc, {
    fetch: async () => jsonResponse(rows),
    storage: ui.storage,
    autostart: false
  });
  await picker.refresh(false);
  assert.equal(choiceButtons(ui.list).length, 80);
  assert.equal(ui.more.hidden, false);
  assert.equal(ui.more.textContent, "모델 더 보기 · 검색 결과 100개 중 80개 표시");
  assert.equal(ui.count.textContent, "검색 결과 100개 중 80개 표시");
  assert.equal(ui.list.querySelector("[role]"), null);
  assert.match(ui.status.textContent, /100개 선택 가능/);
  assert.match(choiceButtons(ui.list)[0].querySelector("small").textContent, /설치됨 · 생성 미검증/);
  ui.doc.activeElement = ui.more;
  ui.more.dispatchEvent({ type: "click", target: ui.more });
  assert.equal(choiceButtons(ui.list).length, 100);
  assert.equal(ui.more.hidden, true);
  assert.equal(ui.doc.activeElement, choiceButtons(ui.list)[99]);
});

test("search still reaches a model past the first page", async () => {
  const ui = harness();
  const picker = createPicker(ui.doc, {
    fetch: async () => jsonResponse(Array.from({ length: 100 }, (_, index) => row(index))),
    storage: ui.storage,
    autostart: false
  });
  await picker.refresh(false);
  ui.search.value = "model-90";
  ui.search.dispatchEvent({ type: "input", target: ui.search });
  const shown = choiceButtons(ui.list);
  assert.equal(shown.length, 1);
  assert.equal(shown[0].getAttribute("data-model-id"), "id-90");
  assert.equal(ui.more.hidden, true);
});

test("a late older catalog response does not replace the newer list", async () => {
  const ui = harness();
  const pending = [];
  const picker = createPicker(ui.doc, {
    fetch: () => new Promise((resolve, reject) => pending.push({ resolve, reject })),
    storage: ui.storage,
    autostart: false
  });
  const older = picker.refresh(true);
  const newer = picker.refresh(false);
  pending[1].resolve(jsonResponse([row(1)]));
  await newer;
  pending[0].resolve(jsonResponse([row(2), row(3)]));
  await older;
  assert.deepEqual(choiceButtons(ui.list).map(button => button.getAttribute("data-model-id")), ["id-1"]);
  assert.match(ui.status.textContent, /1개 선택 가능/);
  const failed = picker.refresh(false);
  const current = picker.refresh(false);
  pending[3].resolve(jsonResponse([row(4)]));
  await current;
  pending[2].reject(new Error("late-catalog"));
  await failed;
  assert.deepEqual(choiceButtons(ui.list).map(button => button.getAttribute("data-model-id")), ["id-4"]);
  assert.match(ui.status.textContent, /1개 선택 가능/);
});

test("favorite rebuild keeps focus and Escape returns to the opener", async () => {
  const ui = harness();
  const picker = createPicker(ui.doc, {
    fetch: async () => jsonResponse([row(1), row(2)]),
    storage: ui.storage,
    autostart: false
  });
  await picker.refresh(false);
  const favorite = ui.list.querySelector("button.model-favorite");
  ui.doc.activeElement = favorite;
  favorite.dispatchEvent({ type: "click", target: favorite });
  assert.equal(ui.doc.activeElement.className, "model-favorite");
  assert.equal(ui.doc.activeElement.getAttribute("data-model-id"), "id-1");
  assert.equal(ui.doc.activeElement.getAttribute("aria-pressed"), "true");
  assert.equal(ui.doc.activeElement.textContent, "★");
  ui.trigger.dispatchEvent({ type: "click", target: ui.trigger });
  assert.equal(ui.panel.open, true);
  assert.equal(ui.doc.activeElement, ui.closer);
  ui.search.focus();
  ui.doc.dispatchEvent({ type: "keydown", key: "Escape", target: ui.search });
  assert.equal(ui.panel.open, false);
  assert.equal(ui.doc.activeElement, ui.trigger);
  ui.trigger.dispatchEvent({ type: "click", target: ui.trigger });
  ui.closer.dispatchEvent({ type: "click", target: ui.closer });
  assert.equal(ui.panel.open, false);
  assert.equal(ui.doc.activeElement, ui.trigger);
});

function bindCurrentRescueOwnerPersistence(ui) {
  ui.context.document = ui.doc;
  vm.runInContext(chatSource.slice(chatSource.indexOf("function storedControlSettings("),
    chatSource.indexOf("function restoreStoredControlSettings(")), ui.context);
  const handler = chatSource.match(/^document\.addEventListener\("awx:rescue-owner-verified"[\s\S]+?^\}\);$/m)?.[0];
  assert.ok(handler, "the current rescue owner persistence handler must be bound");
  vm.runInContext(handler, ui.context);
}

test("rescue owner verification preserves factory provenance before catalog hydration", async () => {
  const ui = firstSessionHarness({ source: "factory", model: "id-2" });
  ui.select.dataset.firstSessionModel = "absent-first-session-id";
  bindCurrentRescueOwnerPersistence(ui);
  ui.doc.dispatchEvent({ type: "awx:rescue-owner-verified" });
  assert.equal(JSON.parse(ui.session.getItem("chat.controlSettings")).source, "factory");
  const picker = createPicker(ui.doc, { fetch: async () => jsonResponse([row(9, { defaultChoice: true })]),
    storage: ui.storage, sessionStorage: ui.session, autostart: false });
  await picker.refresh(false);
  assert.equal(ui.select.value, "id-9");
  assert.equal(JSON.parse(ui.session.getItem("chat.controlSettings")).source, "catalog-default");
});

test("rescue owner verification preserves explicit and unknown control provenance", () => {
  for (const source of ["user", "catalog-default", "", undefined]) {
    const ui = firstSessionHarness(source === undefined ? {} : { source });
    bindCurrentRescueOwnerPersistence(ui);
    ui.doc.dispatchEvent({ type: "awx:rescue-owner-verified" });
    assert.equal(JSON.parse(ui.session.getItem("chat.controlSettings")).source, source || undefined);
  }
  const ui = firstSessionHarness();
  ui.session.setItem("chat.controlSettings", "malformed synthetic settings");
  bindCurrentRescueOwnerPersistence(ui);
  ui.doc.dispatchEvent({ type: "awx:rescue-owner-verified" });
  assert.equal(JSON.parse(ui.session.getItem("chat.controlSettings")).source, undefined);
});

const verifiedPreferenceOwner = "b".repeat(64);

function inheritedPreferenceFixture(stored, effective, overrides = {}, fetchPreferences, prepare) {
  const ui = firstSessionHarness(stored);
  const save = ui.doc.createElement("button");
  save.setAttribute("id", "chat-save-defaults");
  ui.doc.append(save);
  const updatedModel = ui.doc.createElement("option");
  updatedModel.value = "id-fresh";
  ui.select.appendChild(updatedModel);
  if (stored.model) ui.select.value = stored.model;
  if (stored.modelSelectionMode) ui.mode.value = stored.modelSelectionMode;
  ui.select.options = ["id-2", "id-fresh"].map(value => ({ value }));
  ui.select.dataset.awxModelCatalogHydrated = "true";
  ui.mode.options = ["auto", "strict", "preferred"].map(value => ({ value }));
  for (const [id, key, options] of [
    ["searchModeSelect", "searchModeSelect", ["AUTO", "OFF"]],
    ["executionModeSelect", "executionMode", ["AUTO", "STRIKE"]],
    ["useRagToggle", "useRag", null],
    ["googleSearchRescueToggle", "googleSearchRescue", null]
  ]) {
    const control = ui.doc.createElement(options ? "select" : "input");
    control.setAttribute("id", id);
    if (options) {
      control.options = options.map(value => ({ value }));
      control.value = options[0];
    } else {
      control.type = "checkbox";
      control.checked = false;
    }
    ui.context.dom[key] = control;
    control.addEventListener("change", ui.context.handleControlChange);
    ui.doc.append(control);
  }
  prepare?.(ui);
  installBridge({ document: ui.doc, sessionStorage: ui.session, localStorage: ui.storage,
    Event, CustomEvent, addEventListener() {}, fetch: fetchPreferences || (async () => ({ ok: true, redirected: false,
      json: async () => ({ revision: 0, hash: null, defaultsVersion: "test", overrides, factoryDefaults: {},
        ownerScopeId: verifiedPreferenceOwner,
        sources: Object.fromEntries(Object.keys(effective).map(key => [key, key in overrides ? "USER" : "FACTORY"])),
        effective }) })) });
  return ui;
}

function bindStoredModelRestore(ui) {
  Object.assign(ui.context, {
    restoredSessionHydrationGeneration: ui.context.restoredSessionHydrationGeneration ?? 0,
    document: ui.doc, pendingRestoredModelRoute: null, chatModelCatalogReady: false,
    markControlHydrationReady() {}, syncSendButtonState() {}
  });
  const slice = (start, end) => chatSource.slice(chatSource.indexOf(`function ${start}(`), chatSource.indexOf(`function ${end}(`));
  vm.runInContext(slice("restoreStoredControlSettings", "defaultSelectOption")
    + slice("restoredSessionSetting", "applyRestoredTerminalStoppedState"), ui.context);
  for (const type of ["awx:control-settings-owner-verified", "chat:model-catalog"]) {
    const start = chatSource.indexOf(`document.addEventListener("${type}"`);
    assert.ok(start >= 0, `the current ${type} handler must be bound`);
    vm.runInContext(chatSource.slice(start, chatSource.indexOf("\n});", start) + 4), ui.context);
  }
}

for (const [scenario, initialAvailable, storedModel, prefsFirst, manual] of [
  ["catalog first with initial model unavailable", false, "id-fresh", false, false],
  ["catalog first with initial model available", true, "id-fresh", false, false],
  ["catalog first with stored model unavailable", true, "id-unlisted", false, false],
  ["preferences first", false, "id-fresh", true, false],
  ["manual model before preferences", false, "id-fresh", false, true]
]) {
  test(`verified stored model readiness: ${scenario}`, async (t) => {
    let resolvePreferences, picker;
    const preferences = new Promise(resolve => { resolvePreferences = resolve; });
    const rows = [row(3), row(8, { id: "id-fresh" })];
    if (initialAvailable) rows.push(row(2));
    const fetch = t.mock.fn(async () => jsonResponse(rows));
    const draft = { source: "user", ownerScopeId: verifiedPreferenceOwner, sessionId: null,
      model: storedModel, modelSelectionMode: "strict", executionMode: "SELF_ASK",
      executionModeEdited: true, executionModePolicy: 1 };
    const ui = inheritedPreferenceFixture(draft, {}, {}, () => preferences, ui => {
      ui.select.replaceChildren(ui.select.children[0]);
      ui.select.value = "id-2";
      Object.defineProperty(ui.select, "options", { get: () => walk(ui.select).filter(node => node.tag === "option") });
      delete ui.select.dataset.awxModelCatalogHydrated;
      ui.context.dom.executionMode.options.push({ value: "SELF_ASK" });
      bindStoredModelRestore(ui);
      picker = createPicker(ui.doc, { fetch, storage: ui.storage, sessionStorage: ui.session, autostart: false });
    });
    const choose = id => choiceButtons(ui.list).find(button => button.getAttribute("data-model-id") === id);
    if (!prefsFirst) {
      assert.equal((await picker.refresh(false)).ok, true);
      assert.equal(ui.context.chatModelCatalogReady, initialAvailable);
    }
    if (manual) choose("id-3").dispatchEvent({ type: "click" });
    resolvePreferences({ ok: true, redirected: false, json: async () => ({ revision: 0, hash: null,
      defaultsVersion: "test", ownerScopeId: verifiedPreferenceOwner, overrides: {}, factoryDefaults: {},
      effective: { model: "id-fresh", modelSelectionMode: "strict", executionMode: "AUTO" },
      sources: { model: "USER", modelSelectionMode: "USER", executionMode: "FACTORY" } }) });
    await new Promise(resolve => setImmediate(resolve));
    if (prefsFirst) assert.equal((await picker.refresh(false)).ok, true);

    const expectedModel = manual ? "id-3" : storedModel;
    assert.equal(fetch.mock.callCount(), 1);
    assert.equal(ui.select.value, expectedModel);
    assert.equal(ui.mode.value, "strict");
    assert.equal(ui.select.dataset.awxModelCatalogHydrated, "true");
    const unavailable = storedModel === "id-unlisted";
    assert.equal(ui.select.dataset.awxSettingsReady, unavailable ? "blocked" : "ready");
    assert.equal(ui.context.chatModelCatalogReady, !unavailable);
    if (unavailable) {
      const option = ui.select.options.find(item => item.value === storedModel);
      assert.equal(option.disabled, true);
      assert.match(option.textContent, /사용 가능 여부 확인 필요/);
      assert.equal(ui.select.dataset.awxSettingsStatus, "pending-unavailable");
      choose("id-3").dispatchEvent({ type: "click" });
      assert.equal(ui.select.value, "id-3");
      assert.equal(ui.context.chatModelCatalogReady, true);
      assert.equal(ui.select.dataset.awxSettingsReady, "ready");
    } else {
      assert.equal(choose(expectedModel).getAttribute("aria-pressed"), "true");
    }
  });
}

for (const order of ["catalog first", "session first", "same model while unready"]) {
  test(`restored session reconciles catalog readiness once, ${order}`, async (t) => {
    const sessionFirst = order === "session first";
    const ui = firstSessionHarness(null);
    ui.select.value = "id-2";
    Object.defineProperty(ui.select, "options", { get: () => walk(ui.select).filter(node => node.tag === "option") });
    Object.assign(ui.context, { state: { currentSessionId: 7 }, normalizeSessionIdValue: String, restoredSessionHydrationGeneration: 1 });
    bindStoredModelRestore(ui);
    const fetch = t.mock.fn(async () => jsonResponse([row(8)]));
    const picker = createPicker(ui.doc, { fetch, storage: ui.storage, sessionStorage: ui.session, autostart: false });
    const notified = t.mock.fn();
    ui.select.addEventListener("awx:session-model-restored", notified);
    const restore = () => ui.context.applyRestoredSessionSettings({ id: 7, settings: { model: "id-8", modelSelectionMode: "strict" } });
    if (sessionFirst) {
      restore();
      restore();
    }
    assert.equal((await picker.refresh(false)).ok, true);
    if (!sessionFirst) {
      assert.equal(ui.context.chatModelCatalogReady, false);
      if (order === "same model while unready") {
        ui.select.value = "id-8";
        ui.mode.value = "strict";
      }
      restore();
    }
    restore();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(ui.select.value, "id-8");
    assert.equal(ui.context.chatModelCatalogReady, true);
    assert.equal(ui.context.localControlOverrideActive, false);
    assert.equal(ui.session.getItem("chat.controlSettings"), null);
    assert.equal(fetch.mock.callCount(), 1);
    restore();
    assert.equal(notified.mock.callCount(), 1);
    ui.context.applyRestoredSessionSettings({ id: 7, settings: { model: "id-8", modelSelectionMode: "preferred" } });
    assert.equal(ui.mode.value, "preferred");
    assert.equal(notified.mock.callCount(), 2);
  });
}

for (const change of ["owner", "session", "user"]) {
  test(`a pending session route yields to a newer ${change}`, async (t) => {
    const ui = firstSessionHarness({ source: "user", model: "id-2" });
    ui.select.value = "id-2";
    Object.defineProperty(ui.select, "options", { get: () => walk(ui.select).filter(node => node.tag === "option") });
    Object.assign(ui.context, { state: { currentSessionId: 7 }, normalizeSessionIdValue: String, restoredSessionHydrationGeneration: 1 });
    ui.context.dom.googleSearchRescue = { dataset: { rescueOwnerScopeId: "synthetic-owner-a" } };
    bindStoredModelRestore(ui);
    const picker = createPicker(ui.doc, { fetch: async () => jsonResponse([row(2), row(8)]),
      storage: ui.storage, sessionStorage: ui.session, autostart: false });
    const notified = t.mock.fn();
    ui.select.addEventListener("awx:session-model-restored", notified);
    const restore = () => ui.context.applyRestoredSessionSettings({ id: 7, settings: { model: "id-8", modelSelectionMode: "strict" } });
    restore();
    assert.equal(ui.context.pendingRestoredModelRoute.model, "id-8");
    if (change === "owner") ui.context.dom.googleSearchRescue.dataset.rescueOwnerScopeId = "synthetic-owner-b";
    if (change === "session") {
      ui.context.state.currentSessionId = 9;
      ui.context.restoredSessionHydrationGeneration += 1;
    }
    if (change === "user") ui.select.dispatchEvent(new Event("change", { bubbles: true }));
    assert.equal((await picker.refresh(false)).ok, true);
    if (change === "user") restore();
    assert.equal(ui.select.value, "id-2");
    assert.equal(ui.context.pendingRestoredModelRoute, null);
    assert.equal(notified.mock.callCount(), 0);
  });
}

for (const catalogFirst of [false, true]) {
  test(`AUTO reload uses the current catalog default for an unlisted display value, catalog first=${catalogFirst}`, async () => {
    const ui = firstSessionHarness({ source: "user", model: "id-2" });
    walk(ui.select).find(node => node.tag === "option").value = "model-8";
    ui.select.value = "model-8";
    ui.session.setItem("chat.currentSessionId", "7");
    Object.defineProperty(ui.select, "options", { get: () => walk(ui.select).filter(node => node.tag === "option") });
    Object.assign(ui.context, { state: { currentSessionId: 7 }, normalizeSessionIdValue: String, restoredSessionHydrationGeneration: 1 });
    bindStoredModelRestore(ui);
    const picker = createPicker(ui.doc, {
      fetch: async () => jsonResponse([row(2), row(8, { defaultChoice: true })]),
      storage: ui.storage, sessionStorage: ui.session, autostart: false
    });
    if (catalogFirst) await picker.refresh(false);
    ui.context.applyRestoredSessionSettings({ id: 7, settings: { model: "llmrouter.auto", modelSelectionMode: "auto" } });
    if (!catalogFirst) await picker.refresh(false);
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(ui.select.value, "id-8");
    assert.equal(ui.mode.value, "auto");
    assert.equal(ui.context.chatModelCatalogReady, true);
  });
}

for (const [mode, catalogFirst, placeholder] of [
  ["strict", true, false], ["strict", false, false], ["strict", false, true],
  ["preferred", true, false], ["preferred", true, true]
]) {
  test(`unavailable ${mode} session model, catalog first=${catalogFirst}, placeholder=${placeholder}`, async (t) => {
    const ui = firstSessionHarness({ source: "user", model: "id-2" });
    ui.select.value = "id-2";
    Object.defineProperty(ui.select, "options", { get: () => walk(ui.select).filter(node => node.tag === "option") });
    Object.assign(ui.context, { state: { currentSessionId: 7 }, normalizeSessionIdValue: String, restoredSessionHydrationGeneration: 1 });
    bindStoredModelRestore(ui);
    const { dom } = ui.context;
    dom.messageInput = { value: "synthetic draft", disabled: false };
    dom.sendBtn = { disabled: true };
    Object.assign(ui.context, { chatAccessState: "ready", historyMutationPending: false, restoredRunResumeInFlight: false,
      pendingStopBeforeToken: null, pendingAttachments: [], syncChatAccessNotice() {}, currentUnconfirmedFence() {} });
    const bind = (start, end) => vm.runInContext(chatSource.slice(chatSource.indexOf(`function ${start}(`),
      chatSource.indexOf(`function ${end}(`)), ui.context);
    bind("syncSendButtonState", "hasComposerDraftRailToRefresh");
    bind("chatSettingsBlockSend", "isChatSendInFlight");
    let rows = [row(2), row(3), row(8, { selectable: false })];
    const picker = createPicker(ui.doc, { fetch: async () => jsonResponse(rows), storage: ui.storage,
      sessionStorage: ui.session, autostart: false });
    const notified = t.mock.fn();
    ui.select.addEventListener("awx:session-model-restored", notified);
    if (catalogFirst) {
      assert.equal((await picker.refresh(false)).ok, true);
      assert.equal(dom.sendBtn.disabled, false);
    }
    if (placeholder) {
      const option = ui.doc.createElement("option");
      option.value = "id-8";
      option.disabled = true;
      ui.select.appendChild(option);
    }
    const restore = () => ui.context.applyRestoredSessionSettings({ id: 7, settings: { model: "id-8", modelSelectionMode: mode } });
    restore();
    if (catalogFirst) assert.equal(dom.sendBtn.disabled, mode === "strict");
    else assert.equal((await picker.refresh(false)).ok, true);
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(dom.sendBtn.disabled, mode === "strict");
    assert.equal(ui.select.value, mode === "strict" ? "id-8" : "id-2");
    assert.equal(notified.mock.callCount(), 0);
    restore();
    assert.equal(notified.mock.callCount(), 0);

    if (mode === "strict" && catalogFirst) {
      choiceButtons(ui.list).find(button => button.getAttribute("data-model-id") === "id-3").dispatchEvent({ type: "click" });
      assert.equal(ui.select.value, "id-3");
      assert.equal(dom.sendBtn.disabled, false);
    } else {
      rows = [row(2), row(3), row(8)];
      assert.equal((await picker.refresh(false)).ok, true);
      await new Promise(resolve => setImmediate(resolve));
      assert.equal(ui.select.value, "id-8");
      assert.equal(dom.sendBtn.disabled, false);
    }
  });
}

test("an unscoped, foreign or other-conversation draft cannot override verified defaults", async () => {
  for (const [ownerScopeId, sessionId] of [[undefined, null], ["a".repeat(64), null], [verifiedPreferenceOwner, "7"]]) {
    const ui = inheritedPreferenceFixture({ source: "user", model: "id-2", modelSelectionMode: "strict",
      useRag: false, ownerScopeId, sessionId },
    { model: "id-fresh", modelSelectionMode: "preferred", useRag: true });
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(ui.select.value, "id-fresh");
    assert.equal(ui.mode.value, "preferred");
    assert.equal(ui.context.dom.useRag.checked, true);
  }
});

test("refreshes inherited controls on reload before the first send", async () => {
  const first = inheritedPreferenceFixture({ source: "factory" },
    { model: "id-2", modelSelectionMode: "preferred", useRag: true });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(first.select.dataset.awxSettingsStatus, "server-applied");
  assert.equal(first.session.getItem("chat.currentSessionId"), null);
  const inherited = JSON.parse(first.session.getItem("chat.controlSettings"));
  const second = inheritedPreferenceFixture(inherited,
    { model: "id-fresh", modelSelectionMode: "preferred", useRag: true });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(second.select.dataset.awxSettingsStatus, "server-applied");
  assert.equal(second.select.value, "id-fresh", "untouched stored origin was " + inherited.source);
});

test("keeps an explicit draft and applies a saved owner choice on an untouched page", async () => {
  const first = inheritedPreferenceFixture({ source: "factory" },
    { model: "id-fresh", modelSelectionMode: "preferred" }, { model: "id-fresh" });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(first.select.value, "id-fresh");
  first.select.value = "id-2";
  first.select.dispatchEvent(new Event("change", { bubbles: true }));
  const explicit = JSON.parse(first.session.getItem("chat.controlSettings"));
  assert.equal(explicit.source, "user");
  const second = inheritedPreferenceFixture(explicit, { model: "id-fresh", modelSelectionMode: "preferred" });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(second.select.value, "id-2");
});

test("equivalent automatic model choices do not report an unsaved edit", async () => {
  const ui = inheritedPreferenceFixture({ model: "id-2", modelSelectionMode: "auto", source: "user" },
    { model: "llmrouter.auto", modelSelectionMode: "auto", useRag: false },
    { model: "id-2", modelSelectionMode: "auto" });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(ui.select.dataset.awxSettingsStatus, "server-applied");
  ui.mode.value = "strict";
  ui.mode.dispatchEvent(new Event("change", { bubbles: true }));
  assert.equal(ui.select.dataset.awxSettingsStatus, "conversation-edited");
});

test("saving preferences skips untouched controls and preserves an explicit false", async () => {
  const defaults = { model: "id-2", modelSelectionMode: "preferred", searchMode: "AUTO",
    useRag: true, googleSearchRescueEnabled: true, alwaysSearchNaverBrave: true };
  const patches = [];
  let overrides = {};
  const ui = inheritedPreferenceFixture({ source: "factory" }, defaults, {}, async (_url, options) => {
    if (options.method === "PATCH") {
      const { set } = JSON.parse(options.body);
      patches.push(set);
      overrides = { ...overrides, ...set };
    }
    return { ok: true, redirected: false, json: async () => ({
      revision: patches.length, hash: patches.length ? "a".repeat(64) : null, defaultsVersion: "test",
      overrides, effective: { ...defaults, ...overrides }, factoryDefaults: defaults
    }) };
  });
  await new Promise(resolve => setImmediate(resolve));
  const save = ui.doc.getElementById("chat-save-defaults");
  save.dispatchEvent({ type: "click" });
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(patches, [], "an untouched composer must not create personal overrides");

  const rescue = ui.context.dom.googleSearchRescue;
  rescue.checked = false;
  rescue.dispatchEvent(new Event("change", { bubbles: true }));
  save.dispatchEvent({ type: "click" });
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(patches, [{ googleSearchRescueEnabled: false }]);
});

test("the next explicit save refreshes a conflicted revision and supplies its verified owner", async () => {
  const scope = "a".repeat(64);
  const defaults = { searchMode: "AUTO" };
  const attempts = [];
  let revision = 0;
  let overrides = {};
  const hash = () => revision ? "b".repeat(64) : null;
  const ui = inheritedPreferenceFixture({ source: "factory" }, defaults, {}, async (_url, options) => {
    if (options.method === "PATCH") {
      const patch = JSON.parse(options.body);
      attempts.push(patch);
      if (revision === 0) revision = 1; // A different tab committed after the first GET.
      if (patch.expectedRevision !== revision) return { ok: false, status: 409 };
      overrides = { ...overrides, ...patch.set };
      revision++;
    }
    return { ok: true, redirected: false, json: async () => ({
      ownerScopeId: scope, revision, hash: hash(), defaultsVersion: "test",
      overrides, effective: { ...defaults, ...overrides }, factoryDefaults: defaults
    }) };
  });
  await new Promise(resolve => setImmediate(resolve));
  const search = ui.context.dom.searchModeSelect;
  search.value = "OFF";
  search.dispatchEvent(new Event("change", { bubbles: true }));
  const save = ui.doc.getElementById("chat-save-defaults");
  save.dispatchEvent({ type: "click" });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(ui.select.dataset.awxSettingsStatus, "save-failed");
  assert.equal(attempts.length, 1);
  save.dispatchEvent({ type: "click" });
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(attempts.map(patch => patch.expectedRevision), [0, 1]);
  assert.deepEqual(attempts.map(patch => patch.expectedOwnerScopeId), [scope, scope]);
  assert.deepEqual(overrides, { searchMode: "OFF" });
});

test("a cross-conversation save acknowledgement preserves status and refreshes the next save revision", async () => {
  let releaseSave;
  const waitForSave = new Promise(resolve => { releaseSave = resolve; });
  const defaults = { searchMode: "AUTO" };
  const submittedRevisions = [];
  let saved = null, revision = 0;
  const hash = () => revision ? revision.toString(16).padStart(64, "0") : null;
  const fetchPreferences = async (_url, options) => {
    if (options.method === "PATCH") {
      const { expectedRevision, expectedHash, set } = JSON.parse(options.body);
      submittedRevisions.push(expectedRevision);
      if (expectedRevision !== revision || expectedHash !== hash()) return { ok: false, status: 409 };
      await waitForSave;
      saved = { searchMode: set.searchMode };
      revision++;
    }
    return { ok: true, redirected: false, json: async () => ({
      revision, hash: hash(), defaultsVersion: "test",
      overrides: saved || {}, effective: saved || defaults, factoryDefaults: defaults,
      sources: { searchMode: saved ? "USER" : "FACTORY" }
    }) };
  };
  const ui = inheritedPreferenceFixture({ source: "factory" }, defaults, {}, fetchPreferences);
  await new Promise(resolve => setImmediate(resolve));
  const search = ui.context.dom.searchModeSelect;
  search.value = "OFF";
  search.dispatchEvent(new Event("change", { bubbles: true }));
  const save = ui.doc.getElementById("chat-save-defaults");
  save.dispatchEvent({ type: "click" });
  assert.equal(save.disabled, true);
  ui.session.setItem("chat.controlSettings", "null");
  ui.doc.dispatchEvent(new CustomEvent("brain-state:session", { detail: {} }));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(search.value, "AUTO");
  releaseSave();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(ui.select.dataset.awxSettingsStatus, "server-applied");
  assert.equal(save.disabled, false);
  search.value = "OFF";
  search.dispatchEvent(new Event("change", { bubbles: true }));
  search.value = "AUTO";
  search.dispatchEvent(new Event("change", { bubbles: true }));
  save.dispatchEvent({ type: "click" });
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(submittedRevisions, [0, 1]);
  assert.equal(ui.select.dataset.awxSettingsStatus, "server-saved");
});

test("control changes auto-save the session settings draft with the user source", () => {
  const ui = firstSessionHarness();
  const sol = ui.doc.createElement("option");
  sol.value = "chatgpt-oauth:gpt-6.2-sol";
  ui.select.appendChild(sol);
  ui.select.value = "chatgpt-oauth:gpt-6.2-sol";
  ui.select.dispatchEvent({ type: "change" });
  let saved = JSON.parse(ui.session.getItem("chat.controlSettings"));
  assert.equal(saved.source, "user");
  assert.equal(saved.model, "chatgpt-oauth:gpt-6.2-sol");
  ui.mode.value = "preferred";
  ui.mode.dispatchEvent({ type: "change" });
  saved = JSON.parse(ui.session.getItem("chat.controlSettings"));
  assert.equal(saved.source, "user");
  assert.equal(saved.model, "chatgpt-oauth:gpt-6.2-sol");
  assert.equal(saved.modelSelectionMode, "preferred");
});

test("an explicit rescue choice auto-saves owner scope and session fields", () => {
  const ui = firstSessionHarness({ source: "user" });
  ui.session.setItem("chat.currentSessionId", "77");
  ui.context.CURRENT_SESSION_STORAGE_KEY = "chat.currentSessionId";
  bindCurrentRescueOwnerPersistence(ui);
  const rescue = ui.doc.createElement("input");
  rescue.setAttribute("id", "googleSearchRescueToggle");
  rescue.type = "checkbox";
  rescue.checked = true;
  rescue.dataset.rescueExplicit = "true";
  rescue.dataset.rescueOwnerScopeId = "a".repeat(64);
  ui.context.dom.googleSearchRescue = rescue;
  rescue.addEventListener("change", ui.context.handleControlChange);
  rescue.dispatchEvent({ type: "change" });
  const saved = JSON.parse(ui.session.getItem("chat.controlSettings"));
  assert.equal(saved.source, "user");
  assert.equal(saved.googleSearchRescueEnabled, true);
  assert.equal(saved.googleSearchRescueOwnerScopeId, "a".repeat(64));
  assert.equal(saved.googleSearchRescueSessionId, "77");
  ui.doc.dispatchEvent({ type: "awx:rescue-owner-verified" });
  const repersisted = JSON.parse(ui.session.getItem("chat.controlSettings"));
  assert.equal(repersisted.source, "user");
  assert.equal(repersisted.googleSearchRescueEnabled, true);
  assert.equal(repersisted.googleSearchRescueOwnerScopeId, "a".repeat(64));
  assert.equal(repersisted.googleSearchRescueSessionId, "77");
});

test("an explicit Sol 6.2 choice auto-saves, leads recents and survives a preserve-selection refresh", async () => {
  const ui = firstSessionHarness({ source: "user", model: "id-2", modelSelectionMode: "strict" });
  const solRow = row(1, { id: "chatgpt-oauth:gpt-6.2-sol", provider: "chatgpt_oauth",
    endpointId: "chatgpt-oauth", modelId: "gpt-6.2-sol" });
  const picker = createPicker(ui.doc, { fetch: async () => jsonResponse([
    solRow, row(2), row(3, { defaultChoice: true })]),
    storage: ui.storage, sessionStorage: ui.session, autostart: false });
  await picker.refresh(false);
  assert.equal(ui.select.value, "id-2", "a stored user choice keeps the select until an explicit pick");
  const choice = choiceButtons(ui.list).find(button => button.getAttribute("data-model-id") === "chatgpt-oauth:gpt-6.2-sol");
  assert.ok(choice, "the OAuth Sol 6.2 row must render a choice button");
  choice.dispatchEvent({ type: "click" });
  assert.equal(ui.select.value, "chatgpt-oauth:gpt-6.2-sol");
  assert.equal(ui.mode.value, "strict");
  const saved = JSON.parse(ui.session.getItem("chat.controlSettings"));
  assert.equal(saved.model, "chatgpt-oauth:gpt-6.2-sol");
  assert.equal(saved.modelSelectionMode, "strict");
  assert.equal(saved.source, "user");
  assert.equal(JSON.parse(ui.storage.getItem("chat.recentModels"))[0], "chatgpt-oauth:gpt-6.2-sol");
  await picker.refreshPreservingSelection();
  assert.equal(ui.select.value, "chatgpt-oauth:gpt-6.2-sol");
  assert.equal(JSON.parse(ui.storage.getItem("chat.recentModels"))[0], "chatgpt-oauth:gpt-6.2-sol");
});

test("first-session Sol 6.2 keeps its value and provenance across a preserve-selection refresh", async () => {
  const ui = firstSessionHarness();
  ui.select.dataset.firstSessionModel = "chatgpt-oauth:gpt-6.2-sol";
  const picker = createPicker(ui.doc, { fetch: async () => jsonResponse([
    row(1, { id: "chatgpt-oauth:gpt-6.2-sol" }), row(2), row(3, { defaultChoice: true })]),
    storage: ui.storage, sessionStorage: ui.session, autostart: false });
  await picker.refresh(false);
  assert.equal(ui.select.value, "chatgpt-oauth:gpt-6.2-sol");
  assert.equal(ui.mode.value, "preferred");
  const saved = JSON.parse(ui.session.getItem("chat.controlSettings"));
  assert.equal(saved.model, "chatgpt-oauth:gpt-6.2-sol");
  assert.equal(saved.source, "catalog-default");
  await picker.refreshPreservingSelection();
  assert.equal(ui.select.value, "chatgpt-oauth:gpt-6.2-sol");
  assert.equal(ui.mode.value, "preferred");
  const kept = JSON.parse(ui.session.getItem("chat.controlSettings"));
  assert.equal(kept.model, "chatgpt-oauth:gpt-6.2-sol");
  assert.equal(kept.source, "catalog-default");
});

test("server-managed Naver·Brave preferences need no public switch and leave RAG usable", async () => {
  const chatUi = fs.readFileSync(require.resolve("../main/resources/templates/chat-ui.html"), "utf8");
  const settingsHtml = fs.readFileSync(require.resolve("../main/resources/templates/settings.html"), "utf8");
  const settingsPage = fs.readFileSync(require.resolve("../main/resources/static/js/settings-page.js"), "utf8");
  assert.doesNotMatch(chatUi, /alwaysSearchNaverBraveToggle|chat-always-naver-brave-toggle/);
  assert.doesNotMatch(settingsHtml, /data-preference\s*=\s*["']alwaysSearchNaverBrave["']/);
  assert.match(chatUi, /id="useRagToggle"[^>]*data-testid="chat-rag-toggle"/);
  assert.match(settingsPage, /alwaysSearchNaverBrave\s*:/);
  assert.match(settingsPage, /'alwaysSearchNaverBrave'/);
  assert.ok(!chatSource.includes("alwaysSearchNaverBrave"),
    "chat.js must leave the shared search preference to the settings bridge");
  for (const enabled of [true, false]) {
    const methods = [];
    const effective = { alwaysSearchNaverBrave: enabled, useRag: !enabled };
    const ui = inheritedPreferenceFixture({ source: "factory" }, effective, {}, async (_url, opts) => {
      methods.push(opts.method || "GET");
      return { ok: true, redirected: false, json: async () => ({
        revision: 0, hash: null, defaultsVersion: "test", overrides: {}, factoryDefaults: effective,
        ownerScopeId: verifiedPreferenceOwner, effective, sources: { useRag: "FACTORY", alwaysSearchNaverBrave: "FACTORY" }
      }) };
    });
    await new Promise(resolve => setImmediate(resolve));
    assert.ok(!ui.doc.getElementById("alwaysSearchNaverBraveToggle"));
    assert.equal(ui.select.dataset.awxSettingsReady, "ready");
    assert.equal(ui.context.dom.useRag.defaultChecked, !enabled);
    assert.deepEqual(methods, ["GET"], "inherited preferences never cause a PATCH");
  }
  assert.ok(!chatUi.includes("groq"), "Groq must never appear on the chat defaults surface");
});
