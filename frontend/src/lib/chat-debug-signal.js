/**
 * Sanitizers for backend debug signal payloads (`debug_fx`, `trace`,
 * `scoreDelta` SSE events).
 *
 * Upstream envelopes use several key spellings, so `debugFxSignal`
 * normalizes them first. Every label then passes an allowlist
 * (`LABEL_GROUPS`) plus a secret key/value filter before it can render, so
 * credentials can never leak into the chat UI.
 */

/** Display groups: UI summary title -> upstream label keys it collects. */
const LABEL_GROUPS = [
  {
    title: "MLA",
    keys: ["stageBoundaryStage", "stageBoundaryFailureClass", "stageBoundaryReason"]
  },
  {
    title: "Supabase",
    keys: ["supabaseStatus", "supabaseEvidenceNeeded"]
  },
  {
    title: "Agent DB",
    keys: ["agentDbContextStatus", "agentDbContextReason"]
  },
  {
    title: "Browser",
    keys: ["browserStatus"]
  },
  {
    title: "Computer",
    keys: ["computerUseStatus"]
  },
  {
    title: "Next",
    keys: ["debugAiNextAction", "localLlmNextAction", "agentDbContextNextAction", "supabaseNextAction"]
  }
];

/** Flat allowlist of label keys that may reach the UI. */
const ALLOWED_LABEL_KEYS = new Set(LABEL_GROUPS.flatMap((group) => group.keys));
/** Label key names that always read as credentials; their values drop out. */
const SECRET_KEY_PATTERN = /(authorization|token|secret|password|cookie|apikey|apiKey|service[_-]?role)/i;
/** Value shapes that look like tokens/keys; replaced with `[redacted]`. */
const SECRET_VALUE_PATTERN = /(Bearer\s+|sk-[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{16,}|gsk_[A-Za-z0-9]{16,}|pcsk_[A-Za-z0-9_-]{16,}|eyJ[A-Za-z0-9_-]{12,})/i;

/**
 * Unwraps the signal object from whichever envelope key the backend used
 * (`debugFxSignal`, `debug_fx_signal`, `debugFx`, `debug_fx`, `signal`), and
 * otherwise treats the payload itself as the signal.
 * @param {object} payload parsed SSE/event payload.
 * @returns {object} the signal object, or {} for non-object input.
 */
export function debugFxSignal(payload = {}) {
  if (!payload || typeof payload !== "object") return {};
  return payload.debugFxSignal
    || payload.debug_fx_signal
    || payload.debugFx
    || payload.debug_fx
    || payload.signal
    || payload;
}

/**
 * Runs one label value through the allowlist + secret filters: non-allowed
 * or secret-looking keys drop, whitespace flattens, secret-looking values
 * become `[redacted]`, and text clamps at 160 chars.
 */
function safeLabelValue(key, value) {
  if (!ALLOWED_LABEL_KEYS.has(key) || SECRET_KEY_PATTERN.test(key)) return "";
  if (value == null) return "";
  const text = String(value).replace(/\s+/g, " ").trim();
  if (!text || text === "-") return "";
  if (SECRET_VALUE_PATTERN.test(text)) return "[redacted]";
  return text.length > 160 ? `${text.slice(0, 157)}...` : text;
}

/**
 * Builds the sanitized `{key: text}` label map for one payload, reading
 * `signal.labels` first and `payload.labels` as a fallback.
 * @param {object} payload parsed SSE/event payload.
 * @returns {Object<string,string>} allowlisted, non-empty labels only.
 */
export function debugFxLabels(payload = {}) {
  const signal = debugFxSignal(payload);
  const source = signal?.labels || payload?.labels || {};
  if (!source || typeof source !== "object") return {};

  return Object.fromEntries(
    Object.entries(source)
      .map(([key, value]) => [key, safeLabelValue(key, value)])
      .filter(([, value]) => value)
  );
}

/**
 * Joins the per-group label values into the one-line summary rendered under
 * a message (`"TITLE values | TITLE values"`).
 * @param {object} payload parsed SSE/event payload.
 * @returns {string} summary text, or "" when nothing survives sanitizing.
 */
export function debugFxSummary(payload = {}) {
  const labels = debugFxLabels(payload);
  const parts = [];

  for (const group of LABEL_GROUPS) {
    const value = group.keys.map((key) => labels[key]).filter(Boolean).join(" ");
    if (value) parts.push(`${group.title} ${value}`);
  }

  return parts.join(" | ");
}

/**
 * Computes the field merge a message needs after one SSE event. `debug_fx`
 * events are authoritative: an empty sanitized set clears stale labels and
 * summary; other event types keep the previous debug data when they carry
 * none of their own.
 * @param {object} previous current message object.
 * @param {object} event parsed SSE event.
 * @returns {{signal:string, debugLabels:Object<string,string>, debugSummary:string}}
 *   patch to spread onto the message.
 */
export function debugSignalMessagePatch(previous = {}, event = {}) {
  const debugLabels = debugFxLabels(event);
  const debugSummary = debugFxSummary(event);
  const authoritative = event?.type === "debug_fx";

  return {
    signal: event?.type || previous.signal || "",
    debugLabels: Object.keys(debugLabels).length > 0
      ? debugLabels
      : authoritative ? {} : previous.debugLabels || {},
    debugSummary: debugSummary || (authoritative ? "" : previous.debugSummary || "")
  };
}
