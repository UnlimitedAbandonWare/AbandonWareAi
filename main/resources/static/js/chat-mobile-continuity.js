/* Mobile continuity for /chat. chat.js stays frozen: this module only consumes
 * its public DOM/storage contract and global functions.
 *  (1) Persists the last owned session in localStorage['chat.lastOwnedSession.v1']
 *      scoped to the verified ownerScopeId, restores it on mobile tab reopen,
 *      and invalidates immediately on new chat / delete / owner change.
 *  (2) On visibilitychange('visible')/pageshow resyncs the session list and
 *      re-hydrates completed server answers.
 *  (3) Keeps #chatRequestedModel pinned to the next-request model
 *      (#modelSelect.value), separate from the applied-model status pill. */
(() => {
"use strict";

const CURRENT_SESSION_STORAGE_KEY = "chat.currentSessionId";
const OWNED_SESSION_STORAGE_KEY = "chat.lastOwnedSession.v1";
const RESYNC_DEBOUNCE_MS = 1500;
const SYNC_INTERVAL_MS = 2500;
const DELETE_RECHECK_DELAYS_MS = [0, 500, 2000];

function normalizeSessionId(raw) {
  const numeric = Number(raw);
  return Number.isSafeInteger(numeric) && numeric > 0 ? String(numeric) : null;
}

function safeStorage(storage) {
  try {
    if (!storage || typeof storage.getItem !== "function") return null;
    return storage;
  } catch {
    return null;
  }
}

function parseOwnedRecord(raw) {
  if (!raw) return null;
  try {
    const record = JSON.parse(raw);
    if (record?.v !== 1) return null;
    const sessionId = normalizeSessionId(record.sessionId);
    const ownerScopeId = String(record.ownerScopeId || "").trim();
    if (!sessionId || !ownerScopeId) return null;
    return { v: 1, sessionId, ownerScopeId, savedAt: Number(record.savedAt) || 0 };
  } catch {
    return null;
  }
}

function createChatMobileContinuity(env = {}) {
  const win = () => env.window || (typeof window !== "undefined" ? window : null);
  const doc = () => env.document || win()?.document || (typeof document !== "undefined" ? document : null);
  const local = () => safeStorage(env.localStorage || win()?.localStorage);
  const session = () => safeStorage(env.sessionStorage || win()?.sessionStorage);
  const now = () => (typeof env.now === "function" ? env.now() : Date.now());
  const callLater = (fn, ms) => (env.setTimeout || win()?.setTimeout || setTimeout)(fn, ms);
  const microtask = (fn) => (env.queueMicrotask || win()?.queueMicrotask || queueMicrotask)(fn);

  const state = {
    started: false,
    hadSessionPointer: false,
    restoreAttemptedFor: null,
    restoreInFlight: false,
    lastResyncAt: 0,
    resyncInFlight: null,
    interval: null,
    badgeObserver: null,
    syncingBadge: false,
    disposers: []
  };

  function verifiedOwnerScopeId() {
    const el = doc()?.getElementById?.("googleSearchRescueToggle");
    const scope = el?.dataset?.rescueOwnerScopeId;
    return scope ? String(scope) : null;
  }

  function currentSessionId() {
    try {
      return normalizeSessionId(session()?.getItem(CURRENT_SESSION_STORAGE_KEY));
    } catch {
      return null;
    }
  }

  function requestedModel() {
    const select = doc()?.getElementById?.("modelSelect");
    const value = String(select?.value || "").trim();
    return value || null;
  }

  function sessionListRoot() {
    const d = doc();
    return d?.querySelector?.("#chatHistoryList")
      || d?.querySelector?.("[data-session-mode-list]")
      || null;
  }

  function readOwnedSession() {
    try {
      return parseOwnedRecord(local()?.getItem(OWNED_SESSION_STORAGE_KEY));
    } catch {
      return null;
    }
  }

  function writeOwnedSession(sessionId, ownerScopeId) {
    const store = local();
    const sid = normalizeSessionId(sessionId);
    const owner = String(ownerScopeId || "").trim();
    if (!store || !sid || !owner) return false;
    try {
      store.setItem(OWNED_SESSION_STORAGE_KEY,
        JSON.stringify({ v: 1, sessionId: sid, ownerScopeId: owner, savedAt: now() }));
      return true;
    } catch {
      return false;
    }
  }

  function forgetOwnedSession(reason = "") {
    state.restoreAttemptedFor = null;
    try {
      local()?.removeItem(OWNED_SESSION_STORAGE_KEY);
    } catch {
      // storage is optional; the in-memory attempt marker still resets
    }
    if (reason) state.lastForgetReason = reason;
    return true;
  }

  // Persist the pointer only while a verified owner scope is active; a record
  // from another owner is invalidated immediately. A pointer that existed in
  // this page lifetime and vanished (new chat / delete) also invalidates — but
  // a fresh mobile tab legitimately starts pointer-empty, so "never had one"
  // keeps the record for restoreOwnedSession.
  function syncOwnedSession() {
    const sid = currentSessionId();
    const owner = verifiedOwnerScopeId();
    const record = readOwnedSession();
    if (record && owner && record.ownerScopeId !== owner) {
      forgetOwnedSession("owner-mismatch");
    }
    if (!sid) {
      if (!state.restoreInFlight && state.hadSessionPointer && readOwnedSession()) {
        forgetOwnedSession("cleared");
      }
      return false;
    }
    state.hadSessionPointer = true;
    if (!owner) return false;
    const fresh = readOwnedSession();
    if (fresh && fresh.sessionId === sid && fresh.ownerScopeId === owner) return true;
    return writeOwnedSession(sid, owner);
  }

  function canRestoreSurface() {
    const d = doc();
    const input = d?.getElementById?.("messageInput");
    return !win()?.isChatSendInFlight?.()
      && d?.getElementById?.("chatWindow")?.getAttribute?.("aria-busy") !== "true"
      && !(input && d.activeElement === input && input.value?.trim());
  }

  // Restore after a mobile tab kill/reopen: sessionStorage is empty but the
  // durable record and the verified owner still match.
  async function restoreOwnedSession() {
    const record = readOwnedSession();
    if (!record || currentSessionId() || state.restoreInFlight || !canRestoreSurface()) return false;
    const owner = verifiedOwnerScopeId();
    if (!owner) return false; // owner verification pending; keep the record
    if (record.ownerScopeId !== owner) {
      forgetOwnedSession("owner-mismatch");
      return false;
    }
    if (state.restoreAttemptedFor === record.sessionId) return false;
    state.restoreAttemptedFor = record.sessionId;
    state.restoreInFlight = true;
    const w = win();
    try {
      if (typeof w?.selectSessionCandidate === "function") {
        const selected = await w.selectSessionCandidate(Number(record.sessionId), canRestoreSurface);
        if (selected) return true;
      }
      if (!canRestoreSurface()) {
        state.restoreAttemptedFor = null;
        return false;
      }
      if (currentSessionId() || verifiedOwnerScopeId() !== owner) return false;
      const row = sessionListRoot()?.querySelector?.(
        `[data-session-list-row][data-session-id="${record.sessionId}"]`);
      if (row && typeof row.click === "function") {
        row.click();
        return true;
      }
      // List not rendered yet: seed the pointer and let chat.js hydrate it.
      session()?.setItem(CURRENT_SESSION_STORAGE_KEY, record.sessionId);
      if (typeof w?.reconcileRestoredSessionTranscript === "function") {
        w.reconcileRestoredSessionTranscript(canRestoreSurface);
        return true;
      }
      if (typeof w?.refreshSessionList === "function") {
        w.refreshSessionList("mobile-restore");
        return true;
      }
      return false;
    } catch (error) {
      if (error?.status === 403 || error?.status === 404) forgetOwnedSession("restore-gone");
      return false;
    } finally {
      state.restoreInFlight = false;
    }
  }

  // Session list + completed server answers catch up after a background resume.
  function resyncActiveSurface(reason = "resume") {
    if (!canRestoreSurface()) return Promise.resolve(false);
    const at = now();
    if (at - state.lastResyncAt < RESYNC_DEBOUNCE_MS) {
      return state.resyncInFlight || Promise.resolve(false);
    }
    state.lastResyncAt = at;
    const w = win();
    const task = (async () => {
      try {
        if (typeof w?.refreshSessionList === "function") {
          await w.refreshSessionList("mobile-resume");
        } else {
          doc()?.getElementById?.("refreshHistoryBtn")?.click?.();
        }
      } catch {
        // list refresh is best-effort; transcript resync still runs
      }
      if (!canRestoreSurface()) return false;
      try {
        if (currentSessionId()) {
          if (typeof w?.scheduleRestoredSessionTranscriptReconcile === "function") {
            w.scheduleRestoredSessionTranscriptReconcile(canRestoreSurface);
          } else if (typeof w?.reconcileRestoredSessionTranscript === "function") {
            w.reconcileRestoredSessionTranscript(canRestoreSurface);
          }
        } else {
          await restoreOwnedSession();
        }
      } catch {
        // resume is best-effort; the next visible event retries
      }
      syncOwnedSession();
      return reason !== "skip";
    })();
    state.resyncInFlight = task;
    return task;
  }

  function requestedBadge() {
    const d = doc();
    return d?.getElementById?.("chatRequestedModel")
      || d?.querySelector?.("[data-current-model]")
      || null;
  }

  function appliedModelStatusText() {
    const d = doc();
    const el = d?.getElementById?.("chatModelStatus") || d?.getElementById?.("modelStatus");
    return el ? String(el.textContent || "") : "";
  }

  // The badge names the model for the NEXT request; the applied/response model
  // belongs to the status pill and must not overwrite it.
  function syncRequestedModelBadge() {
    if (state.syncingBadge) return false;
    state.syncingBadge = true;
    try {
      const badge = requestedBadge();
      const model = requestedModel();
      if (!badge || !model) return false;
      const writeBadge = win()?.setCurrentModelBadge;
      if (typeof writeBadge === "function") {
        writeBadge(model);
        return true;
      }
      const label = `Current model: ${model}`;
      if (badge.textContent !== model) badge.textContent = model;
      if (badge.title !== label) badge.title = label;
      if (badge.getAttribute?.("aria-label") !== label) badge.setAttribute?.("aria-label", label);
      return true;
    } finally {
      try { state.badgeObserver?.takeRecords?.(); } finally { state.syncingBadge = false; }
    }
  }

  function listen(target, type, handler, options) {
    if (!target?.addEventListener) return;
    target.addEventListener(type, handler, options);
    state.disposers.push(() => target.removeEventListener?.(type, handler, options));
  }

  function observeComposerViewport(document, window) {
    const viewport = window.visualViewport;
    const styles = document.body?.style;
    if (!viewport || !styles) return;
    const update = () => {
      const { height, offsetTop, scale } = viewport;
      const innerHeight = window.innerHeight;
      const inset = document.activeElement?.id === "messageInput" && scale === 1
        && [innerHeight, height, offsetTop].every(Number.isFinite)
        ? Math.max(0, innerHeight - Math.max(0, height) - Math.max(0, offsetTop)) : 0;
      styles.setProperty("--chat-keyboard-inset", `${Math.round(inset)}px`);
    };
    listen(viewport, "resize", update);
    listen(viewport, "scroll", update);
    listen(document, "focusin", update);
    listen(document, "focusout", () => microtask(update));
    state.disposers.push(() => styles.removeProperty("--chat-keyboard-inset"));
    update();
  }

  function start() {
    if (state.started) return api;
    const d = doc();
    const w = win();
    if (!d || !w) return api;
    state.started = true;
    observeComposerViewport(d, w);

    listen(d, "click", (event) => {
      const target = event.target;
      if (target?.closest?.("#newChatBtn")) {
        forgetOwnedSession("new-chat");
        return;
      }
      const deleter = target?.closest?.("[data-session-delete]");
      if (deleter) {
        const row = deleter.parentElement?.querySelector?.("[data-session-list-row]");
        const record = readOwnedSession();
        if (record && row?.dataset?.sessionId === record.sessionId) {
          // confirm() can be cancelled; re-check the pointer instead of trusting the click.
          DELETE_RECHECK_DELAYS_MS.forEach((ms) => callLater(syncOwnedSession, ms));
        }
        return;
      }
      if (target?.closest?.("[data-session-list-row]")) {
        DELETE_RECHECK_DELAYS_MS.forEach((ms) => callLater(syncOwnedSession, ms));
      }
    }, true);

    listen(d, "awx:rescue-owner-verified", () => {
      syncOwnedSession();
      void restoreOwnedSession();
    });

    listen(d, "visibilitychange", () => {
      if (d.visibilityState === "visible") void resyncActiveSurface("visibilitychange");
    });
    listen(w, "pageshow", () => void resyncActiveSurface("pageshow"));
    listen(w, "storage", (event) => {
      if (event.key === OWNED_SESSION_STORAGE_KEY && !event.newValue) {
        state.restoreAttemptedFor = null;
      }
      if (event.key === CURRENT_SESSION_STORAGE_KEY) syncOwnedSession();
    });

    listen(d, "change", (event) => {
      if (event.target?.id === "modelSelect") microtask(syncRequestedModelBadge);
    }, true);

    const Observer = env.MutationObserver || w.MutationObserver;
    const badge = requestedBadge();
    if (typeof Observer === "function" && badge) {
      state.badgeObserver = new Observer(() => {
        if (!state.syncingBadge) syncRequestedModelBadge();
      });
      state.badgeObserver.observe(badge, { childList: true, characterData: true, subtree: true });
    }

    const setIntervalFn = env.setInterval || w.setInterval;
    if (typeof setIntervalFn === "function") {
      state.interval = setIntervalFn(syncOwnedSession, SYNC_INTERVAL_MS);
    }

    syncRequestedModelBadge();
    syncOwnedSession();
    void restoreOwnedSession();
    return api;
  }

  function stop() {
    state.disposers.splice(0).forEach((dispose) => dispose());
    state.badgeObserver?.disconnect?.();
    state.badgeObserver = null;
    const clearIntervalFn = env.clearInterval || win()?.clearInterval;
    if (state.interval !== null && typeof clearIntervalFn === "function") {
      clearIntervalFn(state.interval);
    }
    state.interval = null;
    state.started = false;
    return api;
  }

  const api = {
    start,
    stop,
    syncOwnedSession,
    readOwnedSession,
    writeOwnedSession,
    forgetOwnedSession,
    restoreOwnedSession,
    resyncActiveSurface,
    syncRequestedModelBadge,
    appliedModelStatusText,
    keys: { CURRENT_SESSION_STORAGE_KEY, OWNED_SESSION_STORAGE_KEY },
    state
  };
  return api;
}

if (typeof window !== "undefined" && typeof document !== "undefined") {
  const instance = createChatMobileContinuity({ window, document });
  window.AwxChatMobileContinuity = instance;
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => instance.start(), { once: true });
  } else {
    instance.start();
  }
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { createChatMobileContinuity };
}
})();
