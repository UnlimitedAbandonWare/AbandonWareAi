"use strict";

const STAGES = ["route", "context", "retrieve", "evidence", "answer", "recover"];
const OBSERVED_STAGE = new Map(Object.entries({
  route: "route", routing: "route", model_selection: "route",
  context: "context", context_ready: "context", understanding: "context",
  plan: "route", retrieve: "retrieve", retrieval: "retrieve", search: "retrieve", web: "retrieve",
  evidence: "evidence", answer: "answer", generation: "answer",
  recover: "recover", recovery: "recover", fallback: "recover", retry: "recover"
}));

const STAGE_META = {
  route: {
    title: "Route matrix",
    copy: "The request is classified, bounded, and assigned to a model route before retrieval starts."
  },
  context: {
    title: "Context lathe",
    copy: "Conversation context is shaped into a compact working set without exposing hidden reasoning."
  },
  retrieve: {
    title: "RAG retrieval lattice",
    copy: "The retrieval plane scans indexed evidence and web-search candidates under the same-origin stream contract."
  },
  evidence: {
    title: "Evidence interferometer",
    copy: "Citation and reference signals are aligned before the answer is allowed to stabilize."
  },
  answer: {
    title: "Answer forge",
    copy: "Visible tokens are streamed into the public answer while reasoning payloads remain filtered out."
  },
  recover: {
    title: "Recovery loop",
    copy: "Fallback and recovery signals remain visible as telemetry instead of silently rewriting the run."
  }
};

