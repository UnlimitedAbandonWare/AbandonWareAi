"use strict";

const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const { readFileSync } = require("node:fs");
const { resolve } = require("node:path");

const lab = resolve(__dirname, "../../../main/resources/static/assets/chat-lab/observatory");
const script = resolve(lab, "observatory.js");
const html = readFileSync(resolve(lab, "index.html"), "utf8");
const css = readFileSync(resolve(lab, "observatory.css"), "utf8");
const source = readFileSync(script, "utf8");
const tests = [];
const check = (name, run) => tests.push({ name, run });
let app;

function frame(type, data = {}) {
  return "event: " + type + "\r\ndata: " + JSON.stringify({ ...data, type }) + "\r\n\r\n";
}

function sseResponse(text, options = {}) {
  const bytes = new TextEncoder().encode(text);
  return new Response(new ReadableStream({
    start(controller) {
      for (let start = 0; start < bytes.length; start += 3) controller.enqueue(bytes.slice(start, start + 3));
      controller.close();
    }
  }), { headers: { "Content-Type": "text/event-stream; charset=utf-8" }, ...options });
}

function testNode(type = 1, text = "") {
  return {
    nodeType: type,
    nodes: [],
    append(...nodes) { this.nodes.push(...nodes); },
    replaceChildren(...nodes) { this.nodes = nodes; text = ""; },
    querySelectorAll() { return []; },
    get textContent() { return text + this.nodes.map(node => node.textContent).join(""); },
    set textContent(value) { this.nodes = []; text = value; },
    set innerHTML(_value) { throw new Error("Unsafe HTML sink called"); }
  };
}

const testDoc = {
  createElement: () => testNode(),
  createDocumentFragment: () => testNode(11),
  createTextNode: value => testNode(3, value)
};
const testTarget = () => Object.assign(testNode(), { ownerDocument: testDoc });

check("passes node --check and loads as a CommonJS testable module", () => {
  const syntax = spawnSync(process.execPath, ["--check", script], { encoding: "utf8" });
  assert.equal(syntax.status, 0, syntax.stderr);
  app = require(script);
});

check("declares only local assets and direct chat navigation", () => {
  assert.doesNotMatch(html, /https?:\/\/|<iframe\b|\bsrcdoc=/i);
  const references = [...html.matchAll(/\b(?:href|src)="([^"]+)"/g)].map(match => match[1]);
  assert.deepEqual(references, [
    "./observatory.css", "/js/vendor/chat/marked-18.0.14.min.js",
    "/js/vendor/chat/dompurify-3.4.15.min.js", "/js/vendor/chat/katex-0.18.7.min.js",
    "./observatory.js", "/chat", "?demo=1"
  ]);
  assert.match(html, /<dialog[^>]+id="palette"/);
});

