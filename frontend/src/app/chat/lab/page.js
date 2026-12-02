"use client";

import {
  createElement as h,
  useDeferredValue,
  useMemo,
  useOptimistic,
  useRef,
  useState,
  useTransition
} from "react";
import "./lab.css";

const SECRET_VALUE_PATTERN = /(Bearer\s+|sk-[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{16,}|gsk_[A-Za-z0-9]{16,}|pcsk_[A-Za-z0-9_-]{16,}|eyJ[A-Za-z0-9_-]{12,})/i;
const MODES = ["balanced", "fact", "creative"];

function normalizeNewlines(value) {
  return String(value ?? "").replace(/\r\n?/g, "\n");
}

function fenceLineInfo(line) {
  let indent = 0;
  while (line[indent] === " ") indent += 1;
  if (indent > 3) return null;
  const char = line[indent];
  if (char !== "`" && char !== "~") return null;
  let end = indent;
  while (line[end] === char) end += 1;
  const length = end - indent;
  if (length < 3) return null;
  const rest = line.slice(end);
  return { char, length, rest, info: rest.trim() };
}

function openingFence(line) {
  const fence = fenceLineInfo(line);
  if (!fence) return null;
  if (fence.char === "`" && fence.info.includes("`")) return null;
  return fence;
}

function closingFence(line, openFence) {
  const fence = fenceLineInfo(line);
  return Boolean(
    fence
      && fence.char === openFence.char
      && fence.length >= openFence.length
      && fence.rest.trim() === ""
  );
}

function pendingFencePrefix(line) {
  const match = /^( {0,3})(`{1,2}|~{1,2})$/.exec(line);
  return match ? match[2] : "";
}

export function stabilizeStreamingMarkdown(markdown = "") {
  const source = normalizeNewlines(markdown);
  const lines = source ? source.split("\n") : [];
  let heldFencePrefix = "";

  if (lines.length > 0) {
    heldFencePrefix = pendingFencePrefix(lines[lines.length - 1]);
    if (heldFencePrefix) lines.pop();
  }

  const blocks = [];
  let textLines = [];
  let openFenceState = null;
  let closedFenceCount = 0;

  function pushTextBlock() {
    if (textLines.length === 0) return;
    blocks.push({
      id: `text-${blocks.length}`,
      type: "text",
      content: textLines.join("\n"),
      stable: true,
      terminated: true
    });
    textLines = [];
  }

  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index];
    if (openFenceState) {
      if (closingFence(line, openFenceState)) {
        blocks.push({
          id: `code-${blocks.length}`,
          type: "code",
          content: openFenceState.contentLines.join("\n"),
          info: openFenceState.info,
          marker: openFenceState.char.repeat(openFenceState.length),
          stable: true,
          terminated: true
        });
        closedFenceCount += 1;
        openFenceState = null;
      } else {
        openFenceState.contentLines.push(line);
      }
      continue;
    }

    const opener = openingFence(line);
    if (opener) {
      pushTextBlock();
      openFenceState = { ...opener, line: index, contentLines: [] };
    } else {
      textLines.push(line);
    }
  }

  pushTextBlock();

  let stabilizedText = lines.join("\n");
  let openFence = null;
  if (openFenceState) {
    const marker = openFenceState.char.repeat(openFenceState.length);
    stabilizedText += stabilizedText.endsWith("\n") || stabilizedText.length === 0 ? marker : `\n${marker}`;
    openFence = {
      marker,
      char: openFenceState.char,
      length: openFenceState.length,
      info: openFenceState.info,
      line: openFenceState.line,
      contentLineCount: openFenceState.contentLines.length
    };
    blocks.push({
      id: `code-${blocks.length}`,
      type: "code",
      content: openFenceState.contentLines.join("\n"),
      info: openFenceState.info,
      marker,
      stable: false,
      terminated: false
    });
  }

  return {
    sourceLength: source.length,
    stabilizedText,
    openFence,
    pendingFencePrefix: heldFencePrefix,
    closedFenceCount,
    injectedClosure: Boolean(openFenceState),
    blocks
  };
}

export function parseSseFrames(buffer) {
  const frames = String(buffer ?? "").split("\n\n");
  return { complete: frames.slice(0, -1), rest: frames[frames.length - 1] || "" };
}

export function eventFromFrame(frame) {
  let eventType = "message";
  const data = [];
  for (const line of String(frame ?? "").split("\n")) {
    if (line.startsWith("event:")) eventType = line.slice(6).trim() || eventType;
    if (line.startsWith("data:")) {
      let value = line.slice(5);
      if (value.startsWith(" ")) value = value.slice(1);
      data.push(value);
    }
  }
  const raw = data.join("\n");
  if (!raw) return { type: eventType, data: "" };
  try {
    const parsed = JSON.parse(raw);
    return { ...parsed, type: parsed.type || eventType };
  } catch {
    return { type: eventType, data: raw };
  }
}

function stableFingerprint(value) {
  if (value === undefined) return "undefined";
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map((item) => stableFingerprint(item)).join(",")}]`;
  return `{${Object.keys(value).sort().map((key) => `${JSON.stringify(key)}:${stableFingerprint(value[key])}`).join(",")}}`;
}

function clampText(value, maximum = 180) {
  const text = String(value ?? "").replace(/\s+/g, " ").trim();
  const redacted = text.replace(SECRET_VALUE_PATTERN, "[redacted]");
  return redacted.length > maximum ? `${redacted.slice(0, maximum - 3)}...` : redacted;
}

function eventDetail(event) {
  const candidates = [
    event?.statusSignal?.code,
    event?.data,
    event?.message,
    event?.stage,
    event?.modelUsed,
    event?.error
  ];
  for (const candidate of candidates) {
    if (candidate == null || candidate === "") continue;
    if (typeof candidate === "object") return clampText(stableFingerprint(candidate));
    return clampText(candidate);
  }
  if (Array.isArray(event?.evidence)) return `${event.evidence.length} evidence item(s)`;
  return "";
}

function explicitEventKey(event, type) {
  const explicit = event?.id ?? event?.eventId ?? event?.traceId ?? event?.seq ?? event?.sequence;
  return explicit == null || explicit === "" ? "" : `${type}:${String(explicit)}`;
}

function eventEvidenceItems(event) {
  if (Array.isArray(event?.evidence)) return event.evidence;
  if (Array.isArray(event?.citations)) return event.citations;
  if (event?.evidence && typeof event.evidence === "object") return [event.evidence];
  return [];
}

function evidenceItemKey(item, index) {
  if (!item || typeof item !== "object") return `text:${clampText(item, 120) || index}`;
  const explicit = item.id ?? item.evidenceId ?? item.url ?? item.href;
  if (explicit != null && explicit !== "") return `id:${String(explicit)}`;
  const title = item.title || item.source || item.provider || "";
  if (title) return `title:${clampText(title, 120)}`;
  return `json:${stableFingerprint(item)}`;
}

function mergeDefined(base, update) {
  const merged = { ...base };
  for (const [key, value] of Object.entries(update || {})) {
    if (value !== undefined && value !== null && value !== "") merged[key] = value;
  }
  return merged;
}

function normalizeEvidenceItem(item) {
  if (!item || typeof item !== "object") return { title: clampText(item, 160) || "evidence" };
  return { ...item };
}

function mergeEvidence(existing, additions) {
  const merged = [];
  const positions = new Map();

  for (const item of existing || []) {
    const normalized = normalizeEvidenceItem(item);
    const key = evidenceItemKey(normalized, merged.length);
    positions.set(key, merged.length);
    merged.push(normalized);
  }

  for (const item of additions || []) {
    const normalized = normalizeEvidenceItem(item);
    const key = evidenceItemKey(normalized, merged.length);
    if (positions.has(key)) {
      const position = positions.get(key);
      merged[position] = mergeDefined(merged[position], normalized);
    } else {
      positions.set(key, merged.length);
      merged.push(normalized);
    }
  }

  return merged;
}

export const initialSseTraceState = Object.freeze({
  entries: [],
  evidence: [],
  latestByType: {},
  eventCount: 0,
  duplicateCount: 0,
  anonymousCount: 0,
  phase: "idle",
  done: false,
  error: "",
  lastEventType: ""
});

export function mergeSseTrace(previous = initialSseTraceState, event = {}) {
  const state = { ...initialSseTraceState, ...previous };
  const type = typeof event?.type === "string" && event.type ? event.type : "message";
  const detail = eventDetail(event);
  const evidenceItems = eventEvidenceItems(event);
  const explicitKey = explicitEventKey(event, type);
  let entries = [...(state.entries || [])];
  let duplicateCount = state.duplicateCount || 0;
  let anonymousCount = state.anonymousCount || 0;
  let key = explicitKey;
  let entry;

  if (!key) {
    anonymousCount += 1;
    key = `${type}:anonymous:${anonymousCount}`;
    entry = {
      key,
      type,
      sequence: entries.length,
      at: event?.at ?? event?.ts ?? event?.timestamp ?? "",
      detail,
      evidenceCount: evidenceItems.length
    };
    entries.push(entry);
  } else {
    const existingIndex = entries.findIndex((item) => item.key === key);
    if (existingIndex >= 0) {
      const existing = entries[existingIndex];
      entry = {
        ...existing,
        at: event?.at ?? event?.ts ?? event?.timestamp ?? existing.at,
        detail: detail || existing.detail,
        evidenceCount: Math.max(existing.evidenceCount || 0, evidenceItems.length)
      };
      entries = entries.map((item, index) => index === existingIndex ? entry : item);
      duplicateCount += 1;
    } else {
      entry = {
        key,
        type,
        sequence: entries.length,
        at: event?.at ?? event?.ts ?? event?.timestamp ?? "",
        detail,
        evidenceCount: evidenceItems.length
      };
      entries.push(entry);
    }
  }

  const statusDetail = type === "status" ? detail : "";
  const phase = type === "final" ? "done" : type === "error" ? "error" : statusDetail || state.phase || "idle";
  const error = type === "error" ? detail || "error" : state.error || "";

  return {
    entries,
    evidence: mergeEvidence(state.evidence, evidenceItems),
    latestByType: { ...(state.latestByType || {}), [type]: entry },
    eventCount: entries.length,
    duplicateCount,
    anonymousCount,
    phase,
    done: Boolean(state.done) || type === "final",
    error,
    lastEventType: type
  };
}

function requestId() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  return `req-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function optimisticTurnReducer(current, action) {
  if (action?.type === "append-turn") return [...current, action.userMessage, action.assistantMessage];
  return current;
}

function appendAssistantContent(items, assistantId, content) {
  return items.map((item) => (
    item.id === assistantId ? { ...item, content: `${item.content}${content}` } : item
  ));
}

function patchAssistant(items, assistantId, patch) {
  return items.map((item) => item.id === assistantId ? { ...item, ...patch } : item);
}

function sleep(milliseconds) {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

function abortError(message) {
  const error = new Error(message);
  error.name = "AbortError";
  return error;
}

const REHEARSAL_EVENTS = [
  { type: "status", id: "lab-status-queued", data: "queued" },
  { type: "trace", id: "lab-trace-plan", data: "planner selected fence stabilization rehearsal" },
  {
    type: "evidence",
    id: "lab-evidence-seed",
    evidence: [
      { id: "react-19", title: "React 19 concurrent transition pattern", source: "local rehearsal", score: 0.91 },
      { id: "markdown-fence", title: "Progressive markdown fence stabilizer", source: "local rehearsal", score: 0.88 }
    ]
  },
  { type: "token", data: "Prototype D keeps the pending turn visible while the stream warms up.\n\n" },
  { type: "token", data: "The markdown stabilizer virtualizes a missing fence close so code blocks do not flicker:\n\n" },
  { type: "token", data: "```js\n" },
  { type: "token", data: "const stable = stabilizeStreamingMarkdown(chunk);\n" },
  { type: "token", data: "render(stable.blocks);\n" },
  { type: "token", data: "```\n\n" },
  { type: "token", data: "Evidence and trace events are split into independent drawers." },
  { type: "trace", id: "lab-trace-render", data: "deferred markdown render committed" },
  {
    type: "final",
    id: "lab-final",
    modelUsed: "local-rehearsal",
    ragUsed: true,
    evidence: [
      { id: "markdown-fence", title: "Progressive markdown fence stabilizer", source: "local rehearsal", score: 0.93 }
    ]
  }
];

function MarkdownPreview({ text, streaming }) {
  const stabilized = useMemo(() => stabilizeStreamingMarkdown(text), [text]);

  return h(
    "div",
    {
      className: "markdownPreview",
      "data-open-fence": stabilized.openFence ? "true" : "false"
    },
    stabilized.blocks.length === 0
      ? h("p", { className: "waitingText" }, streaming ? "Waiting for the first token" : "No content")
      : stabilized.blocks.map((block) => {
        if (block.type === "code") {
          return h(
            "pre",
            {
              key: block.id,
              className: block.terminated ? "codeBlock" : "codeBlock codeBlockOpen"
            },
            h(
              "div",
              { className: "codeBlockMeta" },
              h("span", null, block.info || "plain text"),
              h("span", null, block.terminated ? "closed" : "virtual close")
            ),
            h("code", null, block.content || " ")
          );
        }
        return h("p", { key: block.id, className: "markdownText" }, block.content);
      }),
    stabilized.pendingFencePrefix
      ? h("div", { className: "stabilizerNote" }, `holding partial fence prefix ${JSON.stringify(stabilized.pendingFencePrefix)}`)
      : null,
    stabilized.injectedClosure
      ? h("div", { className: "stabilizerNote" }, `virtual fence closure ${stabilized.openFence.marker}`)
      : null
  );
}

function MessageCard({ message, streaming }) {
  return h(
    "article",
    { className: `labMessage ${message.role}` },
    h(
      "div",
      { className: "messageMeta" },
      h("span", null, message.role),
      message.optimistic ? h("span", { className: "pendingBadge" }, "optimistic") : null,
      message.complete ? h("span", { className: "doneBadge" }, "complete") : null
    ),
    message.role === "assistant"
      ? h(MarkdownPreview, { text: message.content, streaming })
      : h("p", { className: "userText" }, message.content)
  );
}

function Drawer({ title, count, open, onToggle, children }) {
  return h(
    "section",
    { className: open ? "labDrawer open" : "labDrawer" },
    h(
      "button",
      {
        type: "button",
        className: "drawerToggle",
        onClick: onToggle,
        "aria-expanded": open
      },
      h("span", null, title),
      h("strong", null, count)
    ),
    open ? h("div", { className: "drawerBody" }, children) : null
  );
}

function EvidenceList({ evidence }) {
  if (evidence.length === 0) return h("p", { className: "drawerEmpty" }, "No evidence events yet");
  return h(
    "ol",
    { className: "evidenceList" },
    evidence.map((item, index) => h(
      "li",
      { key: item.id || item.url || item.title || index },
      h("strong", null, item.title || item.source || `Evidence ${index + 1}`),
      h("span", null, item.url || item.provider || item.source || "local"),
      typeof item.score === "number" ? h("small", null, `score ${item.score}`) : null
    ))
  );
}

function TraceList({ entries, duplicateCount }) {
  if (entries.length === 0) return h("p", { className: "drawerEmpty" }, "No SSE trace events yet");
  return h(
    "ol",
    { className: "traceList" },
    entries.map((entry) => h(
      "li",
      { key: entry.key },
      h("span", { className: `traceType trace-${entry.type}` }, entry.type),
      h("strong", null, entry.detail || entry.key),
      h("small", null, `#${entry.sequence}${entry.evidenceCount ? ` · ${entry.evidenceCount} evidence` : ""}`)
    )),
    duplicateCount ? h("li", { className: "duplicateNote" }, `${duplicateCount} duplicate event(s) merged`) : null
  );
}

export default function ChatLabPage() {
  const [messages, setMessages] = useState([]);
  const [optimisticMessages, addOptimisticTurn] = useOptimistic(messages, optimisticTurnReducer);
  const [draft, setDraft] = useState("");
  const [mode, setMode] = useState("balanced");
  const [streamSource, setStreamSource] = useState("rehearsal");
  const [useRag, setUseRag] = useState(true);
  const [useWebSearch, setUseWebSearch] = useState(false);
  const [status, setStatus] = useState("idle");
  const [sessionId, setSessionId] = useState("");
  const [modelUsed, setModelUsed] = useState("");
  const [ragUsed, setRagUsed] = useState(false);
  const [traceState, setTraceState] = useState(initialSseTraceState);
  const [drawerOpen, setDrawerOpen] = useState({ evidence: true, trace: true });
  const [isTurnPending, startTurnTransition] = useTransition();
  const controllerRef = useRef(null);

  const deferredMessages = useDeferredValue(optimisticMessages);
  const deferredRenderPending = deferredMessages !== optimisticMessages;
  const streaming = status === "streaming" || status === "optimistic" || isTurnPending;
  const canSend = draft.trim().length > 0 && !streaming;

  function applyLabEvent(event, assistantId) {
    setTraceState((current) => mergeSseTrace(current, event));

    if (event.type === "token" || event.type === "message") {
      const content = typeof event.data === "string" ? event.data : event.token || event.text || "";
      if (content) setMessages((items) => appendAssistantContent(items, assistantId, content));
    } else if (event.type === "session" && event.sessionId != null) {
      setSessionId(String(event.sessionId));
    } else if (event.type === "final") {
      if (event.sessionId != null) setSessionId(String(event.sessionId));
      setModelUsed(event.modelUsed || "");
      setRagUsed(Boolean(event.ragUsed));
      setMessages((items) => patchAssistant(items, assistantId, { complete: true, optimistic: false }));
      setStatus("done");
    } else if (event.type === "error") {
      setStatus(typeof event.data === "string" && event.data ? event.data : "error");
    }
  }

  async function runRehearsal(assistantId, signal) {
    for (const event of REHEARSAL_EVENTS) {
      await sleep(110);
      if (signal.aborted) throw abortError("rehearsal aborted");
      applyLabEvent(event, assistantId);
    }
  }

  async function runLiveStream({ text, assistantId, commitTurn, signal }) {
    const nextRequestId = requestId();
    const headers = {
      "content-type": "application/json",
      "accept": "text/event-stream",
      "x-request-id": nextRequestId
    };
    if (sessionId) headers["x-session-id"] = sessionId;

    const response = await fetch("/api/chat/stream", {
      method: "POST",
      headers,
      body: JSON.stringify({
        message: text,
        mode,
        sessionId: sessionId || undefined,
        useRag,
        useWebSearch
      }),
      signal
    });
    if (!response.ok || !response.body) throw new Error(`stream_${response.status}`);

    commitTurn();
    const responseSessionId = response.headers.get("x-session-id");
    if (responseSessionId) setSessionId(responseSessionId);

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const next = await reader.read();
      if (next.done) break;
      buffer += decoder.decode(next.value, { stream: true });
      const parsed = parseSseFrames(buffer);
      buffer = parsed.rest;
      for (const frame of parsed.complete) applyLabEvent(eventFromFrame(frame), assistantId);
    }
  }

  function sendMessage(formEvent) {
    formEvent?.preventDefault();
    const text = draft.trim();
    if (!text || !canSend) return;

    const turnId = requestId();
    const userMessage = {
      id: `user-${turnId}`,
      role: "user",
      content: text,
      optimistic: true,
      complete: true
    };
    const assistantMessage = {
      id: `assistant-${turnId}`,
      role: "assistant",
      content: "",
      optimistic: true,
      complete: false
    };
    const controller = new AbortController();
    controllerRef.current = controller;
    let committed = false;
    const commitTurn = () => {
      if (committed) return;
      committed = true;
      setMessages((items) => [
        ...items,
        { ...userMessage, optimistic: false },
        { ...assistantMessage, optimistic: false }
      ]);
    };

    setDraft("");
    setTraceState(initialSseTraceState);
    setModelUsed("");
    setRagUsed(false);
    setStatus("optimistic");

    startTurnTransition(async () => {
      addOptimisticTurn({ type: "append-turn", userMessage, assistantMessage });
      try {
        setStatus("streaming");
        if (streamSource === "rehearsal") {
          await sleep(260);
          if (controller.signal.aborted) throw abortError("rehearsal aborted before commit");
          commitTurn();
          await runRehearsal(assistantMessage.id, controller.signal);
        } else {
          await runLiveStream({
            text,
            assistantId: assistantMessage.id,
            commitTurn,
            signal: controller.signal
          });
        }
        setStatus((current) => current === "streaming" || current === "optimistic" ? "done" : current);
      } catch (error) {
        if (error?.name === "AbortError") {
          setStatus("stopped");
        } else {
          setStatus(error?.message || "stream_error");
        }
      } finally {
        controllerRef.current = null;
      }
    });
  }

  async function stopStream() {
    controllerRef.current?.abort();
    if (!sessionId || streamSource === "rehearsal") {
      setStatus("stopped");
      return;
    }
    try {
      await fetch("/api/chat/cancel", {
        method: "POST",
        headers: { "content-type": "application/json", "x-session-id": sessionId },
        body: JSON.stringify({ sessionId })
      });
      setStatus("cancelled");
    } catch {
      setStatus("local_stop");
    }
  }

  return h(
    "main",
    { className: "labShell" },
    h(
      "section",
      { className: "labHero" },
      h(
        "div",
        null,
        h("span", { className: "eyebrow" }, "Prototype D"),
        h("h1", null, "Next 16 + React 19 streaming lab"),
        h("p", null, "Optimistic turns, deferred markdown stabilization, and split SSE evidence or trace drawers.")
      ),
      h(
        "dl",
        { className: "labStats" },
        h("div", null, h("dt", null, "status"), h("dd", null, status)),
        h("div", null, h("dt", null, "phase"), h("dd", null, traceState.phase)),
        h("div", null, h("dt", null, "transition"), h("dd", null, isTurnPending ? "pending" : "settled")),
        h("div", null, h("dt", null, "deferred"), h("dd", null, deferredRenderPending ? "catching up" : "current")),
        h("div", null, h("dt", null, "model"), h("dd", null, modelUsed || "-")),
        h("div", null, h("dt", null, "rag"), h("dd", null, ragUsed ? "on" : "pending"))
      )
    ),
    h(
      "section",
      { className: "labLayout" },
      h(
        "section",
        { className: "labConversation" },
        h(
          "div",
          { className: "labToolbar" },
          h(
            "div",
            { className: "sourceSwitch", "aria-label": "stream source" },
            ["rehearsal", "live"].map((source) => h(
              "button",
              {
                key: source,
                type: "button",
                className: streamSource === source ? "active" : "",
                disabled: streaming,
                onClick: () => setStreamSource(source)
              },
              source
            ))
          ),
          h(
            "div",
            { className: "modeSwitch", "aria-label": "answer mode" },
            MODES.map((item) => h(
              "button",
              {
                key: item,
                type: "button",
                className: mode === item ? "active" : "",
                onClick: () => setMode(item)
              },
              item
            ))
          ),
          h(
            "label",
            { className: "labToggle" },
            h("input", { type: "checkbox", checked: useRag, onChange: (event) => setUseRag(event.target.checked) }),
            h("span", null, "RAG")
          ),
          h(
            "label",
            { className: "labToggle" },
            h("input", { type: "checkbox", checked: useWebSearch, onChange: (event) => setUseWebSearch(event.target.checked) }),
            h("span", null, "Web")
          )
        ),
        h(
          "div",
          { className: "labMessages", "aria-live": "polite" },
          deferredMessages.length === 0
            ? h(
              "div",
              { className: "labEmpty" },
              h("strong", null, "Ready for a streaming rehearsal"),
              h("span", null, "The local source is deterministic; the live source uses the existing same-origin SSE BFF.")
            )
            : deferredMessages.map((message) => h(
              MessageCard,
              { key: message.id, message, streaming: streaming && message.role === "assistant" && !message.complete }
            ))
        ),
        h(
          "form",
          { className: "labComposer", onSubmit: sendMessage },
          h("textarea", {
            value: draft,
            onChange: (event) => setDraft(event.target.value),
            rows: 4,
            placeholder: "Ask for markdown with a code fence, or send any prompt to the live stream",
            onKeyDown: (event) => {
              if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) sendMessage(event);
            }
          }),
          h(
            "div",
            { className: "composerActions" },
            h("button", { type: "button", className: "secondaryButton", onClick: stopStream, disabled: !streaming }, "Stop"),
            h("button", { type: "submit", disabled: !canSend }, isTurnPending ? "Streaming" : "Send")
          )
        )
      ),
      h(
        "aside",
        { className: "labDrawers" },
        h(
          Drawer,
          {
            title: "Evidence",
            count: traceState.evidence.length,
            open: drawerOpen.evidence,
            onToggle: () => setDrawerOpen((current) => ({ ...current, evidence: !current.evidence }))
          },
          h(EvidenceList, { evidence: traceState.evidence })
        ),
        h(
          Drawer,
          {
            title: "SSE trace",
            count: traceState.eventCount,
            open: drawerOpen.trace,
            onToggle: () => setDrawerOpen((current) => ({ ...current, trace: !current.trace }))
          },
          h(TraceList, { entries: traceState.entries, duplicateCount: traceState.duplicateCount })
        )
      )
    )
  );
}