const DEMO = {
  question: "RAG와 OAuth 게이트를 하나의 스트리밍 응답 관측소로 설계하면 무엇을 먼저 계측해야 할까요?",
  answer: String.raw`### 관측소는 먼저 지연보다 경계를 계측합니다

스트리밍 응답에서는 모델이 빠르게 말하기 시작하는 것보다 **어느 게이트를 통과했는지**가 더 중요합니다. OAuth 게이트는 same-origin 쿠키와 CSRF 헤더 존재 여부만 노출하고, RAG 게이트는 검색 시작·근거 고정·답변 생성의 세 지점으로 나눕니다. [1][2]

**첫 계측 순서는 다음처럼 고정합니다.** 라우트 결정 시간, 검색 이벤트 수, 근거 개수, 첫 토큰까지의 시간, 마지막 토큰까지의 시간을 분리합니다. [3]

${"```"}js
const boundaryLatency = firstTokenAt - routeCompletedAt;
const retrievalDensity = evidenceCount / Math.max(1, retrievalEvents);
${"```"}

근거 밀도는 아래 비율로 기록하면 회차별 비교가 쉬워집니다. [4]

$$D = \frac{n_{\mathrm{evidence}}}{n_{\mathrm{retrieval}}} \times 100\%$$

마지막으로 recovery 단계를 실패가 아니라 별도 계측 레인으로 둡니다. 그래야 품질 회귀와 전송 장애가 한 지표에 섞이지 않습니다.`,
  evidence: [
    { title: "SSE 경계와 same-origin 전송 계약", kind: "citation", source: "Foundry transport notebook" },
    { title: "CSRF 헤더 존재 여부만 노출하는 게이트 규칙", kind: "citation", source: "OAuth surface memo" },
    { title: "검색 이벤트와 근거 고정 지점", kind: "citation", source: "RAG timing ledger" },
    { title: "근거 밀도 비교식", kind: "citation", source: "Telemetry formula card" },
    { title: "recovery 레인 분리 원칙", kind: "reference", source: "Operations observability note" }
  ]
};

const INSTRUMENTS = {
  rag: {
    title: "RAG lattice",
    copy: "Retrieval heat, evidence count, and citation geometry are treated as calibrated instrument readings rather than decorative badges.",
    specs: [
      "retrieve and evidence phases pulse independently",
      "citation rows are inserted with textContent only",
      "evidence counts remain visible after the stream closes"
    ]
  },
  oauth: {
    title: "OAuth gate",
    copy: "The gate reports only transport posture: same-origin credentials and whether a CSRF header source is present. Secret values never enter the page.",
    specs: [
      "same-origin fetch credentials on every live request",
      "CSRF meta tag takes precedence over the XSRF cookie",
      "no bearer tokens, key material, or raw cookies are rendered"
    ]
  },
  render: {
    title: "Render core",
    copy: "Markdown, math, code, and streaming tokens pass through local vendor libraries and a reduced-motion budget before they reach the answer surface.",
    specs: [
      "DOMPurify returns a DOM fragment, never an HTML string sink",
      "KaTeX rendering uses trust:false with MathML output",
      "canvas motion pauses when reduced motion is requested"
    ]
  }
};

function isDemoMode(search) {
  return new URLSearchParams(search).get("demo") === "1";
}

function createSseParser(onEvent) {
  let buffer = "";
  let type = "message";
  let data = [];
  let size = 0;
  let stopped = false;

  function line(value) {
    if (!value) {
      const event = { type, data: data.join("\n") };
      stopped = data.length > 0 && onEvent(event) === false;
      type = "message";
      data = [];
      size = 0;
      return;
    }
    if (value.startsWith(":")) return;
    const colon = value.indexOf(":");
    const field = colon < 0 ? value : value.slice(0, colon);
    const content = colon < 0 ? "" : value.slice(colon + 1).replace(/^ /, "");
    if (field === "event") type = content || "message";
    if (field === "data") {
      size += content.length + 1;
      if (size > 2_000_000) throw new Error("The stream sent an oversized event.");
      data.push(content);
    }
  }

  return {
    push(chunk) {
      if (stopped) return;
      buffer += chunk;
      let start = 0;
      for (let index = 0; index < buffer.length && !stopped; index++) {
        const character = buffer[index];
        if (character !== "\r" && character !== "\n") continue;
        if (character === "\r" && index === buffer.length - 1) break;
        line(buffer.slice(start, index));
        if (character === "\r" && buffer[index + 1] === "\n") index++;
        start = index + 1;
      }
      buffer = buffer.slice(start);
      if (buffer.length > 2_000_000) throw new Error("The stream sent an oversized line.");
    },
    finish() {
      if (!stopped && buffer.endsWith("\r")) line(buffer.slice(0, -1));
    }
  };
}

function chatRequest(question, { token, header, cookie = "", requestId } = {}) {
  const headers = { "Content-Type": "application/json", Accept: "text/event-stream" };
  const xsrf = cookie.match(/(?:^|;\s*)XSRF-TOKEN=([^;]+)/)?.[1];
  if (token) headers[header || "X-CSRF-TOKEN"] = token;
  else if (xsrf) {
    try { headers["X-XSRF-TOKEN"] = decodeURIComponent(xsrf); } catch { }
  }
  if (requestId) headers["X-Request-Id"] = requestId;
  return {
    method: "POST",
    credentials: "same-origin",
    headers,
    body: JSON.stringify({
      message: question, question, useRag: true, useWebSearch: true,
      searchMode: "AUTO", executionMode: "AUTO"
    })
  };
}

function decodeEvent(event) {
  const terminal = new Set(["final", "error", "stream_failed"]);
  let payload;
  try { payload = JSON.parse(event.data); } catch {
    if (terminal.has(event.type)) throw new Error("The stream sent an invalid terminal event.");
    return event.type === "token" ? { type: "token", data: event.data } : null;
  }
  if (typeof payload === "string" && event.type === "token") return { type: "token", data: payload };
  const type = payload?.type || event.type;
  if (event.type !== "message" && type !== event.type
    && (terminal.has(type) || terminal.has(event.type))) {
    throw new Error("The stream sent conflicting terminal events.");
  }
  return payload && typeof payload === "object" ? { ...payload, type } : null;
}

async function streamLive(fetcher, request, signal, onEvent) {
  const response = await fetcher("/api/chat/stream", { ...request, signal });
  if (!response.ok || response.redirected || !response.body
    || !/^text\/event-stream(?:\s*;|$)/i.test(response.headers.get("Content-Type") || "")) {
    await response.body?.cancel().catch(() => {});
    throw new Error(response.ok ? "The server did not return a chat stream." : "Chat request failed (HTTP " + response.status + ").");
  }

  let finished = false;
  const parser = createSseParser(event => {
    const payload = decodeEvent(event);
    if (!payload) return;
    if (payload.type === "error" || payload.type === "stream_failed") {
      throw new Error("The server could not finish this answer.");
    }
    if (payload.type === "status" && payload.statusSignal?.cancelled === true) {
      throw new Error("The server cancelled this run.");
    }
    onEvent(payload);
    finished = payload.type === "final";
    return !finished;
  });
  const decoder = new TextDecoder();
  const reader = response.body.getReader();
  try {
    while (!finished) {
      const { value, done } = await reader.read();
      if (done) break;
      parser.push(decoder.decode(value, { stream: true }));
    }
    if (!finished) {
      parser.push(decoder.decode());
      parser.finish();
    }
    if (!finished) throw new Error("The stream ended before the final answer.");
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

async function playDemo(onEvent, wait) {
  for (const stage of STAGES) {
    await wait(stage === "recover" ? 200 : 130);
    onEvent({ type: "status", statusSignal: { phase: stage } });
    if (stage === "evidence") onEvent({ type: "evidence", evidence: DEMO.evidence });
    if (stage !== "answer") continue;
    for (const chunk of DEMO.answer.match(/(?:\S+\s*){1,2}/g)) {
      await wait(38);
      onEvent({ type: "token", data: chunk });
    }
  }
  onEvent({ type: "final", data: DEMO.answer, evidence: DEMO.evidence, modelUsed: "Demo fixture" });
}

function publicAnswer(text, streaming = false) {
  const hidden = /<(\/?)(think|thinking|reasoning|analysis)\s*>/gi;
  const hiddenTags = [];
  let visible = "";
  let cursor = 0;
  for (const tag of text.matchAll(hidden)) {
    if (!hiddenTags.length) visible += text.slice(cursor, tag.index);
    const name = tag[2].toLowerCase();
    if (!tag[1]) hiddenTags.push(name);
    else if (hiddenTags.at(-1) === name) hiddenTags.pop();
    cursor = tag.index + tag[0].length;
  }
  if (!hiddenTags.length) visible += text.slice(cursor);
  return streaming ? visible.replace(/<\/?[a-z]*$/i, "") : visible;
}

function parseMarkdown(marked, answer) {
  const options = { async: false };
  if (typeof marked.Marked !== "function") return marked.parse(answer, options);
  const math = {
    name: "foundryMath",
    level: "inline",
    start: source => source.indexOf("$"),
    tokenizer(source) {
      const match = /^(?:\$\$[\s\S]+?\$\$|\$[^\n$]+\$)/.exec(source);
      if (match) return { type: "foundryMath", raw: match[0] };
    },
    renderer(token) {
      return token.raw.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    }
  };
  return new marked.Marked({ extensions: [math] }).parse(answer, options);
}

function renderAnswer(target, raw, { marked, DOMPurify, katex }) {
  const doc = target.ownerDocument;
  const answer = publicAnswer(raw);
  if (typeof marked?.parse === "function" && typeof DOMPurify?.sanitize === "function") {
    try {
      const fragment = DOMPurify.sanitize(parseMarkdown(marked, answer), {
        RETURN_DOM_FRAGMENT: true,
        ALLOWED_TAGS: ["p", "br", "h1", "h2", "h3", "h4", "strong", "em", "del",
          "ul", "ol", "li", "blockquote", "pre", "code", "hr", "table", "thead", "tbody", "tr", "td", "th"],
        ALLOWED_ATTR: [], ALLOW_DATA_ATTR: false, ALLOW_ARIA_ATTR: false
      });
      if (fragment?.nodeType === 11) {
        fragment.querySelectorAll("pre code").forEach(code => colorCode(code, doc));
        decorateMath(fragment, doc, katex);
        target.replaceChildren(fragment);
        return;
      }
    } catch { }
  }
  const fallback = doc.createElement("p");
  fallback.className = "plain-text";
  fallback.textContent = answer;
  target.replaceChildren(fallback);
}

function colorCode(code, doc) {
  const source = code.textContent;
  const tokens = /\/\/[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\b(?:const|let|return|function|if|for|await|async|import|true|false|null)\b|\b\d+(?:\.\d+)?\b/g;
  const fragment = doc.createDocumentFragment();
  let cursor = 0;
  for (const match of source.matchAll(tokens)) {
    fragment.append(doc.createTextNode(source.slice(cursor, match.index)));
    const value = match[0];
    const kind = value.startsWith("//") ? "comment" : /^["'`]/.test(value) ? "string" : /^\d/.test(value) ? "number" : "keyword";
    const token = doc.createElement("span");
    token.className = "token-" + kind;
    token.textContent = value;
    fragment.append(token);
    cursor = match.index + value.length;
  }
  fragment.append(doc.createTextNode(source.slice(cursor)));
  code.replaceChildren(fragment);
}

