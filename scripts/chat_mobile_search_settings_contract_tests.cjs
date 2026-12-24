// Contract tests for the mobile continuity + search settings surfaces:
//   - chat-workspace.css .composer-search full hit area and user-select:none
//   - chat-ui.html / settings.html / settings-page.js template contracts
//   - +new chat rescue-owner state retention (chat-settings-bridge.js + chat.js contract)
//   - chat-mobile-continuity.js re-anchoring after owner re-verification
// Run: node --test scripts/chat_mobile_search_settings_contract_tests.cjs
const assert = require("node:assert/strict");
const test = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const SRC = path.join(__dirname, "..");
const RES = path.join(SRC, "main", "resources");
const readSrc = (rel) => fs.readFileSync(path.join(SRC, ...rel.split("/")), "utf8");
const readRes = (rel) => fs.readFileSync(path.join(RES, ...rel.split("/")), "utf8");

const css = readRes("static/css/chat-workspace.css");
const chatUi = readRes("templates/chat-ui.html");
const settingsHtml = readRes("templates/settings.html");
const settingsPage = readRes("static/js/settings-page.js");
const chatSource = readRes("static/js/chat.js");
const bridgeSource = readRes("static/js/chat-settings-bridge.js");
const { installBridge } = require(path.join(RES, "static/js/chat-settings-bridge.js"));
const { createChatMobileContinuity } = require(path.join(RES, "static/js/chat-mobile-continuity.js"));

const OWNED_KEY = "chat.lastOwnedSession.v1";
const CURRENT_KEY = "chat.currentSessionId";

function cssDecls(selector) {
  const needle = selector + " {";
  const start = css.indexOf(needle);
  assert.notEqual(start, -1, selector + " rule must exist in chat-workspace.css");
  const close = css.indexOf("}", start);
  assert.ok(close > start, selector + " must open a rule block");
  return css.slice(start + needle.length, close);
}

test("the composer-search rescue chip keeps its full hit area and user-select:none", () => {
  const chip = cssDecls(".chat-workspace .composer-search");
  assert.match(chip, /position:\s*relative/, "chip anchors the covering input");
  assert.match(chip, /min-height:\s*44px/, "chip keeps the 44px touch floor");
  assert.match(chip, /min-width:\s*44px/, "chip keeps the 44px touch floor");
  assert.match(chip, /user-select:\s*none/, "long-press must not start text selection");
  assert.match(chip, /-webkit-user-select:\s*none/, "iOS long-press must not start text selection");
  assert.match(chip, /touch-action:\s*manipulation/, "tap reaches the input, not the gesture layer");
  const input = cssDecls(".chat-workspace .composer-search > input");
  assert.match(input, /position:\s*absolute/, "the real checkbox covers the chip");
  assert.match(input, /inset:\s*0/, "the checkbox covers the full chip box");
  assert.match(input, /width:\s*100%/, "the checkbox covers the full chip width");
  assert.match(input, /height:\s*100%/, "the checkbox covers the full chip height");
  assert.match(input, /margin:\s*0/);
  assert.match(input, /opacity:\s*0/, "the covering input stays invisible");
  assert.match(input, /z-index:\s*1/, "the input wins the hit test inside the label");
  assert.match(input, /cursor:\s*pointer/);
  assert.ok(css.includes(".composer-search > input:checked + span"),
    "checked styling stays bound to the covering input");
  assert.ok(css.includes(".composer-search > input:focus-visible + span"),
    "the focus ring stays bound to the covering input");
});

test("the composer icon buttons keep their 44px mobile hit area", () => {
  const icon = cssDecls(".chat-app.chat-workspace .composer .icon");
  assert.match(icon, /width:\s*44px/);
  assert.match(icon, /height:\s*44px/);
  assert.match(icon, /min-height:\s*44px/);
});

test("chat-ui keeps owner scope without exposing a search preference", () => {
  assert.ok(chatUi.includes('<span id="googleSearchRescueToggle" data-owner-scope-only hidden></span>'));
  assert.doesNotMatch(chatUi, /<input[^>]*id="googleSearchRescueToggle"|class="composer-search"/);
});

test("chat-ui loads the modules and anchors for the settings/continuity contract", () => {
  for (const src of ["/js/chat.js", "/js/chat-model-picker.js",
    "/js/chat-mobile-continuity.js", "/js/chat-settings-bridge.js"]) {
    assert.ok(chatUi.includes(`src="${src}`), `chat-ui.html must load ${src}`);
  }
  for (const anchor of ['id="modelSelect"', 'id="modelSelectionMode"', 'id="executionModeSelect"',
    'id="useRagToggle"', 'id="googleSearchRescueToggle"', 'id="newChatBtn"', 'id="chatRequestedModel"',
    'data-current-model', 'data-session-mode-list', 'id="messageInput"', 'id="sendBtn"',
    'id="chat-save-defaults"', 'id="modelBrowser"', 'id="modelBrowserTrigger"', 'id="historyPanel"']) {
    assert.ok(chatUi.includes(anchor), `missing chat-ui anchor ${anchor}`);
  }
  assert.match(chatUi, /data-first-session-model="[^"]*chatgpt-oauth:gpt-6\.2-sol/,
    "Sol 6.2 stays in the first-session candidate list");
  assert.ok(!chatUi.includes("groq"), "Groq must never surface on the chat defaults");
});

