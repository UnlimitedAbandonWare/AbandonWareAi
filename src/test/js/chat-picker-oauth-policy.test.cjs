"use strict";

const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const { createPicker } = require("../../../main/resources/static/js/chat-model-picker.js");

const root = join(__dirname, "..", "..", "..");
const sourcePath = (...parts) => join(root, ...parts);
const pickerSource = readFileSync(sourcePath("main/resources/static/js/chat-model-picker.js"), "utf8");
const traceSource = readFileSync(sourcePath("main/resources/static/js/chat-trace-ui.js"), "utf8");
const traceDockSource = readFileSync(sourcePath("main/resources/static/js/chat-trace-dock.js"), "utf8");
const progressSource = readFileSync(sourcePath("main/resources/static/js/chat-progress-view.js"), "utf8");
const chatSource = readFileSync(sourcePath("main/resources/static/js/chat.js"), "utf8");
const settingsPageSource = readFileSync(sourcePath("main/resources/static/js/settings-page.js"), "utf8");
const settingsRoutingSource = readFileSync(sourcePath("main/resources/static/js/settings-routing.js"), "utf8");
const chatTemplate = readFileSync(sourcePath("main/resources/templates/chat-ui.html"), "utf8");
const settingsTemplate = readFileSync(sourcePath("main/resources/templates/settings.html"), "utf8");

const SOL_MODEL_ORDER = ["gpt-6.2-sol", "gpt-6.1-sol"];
const OAUTH_POLICY = "공개 /chat의 답변과 보조 LLM 생성은 ChatGPT OAuth 전용이며 유료 API로 자동 전환하지 않습니다."
  + " 웹 검색, 임베딩, 리랭킹은 각각 설정된 제공자를 사용합니다.";
const OAUTH_MODE_LABEL = "OAuth 우선 · 허용 화면에서만 API (공개 /chat은 OAuth 전용, 로컬 제외)";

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
    scrollTop: 0,
    attrs: {},
    listeners: {},
    dataset: {}
  };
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
  node.getAttribute = key => Object.prototype.hasOwnProperty.call(node.attrs, key) ? node.attrs[key] : null;
  node.append = (...kids) => {
    for (const kid of kids) {
      kid.parent = node;
      kid.parentElement = node;
      node.children.push(kid);
    }
  };
  node.appendChild = kid => {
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
  node.dispatchEvent = event => {
    const ev = event || {};
    if (!ev.target) Object.defineProperty(ev, "target", { value: node, configurable: true });
    for (const fn of [...(node.listeners[ev.type] || [])]) fn(ev);
    if (ev.bubbles && node.parent) node.parent.dispatchEvent(ev);
    return true;
  };
  node.focus = () => {
    node.owner.activeElement = node;
  };
  node.contains = other => {
    let current = other;
    while (current) {
      if (current === node) return true;
      current = current.parent;
    }
    return false;
  };
  node.getClientRects = () => [{}];
  node.querySelectorAll = selector => queryAll(node, selector);
  node.querySelector = selector => queryAll(node, selector)[0] || null;
  return node;
}