function decorateMath(fragment, doc, katex) {
  if (typeof katex?.render !== "function") return;
  const walker = doc.createTreeWalker(fragment, 4);
  const nodes = [];
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (!node.parentElement?.closest("code, pre") && node.data.includes("$")) nodes.push(node);
  }
  for (const node of nodes) {
    const math = /\$\$([\s\S]+?)\$\$|\$([^\n$]+)\$/g;
    const result = doc.createDocumentFragment();
    let cursor = 0;
    for (const match of node.data.matchAll(math)) {
      const displayMode = match[1] !== undefined;
      const formula = doc.createElement("span");
      formula.className = displayMode ? "math math-display" : "math";
      result.append(doc.createTextNode(node.data.slice(cursor, match.index)));
      try {
        katex.render(match[1] ?? match[2], formula, {
          trust: false, throwOnError: true, displayMode, output: "mathml",
          maxExpand: 300, maxSize: 12
        });
      } catch {
        formula.textContent = match[0];
      }
      result.append(formula);
      cursor = match.index + match[0].length;
    }
    if (cursor) {
      result.append(doc.createTextNode(node.data.slice(cursor)));
      node.replaceWith(result);
    }
  }
}

function label(value, length) {
  return typeof value === "string" ? value.replace(/[\u0000-\u001f\u007f]/g, " ").trim().slice(0, length) : "";
}

