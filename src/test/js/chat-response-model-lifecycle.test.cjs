const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync("main/resources/static/js/chat.js", "utf8");

// Offline contract test (round12): state.responseModelUsed describes the model
// reported by the CURRENT stream response. A follow-up turn (or resume attach)
// whose response carries no x-model-used header must not inherit the previous
// turn's model on the rail / badge readers (chat.js :6304 :6348 :6492).
// Verbatim from main/resources/static/js/chat.js (extracted by declaration):
//   applyChatResponseHeaders.
// Stubbed: header access, rail writers, session/run identity helpers.

const TOP_LEVEL_BOUNDARY = /\n(?:async\s+)?function\s|\n(?:const|let|var|class)\s|\n(?:if|for|while|switch|try|do)\b/;
function declSource(declRe, name) {
  const decl = declRe.exec(source);
  assert.ok(decl, "chat.js is missing declaration " + name);
  const rest = source.slice(decl.index + 1);
  const next = TOP_LEVEL_BOUNDARY.exec(rest);
  return (next ? rest.slice(0, next.index) : rest).trimEnd() + "\n";
}
const fnSource = name => declSource(new RegExp("\\n(?:async\\s+)?function\\s+" + name + "\\s*\\("), name);

const fakeResponse = headers => ({ headers: { get: n => headers[n] || "" } });

function setup({ storedModel = null } = {}) {
  const observed = { rail: [] };
  const context = {
    console,
    state: { currentSessionId: null, responseModelUsed: storedModel, responseTraceId: null },
    dom: { modelStatus: {}, ragStatus: {}, traceStatus: {} },
    activeSessionId: null,
    activeRunToken: null,
    normalizeSessionIdValue: v => (v == null || v === "" ? null : String(v)),
    responseHeader: (r, name) => r?.headers?.get?.(name) || "",
    safeDebugCockpitDetail: v => v,
    rememberCurrentSessionId() {},
    dispatchBrainStateSignal() {},
    setStatusRailValue(_n, value) { observed.rail.push(value); },
    traceRailLabel: v => v,
    modelStatusRailValue: v => v
  };
  vm.createContext(context);
  vm.runInContext(fnSource("applyChatResponseHeaders"), context);
  return { context, observed };
}

test("a new stream response without x-model-used clears the previous turn's model", () => {
  const { context } = setup({ storedModel: "prev-turn-model" });
  context.applyChatResponseHeaders(fakeResponse({}));
  assert.equal(context.state.responseModelUsed, null,
    "stale reported model must not survive into the next turn");
});

test("a response with x-model-used still records the reported model", () => {
  const { context, observed } = setup({ storedModel: "prev-turn-model" });
  context.applyChatResponseHeaders(fakeResponse({ "x-model-used": "srv-used-model" }));
  assert.equal(context.state.responseModelUsed, "srv-used-model");
  assert.equal(observed.rail.at(-1), "적용 srv-used-model");
});

test("a dash placeholder header counts as unreported and clears state", () => {
  const { context } = setup({ storedModel: "prev-turn-model" });
  context.applyChatResponseHeaders(fakeResponse({ "x-model-used": "-" }));
  assert.equal(context.state.responseModelUsed, null,
    "'-' is a non-report; the previous turn's model must not leak");
});

test("sequential responses: reported then unreported turn ends with null", () => {
  const { context } = setup();
  context.applyChatResponseHeaders(fakeResponse({ "x-model-used": "first-turn-model" }));
  assert.equal(context.state.responseModelUsed, "first-turn-model");
  context.applyChatResponseHeaders(fakeResponse({}));
  assert.equal(context.state.responseModelUsed, null,
    "the unreported follow-up turn must fall back to the selection label");
});
