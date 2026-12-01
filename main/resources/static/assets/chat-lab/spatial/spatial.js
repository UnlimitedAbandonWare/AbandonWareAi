"use strict";

const TERMINAL_EVENTS = new Set(["final", "error", "stream_failed"]);
const PHASE_LABELS = {
  route: "Routing", routing: "Routing", model_selection: "Routing",
  context: "Reading context", context_ready: "Reading context", understanding: "Reading context",
  retrieve: "Retrieving evidence", retrieval: "Retrieving evidence", search: "Searching", web: "Searching",
  evidence: "Pinning evidence", answer: "Composing", generation: "Composing",
  recover: "Recovering", recovery: "Recovering", fallback: "Recovering", retry: "Recovering"
};

const DEMO = {
  question: "How should a split-stage chat interface keep evidence inspectable without losing conversational flow?",
  answer: String.raw`### Keep the stream calm and the proof spatial

The conversation should remain a single readable plane: question, tokens, then a stable rendered answer. Evidence, code, equations, and diagrams should not interrupt that plane; they should land beside it as separate objects that can be inspected without scrolling the chat away. [1][2]

**The split-stage pattern works because selection is explicit.** A citation marker or command palette action moves focus to the artifact stage, while the transcript keeps its own position. Confidence must be visible as a ranking signal rather than hidden inside retrieval metadata. [3]

${"```"}js
const artifacts = answer.extract({
  code: "fenced-blocks",
  math: "tex-spans",
  evidence: "citation-rows"
});
stage.pin(artifacts).sortBy("confidence");
${"```"}

A useful spring transition can be small and physical: translate less than twenty pixels, overshoot once, and settle quickly. Reduced-motion users should receive the same final state without the travel. [4]

$$C_i = \operatorname{clamp}(100 \cdot s_i, 0, 100)$$

On narrow screens the second plane becomes a bottom sheet. The tab targets stay at least forty-four pixels tall, horizontal overflow remains zero, and the sheet handle preserves a clear escape back to the stream.`,
  evidence: [
    {
      title: "Split attention without losing the stream",
      source: "Spatial prototype design note",
      kind: "citation",
      confidence: .91,
      snippet: "Persistent conversation position with independent artifact focus."
    },
    {
      title: "Citation confidence as a first-class visual signal",
      source: "Evidence inspection worksheet",
      kind: "citation",
      confidence: .84,
      snippet: "Heat-ranked cards expose confidence before a reader opens a source."
    },
    {
      title: "Artifact extraction from Markdown, not HTML injection",
      source: "Local rendering contract",
      kind: "citation",
      confidence: .76,
      snippet: "Code and math are copied into stage cards after sanitized rendering."
    },
    {
      title: "Small spring motion with a reduced-motion final state",
      source: "Motion budget fixture",
      kind: "reference",
      confidence: .68,
      snippet: "The same end state is preserved when motion is reduced."
    }
  ]
};

function isDemoMode(search) {
  return new URLSearchParams(search).get("demo") === "1";
}

function label(value, length = 120) {
  return typeof value === "string"
    ? value.replace(/[\u0000-\u001f\u007f]/g, " ").trim().slice(0, length)
    : "";
}

function visibleAnswer(text, streaming = false) {
  const hidden = /<(\/?)(think|thinking|reasoning|analysis)\s*>/gi;
  const openTags = [];
  let visible = "";
  let cursor = 0;
  for (const tag of String(text || "").matchAll(hidden)) {
    if (!openTags.length) visible += text.slice(cursor, tag.index);
    const name = tag[2].toLowerCase();
    if (!tag[1]) openTags.push(name);
    else if (openTags.at(-1) === name) openTags.pop();
    cursor = tag.index + tag[0].length;
  }
  if (!openTags.length) visible += text.slice(cursor);
  return streaming ? visible.replace(/<\/?[a-z]*$/i, "") : visible;
}

function createSseParser(onEvent) {
  const encoder = typeof TextEncoder === "function" ? new TextEncoder() : null;
  const measure = value => encoder ? encoder.encode(value).byteLength : value.length;
  let buffer = "";
  let type = "message";
  let dataLines = [];
  let eventBytes = 0;
  let stopped = false;

  function dispatch() {
    if (!dataLines.length) {
      type = "message";
      eventBytes = 0;
      return;
    }
    const frame = { type: type || "message", data: dataLines.join("\n") };
    type = "message";
    dataLines = [];
    eventBytes = 0;
    if (onEvent(frame) === false) stopped = true;
  }

  function consumeLine(line) {
    if (line === "") {
      dispatch();
      return;
    }
    if (line.startsWith(":")) return;
    const colon = line.indexOf(":");
    const field = colon < 0 ? line : line.slice(0, colon);
    let value = colon < 0 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") {
      type = value || "message";
      return;
    }
    if (field !== "data") return;
    const separator = dataLines.length ? 1 : 0;
    const nextBytes = eventBytes + separator + measure(value);
    if (nextBytes > 2_000_000) throw new Error("The stream sent an oversized event.");
    eventBytes = nextBytes;
    dataLines.push(value);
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
        consumeLine(buffer.slice(start, index));
        if (character === "\r" && buffer[index + 1] === "\n") index++;
        start = index + 1;
      }
      buffer = buffer.slice(start);
      if (measure(buffer) > 2_000_000) throw new Error("The stream sent an oversized line.");
    },
    finish() {
      if (stopped) return;
      if (buffer) {
        consumeLine(buffer);
        buffer = "";
      }
      dispatch();
    }
  };
}

function decodeSseFrame(frame) {
  const frameType = frame?.type || "message";
  let payload;
  try {
    payload = JSON.parse(frame?.data || "");
  } catch {
    if (TERMINAL_EVENTS.has(frameType)) throw new Error("The stream sent an invalid terminal event.");
    if (frameType === "token" || frameType === "message") {
      return { type: frameType, data: frame?.data || "" };
    }
    return null;
  }
  if (typeof payload === "string") {
    return { type: frameType === "message" ? "token" : frameType, data: payload };
  }
  if (!payload || typeof payload !== "object") return null;
  const type = typeof payload.type === "string" && payload.type ? payload.type : frameType;
  if (frameType !== "message" && type !== frameType
    && (TERMINAL_EVENTS.has(frameType) || TERMINAL_EVENTS.has(type))) {
    throw new Error("The stream sent conflicting terminal events.");
  }
  return { ...payload, type };
}

function chatRequest(question, { token, header, cookie = "", requestId } = {}) {
  const headers = { "Content-Type": "application/json", Accept: "text/event-stream" };
  const xsrf = cookie.match(/(?:^|;\s*)XSRF-TOKEN=([^;]+)/)?.[1];
  if (token) headers[header || "X-CSRF-TOKEN"] = token;
  else if (xsrf) {
    try { headers["X-XSRF-TOKEN"] = decodeURIComponent(xsrf); } catch { /* malformed cookie */ }
  }
  if (requestId) headers["X-Request-Id"] = requestId;
  return {
    method: "POST",
    credentials: "same-origin",
    headers,
    body: JSON.stringify({
      message: question,
      question,
      useRag: true,
      useWebSearch: true,
      searchMode: "AUTO",
      executionMode: "AUTO"
    })
  };
}

async function streamLive(fetcher, request, signal, onEvent) {
  const response = await fetcher("/api/chat/stream", { ...request, signal });
  if (!response.ok || response.redirected || !response.body
    || !/^text\/event-stream(?:\s*;|$)/i.test(response.headers.get("Content-Type") || "")) {
    await response.body?.cancel().catch(() => {});
    throw new Error(response.ok
      ? "The server did not return a chat stream."
      : "Chat request failed (HTTP " + response.status + ").");
  }

  let finished = false;
  const parser = createSseParser(frame => {
    const payload = decodeSseFrame(frame);
    if (!payload) return;
    if (payload.type === "error" || payload.type === "stream_failed") {
      throw new Error("The server could not finish this answer.");
    }
    const statusSignal = payload.statusSignal || payload.status_signal || payload.signal || payload;
    if (payload.type === "status" && statusSignal?.cancelled === true) {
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

function waitFor(win, ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(signal.reason || new Error("Stopped."));
      return;
    }
    const timer = win.setTimeout(() => {
      signal.removeEventListener("abort", abort);
      resolve();
    }, ms);
    function abort() {
      win.clearTimeout(timer);
      reject(signal.reason || new Error("Stopped."));
    }
    signal.addEventListener("abort", abort, { once: true });
  });
}

async function playDemo(onEvent, wait) {
  const stages = ["route", "context", "retrieve", "evidence", "answer"];
  for (const stage of stages) {
    await wait(stage === "answer" ? 240 : 145);
    onEvent({ type: "status", statusSignal: { phase: stage } });
    if (stage === "evidence") onEvent({ type: "evidence", evidence: DEMO.evidence });
    if (stage !== "answer") continue;
    const chunks = DEMO.answer.match(/(?:\S+\s*){1,2}/g) || [DEMO.answer];
    for (const chunk of chunks) {
      await wait(34);
      onEvent({ type: "token", data: chunk });
    }
  }
  onEvent({ type: "final", data: DEMO.answer, evidence: DEMO.evidence, modelUsed: "Deterministic local fixture" });
}

function parseMarkdown(marked, answer) {
  const math = {
    name: "spatialMath",
    level: "inline",
    start: source => source.indexOf("$"),
    tokenizer(source) {
      const match = /^(?:\$\$[\s\S]+?\$\$|\$[^\n$]+\$)/.exec(source);
      if (match) return { type: "spatialMath", raw: match[0] };
    },
    renderer(token) {
      return token.raw.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    }
  };
  if (typeof marked.Marked === "function") {
    return new marked.Marked({ extensions: [math] }).parse(answer, { async: false });
  }
  return marked.parse(answer, { async: false });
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
          trust: false,
          throwOnError: true,
          displayMode,
          output: "mathml",
          maxExpand: 300,
          maxSize: 12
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

function enhanceCitations(fragment, doc, evidence, citationPrefix) {
  const walker = doc.createTreeWalker(fragment, 4);
  const nodes = [];
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (!node.parentElement?.closest("code, pre, a, .math") && /\[\d{1,2}\]/.test(node.data)) nodes.push(node);
  }
  for (const node of nodes) {
    const pattern = /\[(\d{1,2})\]/g;
    const result = doc.createDocumentFragment();
    let cursor = 0;
    for (const match of node.data.matchAll(pattern)) {
      const number = Number(match[1]);
      result.append(doc.createTextNode(node.data.slice(cursor, match.index)));
      const row = evidence[number - 1];
      if (row) {
        const link = doc.createElement("a");
        link.className = "citation-marker";
        link.href = "#evidence-card-" + number;
        link.dataset.evidenceJump = String(number);
        link.style.setProperty("--citation-heat", confidenceColor(row.confidence));
        link.setAttribute("aria-label", "Open evidence " + number + " in artifact stage");
        link.textContent = match[0];
        result.append(link);
      } else {
        const missing = doc.createElement("sup");
        missing.className = "citation-missing";
        missing.textContent = match[0];
        result.append(missing);
      }
      cursor = match.index + match[0].length;
    }
    if (cursor) {
      result.append(doc.createTextNode(node.data.slice(cursor)));
      node.replaceWith(result);
    }
  }
}

function renderAnswer(target, raw, libs, evidence, citationPrefix) {
  const doc = target.ownerDocument;
  const answer = visibleAnswer(raw);
  if (typeof libs.marked?.parse === "function" && typeof libs.DOMPurify?.sanitize === "function") {
    try {
      const fragment = libs.DOMPurify.sanitize(parseMarkdown(libs.marked, answer), {
        RETURN_DOM_FRAGMENT: true,
        ALLOWED_TAGS: ["a", "p", "br", "h1", "h2", "h3", "h4", "strong", "em", "del",
          "ul", "ol", "li", "blockquote", "pre", "code", "hr", "table", "thead", "tbody", "tr", "td", "th", "sup"],
        ALLOWED_ATTR: ["href"],
        ALLOW_DATA_ATTR: false,
        ALLOW_ARIA_ATTR: false
      });
      if (fragment?.nodeType === 11) {
        fragment.querySelectorAll("pre code").forEach(code => colorCode(code, doc));
        decorateMath(fragment, doc, libs.katex);
        enhanceCitations(fragment, doc, evidence, citationPrefix);
        target.replaceChildren(fragment);
        return;
      }
    } catch { /* Vendor rendering falls back to plain text. */ }
  }
  const fallback = doc.createElement("p");
  fallback.className = "plain-text";
  fallback.textContent = answer;
  target.replaceChildren(fallback);
}

function confidenceValue(item, index) {
  const candidates = ["confidence", "score", "similarity", "relevance", "weight", "rankScore", "rank_score"];
  for (const key of candidates) {
    const raw = item?.[key];
    const value = typeof raw === "number" ? raw : typeof raw === "string" ? Number(raw) : Number.NaN;
    if (!Number.isFinite(value)) continue;
    return Math.round(Math.max(0, Math.min(100, value <= 1 ? value * 100 : value)));
  }
  const title = label(item?.title || item?.source || "evidence", 140);
  const deterministic = 57 + ((index + 1) * 13 + title.length * 7) % 34;
  return Math.max(35, Math.min(96, deterministic - (item?.kind === "reference" ? 5 : 0)));
}

function evidenceValue(item, keys) {
  if (item == null) return "";
  if (typeof item === "string") return keys.includes("snippet") || keys.includes("text") ? item : "";
  if (typeof item !== "object") return "";
  for (const key of keys) {
    const value = item[key];
    if (value == null) continue;
    const text = String(value).trim();
    if (text) return text;
  }
  return "";
}

function evidenceRows(items) {
  return (Array.isArray(items) ? items : []).filter(item => item != null).map((item, index) => {
    const title = label(evidenceValue(item, ["title", "name", "label", "source", "provider"]) || "Untitled source", 130);
    const source = label(evidenceValue(item, ["source", "provider", "type", "kind", "url", "sourceUrl", "source_url"]), 150);
    const snippet = label(evidenceValue(item, ["snippet", "text", "content", "summary", "description", "evidence"]), 260);
    const marker = label(evidenceValue(item, ["marker", "citation", "citationMarker", "citation_marker"]), 24);
    const kind = evidenceValue(item, ["kind", "type"]) === "reference" ? "reference" : "citation";
    return {
      title,
      source,
      snippet,
      marker: marker || "[" + (index + 1) + "]",
      kind,
      confidence: confidenceValue(item, index),
      index
    };
  });
}

function confidenceColor(value) {
  if (value >= 76) return "var(--heat-high)";
  if (value >= 52) return "var(--heat-mid)";
  return "var(--heat-low)";
}

function confidenceHex(value) {
  if (value >= 76) return "#7ef0b2";
  if (value >= 52) return "#ffd36e";
  return "#ff7f91";
}

function springFrames(distance = 16, scale = false) {
  const frames = [];
  for (let step = 0; step <= 16; step++) {
    const t = step / 16;
    const wave = Math.cos(10.8 * t) * Math.exp(-5.4 * t);
    const progress = step === 16 ? 1 : 1 - wave;
    const offset = distance * (1 - progress);
    const entry = {
      opacity: Math.min(1, .25 + progress * .75),
      transform: "translateY(" + offset.toFixed(2) + "px)" + (scale ? " scale(" + (.965 + progress * .035).toFixed(4) + ")" : "")
    };
    frames.push(entry);
  }
  frames[frames.length - 1] = { opacity: 1, transform: "translateY(0px)" + (scale ? " scale(1)" : "") };
  return frames;
}

function springIn(element, motionQuery, options = {}) {
  if (!element || typeof element.animate !== "function") return null;
  const reduced = motionQuery?.matches === true;
  const animation = element.animate(
    options.frames || springFrames(options.distance ?? 14, options.scale === true),
    {
      duration: reduced ? 1 : options.duration || 430,
      easing: reduced ? "linear" : "linear",
      fill: "both",
      composite: "replace"
    }
  );
  animation.finished.catch(() => {});
  return animation;
}

function extractCodeBlocks(markdown) {
  const blocks = [];
  const pattern = /```([A-Za-z0-9_+.-]*)\r?\n([\s\S]*?)```/g;
  for (const match of String(markdown || "").matchAll(pattern)) {
    const code = match[2].replace(/\r?\n$/, "");
    if (!code.trim()) continue;
    blocks.push({ language: label(match[1], 24) || "text", code });
  }
  return blocks.slice(0, 12);
}

function extractMathBlocks(markdown) {
  const rows = [];
  const pattern = /\$\$([\s\S]+?)\$\$|\$([^\n$]+)\$/g;
  for (const match of String(markdown || "").matchAll(pattern)) {
    const display = match[1] !== undefined;
    const source = match[1] ?? match[2];
    if (!source?.trim()) continue;
    rows.push({ source: source.trim(), display });
  }
  return rows.slice(0, 16);
}

function statusPhase(event) {
  const signal = event.statusSignal || event.status_signal || event.signal || event;
  const phase = signal?.phase || signal?.code || "";
  return PHASE_LABELS[phase] || (phase ? label(phase, 42) : "Working");
}

function eventEvidence(event) {
  if (Array.isArray(event.evidence)) return event.evidence;
  if (Array.isArray(event.citations)) return event.citations;
  if (Array.isArray(event.sources)) return event.sources;
  return null;
}

function eventToken(event) {
  if (typeof event.data === "string") return event.data;
  for (const key of ["token", "text", "content", "delta"]) {
    if (typeof event[key] === "string") return event[key];
  }
  return "";
}

function createTurnElements(doc, transcript, question) {
  const item = doc.createElement("li");
  item.className = "turn-item";
  const article = doc.createElement("article");
  article.className = "turn-card";
  const questionLine = doc.createElement("div");
  questionLine.className = "turn-question";
  const badge = doc.createElement("span");
  badge.className = "turn-label";
  badge.textContent = "Ask";
  const questionText = doc.createElement("p");
  questionText.className = "question-text";
  questionText.textContent = question;
  questionLine.append(badge, questionText);
  const shell = doc.createElement("div");
  shell.className = "answer-shell";
  const preview = doc.createElement("div");
  preview.className = "stream-preview";
  preview.setAttribute("aria-label", "Streaming answer preview");
  const rendered = doc.createElement("div");
  rendered.className = "rendered-answer";
  rendered.setAttribute("aria-label", "Assistant answer");
  rendered.hidden = true;
  shell.append(preview, rendered);
  article.append(questionLine, shell);
  item.append(article);
  transcript.append(item);
  return { item, article, shell, preview, rendered };
}

function createArtifactStore(doc, refs, motionQuery, win) {
  const state = {
    code: [],
    math: [],
    evidence: []
  };

  function setCounts() {
    refs.codeCount.textContent = String(state.code.length);
    refs.mathCount.textContent = String(state.math.length);
    refs.evidenceCount.textContent = String(state.evidence.length);
  }

  function clear() {
    state.code = [];
    state.math = [];
    state.evidence = [];
    refs.codeArtifacts.replaceChildren();
    refs.mathArtifacts.replaceChildren();
    refs.evidenceList.replaceChildren();
    refs.diagramDetails.replaceChildren();
    refs.evidenceDiagram.hidden = true;
    refs.codeEmpty.hidden = false;
    refs.mathEmpty.hidden = false;
    refs.evidenceEmpty.hidden = false;
    refs.diagramEmpty.hidden = false;
    setCounts();
  }

  function renderCode(blocks) {
    state.code = blocks;
    refs.codeEmpty.hidden = blocks.length > 0;
    refs.codeArtifacts.replaceChildren(...blocks.map((block, index) => {
      const card = doc.createElement("article");
      card.className = "artifact-card code-card";
      const toolbar = doc.createElement("div");
      toolbar.className = "artifact-toolbar";
      const titleWrap = doc.createElement("div");
      const title = doc.createElement("h3");
      title.className = "artifact-title";
      title.textContent = "Code artifact " + (index + 1);
      const kind = doc.createElement("span");
      kind.className = "artifact-kind";
      kind.textContent = block.language;
      titleWrap.append(title, kind);
      const copy = doc.createElement("button");
      copy.type = "button";
      copy.className = "copy-artifact";
      copy.dataset.copyArtifact = "code-" + index;
      copy.textContent = "Copy";
      toolbar.append(titleWrap, copy);
      const pre = doc.createElement("pre");
      const code = doc.createElement("code");
      code.textContent = block.code;
      pre.append(code);
      colorCode(code, doc);
      card.append(toolbar, pre);
      return card;
    }));
    setCounts();
  }

  function renderMath(rows) {
    state.math = rows;
    refs.mathEmpty.hidden = rows.length > 0;
    refs.mathArtifacts.replaceChildren(...rows.map((row, index) => {
      const card = doc.createElement("article");
      card.className = "artifact-card math-card";
      const toolbar = doc.createElement("div");
      toolbar.className = "artifact-toolbar";
      const titleWrap = doc.createElement("div");
      const title = doc.createElement("h3");
      title.className = "artifact-title";
      title.textContent = "Math artifact " + (index + 1);
      const kind = doc.createElement("span");
      kind.className = "artifact-kind";
      kind.textContent = row.display ? "display" : "inline";
      titleWrap.append(title, kind);
      const copy = doc.createElement("button");
      copy.type = "button";
      copy.className = "copy-artifact";
      copy.dataset.copyArtifact = "math-" + index;
      copy.textContent = "Copy TeX";
      toolbar.append(titleWrap, copy);
      const rendered = doc.createElement("div");
      rendered.className = "math-rendered";
      if (typeof win.katex?.render === "function") {
        try {
          win.katex.render(row.source, rendered, {
            trust: false,
            throwOnError: true,
            displayMode: row.display,
            output: "mathml",
            maxExpand: 300,
            maxSize: 12
          });
        } catch {
          rendered.textContent = row.source;
        }
      } else {
        rendered.textContent = row.source;
      }
      const source = doc.createElement("code");
      source.className = "math-source";
      source.textContent = row.display ? "$$" + row.source + "$$" : "$" + row.source + "$";
      card.append(toolbar, rendered, source);
      return card;
    }));
    setCounts();
  }

  function renderEvidence(rows) {
    state.evidence = rows;
    refs.evidenceEmpty.hidden = rows.length > 0;
    refs.evidenceList.replaceChildren(...rows.map((row, index) => {
      const item = doc.createElement("li");
      item.className = "evidence-card";
      item.id = "evidence-card-" + (index + 1);
      item.style.setProperty("--heat-color", confidenceColor(row.confidence));
      item.style.setProperty("--confidence", String(row.confidence));
      const top = doc.createElement("div");
      top.className = "evidence-topline";
      const title = doc.createElement("h3");
      title.className = "evidence-title";
      title.textContent = (index + 1) + ". " + row.title;
      const pill = doc.createElement("span");
      pill.className = "confidence-pill";
      pill.textContent = row.confidence + "%";
      top.append(title, pill);
      const meta = doc.createElement("div");
      meta.className = "evidence-meta";
      for (const value of [row.marker, row.kind, row.source || "source label unavailable"]) {
        const chip = doc.createElement("span");
        chip.textContent = value;
        meta.append(chip);
      }
      const bar = doc.createElement("div");
      bar.className = "confidence-bar";
      bar.append(doc.createElement("i"));
      item.append(top, meta);
      if (row.snippet) {
        const snippet = doc.createElement("p");
        snippet.className = "evidence-snippet";
        snippet.textContent = row.snippet;
        item.append(snippet);
      }
      item.append(bar);
      return item;
    }));
    renderDiagram(rows);
    setCounts();
  }

  function svgNode(namespace, docRef, tag, attrs, text) {
    const node = docRef.createElementNS(namespace, tag);
    for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, String(value));
    if (text) node.textContent = text;
    return node;
  }

  function renderDiagram(rows) {
    const svg = refs.evidenceDiagram;
    const docRef = svg.ownerDocument;
    const namespace = "http://www.w3.org/2000/svg";
    refs.diagramEmpty.hidden = rows.length > 0;
    refs.diagramDetails.replaceChildren();
    if (!rows.length) {
      svg.hidden = true;
      svg.replaceChildren();
      return;
    }
    svg.hidden = false;
    const pieces = [];
    const title = svgNode(namespace, docRef, "title", {}, "Evidence confidence constellation");
    pieces.push(title);
    for (const x of [80, 160, 240, 320, 400, 480, 560]) {
      pieces.push(svgNode(namespace, docRef, "line", { x1: x, y1: 24, x2: x, y2: 396, class: "diagram-grid" }));
    }
    for (const y of [84, 168, 252, 336]) {
      pieces.push(svgNode(namespace, docRef, "line", { x1: 30, y1: y, x2: 610, y2: y, class: "diagram-grid" }));
    }
    const center = [320, 210];
    const visibleRows = rows.slice(0, 12);
    const positions = visibleRows.map((row, index) => {
      const angle = (-90 + index * (360 / visibleRows.length)) * Math.PI / 180;
      const radiusX = visibleRows.length > 4 ? 225 : 180;
      const radiusY = visibleRows.length > 4 ? 138 : 118;
      return {
        row,
        x: Math.round(center[0] + Math.cos(angle) * radiusX),
        y: Math.round(center[1] + Math.sin(angle) * radiusY)
      };
    });
    for (const point of positions) {
      pieces.push(svgNode(namespace, docRef, "line", {
        x1: center[0], y1: center[1], x2: point.x, y2: point.y, class: "diagram-link"
      }));
    }
    pieces.push(svgNode(namespace, docRef, "circle", {
      cx: center[0], cy: center[1], r: 44, class: "diagram-core"
    }));
    pieces.push(svgNode(namespace, docRef, "text", {
      x: center[0], y: center[1] - 3, class: "diagram-node-label"
    }, "ANSWER"));
    pieces.push(svgNode(namespace, docRef, "text", {
      x: center[0], y: center[1] + 14, class: "diagram-confidence-label"
    }, rows.length + " sources"));

    positions.forEach((point, index) => {
      const group = svgNode(namespace, docRef, "g", {
        class: "diagram-node",
        tabindex: "0",
        role: "button",
        focusable: "true",
        "aria-label": "Evidence " + (index + 1) + ", confidence " + point.row.confidence + " percent"
      });
      const radius = 20 + Math.round(point.row.confidence / 8);
      group.append(
        svgNode(namespace, docRef, "circle", {
          cx: point.x,
          cy: point.y,
          r: radius,
          fill: confidenceHex(point.row.confidence),
          "fill-opacity": ".28",
          stroke: confidenceHex(point.row.confidence),
          "stroke-width": "2.5"
        }),
        svgNode(namespace, docRef, "text", {
          x: point.x,
          y: point.y + 3,
          class: "diagram-node-label"
        }, String(index + 1)),
        svgNode(namespace, docRef, "text", {
          x: point.x,
          y: Math.min(402, point.y + radius + 18),
          class: "diagram-confidence-label"
        }, point.row.confidence + "%")
      );
      const describe = () => {
        refs.diagramDetails.replaceChildren();
        const detail = docRef.createElement("p");
        const strong = docRef.createElement("strong");
        strong.textContent = point.row.title + ": ";
        detail.append(strong, docRef.createTextNode(
          (point.row.snippet || point.row.source || "No snippet reported.") + " Confidence " + point.row.confidence + "%."
        ));
        refs.diagramDetails.append(detail);
      };
      group.addEventListener("click", describe);
      group.addEventListener("keydown", event => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        describe();
      });
      pieces.push(group);
    });
    svg.replaceChildren(...pieces);
    springIn(svg, motionQuery, { distance: 10, duration: 380 });
  }

  function update(raw, evidence) {
    renderCode(extractCodeBlocks(raw));
    renderMath(extractMathBlocks(raw));
    renderEvidence(evidence);
  }

  function copyText(key, button) {
    const [kind, rawIndex] = key.split("-");
    const index = Number(rawIndex);
    const value = kind === "code" ? state.code[index]?.code : state.math[index]?.source;
    if (!value) return;
    const done = () => {
      button.textContent = "Copied";
      win.setTimeout(() => { button.textContent = kind === "code" ? "Copy" : "Copy TeX"; }, 1100);
    };
    if (win.navigator.clipboard?.writeText) {
      win.navigator.clipboard.writeText(value).then(done).catch(() => { button.textContent = "Copy failed"; });
      return;
    }
    const scratch = doc.createElement("textarea");
    scratch.value = value;
    scratch.style.position = "fixed";
    scratch.style.opacity = "0";
    doc.body.append(scratch);
    scratch.select();
    try {
      doc.execCommand("copy");
      done();
    } catch {
      button.textContent = "Copy failed";
    } finally {
      scratch.remove();
    }
  }

  clear();
  return { state, clear, update, renderEvidence, copyText };
}

function createPalette(doc, win, refs, actions, motionQuery) {
  let open = false;
  let selected = 0;
  let lastFocus = null;
  let visibleCommands = [];

  function commands() {
    return actions.getCommands();
  }

  function render() {
    const filter = refs.paletteFilter.value.trim().toLowerCase();
    visibleCommands = commands().filter(command => {
      const haystack = (command.title + " " + command.detail + " " + command.id).toLowerCase();
      return !filter || haystack.includes(filter);
    });
    selected = Math.min(selected, Math.max(0, visibleCommands.length - 1));
    refs.paletteResults.replaceChildren();
    if (!visibleCommands.length) {
      const empty = doc.createElement("p");
      empty.className = "palette-empty";
      empty.textContent = "No matching command.";
      refs.paletteResults.append(empty);
      return;
    }
    visibleCommands.forEach((command, index) => {
      const button = doc.createElement("button");
      button.type = "button";
      button.className = "palette-option";
      button.id = "palette-option-" + command.id;
      button.setAttribute("role", "option");
      button.setAttribute("aria-selected", String(index === selected));
      const title = doc.createElement("span");
      title.className = "palette-option-title";
      title.textContent = command.title;
      const key = doc.createElement("span");
      key.className = "palette-option-kbd";
      key.textContent = command.key || "";
      const detail = doc.createElement("span");
      detail.className = "palette-option-detail";
      detail.textContent = command.detail;
      button.append(title, key, detail);
      button.addEventListener("click", () => execute(index));
      button.addEventListener("mousemove", () => {
        if (selected === index) return;
        selected = index;
        paintSelection();
      });
      refs.paletteResults.append(button);
    });
  }

  function paintSelection() {
    [...refs.paletteResults.querySelectorAll(".palette-option")].forEach((button, index) => {
      button.setAttribute("aria-selected", String(index === selected));
    });
    const active = refs.paletteResults.children[selected];
    if (active?.id) refs.paletteFilter.setAttribute("aria-activedescendant", active.id);
  }

  function execute(index) {
    const command = visibleCommands[index];
    if (!command) return;
    close();
    command.run();
  }

  function openPalette() {
    if (open) return;
    open = true;
    lastFocus = doc.activeElement;
    refs.commandPalette.hidden = false;
    refs.paletteFilter.value = "";
    selected = 0;
    render();
    springIn(refs.commandPalette.querySelector(".palette-card"), motionQuery, {
      frames: springFrames(18, true),
      duration: 460
    });
    refs.paletteFilter.focus();
  }

  function close() {
    if (!open) return;
    open = false;
    refs.commandPalette.hidden = true;
    refs.paletteFilter.removeAttribute("aria-activedescendant");
    if (lastFocus?.focus) lastFocus.focus();
  }

  refs.paletteOpen.addEventListener("click", openPalette);
  refs.paletteClose.addEventListener("click", close);
  refs.commandPalette.addEventListener("click", event => {
    if (event.target?.hasAttribute?.("data-palette-close")) close();
  });
  refs.paletteFilter.addEventListener("input", () => {
    selected = 0;
    render();
  });
  refs.paletteFilter.addEventListener("keydown", event => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!visibleCommands.length) return;
      selected = (selected + (event.key === "ArrowDown" ? 1 : -1) + visibleCommands.length) % visibleCommands.length;
      paintSelection();
    }
    if (event.key === "Enter") {
      event.preventDefault();
      execute(selected);
    }
  });
  doc.addEventListener("keydown", event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      if (open) close();
      else openPalette();
      return;
    }
    if (!open) return;
    if (event.key === "Escape") {
      event.preventDefault();
      close();
    }
  });

  return { open: openPalette, close, render, isOpen: () => open };
}

function start(doc, win) {
  const ids = [
    "mode-label", "stage-toggle", "palette-open", "split-workspace", "stream-status", "empty-state",
    "transcript", "composer", "mode-switch", "prompt", "stop-button", "send-button", "artifact-stage",
    "stage-sheet-toggle", "artifact-stage-body", "code-count", "math-count", "evidence-count",
    "panel-code", "panel-math", "panel-diagram", "panel-evidence", "code-empty", "math-empty",
    "diagram-empty", "evidence-empty", "code-artifacts", "math-artifacts", "evidence-list",
    "evidence-diagram", "diagram-details", "command-palette", "palette-close", "palette-filter", "palette-results"
  ];
  const refs = {};
  for (const id of ids) {
    refs[id.replace(/-([a-z])/g, (_, character) => character.toUpperCase())] = doc.getElementById(id);
  }
  refs.commandPalette = doc.getElementById("command-palette");

  const motionQuery = typeof win.matchMedia === "function"
    ? win.matchMedia("(prefers-reduced-motion: reduce)")
    : { matches: false };
  const demo = isDemoMode(win.location.search);
  const artifactStore = createArtifactStore(doc, refs, motionQuery, win);
  let active = null;
  let activeTurn = null;
  let turnIndex = 0;

  refs.modeLabel.textContent = demo ? "Demo playback" : "Live stream";
  refs.modeSwitch.textContent = demo ? "Live stream" : "Demo playback";
  refs.modeSwitch.href = demo ? win.location.pathname : "?demo=1";

  function isMobileSheet() {
    return typeof win.matchMedia === "function" && win.matchMedia("(max-width: 768px)").matches;
  }

  function setStageOpen(open, focusStage = false) {
    refs.splitWorkspace.dataset.stageOpen = String(open);
    refs.stageToggle.setAttribute("aria-pressed", String(open));
    refs.stageSheetToggle.setAttribute("aria-expanded", String(open));
    if (open) {
      springIn(refs.artifactStage, motionQuery, { distance: isMobileSheet() ? 34 : 12, duration: 430 });
      if (focusStage) {
        const selected = refs.artifactStage.querySelector("[role='tab'][aria-selected='true']");
        selected?.focus();
      }
    }
  }

  function switchTab(name, focusPanel = false) {
    const tabs = [...refs.artifactStage.querySelectorAll("[role='tab']")];
    for (const tab of tabs) {
      const selected = tab.dataset.tab === name;
      tab.setAttribute("aria-selected", String(selected));
      const panel = doc.getElementById(tab.getAttribute("aria-controls"));
      if (panel) panel.hidden = !selected;
    }
    const panel = doc.getElementById("panel-" + name);
    if (panel) {
      springIn(panel, motionQuery, { distance: 8, duration: 290 });
      if (focusPanel) panel.focus();
    }
  }

  function focusEvidence(number) {
    setStageOpen(true);
    switchTab("evidence");
    win.setTimeout(() => {
      const card = doc.getElementById("evidence-card-" + number);
      if (!card) return;
      card.scrollIntoView({ block: "nearest", behavior: motionQuery.matches ? "auto" : "smooth" });
      springIn(card, motionQuery, { distance: 7, duration: 260 });
    }, 30);
  }

  const paletteActions = {
    getCommands() {
      const rows = [
        {
          id: "focus-composer",
          title: "Focus composer",
          detail: "Move keyboard focus to the question input.",
          key: "Ctrl K",
          run: () => refs.prompt.focus()
        },
        {
          id: "toggle-stage",
          title: refs.splitWorkspace.dataset.stageOpen === "true" ? "Collapse artifact stage" : "Open artifact stage",
          detail: "Toggle the split inspection plane without losing the chat position.",
          run: () => setStageOpen(refs.splitWorkspace.dataset.stageOpen !== "true", true)
        },
        {
          id: "tab-code",
          title: "Open code artifacts",
          detail: artifactStore.state.code.length + " extracted code block" + (artifactStore.state.code.length === 1 ? "" : "s") + ".",
          run: () => { setStageOpen(true); switchTab("code", true); }
        },
        {
          id: "tab-math",
          title: "Open math artifacts",
          detail: artifactStore.state.math.length + " extracted TeX expression" + (artifactStore.state.math.length === 1 ? "" : "s") + ".",
          run: () => { setStageOpen(true); switchTab("math", true); }
        },
        {
          id: "tab-diagram",
          title: "Open evidence diagram",
          detail: "Show the spatial confidence constellation for retrieved evidence.",
          run: () => { setStageOpen(true); switchTab("diagram", true); }
        },
        {
          id: "tab-evidence",
          title: "Open confidence heatmap",
          detail: artifactStore.state.evidence.length + " evidence card" + (artifactStore.state.evidence.length === 1 ? "" : "s") + " ranked by confidence.",
          run: () => { setStageOpen(true); switchTab("evidence", true); }
        },
        {
          id: "mode-switch",
          title: demo ? "Switch to live stream" : "Open deterministic demo",
          detail: demo ? "Return to the same-origin live stream mode." : "Replay a local fixture without network access.",
          run: () => { win.location.href = refs.modeSwitch.href; }
        }
      ];
      if (active) {
        rows.splice(1, 0, {
          id: "stop-run",
          title: "Stop active run",
          detail: "Cancel the in-flight stream or demo playback.",
          run: () => active.abort(new Error("Stopped by command palette."))
        });
      }
      if (artifactStore.state.evidence.length) {
        const top = artifactStore.state.evidence.reduce((best, row) => row.confidence > best.confidence ? row : best, artifactStore.state.evidence[0]);
        rows.push({
          id: "top-evidence",
          title: "Inspect strongest evidence",
          detail: top.title + " · " + top.confidence + "% confidence.",
          run: () => focusEvidence(top.index + 1)
        });
      }
      return rows;
    }
  };
  createPalette(doc, win, refs, paletteActions, motionQuery);

  refs.stageToggle.addEventListener("click", () => {
    setStageOpen(refs.splitWorkspace.dataset.stageOpen !== "true", true);
  });
  refs.stageSheetToggle.addEventListener("click", () => {
    setStageOpen(refs.splitWorkspace.dataset.stageOpen !== "true", false);
  });
  refs.artifactStage.addEventListener("click", event => {
    const copy = event.target?.closest?.("[data-copy-artifact]");
    if (copy) artifactStore.copyText(copy.dataset.copyArtifact, copy);
  });
  for (const tab of refs.artifactStage.querySelectorAll("[role='tab']")) {
    tab.addEventListener("click", () => switchTab(tab.dataset.tab, false));
    tab.addEventListener("keydown", event => {
      if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
      event.preventDefault();
      const tabs = [...refs.artifactStage.querySelectorAll("[role='tab']")];
      const current = tabs.indexOf(tab);
      const next = tabs[(current + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length];
      next.focus();
      switchTab(next.dataset.tab, false);
    });
  }
  doc.addEventListener("click", event => {
    const jump = event.target?.closest?.("[data-evidence-jump]");
    if (!jump) return;
    event.preventDefault();
    focusEvidence(Number(jump.dataset.evidenceJump));
  });

  function createTurn(question) {
    const elements = createTurnElements(doc, refs.transcript, question);
    const started = win.performance.now();
    let raw = "";
    let shown = "";
    let frame = 0;
    let evidence = [];
    let incomplete = false;

    function preview() {
      frame = 0;
      const visible = visibleAnswer(raw, true);
      if (visible === shown) return;
      const prefix = visible.startsWith(shown) ? shown.length : 0;
      if (prefix === 0) elements.preview.replaceChildren();
      const token = doc.createElement("span");
      token.className = "stream-token";
      token.textContent = visible.slice(prefix);
      elements.preview.append(token);
      shown = visible;
    }

    function onEvent(event) {
      if (event.type === "status") refs.streamStatus.textContent = statusPhase(event);
      const evidencePayload = eventEvidence(event);
      if (evidencePayload) {
        evidence = evidenceRows(evidencePayload);
        artifactStore.renderEvidence(evidence);
      }
      if (event.type === "token" || event.type === "message") {
        const token = eventToken(event);
        if (token) {
          raw += token;
          if (!frame) frame = win.requestAnimationFrame(preview);
        }
      }
      if (event.type === "final") {
        const finalText = eventToken(event);
        if (finalText.trim()) raw = finalText;
        const finalEvidence = eventEvidence(event);
        if (finalEvidence) {
          evidence = evidenceRows(finalEvidence);
          artifactStore.renderEvidence(evidence);
        }
        incomplete = event.generationTermination?.status === "incomplete" || event.generationTermination?.partial === true;
      }
    }

    function finish() {
      if (frame) win.cancelAnimationFrame(frame);
      elements.preview.hidden = true;
      elements.rendered.hidden = false;
      renderAnswer(elements.rendered, raw, win, evidence, "turn-" + turnIndex);
      artifactStore.update(visibleAnswer(raw), evidence);
      springIn(elements.article, motionQuery, { distance: 9, duration: 320 });
      const elapsed = ((win.performance.now() - started) / 1000).toFixed(1);
      return incomplete ? "Partial answer · " + elapsed + " s" : "Complete · " + elapsed + " s";
    }

    function fail(message) {
      if (frame) win.cancelAnimationFrame(frame);
      const note = doc.createElement("p");
      note.className = "stream-error";
      note.textContent = message;
      elements.shell.append(note);
    }

    return { elements, onEvent, finish, fail, evidence: () => evidence };
  }

  function setRunning(running) {
    refs.sendButton.disabled = running;
    refs.stopButton.hidden = !running;
    refs.prompt.readOnly = running;
  }

  async function run(question) {
    if (active || !question) return;
    const controller = new AbortController();
    active = controller;
    turnIndex += 1;
    const turn = createTurn(question);
    activeTurn = turn;
    refs.emptyState.hidden = true;
    setRunning(true);
    refs.streamStatus.textContent = demo ? "Playing demo" : "Connecting";
    artifactStore.clear();
    springIn(turn.elements.article, motionQuery, { distance: 12, duration: 330 });

    try {
      if (demo) {
        await playDemo(event => turn.onEvent(event), ms => waitFor(win, ms, controller.signal));
      } else {
        await streamLive(win.fetch.bind(win), chatRequest(question, { cookie: doc.cookie }), controller.signal, event => turn.onEvent(event));
      }
      refs.streamStatus.textContent = turn.finish();
    } catch (error) {
      const aborted = controller.signal.aborted;
      const message = aborted ? "Run stopped." : label(error?.message || "The stream failed.", 180);
      turn.fail(message);
      refs.streamStatus.textContent = aborted ? "Stopped" : "Stream failed";
    } finally {
      active = null;
      activeTurn = null;
      setRunning(false);
      refs.prompt.focus();
    }
  }

  refs.composer.addEventListener("submit", event => {
    event.preventDefault();
    const question = refs.prompt.value.trim();
    if (!question || active) return;
    refs.prompt.value = "";
    run(question);
  });
  refs.stopButton.addEventListener("click", () => {
    if (active) active.abort(new Error("Stopped by user."));
  });
  refs.composer.addEventListener("keydown", event => {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      event.preventDefault();
      refs.composer.requestSubmit();
    }
  });

  setStageOpen(true);
  switchTab("code");
  refs.prompt.focus();
  if (demo) {
    refs.prompt.value = DEMO.question;
  }
}

if (typeof document !== "undefined") {
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => start(document, window), { once: true });
  } else {
    start(document, window);
  }
}