function evidenceRows(items) {
  return items.filter(item => item && typeof item === "object").map(item => ({
    title: label(item.title, 110) || "Untitled source",
    source: label(item.source, 130),
    kind: item.kind === "reference" ? "reference" : "citation"
  }));
}

function createEvidenceView(doc, refs) {
  let rows = [];
  let active = -1;

  function setEvidence(items, observed = true) {
    rows = evidenceRows(Array.isArray(items) ? items : []);
    active = -1;
    refs.evidenceCount.textContent = observed ? String(rows.length) : "0";
    refs.evidenceDetail.hidden = true;
    refs.evidenceList.replaceChildren();
    rows.forEach((row, index) => {
      const item = doc.createElement("li");
      const button = doc.createElement("button");
      const number = doc.createElement("span");
      const title = doc.createElement("span");
      button.type = "button";
      button.setAttribute("aria-pressed", "false");
      number.className = "evidence-number";
      number.textContent = String(index + 1).padStart(2, "0");
      title.className = "evidence-title";
      title.textContent = row.title;
      button.append(number, title);
      button.addEventListener("click", () => {
        if (active >= 0) refs.evidenceList.children[active]?.firstElementChild?.setAttribute("aria-pressed", "false");
        active = index;
        button.setAttribute("aria-pressed", "true");
        refs.evidenceDetail.textContent = (row.kind === "reference" ? "Reference · " : "Citation · ")
          + (row.source || "Source label unavailable.");
        refs.evidenceDetail.hidden = false;
      });
      item.append(button);
      refs.evidenceList.append(item);
    });
  }

  return { setEvidence, count: () => rows.length };
}