check("provides three themes with fallback tokens, bounded tracks and touch targets", () => {
  for (const theme of ["Atelier Paper", "Obsidian Blueprint", "High-Contrast Ink"]) assert.ok(html.includes(theme));
  assert.match(css, /#fbf5e8/);
  assert.match(css, /light-dark\(oklch\(/);
  assert.match(css, /@media \(max-width: 960px\)/);
  assert.match(css, /minmax\(0, 1fr\)/);
  assert.match(css, /min-inline-size: 44px;\s*min-block-size: 44px/);
  assert.match(html, /aria-controls="observatory-drawer"/);
});

check("gates streaming animation on reduced-motion preference", () => {
  assert.match(css, /@media \(prefers-reduced-motion: no-preference\) \{\s*\.new-token/);
  assert.equal([...css.matchAll(/animation:/g)].length, 1);
});

check("opens deterministic demo playback only for demo=1", () => {
  assert.equal(app.isDemoMode("?demo=1&other=2"), true);
  for (const query of ["", "?demo=0", "?demo=true", "?notdemo=1"]) assert.equal(app.isDemoMode(query), false);
  assert.match(app.DEMO.question, /[가-힣]/);
  assert.ok(app.DEMO.answer.includes("```js"));
  assert.match(app.DEMO.answer, /\$\$.*\\frac.*\$\$/);
  assert.ok(app.DEMO.evidence.length >= 4);
});

check("plays Korean answer, stages and evidence through the same event shape as live chat", async () => {
  const once = [];
  const twice = [];
  await app.playDemo(event => once.push(event), async () => {});
  await app.playDemo(event => twice.push(event), async () => {});
  assert.deepEqual(once, twice);
  assert.deepEqual(once.filter(event => event.type === "status").map(event => event.statusSignal.phase),
    ["route", "context", "retrieve", "evidence", "answer", "recover"]);
  assert.deepEqual([...html.matchAll(/data-stage="([^"]+)"/g)].map(match => match[1]), app.STAGES);
  assert.equal(once.filter(event => event.type === "token").map(event => event.data).join(""), app.DEMO.answer);
  assert.deepEqual(once.find(event => event.type === "evidence").evidence, app.DEMO.evidence);
  assert.equal(once.at(-1).type, "final");
});

check("makes a same-origin chat POST with stable payload and CSRF precedence", () => {
  const request = app.chatRequest("질문", { token: "synthetic", header: "X-CSRF-TOKEN", cookie: "XSRF-TOKEN=unused" });
  assert.equal(request.method, "POST");
  assert.equal(request.credentials, "same-origin");
  assert.equal(request.headers.Accept, "text/event-stream");
  assert.equal(request.headers["X-CSRF-TOKEN"], "synthetic");
  assert.equal(request.headers["X-XSRF-TOKEN"], undefined);
  assert.deepEqual(JSON.parse(request.body), {
    message: "질문", question: "질문", useRag: true, useWebSearch: true, searchMode: "AUTO", executionMode: "AUTO"
  });
  assert.equal(app.chatRequest("q", { cookie: "demo=1; XSRF-TOKEN=a%2Bb" }).headers["X-XSRF-TOKEN"], "a+b");
  assert.equal(app.chatRequest("q", { cookie: "XSRF-TOKEN=%ff" }).headers["X-XSRF-TOKEN"], undefined);
});

check("parses mixed line endings, comments, and fragmented multi-line SSE frames", () => {
  const seen = [];
  const reader = app.createSseParser(event => seen.push(event));
  for (const chunk of [": heartbeat\r", "\nevent: status\r\n", "data: a\ndata", ": b\r\r", "data: c\n\n"]) reader.push(chunk);
  reader.finish();
  assert.deepEqual(seen, [{ type: "status", data: "a\nb" }, { type: "message", data: "c" }]);
});

check("reads real chat event shapes from byte-fragmented SSE and stops at final", async () => {
  const events = [];
  const signal = new AbortController().signal;
  const fetcher = async (url, request) => {
    assert.equal(url, "/api/chat/stream");
    assert.equal(request.signal, signal);
    assert.equal(request.method, "POST");
    return sseResponse(frame("status", { statusSignal: { phase: "route" } })
      + frame("token", { data: "채광" })
      + frame("evidence", { evidence: [{ title: "도면" }] })
      + frame("final", { data: "채광 설계", modelUsed: "fixture model" })
      + frame("token", { data: "late frame" }));
  };
  await app.streamLive(fetcher, app.chatRequest("질문"), signal, event => events.push(event));
  assert.deepEqual(events.map(event => event.type), ["status", "token", "evidence", "final"]);
  assert.equal(events[1].data, "채광");
  assert.equal(events.at(-1).data, "채광 설계");
});

check("rejects premature EOF, HTTP errors and HTML replies", async () => {
  const request = app.chatRequest("q");
  const signal = new AbortController().signal;
  const observe = () => {};
  await assert.rejects(app.streamLive(async () => sseResponse(frame("token", { data: "partial" })), request, signal, observe),
    /before the final answer/);
  await assert.rejects(app.streamLive(async () => new Response("denied", { status: 403 }), request, signal, observe),
    /HTTP 403/);
  await assert.rejects(app.streamLive(async () => new Response("<html>login</html>"), request, signal, observe),
    /did not return a chat stream/);
});

check("rejects malformed terminal envelopes and withholds server error payload text", async () => {
  const request = app.chatRequest("q");
  const signal = new AbortController().signal;
  const observe = () => assert.fail("Unsafe terminal event reached the renderer");
  await assert.rejects(app.streamLive(async () => sseResponse("event: final\ndata: invalid\n\n"), request, signal, observe),
    /invalid terminal/);
  await assert.rejects(app.streamLive(async () => sseResponse("event: final\ndata: {\"type\":\"token\"}\n\n"),
    request, signal, observe), /conflicting terminal/);
  await assert.rejects(app.streamLive(async () => sseResponse(frame("error", { data: "private payload" })),
    request, signal, observe), error => !error.message.includes("private payload"));
});

check("renders hostile markup as literal text when either vendor is unavailable", () => {
  const attack = "<img src=x onerror=alert(1)><svg onload=alert(2)></svg>[bad](javascript:alert(3))";
  for (const vendors of [{}, { marked: { parse: () => attack } }, { DOMPurify: { sanitize: () => attack } }]) {
    const target = testTarget();
    app.renderAnswer(target, attack, vendors);
    assert.equal(target.nodes.length, 1);
    assert.equal(target.nodes[0].className, "plain-text");
    assert.equal(target.textContent, attack);
  }
});

check("inserts only a sanitized DOM fragment and confines math capabilities", () => {
  const target = testTarget();
  const attack = "<img src=x onerror=alert(1)>";
  const safe = testDoc.createDocumentFragment();
  safe.append(testDoc.createTextNode("safe text"));
  app.renderAnswer(target, attack, {
    marked: { parse: value => value },
    DOMPurify: {
      sanitize(value, config) {
        assert.equal(value, attack);
        assert.equal(config.RETURN_DOM_FRAGMENT, true);
        assert.equal(config.ALLOW_DATA_ATTR, false);
        assert.deepEqual(config.ALLOWED_ATTR, []);
        assert.ok(!config.ALLOWED_TAGS.includes("script"));
        return safe;
      }
    }
  });
  assert.deepEqual(target.nodes, [safe]);
  assert.doesNotMatch(source, /\.(?:innerHTML|outerHTML)\s*=|insertAdjacentHTML\s*\(/);
  assert.match(source, /trust: false/);
});

check("preserves TeX escapes through Markdown and quotes math markup as text", () => {
  const formula = String.raw`$$R = 100\% < 101\%$$`;
  class Marked {
    constructor({ extensions }) { [this.math] = extensions; }
    parse(text, options) {
      assert.equal(options.async, false);
      assert.equal(this.math.level, "inline");
      assert.equal(this.math.start("math " + text), 5);
      assert.equal(this.math.tokenizer("ordinary text"), undefined);
      return this.math.renderer(this.math.tokenizer(text));
    }
  }
  assert.equal(app.parseMarkdown({ Marked }, formula), String.raw`$$R = 100\% &lt; 101\%$$`);
});

check("colors code as DOM text and leaves embedded tags inert", () => {
  const code = testTarget();
  const value = 'const x = "<img onerror=bad()>"; // <svg>';
  code.textContent = value;
  app.colorCode(code, testDoc);
  assert.equal(code.textContent, value);
  assert.deepEqual(code.nodes[0].nodes.filter(node => node.className).map(node => node.className),
    ["token-keyword", "token-string", "token-comment"]);
});

check("filters nested and partial reasoning tags from streamed public answer text", () => {
  assert.equal(app.publicAnswer("안녕<think>private<analysis>nested</analysis>still private</think>하세요"), "안녕하세요");
  assert.equal(app.publicAnswer("visible<thin", true), "visible");
  assert.equal(app.publicAnswer("visible<think>partial private", true), "visible");
});

async function main() {
  let passed = 0;
  for (const { name, run } of tests) {
    try {
      await run();
      passed++;
    } catch (error) {
      console.error("FAIL " + name + "\n" + error.message);
    }
  }
  const count = passed + "/" + tests.length;
  if (passed === tests.length) console.log("PASS " + count + " Observatory checks");
  else {
    console.error("FAIL " + count + " Observatory checks");
    process.exitCode = 1;
  }
}

void main();
