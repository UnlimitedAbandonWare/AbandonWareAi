"use strict";

const STAGES = ["route", "context", "retrieve", "evidence", "answer", "recover"];
const OBSERVED_STAGE = new Map(Object.entries({
  route: "route", routing: "route", model_selection: "route",
  context: "context", context_ready: "context", understanding: "context",
  plan: "route", retrieve: "retrieve", retrieval: "retrieve", search: "retrieve", web: "retrieve",
  evidence: "evidence", answer: "answer", generation: "answer",
  recover: "recover", recovery: "recover", fallback: "recover", retry: "recover"
}));

const DEMO = {
  question: "서울의 작은 공공도서관에 오후 빛을 들이려면 어떻게 설계해야 할까요?",
  answer: String.raw`### 빛이 낮아지는 열람실

서향 유리를 넓히기보다, 처마 깊이를 먼저 정합니다. 높은 창에서 들어온 빛은 밝은 천장으로 보내고, 낮은 창은 앉은 사람의 시야와 마당을 잇습니다. [1][2]

**늦은 오후를 기준으로 단면을 자릅니다.** 서가 뒤의 간접광은 남겨 두되, 책상 위 직사광이 길어지는 시간만 표시합니다. [3]

${"```"}js
const daylightHours = hours.filter(hour => hour.illuminance >= 300);
const coverage = daylightHours.length / hours.length;
${"```"}

유효 채광 시간의 비율은 아래처럼 기록합니다. [4]

$$R = \frac{t_{\mathrm{lit}}}{t_{\mathrm{open}}} \times 100\%$$

마지막으로 같은 자리에서 오전과 오후를 비교해 차양 각도를 조정합니다.`,
  evidence: [
    { title: "서향 입면 · 처마 단면", kind: "citation", source: "도면 A–03" },
    { title: "창턱 높이와 열람석 시야", kind: "citation", source: "도면 A–08" },
    { title: "오후 4시 일사 경로", kind: "citation", source: "현장 관찰 기록" },
    { title: "유효 채광 시간 산정", kind: "citation", source: "채광 계산 노트" },
    { title: "차양 각도 비교", kind: "reference", source: "계절별 모형 검토" }
  ]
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
    try { headers["X-XSRF-TOKEN"] = decodeURIComponent(xsrf); } catch { /* malformed cookie */ }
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
      await wait(44);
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
  // Keep Markdown punctuation escapes out of TeX spans until KaTeX reads them.
  const math = {
    name: "observatoryMath",
    level: "inline",
    start: source => source.indexOf("$"),
    tokenizer(source) {
      const match = /^(?:\$\$[\s\S]+?\$\$|\$[^\n$]+\$)/.exec(source);
      if (match) return { type: "observatoryMath", raw: match[0] };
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
    } catch { /* Markdown vendor failure falls back to text. */ }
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
  const walker = doc.createTreeWalker(fragment, 4); // NodeFilter.SHOW_TEXT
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
  const positions = [[64, 43], [253, 43], [274, 136], [160, 155], [47, 137]];
  let rows = [];
  let active = -1;

  function graph() {
    function svg(tag, attrs, text) {
      const node = doc.createElementNS(refs.graph.namespaceURI, tag);
      for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
      if (text) node.textContent = text;
      return node;
    }
    const orbit = svg("ellipse", { cx: 160, cy: 91, rx: 116, ry: 65, class: "graph-orbit" });
    const nodes = rows.slice(0, positions.length).map((row, index) => {
      const [cx, cy] = positions[index];
      return [
        svg("line", { x1: 160, y1: 91, x2: cx, y2: cy, class: "graph-edge " + row.kind }),
        svg("circle", { cx, cy, r: 14, class: "graph-source" + (index === active ? " selected" : "") }),
        svg("text", { x: cx, y: cy + 4, "text-anchor": "middle", class: "graph-number" }, String(index + 1))
      ];
    });
    refs.graph.replaceChildren(orbit, ...nodes.flat(),
      svg("circle", { cx: 160, cy: 91, r: 21, class: "graph-center" }),
      svg("text", { x: 160, y: 95, "text-anchor": "middle", class: "graph-center-number" }, "A"));
    refs.graph.toggleAttribute("hidden", rows.length === 0);
  }

  function setEvidence(items, observed = true) {
    rows = evidenceRows(items);
    active = -1;
    refs.evidenceList.replaceChildren();
    refs.evidenceDetail.hidden = true;
    refs.evidenceCount.textContent = observed ? String(rows.length) : "—";
    refs.evidenceNote.textContent = rows.length
      ? "A marks the answer. Solid lines show citations. Dotted lines show references."
      : observed ? "The server reported no evidence sources." : "Waiting for an evidence signal.";
    graph();
    rows.forEach((row, index) => {
      const item = doc.createElement("li");
      const button = doc.createElement("button");
      const number = doc.createElement("span");
      button.type = "button";
      button.setAttribute("aria-pressed", "false");
      number.textContent = String(index + 1).padStart(2, "0");
      button.append(number, doc.createTextNode(row.title));
      button.addEventListener("click", () => {
        if (active >= 0) refs.evidenceList.children[active].firstElementChild.setAttribute("aria-pressed", "false");
        active = index;
        button.setAttribute("aria-pressed", "true");
        refs.evidenceDetail.textContent = row.source || "Source label unavailable.";
        refs.evidenceDetail.hidden = false;
        graph();
      });
      item.append(button);
      refs.evidenceList.append(item);
    });
  }

  return setEvidence;
}

function setupPalette(doc, refs, commands) {
  let opener;
  function draw() {
    const term = refs.paletteFilter.value.trim().toLowerCase();
    const options = commands.filter(([title]) => title.toLowerCase().includes(term));
    refs.paletteEmpty.hidden = options.length > 0;
    refs.paletteOptions.replaceChildren(...options.map(([title, action]) => {
      const item = doc.createElement("li");
      const button = doc.createElement("button");
      button.type = "button";
      button.textContent = title;
      button.addEventListener("click", () => {
        refs.palette.close();
        action();
      });
      item.append(button);
      return item;
    }));
  }
  function open() {
    if (refs.palette.open) return;
    opener = doc.activeElement;
    refs.paletteFilter.value = "";
    draw();
    refs.palette.showModal();
    refs.paletteFilter.focus();
  }
  refs.paletteOpen.addEventListener("click", open);
  refs.palette.addEventListener("close", () => {
    if (doc.activeElement === doc.body) opener?.focus();
  });
  refs.paletteFilter.addEventListener("input", draw);
  refs.paletteFilter.addEventListener("keydown", event => {
    const first = refs.paletteOptions.querySelector("button");
    if (first && event.key === "ArrowDown") {
      event.preventDefault();
      first.focus();
    }
    if (first && event.key === "Enter") {
      event.preventDefault();
      first.click();
    }
  });
  doc.addEventListener("keydown", event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      if (refs.palette.open) refs.palette.close();
      else open();
    }
  });
}

function createTurn(win, refs, setEvidence) {
  const observed = new Set();
  const pills = [...refs.timeline.querySelectorAll("[data-stage]")];
  const started = win.performance.now();
  let raw = "";
  let shown = "";
  let stage = "";
  let frame = 0;
  let count = 0;
  let evidenceSignature = "";
  let incomplete = false;

  function clock() {
    refs.elapsed.textContent = ((win.performance.now() - started) / 1000).toFixed(1) + " s";
  }
  function paintStages() {
    for (const pill of pills) {
      const name = pill.dataset.stage;
      pill.dataset.state = name === stage ? "current" : observed.has(name) ? "seen" : "pending";
      if (name === stage) pill.setAttribute("aria-current", "step");
      else pill.removeAttribute("aria-current");
    }
  }
  function observe(name) {
    if (!name || stage === name) return;
    observed.add(name);
    stage = name;
    paintStages();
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
    refs.eventCount.textContent = String(++count);
    clock();
    if (event.type === "status") observe(OBSERVED_STAGE.get(event.statusSignal?.phase));
    if (event.type === "evidence" || (event.type === "final" && Array.isArray(event.evidence))) {
      const items = Array.isArray(event.evidence) ? event.evidence : [];
      const signature = JSON.stringify(evidenceRows(items));
      if (signature !== evidenceSignature && (event.type === "evidence" || items.length || !evidenceSignature)) {
        setEvidence(items);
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
      refs.model.textContent = label(event.modelUsed, 80) || "—";
      incomplete = event.generationTermination?.status === "incomplete";
    }
  }
  function finish() {
    if (frame) win.cancelAnimationFrame(frame);
    stage = "";
    paintStages();
    clock();
    refs.answer.classList.remove("streaming-text");
    renderAnswer(refs.answer, raw, win);
  }

  paintStages();
  setEvidence([], false);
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

function start(doc, win) {
  const refs = {};
  for (const id of ["mode", "theme", "shortcut", "drawer-tab", "run-status", "empty-state", "current-turn",
    "question", "answer", "composer", "prompt", "mode-switch", "stop", "send", "timeline", "model", "elapsed",
    "event-count", "evidence-count", "evidence-note", "evidence-list", "evidence-detail",
    "palette", "palette-open", "palette-filter", "palette-options", "palette-empty"]) {
    refs[id.replace(/-([a-z])/g, (_, character) => character.toUpperCase())] = doc.getElementById(id);
  }
  refs.drawer = doc.getElementById("observatory-drawer");
  refs.graph = doc.getElementById("evidence-graph");
  const setEvidence = createEvidenceView(doc, refs);
  const demo = isDemoMode(win.location.search);
  const narrow = win.matchMedia("(max-width: 960px)");
  let active;

  function drawer(expanded) {
    refs.drawer.hidden = !expanded;
    refs.drawerTab.setAttribute("aria-expanded", String(expanded));
  }
  drawer(!narrow.matches);
  narrow.addEventListener("change", event => drawer(!event.matches));
  function toggleDrawer() {
    drawer(refs.drawer.hidden);
    if (narrow.matches && !refs.drawer.hidden) refs.drawer.scrollIntoView({ block: "nearest" });
  }
  refs.drawerTab.addEventListener("click", toggleDrawer);

  function theme(value) {
    if (!["paper", "blueprint", "ink"].includes(value)) return;
    doc.documentElement.dataset.theme = value;
    refs.theme.value = value;
    try { win.localStorage.setItem("observatory-theme", value); } catch { /* optional persistence */ }
  }
  try { theme(win.localStorage.getItem("observatory-theme")); } catch { /* use the page default */ }
  refs.theme.addEventListener("change", () => theme(refs.theme.value));
  if (/Mac|iPhone|iPad/.test(win.navigator.platform || "")) refs.shortcut.textContent = "⌘ K";

  async function run(question) {
    if (active || !question) return;
    const controller = new AbortController();
    active = controller;
    refs.question.textContent = question;
    refs.currentTurn.hidden = false;
    refs.emptyState.hidden = true;
    refs.answer.replaceChildren();
    refs.answer.setAttribute("aria-busy", "true");
    refs.model.textContent = "—";
    refs.eventCount.textContent = "0";
    refs.send.disabled = true;
    refs.stop.hidden = false;
    refs.runStatus.textContent = demo ? "Playing demo" : "Connecting";
    const turn = createTurn(win, refs, setEvidence);
    const timer = win.setInterval(turn.clock, 100);
    const receive = event => {
      if (controller.signal.aborted) return;
      if (!demo && refs.runStatus.textContent !== "Streaming") refs.runStatus.textContent = "Streaming";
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
      refs.runStatus.textContent = turn.outcome();
    } catch (error) {
      refs.runStatus.textContent = controller.signal.aborted ? "Viewing stopped" :
        error instanceof TypeError ? "Connection interrupted" : error.message;
    } finally {
      win.clearInterval(timer);
      turn.finish();
      refs.answer.removeAttribute("aria-busy");
      refs.stop.hidden = true;
      refs.send.disabled = false;
      active = null;
    }
  }

  refs.stop.addEventListener("click", () => {
    active?.abort();
    refs.prompt.focus();
  });
  refs.composer.addEventListener("submit", event => {
    event.preventDefault();
    void run(demo ? DEMO.question : refs.prompt.value.trim());
  });
  setupPalette(doc, refs, [
    ["Focus question", () => refs.prompt.focus()],
    ["Toggle telemetry and evidence", toggleDrawer],
    ["Atelier Paper", () => theme("paper")],
    ["Obsidian Blueprint", () => theme("blueprint")],
    ["High-Contrast Ink", () => theme("ink")],
    [demo ? "Replay demo" : "Open demo", () => demo ? void run(DEMO.question) : refs.modeSwitch.click()]
  ]);
  if (demo) {
    refs.mode.textContent = "Chat Lab / Demo playback";
    refs.modeSwitch.textContent = "Open live workspace";
    refs.modeSwitch.href = "./index.html";
    refs.prompt.value = DEMO.question;
    refs.prompt.readOnly = true;
    refs.send.textContent = "Replay demo";
    void run(DEMO.question);
  }
}

if (typeof module === "object" && module.exports) {
  module.exports = { DEMO, STAGES, isDemoMode, createSseParser, chatRequest, streamLive,
    playDemo, publicAnswer, parseMarkdown, renderAnswer, colorCode };
} else {
  start(document, window);
}