function createTraceConstellation(doc, svg, onSelect) {
  const namespace = "http://www.w3.org/2000/svg";
  const center = [180, 120];
  const positions = new Map(Object.entries({
    route: [52, 75], context: [130, 39], retrieve: [238, 48],
    evidence: [310, 116], answer: [235, 195], recover: [91, 187]
  }));
  const nodes = new Map();
  const edges = new Map();
  let selected = "route";

  function svgNode(tag, attrs, text) {
    const node = doc.createElementNS(namespace, tag);
    for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
    if (text) node.textContent = text;
    return node;
  }

  const title = svg.querySelector("title");
  const pieces = [];
  if (title) pieces.push(title);
  for (const x of [60, 120, 180, 240, 300]) {
    pieces.push(svgNode("line", { x1: x, y1: 12, x2: x, y2: 228, class: "trace-grid-line" }));
  }
  for (const y of [48, 96, 144, 192]) {
    pieces.push(svgNode("line", { x1: 16, y1: y, x2: 344, y2: y, class: "trace-grid-line" }));
  }

  for (const stage of STAGES) {
    const [x, y] = positions.get(stage);
    const edge = svgNode("line", { x1: center[0], y1: center[1], x2: x, y2: y, class: "trace-edge" });
    edges.set(stage, edge);
    pieces.push(edge);
  }
  pieces.push(svgNode("circle", { cx: center[0], cy: center[1], r: 29, class: "trace-center" }));
  pieces.push(svgNode("text", { x: center[0], y: center[1] + 4, class: "trace-center-label" }, "TRACE"));

  for (const stage of STAGES) {
    const [x, y] = positions.get(stage);
    const group = svgNode("g", {
      class: "trace-node", tabindex: "0", focusable: "true", role: "button",
      "aria-label": STAGE_META[stage].title, "data-stage": stage, "data-state": "pending",
      "data-selected": stage === selected ? "true" : "false"
    });
    group.append(
      svgNode("circle", { cx: x, cy: y, r: 22, class: "node-ring" }),
      svgNode("circle", { cx: x, cy: y, r: 8, class: "node-core" }),
      svgNode("text", {
        x, y: y + (y < center[1] ? -29 : 38), "text-anchor": "middle", class: "node-label"
      }, stage)
    );
    const choose = () => {
      selected = stage;
      paintSelection();
      onSelect(stage);
    };
    group.addEventListener("click", choose);
    group.addEventListener("keydown", event => {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      choose();
    });
    nodes.set(stage, group);
    pieces.push(group);
  }
  svg.replaceChildren(...pieces);

  function paintSelection() {
    for (const [stage, node] of nodes) node.setAttribute("data-selected", stage === selected ? "true" : "false");
  }

  function setStage(current, observed) {
    for (const [stage, node] of nodes) {
      const state = stage === current ? "current" : observed.has(stage) ? "seen" : "pending";
      node.setAttribute("data-state", state);
      edges.get(stage)?.classList.toggle("is-seen", observed.has(stage));
    }
  }

  function reset() {
    for (const [stage, node] of nodes) {
      node.setAttribute("data-state", "pending");
      edges.get(stage)?.classList.remove("is-seen");
    }
    paintSelection();
  }

  reset();
  return { setStage, reset, selected: () => selected };
}

function createTelemetryWave(win, canvas, motionQuery) {
  const context = canvas.getContext ? canvas.getContext("2d", { alpha: true }) : null;
  let width = 0;
  let height = 0;
  let frame = 0;
  let phase = 0;
  let energy = .18;

  function paused() {
    return motionQuery.matches || win.document.visibilityState === "hidden";
  }

  function resize() {
    if (!context) return;
    const rect = canvas.getBoundingClientRect();
    const ratio = Math.min(win.devicePixelRatio || 1, 2);
    width = Math.max(1, rect.width);
    height = Math.max(1, rect.height);
    canvas.width = Math.floor(width * ratio);
    canvas.height = Math.floor(height * ratio);
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    draw();
  }

  function line(offset, amplitude, color, thickness) {
    context.beginPath();
    const middle = height * (.48 + offset);
    for (let x = 0; x <= width + 8; x += 8) {
      const attenuation = .35 + .65 * Math.sin((x / Math.max(width, 1)) * Math.PI);
      const y = middle
        + Math.sin(x * .018 + phase * (1.1 + offset * 3)) * amplitude * attenuation
        + Math.sin(x * .041 - phase * .7) * amplitude * .24;
      if (x === 0) context.moveTo(x, y);
      else context.lineTo(x, y);
    }
    context.strokeStyle = color;
    context.lineWidth = thickness;
    context.stroke();
  }

  function draw() {
    if (!context || width <= 0 || height <= 0) return;
    context.clearRect(0, 0, width, height);
    context.fillStyle = "rgba(3, 5, 9, .12)";
    context.fillRect(0, 0, width, height);
    context.strokeStyle = "rgba(100, 244, 255, .06)";
    context.lineWidth = 1;
    for (const y of [.28, .5, .72]) {
      context.beginPath();
      context.moveTo(0, height * y);
      context.lineTo(width, height * y);
      context.stroke();
    }
    line(-.12, 9 + energy * 22, "rgba(100, 244, 255, .30)", 1.15);
    line(.02, 14 + energy * 30, "rgba(255, 177, 77, .34)", 1.35);
    line(.15, 7 + energy * 18, "rgba(157, 255, 159, .20)", 1);
  }

  function tick() {
    frame = 0;
    if (paused()) return;
    phase += .022 + energy * .018;
    energy = Math.max(.12, energy * .986);
    draw();
    frame = win.requestAnimationFrame(tick);
  }

  function sync() {
    if (paused()) {
      if (frame) win.cancelAnimationFrame(frame);
      frame = 0;
      draw();
      return;
    }
    if (!frame) frame = win.requestAnimationFrame(tick);
  }

  function poke(amount) {
    energy = Math.min(1, energy + amount);
    if (paused()) draw();
  }

  if (context) {
    win.addEventListener("resize", resize);
    win.document.addEventListener("visibilitychange", sync);
    if (typeof motionQuery.addEventListener === "function") motionQuery.addEventListener("change", sync);
    else if (typeof motionQuery.addListener === "function") motionQuery.addListener(sync);
    resize();
    win.setTimeout(resize, 0);
    sync();
  }
  return { poke };
}