function matches(node, selector) {
  const attr = selector.match(/^\[([a-zA-Z0-9_-]+)(?:="([^"]*)")?\]$/);
  if (attr) {
    const value = node.getAttribute(attr[1]);
    return value !== null && (attr[2] === undefined || value === attr[2]);
  }
  if (selector.startsWith(".")) return node.classList.contains(selector.slice(1));
  const dot = selector.indexOf(".");
  if (dot >= 0) {
    const tag = selector.slice(0, dot);
    const className = selector.slice(dot + 1);
    return node.classList.contains(className) && (!tag || node.tag === tag);
  }
  return node.tag === selector;
}

function queryAll(node, selector) {
  const out = [];
  for (const child of node.children || []) {
    if (matches(child, selector)) out.push(child);
    out.push(...queryAll(child, selector));
  }
  return out;
}

function walk(node, acc = []) {
  acc.push(node);
  for (const child of node.children || []) walk(child, acc);
  return acc;
}

function pickerHarness(surface = "chat") {
  const doc = element("document");
  doc.owner = doc;
  doc.activeElement = null;
  doc.getElementById = id => walk(doc).find(node => node.attrs.id === id) || null;
  doc.createElement = tag => {
    const node = element(tag);
    node.owner = doc;
    return node;
  };
  const select = element("select");
  select.owner = doc;
  select.setAttribute("id", "modelSelect");
  if (surface === "settings") select.dataset.preference = "model";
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
  panel.showModal = () => {
    panel.open = true;
  };
  panel.close = () => {
    panel.open = false;
  };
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
  const sessionStore = new Map([["chat.controlSettings", JSON.stringify({ source: "user" })]]);
  const storage = {
    getItem: key => store.has(key) ? store.get(key) : null,
    setItem: (key, value) => store.set(key, String(value))
  };
  const sessionStorage = {
    getItem: key => sessionStore.has(key) ? sessionStore.get(key) : null,
    setItem: (key, value) => sessionStore.set(key, String(value))
  };
  return { doc, select, trigger, panel, closer, search, filter, status, count, list, more, refresh, storage, sessionStorage };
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

function oauthRow(modelId, extra = {}) {
  return row("chatgpt-oauth:" + modelId, {
    modelId,
    provider: "chatgpt_oauth",
    endpointId: "chatgpt-oauth",
    evidence: "server_catalog",
    ...extra
  });
}

function apiRow(id, modelId, extra = {}) {
  return row(id, {
    modelId,
    provider: "Gemini",
    endpointId: "gemini",
    evidence: "server_catalog",
    ...extra
  });
}

function localRow(modelId, extra = {}) {
  return row(modelId, {
    modelId,
    provider: "Ollama",
    endpointId: "local-default",
    ...extra
  });
}

function catalogRows() {
  return [
    oauthRow("gpt-6.1-sol"),
    apiRow("llmrouter.gemini", "gemini-2.5-pro"),
    oauthRow("gpt-6.0-sol"),
    oauthRow("gpt-6.2-sol"),
    localRow("llama3.1")
  ];
}

function jsonResponse(rows) {
  return {
    ok: true,
    redirected: false,
    headers: { get: name => String(name).toLowerCase() === "content-type" ? "application/json" : null },
    json: async () => rows
  };
}

function choiceButtons(list) {
  return list.querySelectorAll("button.model-choice-select").filter(button => button.getAttribute("data-model-more") !== "1");
}

async function refreshedPicker(ui, rows = catalogRows(), options = {}) {
  const picker = createPicker(ui.doc, {
    fetch: options.fetch || (async () => jsonResponse(rows)),
    storage: ui.storage,
    sessionStorage: ui.sessionStorage,
    autostart: false
  });
  const pending = picker.refresh(false);
  return { picker, pending };
}

function assertOAuthPolicyCopy(text) {
  assert.ok(text.endsWith(OAUTH_POLICY), "catalog status must end with the exact OAuth/retrieval policy copy");
  assert.match(text, /ChatGPT OAuth 전용이며 유료 API로 자동 전환하지 않습니다/);
  assert.match(text, /웹 검색, 임베딩, 리랭킹은 각각 설정된 제공자를 사용합니다/);
}

function selectionModeBlock(template, marker) {
  const escaped = marker.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return template.match(new RegExp("<select\\b(?=[^>]*" + escaped + ")[^>]*>([\\s\\S]*?)<\\/select>"));
}

function traceOverview(fields) {
  const window = { location: { search: "?debug=1" } };
  const state = { summaryFields: {}, overview: {}, slot: {}, assistant: {} };
  const document = { querySelector: () => null, addEventListener() {} };
  const context = vm.createContext({ window, document, state, fields, URLSearchParams });
  vm.runInContext(traceSource.replace("  window.AwxChatTraceUi =",
    "  showOverview(state, fields);\n  window.AwxChatTraceUi ="), context);
  return state.overview.textContent;
}

test("SOL_MODEL_ORDER stays the exact two-entry ChatGPT OAuth priority contract", () => {
  const declaration = pickerSource.match(/const SOL_MODEL_ORDER = (\[[^\n]+\]);/);
  assert.ok(declaration, "chat-model-picker.js must declare SOL_MODEL_ORDER");
  assert.deepEqual(JSON.parse(declaration[1]), SOL_MODEL_ORDER);
  assert.equal(pickerSource.match(/SOL_MODEL_ORDER\.indexOf\(row\.modelId\)/)?.[0], "SOL_MODEL_ORDER.indexOf(row.modelId)");
});

test("/chat first-session candidates preserve the SOL 6.2 then SOL 6.1 OAuth order", () => {
  const candidates = chatTemplate.match(/data-first-session-model="([^"]+)"/)?.[1]
    .split(",").map(value => value.trim()).filter(Boolean);
  assert.ok(candidates.length >= 2, "chat-ui.html must expose first-session model candidates");
  assert.deepEqual(candidates.filter(value => /gpt-6\.[12]-sol$/.test(value)),
    SOL_MODEL_ORDER.map(model => "chatgpt-oauth:" + model));
});

for (const surface of ["chat", "settings"]) {
  test(surface + " picker behavior preserves SOL OAuth order before other lanes", async () => {
    const ui = pickerHarness(surface);
    const { pending } = await refreshedPicker(ui);
    assert.equal((await pending).ok, true);
    assert.deepEqual(choiceButtons(ui.list).slice(0, 3).map(button => button.getAttribute("data-model-id")), [
      "chatgpt-oauth:gpt-6.2-sol",
      "chatgpt-oauth:gpt-6.1-sol",
      "chatgpt-oauth:gpt-6.0-sol"
    ]);
    const selectableIds = walk(ui.select).filter(node => node.tag === "option" && node.value.startsWith("chatgpt-oauth:"))
      .map(node => node.value);
    assert.deepEqual(selectableIds.slice(0, 3), [
      "chatgpt-oauth:gpt-6.2-sol",
      "chatgpt-oauth:gpt-6.1-sol",
      "chatgpt-oauth:gpt-6.0-sol"
    ]);
    assertOAuthPolicyCopy(ui.status.textContent);
  });
}

test("SOL chain fallback stays inside exact ChatGPT OAuth identities and rejects lookalikes", async () => {
  for (const sol62 of ["absent", "unselectable"]) {
    const ui = pickerHarness("chat");
    ui.select.dataset.firstSessionModel = "chatgpt-oauth:gpt-6.2-sol,chatgpt-oauth:gpt-6.1-sol";
    ui.sessionStorage.setItem("chat.controlSettings", JSON.stringify({ source: "factory" }));
    const lookalike = oauthRow("gpt-6.2-sol-preview");
    const rows = [
      lookalike,
      apiRow("llmrouter.gemini", "gemini-2.5-pro", { defaultChoice: true }),
      oauthRow("gpt-6.1-sol"),
      localRow("llama3.1")
    ];
    if (sol62 === "unselectable") rows.push(oauthRow("gpt-6.2-sol", { selectable: false, reason: "auth_missing" }));
    const { pending } = await refreshedPicker(ui, rows);
    assert.equal((await pending).ok, true);
    assert.equal(ui.select.value, "chatgpt-oauth:gpt-6.1-sol", sol62);
    assert.deepEqual(choiceButtons(ui.list).slice(0, 2).map(button => button.getAttribute("data-model-id")), [
      "chatgpt-oauth:gpt-6.1-sol",
      "chatgpt-oauth:gpt-6.2-sol-preview"
    ]);
    assertOAuthPolicyCopy(ui.status.textContent);
  }
});

test("both /chat and /settings mount the shared picker on an explicit catalog-status surface", () => {
  for (const [name, template] of [["chat-ui.html", chatTemplate], ["settings.html", settingsTemplate]]) {
    assert.match(template, /<script defer src="\/js\/chat-model-picker\.js\?v=[^"]+"><\/script>/, name + " picker script");
    assert.match(template, /<p\b[^>]*data-model-catalog-status[^>]*role="status"/, name + " live catalog status");
    assert.match(template, /<dialog\b[^>]*id="modelBrowser"/, name + " model browser dialog");
    assert.match(template, /data-model-refresh/, name + " catalog refresh control");
  }
});

for (const surface of ["chat", "settings"]) {
  test(surface + " picker keeps exact OAuth policy copy before and after a successful catalog refresh", async () => {
    const ui = pickerHarness(surface);
    const { pending } = await refreshedPicker(ui);
    assertOAuthPolicyCopy(ui.status.textContent);
    const result = await pending;
    assert.equal(result.ok, true);
    assert.equal(result.oauthCount, 3);
    assertOAuthPolicyCopy(ui.status.textContent);
  });
}

test("picker keeps the OAuth policy visible when the catalog is unavailable", async () => {
  const ui = pickerHarness("chat");
  const picker = createPicker(ui.doc, {
    fetch: async () => ({ ok: false, redirected: false, status: 503, headers: { get: () => null } }),
    storage: ui.storage,
    sessionStorage: ui.sessionStorage,
    autostart: false
  });
  assert.equal((await picker.refresh()).ok, false);
  assert.match(ui.status.textContent, /모델 상태를 확인하지 못했습니다/);
  assertOAuthPolicyCopy(ui.status.textContent);
});

test("picker keeps the OAuth policy visible after terminal catalog authorization or quota states", async () => {
  for (const httpStatus of [401, 403, 429]) {
    const ui = pickerHarness("chat");
    const picker = createPicker(ui.doc, {
      fetch: async () => ({ ok: false, redirected: false, status: httpStatus, headers: { get: () => "application/json" } }),
      storage: ui.storage,
      sessionStorage: ui.sessionStorage,
      autostart: false
    });
    assert.equal((await picker.refresh()).ok, false);
    assertOAuthPolicyCopy(ui.status.textContent);
    assert.equal((await picker.refresh()).status, httpStatus);
    assertOAuthPolicyCopy(ui.status.textContent);
  }
});

test("chat and settings oauth_api labels scope API use without changing the public OAuth-only rule", () => {
  for (const [name, template, marker] of [
    ["chat-ui.html", chatTemplate, 'id="modelSelectionMode"'],
    ["settings.html", settingsTemplate, 'data-preference="modelSelectionMode"']
  ]) {
    const block = selectionModeBlock(template, marker);
    assert.ok(block, name + " model selection mode control");
    const option = block[1].match(/<option\s+value="oauth_api">([^<]+)<\/option>/);
    assert.ok(option, name + " oauth_api option");
    assert.equal(option[1], OAUTH_MODE_LABEL);
  }
});

test("settings mode help separates public ChatGPT OAuth generation from retrieval provider policies", () => {
  const help = settingsTemplate.match(/<p\b[^>]*id="mode-help"[^>]*>([\s\S]*?)<\/p>/);
  assert.ok(help, "settings.html mode help");
  assert.match(help[1], /공개 \/chat의 답변과 보조 LLM 생성은 ChatGPT OAuth만 사용합니다 \(chat\.llm\.authOnly=true\)/);
  assert.match(help[1], /유료 API나 로컬 LLM으로 자동 전환하지 않습니다/);
  assert.match(help[1], /웹 검색, 임베딩, 리랭킹은 각각 설정된 제공자 정책을 따릅니다/);
  assert.match(help[1], /API 사용이 허용된 화면에서는 추가 요금이 발생할 수 있습니다/);
});

test("picker policy copy is generated as one LLM OAuth sentence plus a distinct retrieval-provider sentence", () => {
  const fn = pickerSource.match(/function setCatalogStatus\(message\) \{[\s\S]*?\n    \}/);
  assert.ok(fn, "setCatalogStatus implementation");
  assert.match(fn[0], /ChatGPT OAuth 전용이며 유료 API로 자동 전환하지 않습니다/);
  assert.match(fn[0], /웹 검색, 임베딩, 리랭킹은 각각 설정된 제공자를 사용합니다/);
  const sentences = OAUTH_POLICY.split(". ");
  assert.equal(sentences.length, 2);
  assert.match(sentences[0], /OAuth 전용이며 유료 API로 자동 전환하지 않습니다$/);
  assert.doesNotMatch(sentences[0], /웹 검색|임베딩|리랭킹/);
  assert.match(sentences[1], /^웹 검색, 임베딩, 리랭킹은/);
  assert.doesNotMatch(sentences[1], /ChatGPT OAuth|유료 API/);
});

test("user-facing picker and settings sources contain no positive automatic paid-API fallback claim", () => {
  const files = new Map([
    ["main/resources/templates/chat-ui.html", chatTemplate],
    ["main/resources/templates/settings.html", settingsTemplate],
    ["main/resources/static/js/chat-model-picker.js", pickerSource],
    ["main/resources/static/js/settings-page.js", settingsPageSource],
    ["main/resources/static/js/settings-routing.js", settingsRoutingSource],
    ["main/resources/static/js/chat.js", chatSource],
    ["main/resources/static/js/chat-progress-view.js", progressSource],
    ["main/resources/static/js/chat-trace-dock.js", traceDockSource],
    ["main/resources/static/js/chat-trace-ui.js", traceSource]
  ]);
  const explicitClaims = [
    /유료 API로(?:는)? 자동(?:으로)? 전환(?:합니다|됩니다|한다)/,
    /유료 API 자동 폴백/,
    /automatic(?:ally)? paid[- ]API fallback/i,
    /(?:falls? back|falling back) automatically to (?:a )?paid API/i,
    /paid API fallback is automatic/i
  ];
  for (const [name, source] of files) {
    for (const pattern of explicitClaims) assert.doesNotMatch(source, pattern, name + " positive fallback claim");
    source.split(/\n/).forEach((line, index) => {
      if (!/(?:OAuth|ChatGPT)/i.test(line) || !/(?:유료 API|paid API)/i.test(line)
          || !/(?:자동|automatic|fallback|폴백)/i.test(line)) return;
      const negatedOrScoped = /하지 않습니다|않습니다|never|does not|no automatic/i.test(line)
        || (/허용 화면에서만 API/.test(line) && /공개 \/chat은 OAuth 전용/.test(line));
      assert.ok(negatedOrScoped, name + ":" + (index + 1) + " must not assert automatic paid-API fallback for OAuth");
    });
  }
});

test("trace source labels generation fallback separately from embedding and reranking provider facts", () => {
  for (const pattern of [
    /\["fallbackCount",\s*"생성 대체 횟수"\]/,
    /\["fallbackReason",\s*"생성 대체 사유"\]/,
    /\["embed\.apiLane\.servingProvider",\s*"임베딩 제공자"\]/,
    /\["embed\.apiLane\.fallbackReason",\s*"임베딩 대체 사유"\]/,
    /\["rerank\.chain\.backend",\s*"리랭킹 백엔드"\]/,
    /\["rerank\.api\.disabledReason",\s*"리랭킹 API 비활성 사유"\]/
  ]) assert.match(traceSource, pattern);
  assert.match(traceSource, /OAuth 전용 생성/);
});

test("progress trace copy keeps model fallback, evidence fallback and OAuth transport evidence distinct", () => {
  assert.ok(progressSource.includes("[fallback, '모델 폴백 ' + facts?.fallbackCount + '회', 'bypass']"),
    "generation fallback badge must be labeled as model fallback");
  assert.ok(progressSource.includes("[evidenceFallback, '근거 폴백', 'strike']"),
    "evidence fallback badge must remain a separate evidence lane");
  assert.ok(progressSource.includes("'chat.llm.authOnly': 'OAuth 전용 실행'"),
    "authOnly fact must remain an OAuth execution label");
  assert.ok(progressSource.includes("'chat.llm.rejectedTransports': '전송 전 차단된 비OAuth 호출'"),
    "blocked non-OAuth generation transport evidence must remain explicit");
  assert.doesNotMatch(progressSource, /유료 API|paid API/i);
});

test("trace overview renders OAuth-only generation, search receipts, embedding and reranking as separate policy lanes", () => {
  const text = traceOverview({
    executionTrace: {
      facts: {
        requestedModel: "chatgpt-oauth:gpt-6.2-sol",
        observedModel: "chatgpt-oauth:gpt-6.2-sol",
        observedProvider: "chatgpt-oauth",
        "chat.llm.authOnly": true,
        fallbackCount: 1,
        fallbackReason: "oauth_retry_without_paid_api",
        "embed.apiLane.servingProvider": "local-embedding",
        "embed.apiLane.fallbackReason": "api_disabled",
        "rerank.chain.backend": "local-reranker",
        "rerank.api.disabledReason": "missing_key"
      },
      searches: []
    },
    searchProviders: [
      { provider: "brave", outcome: "OK", returnedCount: 3, afterFilterCount: 2,
        clientAttemptObserved: true, providerReceiptObserved: true },
      { provider: "naver", outcome: "TRUE_ZERO", returnedCount: 0, afterFilterCount: 0,
        clientAttemptObserved: true, providerReceiptObserved: true },
      { provider: "exa", outcome: "SKIPPED", failureReason: "missing_key",
        clientAttemptObserved: false, providerReceiptObserved: false }
    ]
  });
  assert.match(text, /모델: chatgpt-oauth:gpt-6\.2-sol/);
  assert.match(text, /OAuth 전용 생성/);
  assert.match(text, /생성 대체 횟수: 1/);
  assert.match(text, /생성 대체 사유: oauth_retry_without_paid_api/);
  assert.match(text, /임베딩 제공자: local-embedding/);
  assert.match(text, /임베딩 대체 사유: api_disabled/);
  assert.match(text, /리랭킹 백엔드: local-reranker/);
  assert.match(text, /리랭킹 API 비활성 사유: missing_key/);
  assert.match(text, /Brave: OK \(검색 완료\) · 반환 3 · 필터 후 2/);
  assert.match(text, /Naver: TRUE_ZERO \(검색 결과 0건\) · 반환 0 · 필터 후 0/);
  assert.match(text, /Exa: SKIPPED \(검색 키 미설정\)/);
  assert.ok(text.indexOf("생성 대체 사유") < text.indexOf("임베딩 대체 사유"), "generation and embedding fallback labels must not be merged");
  assert.doesNotMatch(text, /유료 API로 자동 전환|automatic paid[- ]API fallback/i);
});

test("trace metadata ingestion admits generation and retrieval fallback facts only as bounded safe values", () => {
  assert.match(traceSource, /for \(const key of \["requestedModel", "observedModel"\]\)/);
  assert.match(traceSource, /facts\?\.\["chat\.llm\.authOnly"\]/);
  assert.match(traceSource, /"fallbackReason", "embed\.apiLane\.servingProvider", "embed\.apiLane\.fallbackReason",\s*\n\s*"rerank\.chain\.backend", "rerank\.api\.disabledReason"/);
  assert.ok(traceSource.includes("/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$/.test(value)"),
    "fallback metadata must use the bounded token shape");
  assert.ok(traceSource.includes("!/^(sk-|AIza|eyJ)/.test(value)"),
    "fallback metadata must reject secret-shaped values");
});

test("settings catalog copy points users to answer trace instead of claiming generation success", () => {
  assert.match(settingsPageSource, /목록 확인은 실제 생성 성공을 뜻하지 않습니다/);
  assert.match(settingsPageSource, /실제 사용 모델은 답변 trace에서 확인합니다/);
  assert.match(settingsTemplate, /연결 관리와 모델 목록 확인은 개인 기본값을 저장하지 않습니다\. 현재 선택과 작성 내용은 유지합니다/);
});
