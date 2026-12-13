import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = fs.readFileSync(new URL("../src/app/chat/page.js", import.meta.url), "utf8");

function activeFunction(name) {
  const pattern = new RegExp(`^( *)(?:async )?function ${name}\\(`, "m");
  const start = pattern.exec(source);
  assert.ok(start, `missing active function ${name}`);
  const tail = source.slice(start.index);
  const end = new RegExp(`^${start[1]}}\\r?$`, "m").exec(tail);
  assert.ok(end, `missing end of ${name}`);
  return tail.slice(0, end.index + end[0].length);
}

function fixture(frames, cancelResult) {
  let status = "idle";
  let messages = [];
  let readerCancelled = false;
  let readerReleased = false;
  let cancel;
  let signal;
  let receivedAllFrames;
  const framesApplied = new Promise((resolve) => { receivedAllFrames = resolve; });
  let chunkIndex = 0;
  const context = vm.createContext({
    AbortController, TextDecoder, Response, Set,
    activeStreamRef: { current: null }, pendingHistoryRef: { current: null },
    canSend: true, draft: "A synthetic question", requestId: () => "req-1", sessionId: "7",
    mode: "balanced", useRag: true, useWebSearch: false,
    setDraft() {}, setRequest() {}, setEvidence() {}, setSessionId() {},
    setMessages(update) { messages = update(messages); },
    setModelUsed() {}, setRagUsed() {}, setStreamActive() {}, refreshSessions() {},
    setStatus(value) { status = typeof value === "function" ? value(status) : value; },
    async fetch(url, options) {
      if (url === "/api/chat/cancel") {
        cancel = JSON.parse(options.body);
        return Response.json(cancelResult, { status: cancelResult?.status || 200 });
      }
      signal = options.signal;
      return {
        ok: true,
        headers: new Headers(),
        body: { getReader: () => ({
          async cancel() { readerCancelled = true; },
          releaseLock() { readerReleased = true; },
          async read() {
            if (chunkIndex < frames.length) return { value: new TextEncoder().encode(frames[chunkIndex++]) };
            receivedAllFrames();
            if (cancelResult === undefined) return { done: true };
            if (signal.aborted) throw signal.reason;
            return new Promise((_, reject) => signal.addEventListener("abort", () => reject(signal.reason), { once: true }));
          }
        }) }
      };
    }
  });
  vm.runInContext([
    "const TERMINAL_EVENTS = new Set(['final', 'error', 'stream_failed']);",
    ...["parseSseFrames", "eventFromFrame", "applyStreamEvent", "sendMessage", "stopStream"].map(activeFunction)
  ].join("\n"), context);
  return {
    context, framesApplied, status: () => status, cancel: () => cancel,
    messages: () => messages, readerClosed: () => readerCancelled && readerReleased
  };
}

test("EOF before a terminal frame is interrupted even after a token", async () => {
  const state = fixture(['event: token\ndata: {"type":"token","data":"partial"}\n\n']);
  await state.context.sendMessage();
  assert.equal(state.status(), "stream_interrupted");
});

test("a valid final completes and a failed or malformed terminal stays a failure", async () => {
  for (const [frame, expected] of [
    ['event: final\ndata: {"type":"final","sessionId":7,"ragUsed":true}\n\n', "done"],
    ['event: final\ndata: {"type":"final","sessionId":7,"ragUsed":false}\n\nevent: status\ndata: finishing\n\n', "done"],
    ['event: stream_failed\ndata: {"type":"stream_failed","code":"transport_error"}\n\n', "transport_error"],
    ['event: final\ndata: {}\n\n', "malformed_terminal_event"],
    ['event: final\ndata: {broken\n\n', "malformed_terminal_event"]
  ]) {
    const state = fixture([frame]);
    await state.context.sendMessage();
    assert.equal(state.status(), expected);
  }
});