function createPipeline(doc) {
  const rows = new Map([...doc.querySelectorAll("#pulse-strip [data-pipe]")].map(row => [row.dataset.pipe, row]));
  const output = {
    oauth: doc.getElementById("oauth-state"),
    rag: doc.getElementById("rag-state"),
    model: doc.getElementById("model-state"),
    recovery: doc.getElementById("recovery-state")
  };

  function set(pipe, state, text) {
    const row = rows.get(pipe);
    if (row) row.dataset.state = state;
    if (output[pipe]) output[pipe].textContent = text;
  }

  function reset(demo, csrfPresent) {
    set("oauth", "active", demo ? "fixture only" : csrfPresent ? "header source present" : "same-origin cookie");
    set("rag", "idle", "standby");
    set("model", "idle", "idle");
    set("recovery", "idle", "watching");
  }

  function stage(stageName) {
    if (stageName === "route") {
      set("oauth", "complete", "transport bound");
      set("rag", "active", "route scoped");
      set("model", "active", "route selected");
    }
    if (stageName === "context") {
      set("oauth", "complete", "transport bound");
      set("rag", "active", "context shaped");
    }
    if (stageName === "retrieve") {
      set("rag", "active", "retrieving");
    }
    if (stageName === "evidence") {
      set("rag", "complete", "evidence locked");
    }
    if (stageName === "answer") {
      set("rag", "complete", "evidence locked");
      set("model", "active", "generating");
    }
    if (stageName === "recover") {
      set("recovery", "active", "engaged");
    }
  }

  function complete(text) {
    set("oauth", "complete", "closed clean");
    set("rag", "complete", "settled");
    set("model", "complete", text === "Partial answer" ? "partial" : "complete");
    set("recovery", rows.get("recovery")?.dataset.state === "active" ? "complete" : "idle",
      rows.get("recovery")?.dataset.state === "active" ? "resolved" : "unused");
  }

  function fail() {
    set("model", "alert", "fault");
    if (rows.get("rag")?.dataset.state === "active") set("rag", "alert", "incomplete");
    if (rows.get("oauth")?.dataset.state === "active") set("oauth", "alert", "not established");
  }

  return { set, reset, stage, complete, fail };
}

function createTurn(win, refs, evidenceView, trace, hooks) {
  const observed = new Set();
  const started = win.performance.now();
  let raw = "";
  let shown = "";
  let stage = "";
  let frame = 0;
  let count = 0;
  let evidenceSignature = "";
  let incomplete = false;

  function clock() {
    const elapsed = ((win.performance.now() - started) / 1000).toFixed(1) + " s";
    refs.elapsed.textContent = elapsed;
    hooks.clock?.(elapsed);
  }

  function observe(name) {
    if (!name || stage === name) return;
    observed.add(name);
    stage = name;
    trace.setStage(stage, observed);
    hooks.stage?.(name);
  }

  function preview() {
    frame = 0;
    const visible = publicAnswer(raw, true);
    if (visible === shown) return;
    if (visible.trim() && !observed.has("answer")) observe("answer");
    const next = refs.answer.ownerDocument.createElement("span");
    next.className = "new-token";
    const start = visible.startsWith(shown) ? shown.length : 0;
    next.textContent = visible.slice(start);
    refs.answer.replaceChildren(visible.slice(0, start), next);
    refs.answer.classList.add("streaming-text");
    shown = visible;
  }

  function onEvent(event) {
    count += 1;
    refs.eventCount.textContent = String(count);
    clock();
    hooks.event?.(event);
    if (event.type === "status") observe(OBSERVED_STAGE.get(event.statusSignal?.phase));
    if (event.type === "evidence" || (event.type === "final" && Array.isArray(event.evidence))) {
      const items = Array.isArray(event.evidence) ? event.evidence : [];
      const signature = JSON.stringify(evidenceRows(items));
      if (signature !== evidenceSignature && (event.type === "evidence" || items.length || !evidenceSignature)) {
        evidenceView.setEvidence(items);
        evidenceSignature = signature;
      }
      if (event.type === "evidence" || items.length) observe("evidence");
    }
    if (event.type === "token" && typeof event.data === "string") {
      raw += event.data;
      if (!frame) frame = win.requestAnimationFrame(preview);
    }
    if (event.type === "final") {
      if (typeof event.data === "string" && event.data.trim()) raw = event.data;
      if (!observed.has("answer") && publicAnswer(raw).trim()) observe("answer");
      refs.modelUsed.textContent = label(event.modelUsed, 80) || "—";
      incomplete = event.generationTermination?.status === "incomplete";
    }
  }

  function finish() {
    if (frame) win.cancelAnimationFrame(frame);
    trace.setStage("", observed);
    clock();
    refs.answer.classList.remove("streaming-text");
    renderAnswer(refs.answer, raw, win);
  }

  clock();
  return { onEvent, finish, clock, outcome: () => incomplete ? "Partial answer" : "Complete" };
}

