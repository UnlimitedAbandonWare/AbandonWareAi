const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync("main/resources/static/js/chat.js", "utf8");

// Offline contract test (round11): the top [data-current-model] badge must show
// the model that actually answered once the turn's `final` event reports
// modelUsed (or the earlier x-model-used header populated state.responseModelUsed),
// while still showing the dropdown selection when no used model was reported.
// Verbatim from main/resources/static/js/chat.js (extracted by declaration):
//   renderChatEvent, setCurrentModelBadge, modelStatusRailValue,
//   normalizedAnswerMode, finalAnswerMode, answerModeLabel, answerModeRailText.
// Stubbed: DOM badge/rail, session/run identity, evidence + diagnostic helpers.

const TOP_LEVEL_BOUNDARY = /\n(?:async\s+)?function\s|\n(?:const|let|var|class)\s|\n(?:if|for|while|switch|try|do)\b/;
function declSource(declRe, name) {
  const decl = declRe.exec(source);
  assert.ok(decl, "chat.js is missing declaration " + name);
  const rest = source.slice(decl.index + 1);
  const next = TOP_LEVEL_BOUNDARY.exec(rest);
  return (next ? rest.slice(0, next.index) : rest).trimEnd() + "\n";
}
const fnSource = name => declSource(new RegExp("\\n(?:async\\s+)?function\\s+" + name + "\\s*\\("), name);
const constSource = name => declSource(new RegExp("\\nconst\\s+" + name + "\\s*="), name);

function setup({ selectValue = "sel-pick", storedModel = null, initialBadge = null } = {}) {
  const observed = { rail: [], badgeSets: [] };
  const badge = {
    textContent: initialBadge ?? selectValue,
    title: "",
    attrs: {},
    setAttribute(name, value) { this.attrs[name] = String(value); }
  };
  const context = {
    window: {},
    console,
    WeakMap,
    Map,
    assistantReasoningStates: new WeakMap(),
    state: { currentSessionId: 42, responseModelUsed: storedModel, responseTraceId: null },
    dom: {
      modelSelect: { value: selectValue },
      modelStatus: {},
      chatMessages: {},
      streamStatus: {},
      currentModelBadge: badge
    },
    isAssistantStreamStopped: () => false,
    recordChatTransitionDebug() {},
    clearAssistantPendingPlaceholder() {},
    sessionIdFromPayload: payload => payload?.sessionId ?? null,
    rememberCurrentSessionId() {},
    dispatchBrainStateSignal() {},
    stripAssistantReasoningBlocks: text => text,
    renderAssistantFinalAnswer() {},
    scrollChatToBottom() {},
    reflectAssistantModelFallback() {},
    setStatusRailValue(node, value) { observed.rail.push(value); },
    renderExecutionModeReceipt() {},
    suppressDirectLiteralDiagnostics: () => false,
    suppressCompactExternalProofDiagnostics: () => false,
    suppressLocalUiModeDiagnostics: () => false,
    shouldSuppressMessageDiagnostics: () => false,
    updateOrchestrationSignalBar() {},
    resetCurrentTurnHealthOverlay() {},
    selectPrimaryDiagnostic: () => null,
    renderPrimaryDiagnostic() {},
    currentTurnHealthOverlay: null,
    upsertAnswerModeBadge() {},
    persistAnswerModeBadge() {},
    upsertSessionModeBadgeInList() {},
    renderEvidenceRail() {},
    renderFallbackEvidenceDiagnostic() {},
    renderGoogleSearchRescue() {},
    setCoreStatus() {},
    strictBackendSessionId: () => null,
    refreshSessionList: async () => true,
    sessionTraceLabel: () => "trace",
    sameActiveRunIdentity: () => false,
    classifyChatFailure: meta => meta,
    chatFailureError: meta => Object.assign(new Error("typed failure"), { chatFailure: meta }),
    UNKNOWN_ANSWER_MODES: new Set(["unknown", "none", "null", "undefined", "-"])
  };
  vm.createContext(context);
  for (const src of [
    constSource("normalizedAnswerMode"),
    constSource("finalAnswerMode"),
    constSource("answerModeLabel"),
    constSource("answerModeRailText"),
    constSource("modelStatusRailValue"),
    fnSource("setCurrentModelBadge"),
    fnSource("renderChatEvent")
  ]) vm.runInContext(src, context);
  const assistant = { dataset: {}, parentElement: null };
  return { context, observed, badge, assistant };
}

test("a reported modelUsed replaces the selection echo on the top badge", () => {
  const { context, observed, badge, assistant } = setup();
  context.renderChatEvent({ type: "final", sessionId: 42, data: "synthetic answer", modelUsed: "srv-used-model", evidence: [] }, assistant, "final");
  assert.equal(badge.textContent, "srv-used-model", "badge must show the model that answered");
  assert.equal(badge.attrs["aria-label"], "Current model: srv-used-model");
  assert.equal(observed.rail.at(-1), "적용 srv-used-model");
});

test("an unreported turn keeps the selection label on the badge", () => {
  const { context, observed, badge, assistant } = setup();
  context.renderChatEvent({ type: "final", sessionId: 42, data: "synthetic answer", evidence: [] }, assistant, "final");
  assert.equal(badge.textContent, "sel-pick", "no reported model means the badge stays the selection");
  assert.equal(observed.rail.at(-1), "요청 sel-pick");
});

test("a model reported only via the response header still reaches the badge", () => {
  const { context, observed, badge, assistant } = setup({ storedModel: "hdr-used-model" });
  context.renderChatEvent({ type: "final", sessionId: 42, data: "synthetic answer", evidence: [] }, assistant, "final");
  assert.equal(badge.textContent, "hdr-used-model");
  assert.equal(observed.rail.at(-1), "적용 hdr-used-model");
});

test("a UI-mode marker resolves to the local selection instead of the raw marker", () => {
  const { context, badge, assistant } = setup({ selectValue: "local-llama", initialBadge: "stale-badge" });
  context.renderChatEvent({ type: "final", sessionId: 42, data: "synthetic answer", modelUsed: "ui-mode:local:evidence", evidence: [] }, assistant, "final");
  assert.equal(badge.textContent, "local-llama", "marker must resolve through the same rail mapping");
});