test("settings page omits manual web search preferences", () => {
  assert.doesNotMatch(settingsHtml, /data-preference="(?:searchMode|googleSearchRescueEnabled|alwaysSearchNaverBrave)"/);
  assert.match(settingsHtml, /data-preference="useRag"/);
  assert.ok(settingsHtml.includes('src="/js/settings-page.js'));
});

test("settings-page coerces rescue and Naver·Brave drafts to booleans and names them", () => {
  assert.match(settingsPage, /googleSearchRescueEnabled:'[^']+'/, "names entry for the rescue key");
  assert.match(settingsPage, /alwaysSearchNaverBrave:'[^']+'/, "names entry for the Naver·Brave key");
  const booleans = settingsPage.match(/\[([^\]]*)\]\.includes\(key\)\)\s*return value === 'true'/);
  assert.ok(booleans, "fieldValue must keep a boolean coercion list");
  for (const key of ["'googleSearchRescueEnabled'", "'alwaysSearchNaverBrave'"]) {
    assert.ok(booleans[1].includes(key), `fieldValue must coerce ${key} to a real boolean`);
  }
});

test("the server contract accepts and defaults the alwaysSearchNaverBrave key", () => {
  const service = readSrc("main/java/com/example/lms/service/ChatPreferenceService.java");
  const defaults = readSrc("main/java/com/example/lms/config/ChatDefaultsProperties.java");
  const dto = readSrc("main/java/com/example/lms/dto/ChatRequestDto.java");
  const guard = readSrc("main/java/com/example/lms/service/guard/GuardContext.java");
  const controller = readSrc("main/java/com/example/lms/api/ChatPreferencesController.java");
  assert.match(service, /"alwaysSearchNaverBrave"/, "server preference keys accept the flag");
  assert.match(service, /case "useRag", "useWebSearch", "googleSearchRescueEnabled", "chatTraceEnabled", "alwaysSearchNaverBrave"/,
    "the flag validates as a boolean preference");
  assert.match(defaults, /private Boolean alwaysSearchNaverBrave/, "server factory default declares the flag");
  assert.match(defaults, /values\.put\("alwaysSearchNaverBrave"/, "factory defaults ship the flag to clients");
  assert.match(dto, /alwaysSearchNaverBrave/, "the request DTO carries the flag");
  assert.match(guard, /setAlwaysSearchNaverBrave/, "the guard context applies the flag");
  assert.match(controller, /result\.put\("effective"/);
  assert.match(controller, /result\.put\("factoryDefaults"/);
});

test("chat.js and the bridge keep the rescue owner contract anchors", () => {
  for (const anchor of ["googleSearchRescueOwnerScopeId", "googleSearchRescueSessionId",
    "rescueExplicit", "awx:rescue-owner-verified", "defaultChecked === true",
    "persistControlSettings(storedControlSettings()?.source)"]) {
    assert.ok(chatSource.includes(anchor), `chat.js must keep the ${anchor} contract`);
  }
  for (const anchor of ["rescueOwnerScopeId", "rescueInherited", "rescueExplicit",
    "awx:rescue-owner-verified", "brain-state:session", "googleSearchRescueEnabled"]) {
    assert.ok(bridgeSource.includes(anchor), `chat-settings-bridge.js must keep the ${anchor} contract`);
  }
});

// ---- Functional harness ----------------------------------------------------

function camel(name) {
  return name.replace(/-([a-z])/g, (_, c) => c.toUpperCase());
}

function matches(el, sel) {
  if (!el) return false;
  if (sel === "*") return true;
  const id = sel.match(/^#([\w-]+)$/);
  if (id) return el.id === id[1];
  const attr = sel.match(/^\[data-([\w-]+)(?:="([^"]*)")?\]$/);
  if (attr) {
    const key = camel(attr[1]);
    return Object.hasOwn(el.dataset || {}, key)
      && (attr[2] === undefined || String(el.dataset[key]) === attr[2]);
  }
  const cls = sel.match(/^\.([\w-]+)$/);
  if (cls) return String(el.className || "").split(/\s+/).includes(cls[1]);
  return el.tag === sel || el.tagName === sel.toUpperCase();
}

function query(root, sel, out = []) {
  for (const child of root.children || []) {
    if (matches(child, sel)) out.push(child);
    query(child, sel, out);
  }
  return out;
}

function emit(node, event) {
  const ev = typeof event === "string" ? { type: event } : event;
  if (!ev.target) ev.target = node;
  for (const fn of node.listeners?.[ev.type] || []) fn(ev);
  if (ev.bubbles && node.parent) emit(node.parent, ev);
}

function node(tag) {
  const el = {
    tag,
    tagName: String(tag).toUpperCase(),
    id: "",
    children: [],
    parent: null,
    parentElement: null,
    attrs: {},
    dataset: {},
    listeners: {},
    className: "",
    value: "",
    checked: false,
    defaultChecked: false,
    disabled: false,
    hidden: false,
    textContent: "",
    title: "",
    type: "",
    options: null
  };
  el.setAttribute = (key, value) => { el.attrs[key] = String(value); };
  el.getAttribute = (key) => (Object.hasOwn(el.attrs, key) ? el.attrs[key] : null);
  el.addEventListener = (type, fn) => { (el.listeners[type] ||= []).push(fn); };
  el.removeEventListener = (type, fn) => {
    el.listeners[type] = (el.listeners[type] || []).filter(f => f !== fn);
  };
  el.dispatchEvent = (event) => { emit(el, event); return true; };
  el.appendChild = (kid) => { kid.parent = el; kid.parentElement = el; el.children.push(kid); return kid; };
  el.closest = (sel) => {
    for (let n = el; n; n = n.parent) if (matches(n, sel)) return n;
    return null;
  };
  el.querySelector = (sel) => query(el, sel)[0] || null;
  el.querySelectorAll = (sel) => query(el, sel);
  el.focus = () => {};
  return el;
}

function document_() {
  const doc = node("document");
  doc.visibilityState = "visible";
  doc.getElementById = (id) => query(doc, "*").find(n => n.id === id)
    || query(doc, "*").find(n => n.attrs?.id === id) || null;
  doc.createElement = (tag) => node(tag);
  return doc;
}

function storage() {
  const map = new Map();
  return {
    getItem: key => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => map.set(key, String(value)),
    removeItem: key => map.delete(key)
  };
}

const tick = () => new Promise(resolve => setImmediate(resolve));

function bridgeHarness({ effective, scope, sessionEntries = {}, ownerScopeOnly = false,
  overrides = {}, sources = {}, surface, templateMode = "AUTO", hasTrace = false }) {
  const doc = document_();
  doc.body = node("body");
  doc.body.dataset.chatSurface = surface;
  const place = (tag, id, init = {}) => {
    const el = node(tag);
    el.id = id;
    Object.assign(el, init);
    doc.appendChild(el);
    return el;
  };
  const model = place("select", "modelSelect");
  model.dataset.awxModelCatalogHydrated = "true";
  const mode = place("select", "modelSelectionMode");
  const exec = place("select", "executionModeSelect");
  const search = place("select", "searchModeSelect");
  const rag = place("input", "useRagToggle", { type: "checkbox", checked: true });
  const rescue = ownerScopeOnly
    ? place("span", "googleSearchRescueToggle", { dataset: { ownerScopeOnly: "" } })
    : place("input", "googleSearchRescueToggle", { type: "checkbox" });
  // chat-ui.html ships this toggle; the bridge must bind whether or not it manages it yet.
  const naverBrave = place("input", "alwaysSearchNaverBraveToggle", { type: "checkbox" });
  const save = place("button", "chat-save-defaults");
  const statusEl = place("p", "chat-defaults-status");
  const send = place("button", "sendBtn");
  const input = place("textarea", "messageInput", { value: "draft" });
  const trace = hasTrace ? place("input", "chatTraceToggle", { type: "checkbox" }) : null;
  model.options = [{ value: "id-2" }, { value: "id-9" }];
  mode.options = ["preferred", "strict", "auto", "oauth_api"].map(value => ({ value }));
  exec.options = ["AUTO", "STRIKE", "SELF_ASK"].map(value => ({ value, defaultSelected: value === templateMode }));
  exec.value = templateMode;
  search.options = ["AUTO", "OFF", "FORCE_LIGHT", "FORCE_DEEP"].map(value => ({ value }));
  const sessionStorage = storage();
  const localStorage = storage();
  for (const [key, value] of Object.entries(sessionEntries)) sessionStorage.setItem(key, value);
  const calls = [];
  const listeners = {};
  const snapshot = {
    revision: 0, hash: "a".repeat(64), defaultsVersion: "test", overrides: { ...overrides },
    effective: { ...effective }, factoryDefaults: effective,
    sources: { ...Object.fromEntries(Object.keys(effective).map(key => [key, "FACTORY"])), ...sources },
    ownerScopeId: scope
  };
  const win = {
    document: doc, sessionStorage, localStorage, Event, CustomEvent,
    addEventListener(type, callback) { listeners[type] = callback; }, removeEventListener() {},
    fetch: async (url, options = {}) => {
      const payload = options.body && JSON.parse(options.body);
      calls.push({ url, method: options.method || "GET", payload });
      if (options.method === "PATCH") {
        Object.assign(snapshot.overrides, payload.set);
        Object.assign(snapshot.effective, payload.set);
        for (const key of Object.keys(payload.set)) snapshot.sources[key] = "USER";
        snapshot.revision += 1;
        snapshot.hash = "b".repeat(64);
      }
      return { ok: true, redirected: false, json: async () => snapshot };
    }
  };
  return { doc, win, model, mode, exec, search, rag, rescue, naverBrave,
    save, statusEl, send, input, trace, sessionStorage, localStorage, calls, snapshot, listeners };
}

function continuityHarness({ ownerScope = "scope-1", sessionId = null, record = null } = {}) {
  const doc = document_();
  const win = node("window");
  const localStorage = storage();
  const sessionStorage = storage();
  const rescue = doc.appendChild(node("input"));
  rescue.id = "googleSearchRescueToggle";
  if (ownerScope) rescue.dataset.rescueOwnerScopeId = ownerScope;
  const modelSelect = doc.appendChild(node("select"));
  modelSelect.id = "modelSelect";
  modelSelect.value = "chatgpt-oauth:gpt-6.2-sol";
  const badge = doc.appendChild(node("span"));
  badge.id = "chatRequestedModel";
  const status = doc.appendChild(node("span"));
  status.id = "modelStatus";
  const newChat = doc.appendChild(node("button"));
  newChat.id = "newChatBtn";
  const list = doc.appendChild(node("div"));
  list.dataset.sessionModeList = "true";
  if (sessionId) sessionStorage.setItem(CURRENT_KEY, String(sessionId));
  if (record) localStorage.setItem(OWNED_KEY, JSON.stringify(record));
  const calls = { refresh: [], select: [] };
  win.refreshSessionList = async (reason) => { calls.refresh.push(reason); return true; };
  win.selectSessionCandidate = async (id) => {
    calls.select.push(id);
    sessionStorage.setItem(CURRENT_KEY, String(id));
    return true;
  };
  const instance = createChatMobileContinuity({
    window: win, document: doc, localStorage, sessionStorage,
    setTimeout: (fn) => { fn(); return 0; },
    setInterval: () => 0, clearInterval: () => {},
    queueMicrotask: (fn) => fn()
  });
  return { instance, doc, win, localStorage, sessionStorage,
    rescue, modelSelect, badge, newChat, list, calls };
}

// ---- Functional contract ----------------------------------------------------

const homepage = {
  scope: "e".repeat(64), surface: "web", templateMode: "AUTO",
  effective: { model: "id-2", modelSelectionMode: "preferred", executionMode: "AUTO", useRag: true }
};

function chooseExecution(h, value) {
  h.exec.value = value;
  h.exec.dispatchEvent({ type: "change", isTrusted: true });
}

test('same-owner settings recheck leaves an enabled trace usable during ordinary session notification', async () => {
  const h = bridgeHarness({ ...homepage, hasTrace: true, sessionEntries: { [CURRENT_KEY]:'42' } });
  h.model.value = 'id-2';
  installBridge(h.win);
  await tick();
  assert.equal(h.trace.checked, true);
  const changes = [];
  h.trace.addEventListener('change', () => changes.push(h.trace.checked));
  let resolve;
  const fetch = h.win.fetch;
  h.win.fetch = (...args) => new Promise(done => { resolve = () => done(fetch(...args)); });
  h.doc.dispatchEvent(new CustomEvent('brain-state:session', {detail:{sessionId:'42'}}));
  assert.equal(h.trace.checked, true);
  assert.equal(h.model.dataset.awxSettingsReady, 'ready');
  assert.equal(h.send.disabled, false);
  resolve();
  await tick();
  assert.equal(h.trace.disabled, false);
  assert.deepEqual(changes, []);
});

test('unknown owner or failed read closes diagnostics and explains why', async () => {
  const missing = bridgeHarness({ ...homepage, scope: undefined, hasTrace: true });
  installBridge(missing.win);
  await tick();
  assert.equal(missing.trace.checked, false);
  assert.equal(missing.trace.disabled, true);
  assert.equal(missing.trace.dataset.tracePreference, 'unavailable');
  assert.match(missing.trace.title, /권한/);

  const h = bridgeHarness({ ...homepage, hasTrace: true, sessionEntries: { [CURRENT_KEY]:'42' } });
  h.model.value = 'id-2';
  installBridge(h.win);
  await tick();
  h.win.fetch = async () => { throw new Error('synthetic transport failure'); };
  h.doc.dispatchEvent(new CustomEvent('brain-state:session', {detail:{sessionId:'42'}}));
  assert.equal(h.trace.checked, true);
  await tick();
  assert.equal(h.trace.checked, false);
  assert.equal(h.trace.dataset.tracePreference, 'unavailable');
  assert.match(h.trace.title, /확인하지 못/);
  assert.equal(h.model.dataset.awxSettingsReady, 'ready');
});

test('a delayed old trace preference cannot replace a newer owner or explicit OFF', async () => {
  const h = bridgeHarness({ ...homepage, hasTrace: true, sessionEntries:{[CURRENT_KEY]:'42'} });
  installBridge(h.win);
  await tick();
  const changes = [];
  h.trace.addEventListener('change', event => changes.push(Boolean(event.detail?.traceOwnerReset)));
  const older = structuredClone(h.snapshot);
  let releaseOld;
  const fetch = h.win.fetch;
  h.win.fetch = () => new Promise(resolve => { releaseOld = () => resolve({ok:true, redirected:false, json:async()=>older}); });
  h.doc.dispatchEvent(new CustomEvent('brain-state:session', {detail:{sessionId:'42'}}));
  h.snapshot.ownerScopeId = 'f'.repeat(64);
  h.snapshot.overrides.chatTraceEnabled = false;
  h.win.fetch = fetch;
  h.doc.dispatchEvent(new CustomEvent('brain-state:session', {detail:{sessionId:'42'}}));
  await tick();
  releaseOld();
  await tick();
  assert.equal(h.trace.checked, false);
  assert.equal(h.trace.dataset.tracePreference, 'verified');
  assert.deepEqual(changes, [true]);
  assert.equal(h.calls.filter(call => call.method === 'PATCH').length, 0);
});

test('a genuine OFF is saved through a same-owner session notification and reverified after tab restore', async () => {
  const h = bridgeHarness({ ...homepage, hasTrace: true, sessionEntries:{[CURRENT_KEY]:'42'} });
  installBridge(h.win);
  await tick();
  assert.equal(h.trace.checked, true);
  h.trace.checked = false;
  h.trace.dispatchEvent({type:'change', bubbles:true});
  h.doc.dispatchEvent(new CustomEvent('brain-state:session', {detail:{sessionId:'42'}}));
  assert.equal(h.trace.checked, false);
  await tick();
  const patches = h.calls.filter(call => call.method === 'PATCH');
  assert.equal(patches.length, 1);
  assert.deepEqual(patches[0].payload.set, {chatTraceEnabled:false});
  assert.equal(patches[0].payload.expectedOwnerScopeId, homepage.scope);
  h.listeners.pagehide();
  assert.equal(h.trace.dataset.tracePreference, 'checking');
  h.listeners.pageshow({persisted:true});
  await tick();
  assert.equal(h.trace.dataset.tracePreference, 'verified');
  assert.equal(h.trace.checked, false);
  assert.equal(h.trace.disabled, false);
});

test("the homepage keeps the template strategy when server AUTO is inherited and writes nothing on load", async () => {
  assert.match(chatUi, /<option value="AUTO" selected\b[^>]*>자동<\/option>/);
  assert.match(chatUi, /<option value="SELF_ASK">추가 검색<\/option>/);
  const h = bridgeHarness(homepage);
  assert.equal(h.exec.value, "AUTO");
  installBridge(h.win);
  await tick();
  assert.equal(h.exec.value, "AUTO");
  assert.equal(h.model.dataset.awxSettingsReady, "ready");
  assert.equal(h.calls.filter(call => call.method === "PATCH").length, 0);
});

test("explicit strategy values and compact AUTO take precedence over the homepage fallback", async () => {
  for (const mode of ["AUTO", "STRIKE", "SELF_ASK"]) {
    const h = bridgeHarness({ ...homepage, effective: { ...homepage.effective, executionMode: mode },
      sources: { executionMode: "USER" }, overrides: { executionMode: mode } });
    installBridge(h.win);
    await tick();
    assert.equal(h.exec.value, mode, "a saved personal override is an explicit choice");
    assert.equal(h.calls.filter(call => call.method === "PATCH").length, 0);
    chooseExecution(h, "SELF_ASK");
    assert.equal(h.exec.value, "SELF_ASK");
  }
  for (const config of [{ sources: { executionMode: "ADMIN_DB" } },
    { sources: { executionMode: "ADMIN_CONFIG" } }, { surface: "compact" }, { templateMode: "AUTO" }]) {
    const h = bridgeHarness({ ...homepage, ...config });
    installBridge(h.win);
    await tick();
    assert.equal(h.exec.value, "AUTO");
  }
});

test("opening chat persists only legacy local execution mode and keeps later explicit imports", async () => {
  const core = require(path.join(RES, "static/js/chat-settings-bridge.js"));
  const h = bridgeHarness(homepage);
  const values = { executionMode: "SELF_ASK", searchMode: "OFF", useRag: false, model: "id-2" };
  const input = core.exportSettings(values);
  h.localStorage.setItem(core.STORAGE_KEY, input);
  installBridge(h.win);
  await tick();
  const expected = { ...values, executionMode: "AUTO" };
  assert.deepEqual(core.importSettings(h.localStorage.getItem(core.STORAGE_KEY)), expected);
  assert.deepEqual(core.importSettings(input), values);
  assert.equal(h.calls.filter(call => call.method === "PATCH").length, 0);
  await core.savePreferences(h.win, h.snapshot, { executionMode: "AUTO" }, [], true);
  assert.deepEqual(core.importSettings(h.localStorage.getItem(core.STORAGE_KEY)), expected);
});

test("old additional-search drafts migrate once, including explicit edits, without touching sibling settings", async () => {
  for (const sessionId of [null, "37"]) {
    const draft = { source: "user", ownerScopeId: homepage.scope, sessionId, executionMode: "SELF_ASK",
      executionModeEdited: true, useRag: false, model: "id-2" };
    const entries = { "chat.controlSettings": JSON.stringify(draft) };
    if (sessionId) entries["chat.currentSessionId"] = sessionId;
    const h = bridgeHarness({ ...homepage, sessionEntries: entries });
    h.doc.addEventListener("awx:control-settings-owner-verified", ({ detail }) => {
      if (detail.executionMode) h.exec.value = detail.executionMode;
    });
    installBridge(h.win);
    await tick();
    assert.equal(h.exec.value, "AUTO");
    assert.deepEqual(JSON.parse(h.sessionStorage.getItem("chat.controlSettings")),
      { ...draft, executionMode: "AUTO", executionModeEdited: false });
    assert.equal(h.calls.filter(call => call.method === "PATCH").length, 0);
  }
});

test("new web chats ignore incidental extra-search drafts but respect verified edits and configured defaults", async () => {
  for (const executionModeEdited of [undefined, true, false]) {
    const draft = { source: "user", ownerScopeId: homepage.scope, sessionId: null,
      executionMode: "SELF_ASK", executionModeEdited, executionModePolicy: 1 };
    const h = bridgeHarness({ ...homepage, sessionEntries: { "chat.controlSettings": JSON.stringify(draft) } });
    h.doc.addEventListener("awx:control-settings-owner-verified", ({ detail }) => {
      if (detail.executionMode) h.exec.value = detail.executionMode;
    });
    installBridge(h.win);
    await tick();
    assert.equal(h.exec.value, executionModeEdited === true ? "SELF_ASK" : "AUTO");
    assert.equal(h.calls.filter(call => call.method === "PATCH").length, 0);
  }
  for (const [surface, source] of [["web", "ADMIN_DB"], ["web", "ADMIN_CONFIG"], ["compact", "USER"]]) {
    const h = bridgeHarness({ ...homepage, surface, sources: { executionMode: source },
      effective: { ...homepage.effective, executionMode: "SELF_ASK" } });
    installBridge(h.win);
    await tick();
    assert.equal(h.exec.value, "SELF_ASK");
  }
});

test("a stale extra-search value without an override follows the rendered web default", async () => {
  for (const [source, templateMode] of [["USER", "AUTO"], ["FACTORY", "AUTO"], ["FACTORY", "SELF_ASK"]]) {
    const h = bridgeHarness({ ...homepage, templateMode, sources: { executionMode: source },
      effective: { ...homepage.effective, executionMode: "SELF_ASK" } });
    installBridge(h.win);
    await tick();
    assert.equal(h.exec.value, templateMode);
    assert.equal(h.calls.filter(call => call.method === "PATCH").length, 0);
  }
});

test("a choice made during fetch is saved explicitly even when equal to inherited server AUTO", async () => {
  const h = bridgeHarness(homepage);
  const fetch = h.win.fetch;
  let release;
  h.win.fetch = async (...args) => {
    await new Promise(resolve => { release = resolve; });
    return fetch(...args);
  };
  installBridge(h.win);
  chooseExecution(h, "AUTO");
  h.win.fetch = fetch;
  release();
  await tick();
  assert.equal(h.exec.value, "AUTO");
  assert.equal(h.calls.filter(call => call.method === "PATCH").length, 0);
  h.save.dispatchEvent({ type: "click" });
  await tick();
  assert.deepEqual(h.calls.filter(call => call.method === "PATCH").map(call => call.payload.set), [{ executionMode: "AUTO" }]);
  h.save.dispatchEvent({ type: "click" });
  await tick();
  assert.equal(h.calls.filter(call => call.method === "PATCH").length, 1);
  h.exec.value = "SELF_ASK";
  h.doc.dispatchEvent({ type: "brain-state:session", detail: {} });
  await tick();
  assert.equal(h.exec.value, "AUTO");
});

test("new chat reads the committed mode after a pending save and keeps newer edits", async () => {
  for (const newer of [null, "STRIKE"]) {
    const h = bridgeHarness(homepage);
    const fetch = h.win.fetch;
    let release;
    const pending = new Promise(resolve => { release = resolve; });
    h.win.fetch = async (url, options) => {
      if (options?.method === "PATCH") await pending;
      return fetch(url, options);
    };
    installBridge(h.win);
    await tick();
    chooseExecution(h, "SELF_ASK");
    h.save.dispatchEvent({ type: "click" });
    h.exec.value = "AUTO";
    h.doc.dispatchEvent({ type: "brain-state:session", detail: {} });
    await tick();
    if (newer) chooseExecution(h, newer);
    release();
    await tick();
    assert.equal(h.snapshot.overrides.executionMode, "SELF_ASK");
    assert.equal(h.exec.value, newer || "SELF_ASK");
    assert.equal(h.model.dataset.awxSettingsReady, "ready");
    assert.equal(h.calls.filter(call => call.method === "PATCH").length, 1);
  }
});

test("a failed save from the previous conversation cannot block new chat", async () => {
  const h = bridgeHarness(homepage);
  const fetch = h.win.fetch;
  let fail;
  const pending = new Promise(resolve => { fail = resolve; });
  h.win.fetch = (url, options) => options?.method === "PATCH" ? pending : fetch(url, options);
  installBridge(h.win);
  await tick();
  chooseExecution(h, "SELF_ASK");
  h.save.dispatchEvent({ type: "click" });
  h.exec.value = "AUTO";
  h.doc.dispatchEvent({ type: "brain-state:session", detail: {} });
  await tick();
  const whileSaving = h.model.dataset.awxSettingsReady;
  fail({ ok: false, status: 500 });
  await tick();
  assert.equal(h.model.dataset.awxSettingsReady, "ready");
  assert.equal(whileSaving, "ready");
  assert.equal(h.exec.value, "AUTO");
  assert.equal(h.snapshot.revision, 0);
});

test("only a valid user execution draft for the verified owner and current session is restored", async () => {
  const draft = { source: "user", ownerScopeId: homepage.scope, sessionId: null, executionMode: "STRIKE" };
  for (const [patch, expected] of [[{}, "STRIKE"], [{ ownerScopeId: undefined }, "AUTO"],
    [{ ownerScopeId: "a".repeat(64) }, "AUTO"], [{ sessionId: "other" }, "AUTO"],
    [{ source: "composer" }, "AUTO"], [{ executionMode: "invalid" }, "AUTO"]]) {
    const h = bridgeHarness({ ...homepage, sessionEntries: { "chat.controlSettings": JSON.stringify({ ...draft, ...patch }) } });
    h.doc.addEventListener("awx:control-settings-owner-verified", event => {
      if (h.exec.options.some(option => option.value === event.detail.executionMode)) h.exec.value = event.detail.executionMode;
    });
    installBridge(h.win);
    await tick();
    assert.equal(h.exec.value, expected);
    assert.equal(h.calls.filter(call => call.method === "PATCH").length, 0);
  }
});

test("an incidental execution value in a RAG draft neither masks inheritance nor becomes a personal override", async () => {
  const draft = { source: "user", ownerScopeId: homepage.scope, sessionId: null,
    executionMode: "AUTO", executionModeEdited: false, useRag: false };
  const h = bridgeHarness({ ...homepage, sessionEntries: { "chat.controlSettings": JSON.stringify(draft) } });
  h.doc.addEventListener("awx:control-settings-owner-verified", event => {
    if (event.detail.executionMode) h.exec.value = event.detail.executionMode;
    h.rag.checked = event.detail.useRag;
  });
  installBridge(h.win);
  await tick();
  assert.equal(h.exec.value, "AUTO");
  h.save.dispatchEvent({ type: "click" });
  await tick();
  assert.deepEqual(h.calls.filter(call => call.method === "PATCH").map(call => call.payload.set), [{ useRag: false }]);
});

test("a faster RAG-only draft cannot block the reopened conversation's execution strategy", () => {
  const start = chatSource.indexOf("function applyRestoredSessionSettings(");
  const end = chatSource.indexOf("\n}", start) + 2;
  for (const marker of [undefined, "true", "legacy"]) {
    const executionMode = { value: "SELF_ASK", dataset: { executionModeEdited: marker } };
    const sandbox = { dom: { executionMode }, localControlOverrideActive: true,
      restoredSessionSetting: (settings, key) => settings[key], syncControlStatus() {} };
    vm.runInNewContext(chatSource.slice(start, end), sandbox);
    sandbox.applyRestoredSessionSettings({ settings: { executionMode: "STRIKE" } });
    assert.equal(executionMode.value, marker ? "SELF_ASK" : "STRIKE");
  }
});

test("switching conversations sends only the selected conversation's execution strategy", async () => {
  const executionMode = {
    value: "AUTO", dataset: {},
    options: [{ value: "AUTO", defaultSelected: true }, { value: "SELF_ASK" }]
  };
  const sessions = {
    42: { settings: { executionMode: "SELF_ASK", useRag: false }, messages: [] },
    43: { settings: { useRag: true }, messages: [] }
  };
  const state = { currentSessionId: 41 };
  const useRag = { checked: true, dataset: {} };
  const sandbox = {
    dom: { executionMode, useRag }, state, localControlOverrideActive: true,
    sessionSelectionGeneration: 0, sessionListRefreshGeneration: 0,
    restoredSessionHydrationGeneration: 0, restoredSessionHydrated: false,
    strictBackendSessionId: Number, normalizeSessionIdValue: Number,
    sessionSelectionBusy: () => false, sessionListRowMetadata: () => ({}),
    chatTraceRequestUrl: url => url, withChatCorrelationHeaders: () => ({}),
    apiCall: async url => ({ json: async () => sessions[url.split("/").at(-1)] }),
    validateSessionDetail: (_id, detail) => detail,
    rememberCurrentSessionId: id => { state.currentSessionId = id; },
    turnTracesByTurnId: () => ({}), historyPanel: null
  };
  for (const name of [
    "setSessionSelectionNotice", "clearActiveRunIdentity", "clearSessionModeDiagnostics",
    "resetCurrentTurnPresentation", "restoreSessionModeBadge", "syncSelectedSessionRow",
    "syncSessionSelectionCapability", "dispatchBrainStateSignal", "syncControlStatus",
    "restoredSessionModel", "restoredSelectionMode", "markControlHydrationReady"
  ]) sandbox[name] = () => {};
  vm.createContext(sandbox);
  for (const name of [
    "selectSessionCandidate", "defaultSelectOption", "resetExecutionModeToDefault",
    "applyRestoredSessionSettings", "restoredSessionSetting", "restoredSessionBoolean",
    "modelSelectionPayload", "snapshotChatSubmission"
  ]) {
    const start = chatSource.indexOf("function " + name + "(");
    const declaration = name === "selectSessionCandidate" ? start - "async ".length : start;
    const end = chatSource.indexOf("\n}", start) + 2;
    vm.runInContext(chatSource.slice(declaration, end), sandbox);
  }
  for (const [id, expected, rag] of [[42, "SELF_ASK", false], [43, "AUTO", true], [42, "SELF_ASK", false]]) {
    assert.equal(await sandbox.selectSessionCandidate(id), true);
    assert.equal(sandbox.snapshotChatSubmission("test message").executionMode, expected);
    assert.equal(useRag.checked, rag);
  }
  delete sessions[42].settings.executionMode;
  assert.equal(await sandbox.selectSessionCandidate(42), true);
  assert.equal(sandbox.snapshotChatSubmission("same conversation").executionMode, "SELF_ASK");
});

test("an acknowledged fresh execution preference no longer masks a later personal reset", async () => {
  for (const source of ["FACTORY", "ADMIN_DB"]) {
    const h = bridgeHarness(homepage);
    installBridge(h.win);
    await tick();
    chooseExecution(h, "AUTO");
    h.sessionStorage.setItem("chat.controlSettings", JSON.stringify({ source: "user", ownerScopeId: homepage.scope,
      sessionId: null, executionMode: "AUTO", executionModeEdited: true }));
    h.save.dispatchEvent({ type: "click" });
    await tick();
    delete h.snapshot.overrides.executionMode;
    h.snapshot.sources.executionMode = source;
    h.snapshot.effective.executionMode = source === "FACTORY" ? "AUTO" : "STRIKE";
    h.doc.dispatchEvent({ type: "awx:settings-retry" });
    await tick();
    assert.equal(h.exec.value, source === "FACTORY" ? "AUTO" : "STRIKE");
    assert.equal(h.calls.filter(call => call.method === "PATCH").length, 1);
  }
});

test("public session events use the hidden owner scope without repeating a verified preference read", async () => {
  const scope = "d".repeat(64);
  const effective = { model: "id-2", modelSelectionMode: "preferred", executionMode: "AUTO",
    useRag: true, googleSearchRescueEnabled: false };
  const h = bridgeHarness({ effective, scope, ownerScopeOnly: true });
  installBridge(h.win);
  await tick();
  assert.equal(h.rescue.dataset.rescueOwnerScopeId, scope);
  const initialReads = h.calls.filter(call => call.method === "GET").length;
  h.sessionStorage.setItem("chat.currentSessionId", "42");
  h.doc.dispatchEvent({ type: "brain-state:session", detail: { sessionId: 42 } });
  await tick();
  assert.equal(h.calls.filter(call => call.method === "GET").length, initialReads);

  delete h.rescue.dataset.rescueOwnerScopeId;
  h.doc.dispatchEvent({ type: "brain-state:session", detail: { sessionId: 42 } });
  await tick();
  assert.equal(h.calls.filter(call => call.method === "GET").length, initialReads + 1);
  assert.equal(h.rescue.dataset.rescueOwnerScopeId, scope);
});

test("a new chat keeps the verified rescue owner state through the bridge re-read", async () => {
  const scope = "f".repeat(64);
  const effective = { model: "id-2", modelSelectionMode: "preferred", executionMode: "AUTO",
    searchMode: "AUTO", useRag: true, googleSearchRescueEnabled: true };
  const h = bridgeHarness({ effective, scope });
  let verifyEvents = 0;
  h.doc.addEventListener("awx:rescue-owner-verified", () => { verifyEvents += 1; });
  installBridge(h.win);
  await tick();
  assert.equal(h.calls.length, 1, "bridge reads the preference endpoint once");
  assert.equal(h.model.dataset.awxSettingsBridge, "bound");
  assert.equal(h.model.dataset.awxSettingsStatus, "server-applied");
  assert.equal(h.model.dataset.awxSettingsReady, "ready");
  assert.equal(h.rescue.checked, true, "server effective rescue preference is applied");
  assert.equal(h.rescue.dataset.rescueOwnerScopeId, scope);
  assert.equal(h.rescue.dataset.rescueInherited, "true");
  assert.equal(verifyEvents, 1);
  assert.equal(h.naverBrave.checked, false, "an unmanaged toggle is left untouched");

  // chat.js startNewChatSession() resets the chip and drops the owner scope (chat.js:1664-1667)
  h.rescue.checked = false;
  delete h.rescue.dataset.rescueExplicit;
  delete h.rescue.dataset.rescueOwnerScopeId;
  h.sessionStorage.removeItem("chat.controlSettings");
  h.doc.dispatchEvent({ type: "brain-state:session", detail: {} });
  await tick();
  assert.equal(h.calls.length, 2, "a new conversation re-reads the verified preferences");
  assert.equal(h.rescue.dataset.rescueOwnerScopeId, scope, "owner scope is re-verified");
  assert.equal(h.rescue.dataset.rescueInherited, "true");
  assert.equal(h.rescue.checked, true,
    "+새 대화 keeps the verified rescue state instead of a cleared chip");
  assert.equal(verifyEvents, 2, "the bridge re-broadcasts owner verification for continuity");
});

test("a scoped rescue draft restores inside the same session after a reload", async () => {
  const scope = "e".repeat(64);
  const effective = { model: "id-2", modelSelectionMode: "preferred", executionMode: "AUTO",
    searchMode: "AUTO", useRag: true, googleSearchRescueEnabled: true };
  const h = bridgeHarness({ effective, scope, sessionEntries: {
    "chat.currentSessionId": "s-9",
    "chat.controlSettings": JSON.stringify({ model: "id-9", modelSelectionMode: "strict",
      source: "user", googleSearchRescueEnabled: false,
      googleSearchRescueOwnerScopeId: scope, googleSearchRescueSessionId: "s-9" })
  } });
  h.rescue.checked = true;
  h.rescue.defaultChecked = true;
  installBridge(h.win);
  await tick();
  assert.equal(h.rescue.checked, false, "the scoped draft wins over the server effective inside the session");
  assert.equal(h.rescue.dataset.rescueExplicit, "true");
  assert.equal(h.rescue.dataset.rescueOwnerScopeId, scope);
  assert.equal(h.model.dataset.awxSettingsStatus, "session-preserved",
    "the conversation keeps its explicit choice instead of a defaults replay");
});

test("a new chat clears the durable pointer but the re-verified owner re-anchors continuity", () => {
  const h = continuityHarness({ sessionId: 42 });
  h.instance.start();
  let stored = JSON.parse(h.localStorage.getItem(OWNED_KEY));
  assert.equal(stored.sessionId, "42");
  assert.equal(stored.ownerScopeId, "scope-1");
  assert.equal(h.badge.textContent, "chatgpt-oauth:gpt-6.2-sol",
    "the requested-model badge keeps the pinned next-request model");

  h.doc.dispatchEvent({ type: "click", target: h.newChat });
  assert.equal(h.localStorage.getItem(OWNED_KEY), null, "new chat invalidates the durable pointer");

  // chat.js clears the owner scope until the bridge re-verifies it (chat.js:1667).
  delete h.rescue.dataset.rescueOwnerScopeId;
  h.sessionStorage.setItem(CURRENT_KEY, "43");
  assert.equal(h.instance.syncOwnedSession(), false,
    "no durable write while the rescue owner is unverified");
  assert.equal(h.localStorage.getItem(OWNED_KEY), null);

  h.rescue.dataset.rescueOwnerScopeId = "scope-1";
  h.doc.dispatchEvent({ type: "awx:rescue-owner-verified" });
  stored = JSON.parse(h.localStorage.getItem(OWNED_KEY));
  assert.equal(stored.sessionId, "43");
  assert.equal(stored.ownerScopeId, "scope-1",
    "the surviving rescue owner state re-anchors continuity for the new session");
});