function waitFor(win, ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(signal.reason);
      return;
    }
    const timer = win.setTimeout(() => {
      signal.removeEventListener("abort", abort);
      resolve();
    }, ms);
    function abort() {
      win.clearTimeout(timer);
      reject(signal.reason);
    }
    signal.addEventListener("abort", abort, { once: true });
  });
}

function setupInstrumentBench(doc, refs, motionQuery) {
  let active = "rag";

  function render(key) {
    const spec = INSTRUMENTS[key];
    refs.instrumentTitle.textContent = spec.title;
    refs.instrumentCopy.textContent = spec.copy;
    refs.instrumentSpecs.replaceChildren(...spec.specs.map(text => {
      const item = doc.createElement("li");
      item.textContent = text;
      return item;
    }));
    for (const card of refs.instrumentCards.querySelectorAll("[data-instrument]")) {
      const selected = card.dataset.instrument === key;
      card.classList.toggle("is-active", selected);
      card.setAttribute("aria-pressed", String(selected));
    }
  }

  function morph(key) {
    if (!INSTRUMENTS[key] || key === active) return;
    const card = refs.instrumentCards.querySelector('[data-instrument="' + key + '"]');
    if (!card) return;
    refs.instrumentDetail.classList.remove("is-receiving");
    card.classList.add("is-outgoing");
    const update = () => {
      card.classList.remove("is-outgoing");
      active = key;
      render(key);
      refs.instrumentDetail.classList.add("is-receiving");
    };
    let transitioned = false;
    if (!motionQuery.matches && typeof doc.startViewTransition === "function") {
      try {
        doc.startViewTransition(update);
        transitioned = true;
      } catch { }
    }
    if (!transitioned) update();
  }

  refs.instrumentCards.addEventListener("click", event => {
    const card = event.target.closest("[data-instrument]");
    if (card) morph(card.dataset.instrument);
  });
  render(active);
}