test("final commits the approved answer and releases an open reader without applying late frames", async () => {
  const state = fixture([
    'event: token\ndata: {"type":"token","data":"draft"}\n\n'
      + 'event: final\ndata: {"type":"final","ragUsed":true,"sessionId":7,"data":"approved"}\n\n'
      + 'event: token\ndata: {"type":"token","data":"late"}\n\n'
  ], { cancelled: true });
  const sending = state.context.sendMessage();
  const finished = await Promise.race([
    sending.then(() => true),
    state.framesApplied.then(() => false)
  ]);
  if (!finished) state.context.activeStreamRef.current.controller.abort();
  await sending;
  assert.equal(finished, true);
  assert.equal(state.context.activeStreamRef.current, null);
  assert.equal(state.readerClosed(), true);
  assert.equal(state.messages().at(-1).content, "approved");
});

test("Stop uses only the streamed run identity and requires affirmative cancellation", async () => {
  const active = 'event: session\ndata: {"type":"session","sessionId":42,"runToken":"fixture-run"}\n\n';
  for (const [frames, reply, expected, expectedCancel] of [
    [[active], { cancelled: true }, "cancelled", { sessionId: "42", runToken: "fixture-run" }],
    [[active], { cancelled: false }, "local_stop", { sessionId: "42", runToken: "fixture-run" }],
    [[active], { status: 400, cancelled: true }, "local_stop", { sessionId: "42", runToken: "fixture-run" }],
    [[], { cancelled: true }, "local_stop", undefined]
  ]) {
    const state = fixture(frames, reply);
    const sending = state.context.sendMessage();
    await state.framesApplied;
    await state.context.stopStream();
    await sending;
    assert.deepEqual(state.cancel(), expectedCancel);
    assert.equal(state.status(), expected);
  }
});

function historyFixture() {
  let state = { sessionId: "1", messages: [], evidence: [] };
  const pending = new Map();
  const context = vm.createContext({
    AbortController,
    activeStreamRef: { current: null }, pendingHistoryRef: { current: null },
    setHistoryActive() {},
    setStatus(status) { state.status = status; },
    setSessionId(id) { state.sessionId = id; },
    setMessages(messages) { state.messages = messages; },
    setEvidence(evidence) { state.evidence = evidence; },
    setRequest() {}, setModelUsed() {}, setRagUsed() {},
    fetch(url, { signal }) {
      return new Promise((resolve) => pending.set(url, { signal, resolve }));
    }
  });
  vm.runInContext(activeFunction("openSession"), context);
  return { context, pending, state: () => JSON.parse(JSON.stringify(state)) };
}

test("history keeps reused evidence markers attached to their distinct restored answers", async () => {
  const browser = historyFixture();
  const request = browser.context.openSession(7);
  browser.pending.get("/api/chat/sessions/7").resolve(Response.json({
    id: 7,
    messages: [
      { turnId: 8, role: "assistant", content: "First", evidence: [{ marker: "W1", title: "First source" }] },
      { turnId: 9, role: "assistant", content: "Second", evidence: [{ marker: "W1", title: "Second source" }] },
      { role: "system", content: "system metadata" }
    ]
  }));
  await request;
  const state = browser.state();
  assert.deepEqual(state.messages.map((message) => message.evidence[0].title), ["First source", "Second source"]);
  assert.notEqual(state.messages[0].id, state.messages[1].id);
  assert.equal(state.sessionId, "7");
  assert.equal(state.status, "history_loaded");
});

test("late or mismatched session detail cannot replace the active history", async () => {
  const browser = historyFixture();
  const old = browser.context.openSession(7);
  const current = browser.context.openSession(8);
  assert.equal(browser.pending.get("/api/chat/sessions/7").signal.aborted, true);
  browser.pending.get("/api/chat/sessions/8").resolve(Response.json({ id: 8, messages: [] }));
  await current;
  browser.pending.get("/api/chat/sessions/7").resolve(Response.json({ id: 7, messages: [] }));
  await old;
  assert.equal(browser.state().sessionId, "8");

  const mismatch = browser.context.openSession(9);
  browser.pending.get("/api/chat/sessions/9").resolve(Response.json({ id: 7, messages: [] }));
  await mismatch;
  assert.equal(browser.state().sessionId, "8");
  assert.equal(browser.state().status, "history_unavailable");
});
