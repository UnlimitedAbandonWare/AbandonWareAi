"use strict";

const DEMO = {
  question: "종이의 결을 살린 AI 대화면은 어떻게 달라져야 할까요?",
  answer: String.raw`### 여백이 먼저 답하는 화면

핵심은 더 많은 패널이 아니라 **읽는 순서가 보이는 판면**입니다. 질문은 활자로 놓고, 근거는 본문 밖 여백에 두며, 생성 중인 토큰은 잉크가 마르듯 짧게 떠오르게 합니다. [1][2]

**편집형 인터페이스의 규칙**은 단순합니다. 본문은 한 줄에 너무 많은 글자를 싣지 않고, 인용 번호는 문장에서 바로 확인하며, 코드와 수식은 인쇄물의 별도 판처럼 다룹니다. [3]

${"```"}js
const rhythm = tokens.map((token, index) => ({
  token,
  delay: Math.min(index * 18, 180)
}));
const legible = rhythm.filter(entry => entry.token.trim().length > 0);
${"```"}

판면의 밀도는 아래 비율처럼 조정할 수 있습니다. [4]

$$D = \frac{w_{\mathrm{text}}}{w_{\mathrm{text}} + w_{\mathrm{margin}}}$$

마지막으로 모바일에서는 여백의 주석을 본문 아래에 그대로 펼칩니다. 정보량을 줄이지 않되, 가로 스크롤 없이 같은 순서로 읽히게 하는 것이 이 프로토타입의 기준입니다.`,
  evidence: [
    { title: "스위스 그리드와 기준선", source: "Atelier layout study, plate 01", kind: "reference" },
    { title: "본문과 주석의 거리", source: "Tufte margin-note reading pattern", kind: "citation" },
    { title: "인쇄물처럼 다루는 코드 판", source: "Tactile artifact proof, local fixture", kind: "citation" },
    { title: "본문 대 여백 밀도식", source: "Editorial density worksheet", kind: "reference" }
  ]
};

const TERMINAL_EVENTS = new Set(["final", "error", "stream_failed"]);
const PHASE_LABELS = {
  route: "Routing",
  routing: "Routing",
  model_selection: "Routing",
  context: "Reading context",
  context_ready: "Reading context",
  retrieve: "Retrieving",
  retrieval: "Retrieving",
  search: "Searching",
  web: "Searching",
  evidence: "Setting evidence",
  answer: "Composing",
  generation: "Composing",
  recover: "Recovering",
  recovery: "Recovering",
  fallback: "Recovering",
  rag_inspector: "Retrieving"
};

function isDemoMode(search) {
  return new URLSearchParams(search).get("demo") === "1";
}

function label(value, length) {
  return typeof value === "string"
    ? value.replace(/[\u0000-\u001f\u007f]/g, " ").trim().slice(0, length)
    : "";
}

function visibleAnswer(text, streaming = false) {
  const hidden = /<(\/?)(think|thinking|reasoning|analysis)\s*>/gi;
  const openTags = [];
  let visible = "";
  let cursor = 0;
  for (const tag of text.matchAll(hidden)) {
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

async function playDemo(onEvent, wait) {
  const stages = ["route", "context", "retrieve", "evidence", "answer"];
  for (const stage of stages) {
    await wait(stage === "answer" ? 240 : 150);
    onEvent({ type: "status", statusSignal: { phase: stage } });
    if (stage === "evidence") onEvent({ type: "evidence", evidence: DEMO.evidence });
    if (stage !== "answer") continue;
    const chunks = DEMO.answer.match(/(?:\S+\s*){1,2}/g) || [DEMO.answer];
    for (const chunk of chunks) {
      await wait(42);
      onEvent({ type: "token", data: chunk });
    }
  }
  onEvent({ type: "final", data: DEMO.answer, evidence: DEMO.evidence, modelUsed: "Deterministic local fixture" });
}

function parseMarkdown(marked, answer) {
  const math = {
    name: "atelierMath",
    level: "inline",
    start: source => source.indexOf("$"),
    tokenizer(source) {
      const match = /^(?:\$\$[\s\S]+?\$\$|\$[^\n$]+\$)/.exec(source);
      if (match) return { type: "atelierMath", raw: match[0] };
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

function enhanceCodeCards(fragment, doc) {
  for (const pre of [...fragment.querySelectorAll("pre")]) {
    const code = pre.querySelector("code");
    if (code) colorCode(code, doc);
    const figure = doc.createElement("figure");
    figure.className = "code-card";
    const caption = doc.createElement("figcaption");
    const title = doc.createElement("span");
    title.textContent = "Typeset code plate";
    const copy = doc.createElement("button");
    copy.type = "button";
    copy.className = "copy-code";
    copy.dataset.copyCode = "";
    copy.textContent = "Copy";
    caption.append(title, copy);
    pre.parentNode.replaceChild(figure, pre);
    figure.append(caption, pre);
  }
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

function enhanceHeadings(fragment, doc, headingPrefix) {
  [...fragment.querySelectorAll("h1, h2, h3, h4")].forEach((heading, index) => {
    const id = `${headingPrefix}-section-${index + 1}`;
    heading.id = id;
    const anchor = doc.createElement("a");
    anchor.className = "heading-anchor";
    anchor.href = "#" + id;
    anchor.setAttribute("aria-label", "Link to this answer section");
    anchor.textContent = "#";
    heading.append(anchor);
  });
}

function enhanceCitations(fragment, doc, citationCount, citationPrefix) {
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
      if (number >= 1 && number <= citationCount) {
        const link = doc.createElement("a");
        link.className = "citation-marker";
        link.href = "#" + citationPrefix + "-citation-" + number;
        link.setAttribute("aria-label", "Jump to margin note " + number);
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

function renderAnswer(target, raw, libs, citationCount, headingPrefix) {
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
        enhanceHeadings(fragment, doc, headingPrefix);
        enhanceCodeCards(fragment, doc);
        decorateMath(fragment, doc, libs.katex);
        enhanceCitations(fragment, doc, citationCount, headingPrefix);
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

function evidenceRows(items) {
  return Array.isArray(items) ? items.filter(item => item && typeof item === "object").map(item => ({
    title: label(item.title, 110) || "Untitled source",
    source: label(item.source, 150),
    kind: item.kind === "reference" ? "reference" : "citation"
  })) : [];
}

function createEvidenceRail(doc, refs) {
  return function setEvidence(items, observed = true, citationPrefix = "") {
    const rows = evidenceRows(items);
    refs.evidenceCount.textContent = observed ? String(rows.length) : "—";
    refs.evidenceEmpty.hidden = rows.length > 0;
    refs.citationList.replaceChildren(...rows.map((row, index) => {
      const item = doc.createElement("li");
      item.id = (citationPrefix ? citationPrefix + "-citation-" : "citation-") + (index + 1);
      const title = doc.createElement("strong");
      title.className = "citation-title";
      title.textContent = row.title;
      const source = doc.createElement("span");
      source.className = "citation-source";
      source.textContent = row.source || "Source label unavailable.";
      const kind = doc.createElement("span");
      kind.className = "citation-kind";
      kind.textContent = row.kind;
      item.append(title, source, kind);
      return item;
    }));
    return rows;
  };
}

function statusPhase(event) {
  const signal = event.statusSignal || event.status_signal || event.signal || event;
  const phase = signal?.phase || signal?.code || "";
  return PHASE_LABELS[phase] || (phase ? label(phase, 42) : "Working");
}

function createTurnElements(doc, transcript, question) {
  const item = doc.createElement("li");
  item.className = "turn-item";
  const article = doc.createElement("article");
  article.className = "turn";
  const questionLine = doc.createElement("p");
  questionLine.className = "question";
  const questionLabel = doc.createElement("span");
  questionLabel.textContent = "Question";
  const questionText = doc.createElement("strong");
  questionText.textContent = question;
  questionLine.append(questionLabel, questionText);
  const sheet = doc.createElement("div");
  sheet.className = "answer-sheet";
  sheet.dataset.streaming = "true";
  const preview = doc.createElement("div");
  preview.className = "stream-preview";
  preview.setAttribute("aria-label", "Streaming answer preview");
  const rendered = doc.createElement("div");
  rendered.className = "rendered-answer";
  rendered.setAttribute("aria-label", "Assistant answer");
  rendered.hidden = true;
  sheet.append(preview, rendered);
  article.append(questionLine, sheet);
  item.append(article);
  transcript.append(item);
  return { item, sheet, preview, rendered };
}

function createTurn(win, refs, elements, setEvidence, turnIndex) {
  const doc = elements.rendered.ownerDocument;
  const citationPrefix = "turn-" + turnIndex;
  const started = win.performance.now();
  let raw = "";
  let shown = "";
  let frame = 0;
  let events = 0;
  let citationCount = 0;
  let incomplete = false;

  function clock() {
    refs.elapsed.textContent = ((win.performance.now() - started) / 1000).toFixed(1) + " s";
  }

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
    events += 1;
    refs.eventCount.textContent = String(events);
    clock();
    if (event.type === "status") refs.streamStatus.textContent = statusPhase(event);
    if (event.type === "evidence" || (event.type === "final" && Array.isArray(event.evidence))) {
      const rows = setEvidence(event.evidence, true, citationPrefix);
      citationCount = rows.length;
    }
    if ((event.type === "token" || event.type === "message") && typeof event.data === "string") {
      raw += event.data;
      if (!frame) frame = win.requestAnimationFrame(preview);
    }
    if (event.type === "final") {
      if (typeof event.data === "string" && event.data.trim()) raw = event.data;
      refs.modelUsed.textContent = label(event.modelUsed || event.observedModel || event.observed_model, 90) || "—";
      incomplete = event.generationTermination?.status === "incomplete" || event.generationTermination?.partial === true;
    }
  }

  function finish() {
    if (frame) win.cancelAnimationFrame(frame);
    elements.sheet.dataset.streaming = "false";
    elements.preview.hidden = true;
    elements.rendered.hidden = false;
    clock();
    renderAnswer(elements.rendered, raw, win, citationCount, citationPrefix);
  }

  function fail(message) {
    const note = doc.createElement("p");
    note.className = "stream-error";
    note.textContent = message;
    elements.sheet.append(note);
  }

  clock();
  return {
    onEvent,
    finish,
    fail,
    clock,
    outcome: () => incomplete ? "Partial answer" : "Complete"
  };
}

function setupTheme(doc, win, button) {
  function apply(theme) {
    const next = theme === "obsidian" ? "obsidian" : "paper";
    doc.documentElement.dataset.theme = next;
    button.setAttribute("aria-pressed", String(next === "obsidian"));
    button.textContent = next === "obsidian" ? "Paper" : "Obsidian";
    try { win.localStorage.setItem("atelier-theme", next); } catch { /* optional persistence */ }
  }
  let initial = "paper";
  try { initial = win.localStorage.getItem("atelier-theme") || "paper"; } catch { /* use the page default */ }
  apply(initial);
  button.addEventListener("click", () => {
    apply(doc.documentElement.dataset.theme === "obsidian" ? "paper" : "obsidian");
  });
}

function setupAnchorSpy(doc, win) {
  const links = [...doc.querySelectorAll("[data-anchor-link]")];
  const pairs = links.map(link => [link, doc.getElementById(link.dataset.anchorLink)]).filter(([, section]) => section);
  if (!pairs.length || typeof win.IntersectionObserver !== "function") return;
  const observer = new win.IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      for (const [link, section] of pairs) {
        if (section === entry.target) link.setAttribute("aria-current", "true");
        else link.removeAttribute("aria-current");
      }
    }
  }, { rootMargin: "-28% 0px -58% 0px", threshold: 0.01 });
  for (const [, section] of pairs) observer.observe(section);
}

function setupCopyButtons(doc, win) {
  doc.addEventListener("click", event => {
    const button = event.target?.closest?.("[data-copy-code]");
    if (!button) return;
    const pre = button.closest(".code-card")?.querySelector("pre");
    if (!pre) return;
    const done = () => {
      button.textContent = "Copied";
      win.setTimeout(() => { button.textContent = "Copy"; }, 1200);
    };
    if (win.navigator.clipboard?.writeText) {
      win.navigator.clipboard.writeText(pre.textContent).then(done).catch(() => {
        button.textContent = "Copy failed";
      });
      return;
    }
    const scratch = doc.createElement("textarea");
    scratch.value = pre.textContent;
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
  });
}

function start(doc, win) {
  const refs = {};
  for (const id of ["mode-label", "theme-toggle", "stream-status", "empty-state", "transcript",
    "evidence-count", "evidence-empty", "citation-list", "model-used", "elapsed", "event-count",
    "mode-switch", "chat-form", "prompt", "stop-button", "send-button"]) {
    refs[id.replace(/-([a-z])/g, (_, character) => character.toUpperCase())] = doc.getElementById(id);
  }

  const demo = isDemoMode(win.location.search);
  const setEvidence = createEvidenceRail(doc, refs);
  let active = null;
  let turnIndex = 0;

  setupTheme(doc, win, refs.themeToggle);
  setupAnchorSpy(doc, win);
  setupCopyButtons(doc, win);
  setEvidence([], false);

  async function run(question) {
    if (active || !question) return;
    const controller = new AbortController();
    active = controller;
    turnIndex += 1;
    const currentTurn = turnIndex;
    refs.emptyState.hidden = true;
    refs.sendButton.disabled = true;
    refs.stopButton.hidden = false;
    refs.streamStatus.textContent = demo ? "Playing demo" : "Connecting";
    refs.modelUsed.textContent = "—";
    refs.eventCount.textContent = "0";
    refs.elapsed.textContent = "0.0 s";
    setEvidence([], false);
    const elements = createTurnElements(doc, refs.transcript, question);
    elements.item.scrollIntoView({ block: "nearest" });
    const turn = createTurn(win, refs, elements, setEvidence, currentTurn);
    const timer = win.setInterval(turn.clock, 100);
    const receive = event => {
      if (controller.signal.aborted) return;
      if (!demo && event.type !== "status" && refs.streamStatus.textContent === "Connecting") {
        refs.streamStatus.textContent = "Streaming";
      }
      turn.onEvent(event);
    };

    try {
      if (demo) {
        await playDemo(receive, ms => waitFor(win, ms, controller.signal));
      } else {
        const request = chatRequest(question, {
          token: doc.querySelector('meta[name="_csrf"]')?.content,
          header: doc.querySelector('meta[name="_csrf_header"]')?.content,
          cookie: doc.cookie,
          requestId: win.crypto?.randomUUID?.()
        });
        await streamLive(win.fetch.bind(win), request, controller.signal, receive);
      }
      refs.streamStatus.textContent = turn.outcome();
    } catch (error) {
      const message = controller.signal.aborted ? "Viewing stopped"
        : error instanceof TypeError ? "Connection interrupted"
        : error?.message || "The stream could not finish.";
      refs.streamStatus.textContent = message;
      turn.fail(message);
    } finally {
      win.clearInterval(timer);
      turn.finish();
      refs.stopButton.hidden = true;
      refs.sendButton.disabled = false;
      active = null;
    }
  }

  refs.stopButton.addEventListener("click", () => {
    active?.abort();
    refs.prompt.focus();
  });
  refs.chatForm.addEventListener("submit", event => {
    event.preventDefault();
    void run(demo ? DEMO.question : refs.prompt.value.trim());
  });

  if (demo) {
    refs.modeLabel.textContent = "Demo playback";
    refs.modeSwitch.textContent = "Live stream";
    refs.modeSwitch.href = "./index.html";
    refs.prompt.value = DEMO.question;
    refs.prompt.readOnly = true;
    refs.sendButton.textContent = "Replay demo";
    void run(DEMO.question);
  }
}

if (typeof module === "object" && module.exports) {
  module.exports = {
    DEMO,
    isDemoMode,
    visibleAnswer,
    createSseParser,
    decodeSseFrame,
    chatRequest,
    streamLive,
    playDemo,
    renderAnswer,
    evidenceRows
  };
} else {
  start(document, window);
}