function start(doc, win) {
  const refs = {};
  for (const id of ["mode-label", "mode-switch", "stream-status", "empty-state", "current-turn",
    "question", "answer", "composer", "prompt", "stop-button", "send-button", "oauth-state", "rag-state",
    "model-state", "recovery-state", "model-used", "elapsed", "event-count", "evidence-count", "evidence-list",
    "evidence-detail", "trace-constellation", "trace-detail-title", "trace-detail-copy", "trace-detail-events",
    "trace-detail-time", "instrument-cards", "instrument-detail", "instrument-title", "instrument-copy",
    "instrument-specs"]) {
    refs[id.replace(/-([a-z])/g, (_, character) => character.toUpperCase())] = doc.getElementById(id);
  }

  const demo = isDemoMode(win.location.search);
  const motionQuery = win.matchMedia("(prefers-reduced-motion: reduce)");
  const evidenceView = createEvidenceView(doc, refs);
  const pipeline = createPipeline(doc);
  const wave = createTelemetryWave(win, doc.getElementById("telemetry-wave"), motionQuery);
  const traceStats = new Map(STAGES.map(stage => [stage, { events: 0, elapsed: "0.0 s" }]));
  let selectedStage = "route";
  let currentStage = "";
  let active;

  function updateTraceDetail(elapsed) {
    const meta = STAGE_META[selectedStage];
    const stats = traceStats.get(selectedStage);
    refs.traceDetailTitle.textContent = meta.title;
    refs.traceDetailCopy.textContent = meta.copy;
    refs.traceDetailEvents.textContent = String(stats.events);
    refs.traceDetailTime.textContent = elapsed || stats.elapsed;
  }

  const trace = createTraceConstellation(doc, refs.traceConstellation, stage => {
    selectedStage = stage;
    updateTraceDetail(refs.elapsed.textContent);
  });

  setupInstrumentBench(doc, refs, motionQuery);
  evidenceView.setEvidence([], false);
  updateTraceDetail();

  const csrfPresent = Boolean(doc.querySelector('meta[name="_csrf"]')?.content
    || doc.cookie.match(/(?:^|;\s*)XSRF-TOKEN=([^;]+)/));
  pipeline.set("oauth", "idle", csrfPresent ? "header source present" : "same-origin cookie");

  async function run(question) {
    if (active || !question) return;
    const controller = new AbortController();
    active = controller;
    currentStage = "";
    for (const stage of STAGES) traceStats.set(stage, { events: 0, elapsed: "0.0 s" });
    trace.reset();
    evidenceView.setEvidence([], false);
    refs.question.textContent = question;
    refs.currentTurn.hidden = false;
    refs.emptyState.hidden = true;
    refs.answer.replaceChildren();
    refs.answer.setAttribute("aria-busy", "true");
    refs.modelUsed.textContent = "—";
    refs.eventCount.textContent = "0";
    refs.sendButton.disabled = true;
    refs.stopButton.hidden = false;
    refs.streamStatus.textContent = demo ? "Playing demo" : "Connecting";
    pipeline.reset(demo, csrfPresent);
    wave.poke(.32);

    const hooks = {
      stage(name) {
        currentStage = name;
        pipeline.stage(name);
        wave.poke(.16);
      },
      event(event) {
        const key = event.type === "evidence" ? "evidence"
          : OBSERVED_STAGE.get(event.statusSignal?.phase) || currentStage || "route";
        const stats = traceStats.get(key);
        stats.events += 1;
        stats.elapsed = refs.elapsed.textContent;
        updateTraceDetail(refs.elapsed.textContent);
        wave.poke(.035);
      },
      clock(elapsed) {
        if (currentStage) traceStats.get(currentStage).elapsed = elapsed;
        refs.traceDetailTime.textContent = elapsed;
      }
    };
    const turn = createTurn(win, refs, evidenceView, trace, hooks);
    const timer = win.setInterval(turn.clock, 100);
    const receive = event => {
      if (controller.signal.aborted) return;
      if (!demo && refs.streamStatus.textContent !== "Streaming") refs.streamStatus.textContent = "Streaming";
      turn.onEvent(event);
    };

    try {
      if (demo) await playDemo(receive, ms => waitFor(win, ms, controller.signal));
      else {
        const request = chatRequest(question, {
          token: doc.querySelector('meta[name="_csrf"]')?.content,
          header: doc.querySelector('meta[name="_csrf_header"]')?.content,
          cookie: doc.cookie,
          requestId: win.crypto?.randomUUID?.()
        });
        await streamLive(win.fetch.bind(win), request, controller.signal, receive);
      }
      refs.streamStatus.textContent = turn.outcome();
      pipeline.complete(turn.outcome());
    } catch (error) {
      refs.streamStatus.textContent = controller.signal.aborted ? "Viewing stopped" :
        error instanceof TypeError ? "Connection interrupted" : error.message;
      pipeline.fail();
    } finally {
      win.clearInterval(timer);
      turn.finish();
      refs.answer.removeAttribute("aria-busy");
      refs.stopButton.hidden = true;
      refs.sendButton.disabled = false;
      active = null;
    }
  }

  refs.stopButton.addEventListener("click", () => {
    active?.abort();
    refs.prompt.focus();
  });
  refs.composer.addEventListener("submit", event => {
    event.preventDefault();
    void run(demo ? DEMO.question : refs.prompt.value.trim());
  });

  if (demo) {
    refs.modeLabel.textContent = "Demo playback";
    refs.modeSwitch.textContent = "Open live workspace";
    refs.modeSwitch.href = "./index.html";
    refs.prompt.value = DEMO.question;
    refs.prompt.readOnly = true;
    refs.sendButton.textContent = "Replay demo";
    void run(DEMO.question);
  }
}

if (typeof module === "object" && module.exports) {
  module.exports = { DEMO, STAGES, STAGE_META, INSTRUMENTS, isDemoMode, createSseParser, chatRequest,
    decodeEvent, streamLive, playDemo, publicAnswer, parseMarkdown, renderAnswer, colorCode,
    evidenceRows, createTelemetryWave };
} else {
  start(document, window);
}
