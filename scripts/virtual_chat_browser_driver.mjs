#!/usr/bin/env node
'use strict';
// Playwright browser driver for AbandonWareAi virtual-user multi-turn chat testing.
// Supports interactive NDJSON RPC over stdin/stdout so Python's adaptive persona engine
// can read each assistant reply + AnswerExecutionTrace before generating the next turn.
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import readline from 'node:readline';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { inspectAnswerTrace, traceExecutionFactsMatch, visibleAnswerText } from './chat_public_browser_verify.mjs';

const req = createRequire(import.meta.url);
const { selectModel, bareModelId } = req('./browser_model_select.js');

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = path.resolve(__dirname, '..');
const PUBLIC_HOST = 'abandonwareai.kro.kr';
const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '[::1]', '::1']);
const ALLOWED_CHANNELS = new Set(['chrome', 'msedge']);
const DEFAULT_CHAT_TIMEOUT_MS = 90000;

function loadChromium() {
  for (const cand of [
    'playwright',
    'playwright-core',
    path.join(ROOT, 'var', 'input-verify', 'node_modules', 'playwright-core'),
  ]) {
    try {
      const pw = req(cand);
      if (pw && pw.chromium) return pw.chromium;
    } catch {
      // try next candidate
    }
  }
  throw new Error('playwright_unavailable');
}

function validateTargetUrl(rawUrl, allowPublic) {
  const u = new URL(rawUrl);
  const isLoopback = u.protocol === 'http:' && LOOPBACK_HOSTS.has(u.hostname);
  const isPublic = u.protocol === 'https:' && u.hostname === PUBLIC_HOST;
  const isMainLoopback = isLoopback && ['18180', '18181'].includes(u.port);
  if (u.username || u.password || (isMainLoopback && !allowPublic)
      || (!isLoopback && !(isPublic && allowPublic && !u.port))) {
    throw new Error('target_url_disallowed_or_public_flag_missing');
  }
  return u.origin + '/chat';
}

function parseArgs(argv) {
  const opts = {
    url: 'http://127.0.0.1:18190/chat',
    allowPublic: false,
    userDataDir: null,
    channel: null,
    headful: false,
    timeoutMs: DEFAULT_CHAT_TIMEOUT_MS,
    presentationTimeoutMs: 5000,
    visitorDefault: false,
  };
  for (let i = 0; i < argv.length; i++) {
    const k = argv[i];
    if (k === '--url') opts.url = argv[++i];
    else if (k === '--public') opts.allowPublic = true;
    else if (k === '--user-data-dir') opts.userDataDir = path.resolve(ROOT, argv[++i]);
    else if (k === '--browser-channel') opts.channel = argv[++i];
    else if (k === '--headful') opts.headful = true;
    else if (k === '--timeout-ms') opts.timeoutMs = Number(argv[++i]);
    else if (k === '--visitor-default') opts.visitorDefault = true;
    else if (k === '--presentation-timeout-ms') opts.presentationTimeoutMs = Number(argv[++i]);
    else if (k === '--rpc') opts.rpc = true;
    else throw new Error('unknown_arg:' + k);
  }
  if (opts.channel && !ALLOWED_CHANNELS.has(opts.channel)) {
    throw new Error('invalid_browser_channel');
  }
  if (opts.visitorDefault && opts.userDataDir) throw new Error('visitor_default_requires_fresh_context');
  if (![opts.timeoutMs, opts.presentationTimeoutMs].every(ms => Number.isSafeInteger(ms) && ms > 0)) {
    throw new Error('invalid_timeout');
  }
  opts.url = validateTargetUrl(opts.url, opts.allowPublic);
  opts.publicTarget = new URL(opts.url).hostname === PUBLIC_HOST;
  return opts;
}

export function parseSseFrames(rawBody) {
  const normalized = String(rawBody || '').replace(/\r\n?/g, '\n');
  const blocks = normalized.split('\n\n');
  const events = [];
  let finalPayload = null;
  let streamError = null;
  let cancelled = false;
  let sessionId = null;
  let tokensText = '';
  let finalCount = 0;
  let conflictingSession = false;

  // A trailing fragment without a blank line is not a dispatched SSE event.
  for (const block of blocks.slice(0, -1)) {
    const dataLines = [];
    let evType = 'message';
    for (const line of block.split('\n')) {
      if (line.startsWith('event:')) evType = line.slice(6).trim();
      else if (line.startsWith('data:')) dataLines.push(line.slice(5).replace(/^ /, ''));
    }
    if (!dataLines.length) continue;
    const raw = dataLines.join('\n');
    if (raw === '[DONE]') continue;
    let payload = null;
    try {
      payload = JSON.parse(raw);
    } catch {
      continue;
    }
    const effType = payload?.type || evType;
    events.push({ type: effType });
    if (payload?.sessionId != null) {
      if (sessionId != null && String(sessionId) !== String(payload.sessionId)) conflictingSession = true;
      sessionId = payload.sessionId;
    }
    if (effType === 'token' || effType === 'message') {
      if (typeof payload?.data === 'string') tokensText += payload.data;
    } else if (effType === 'status') {
      const sig = payload?.statusSignal || payload;
      if (sig?.cancelled === true || String(sig?.code || '').toLowerCase() === 'cancelled') {
        cancelled = true;
      }
    } else if (effType === 'error' || effType === 'stream_failed') {
      streamError = payload?.code || payload?.reasonCode || payload?.data || 'stream_failed';
    } else if (effType === 'final') {
      finalCount += 1;
      finalPayload = payload;
    }
  }
  return { events, finalPayload, finalCount, streamError, cancelled, sessionId, conflictingSession, tokensText };
}

export function completedTurn(parsed, stream, cancelled) {
  const fp = parsed.finalPayload;
  return Boolean(stream?.closed && stream.httpStatus >= 200 && stream.httpStatus < 300
    && !stream.transportError && !stream.truncated && !cancelled && !parsed.cancelled
    && !parsed.streamError && !parsed.conflictingSession && parsed.finalCount === 1
    && typeof fp?.data === 'string' && fp.data.trim()
    && !fp.generationTermination?.partial && fp.generationTermination?.status !== 'incomplete');
}


function observeBrowserStream({ visitorDefault, publicTarget }) {
  const assistants = '#chatWindow .message.assistant';
  const origFetch = window.fetch.bind(window);
  const visible = node => {
    if (!node || !node.getClientRects().length) return false;
    for (let current = node; current; current = current.parentElement) {
      const style = getComputedStyle(current);
      if (current.hidden || style.visibility !== 'visible' || style.display === 'none'
          || style.opacity === '0' || style.contentVisibility === 'hidden') return false;
    }
    return true;
  };
  const waiting = text => /^(?:[.…]+|(?:확인|검색|생각|처리|답변 생성|답변을 생성)\s*중(?:입니다|이에요)?[\s.!…]*|(?:checking|loading|thinking|generating)(?:\s+answer)?[\s.!…]*)$/iu.test(text);
  const nonProse = 'button,script,style,template,.message-debug-fx,.message-actions,.evidence-rail,.awx-trace,'
    + '[data-role="evidence"],[data-chat-mechanism],[data-answer-only-diagnostics],[data-selection-entropy-card],'
    + '[data-live-region="excluded"],[data-trace-root],[data-answer-copy],.answer-integrity-warning,.citation-popover';
  const collectProse = node => {
    if (node.nodeType === Node.TEXT_NODE) return node.textContent;
    if (node.nodeType !== Node.ELEMENT_NODE || node.matches(nonProse) || !visible(node)) return '';
    const text = [...node.childNodes].map(collectProse).join('');
    return /^(block|list-item|table-row|table-cell)$/u.test(getComputedStyle(node).display) ? ' ' + text + ' ' : text;
  };
  const rawBody = bubble => {
    const body = bubble.matches('.chat-answer-body') ? bubble : bubble.querySelector(':scope > .chat-answer-body');
    if (body) return collectProse(body).trim();
    return [...bubble.childNodes].filter(node => node.nodeType === Node.TEXT_NODE)
      .map(node => node.textContent).join('').trim();
  };
  window.__vcArmTurn = (prompt, searchMode) => {
    window.__vcTurn?.observer.disconnect();
    const root = document.querySelector('#chatWindow');
    const before = new Set(root?.querySelectorAll(assistants) || []);
    const turn = { requests: [], prompt, searchMode, startedAt: performance.now(), firstBodyAt: null, before };
    turn.display = (expectedId, fragment) => {
      const answers = [...document.querySelectorAll(assistants)];
      const fresh = answers.filter(node => !before.has(node));
      if (fresh.length !== 1 || answers.at(-1) !== fresh[0]) {
        return { status: fresh.length ? 'ambiguous' : 'missing' };
      }
      const node = fresh[0];
      if (expectedId != null && (node.dataset.answerTraceTurnId !== expectedId
          || answers.some(other => other !== node && other.dataset.answerTraceTurnId === expectedId))) {
        return { status: 'unbound' };
      }
      if (!visible(node)) return { status: 'hidden' };
      if (node.dataset.failureKind || ['error', 'stopped'].includes(node.dataset.state)) return { status: 'failed' };
      const text = rawBody(node);
      const meaningful = text && !waiting(text);
      if (meaningful && fragment && text.replace(/\s+/gu, ' ').trim() === fragment) {
        return { status: 'token_fragment' };
      }
      if (meaningful && turn.firstBodyAt == null) turn.firstBodyAt = performance.now();
      if (node.dataset.state !== 'ready') return { status: 'streaming' };
      if (!meaningful) return { status: text ? 'placeholder' : 'empty' };
      return { status: 'complete', index: answers.indexOf(node), observedAt: performance.now() };
    };
    turn.observer = new MutationObserver(() => turn.display(null));
    if (root) turn.observer.observe(root, { subtree: true, childList: true, attributes: true, characterData: true });
    window.__vcTurn = turn;
  };

  async function consume(response, entry) {
    const decoder = new TextDecoder();
    try {
      const reader = response.clone().body.getReader();
      let candidate = '';
      for (;;) {
        const part = await reader.read();
        if (part.done) break;
        if (!entry.firstByteAt) entry.firstByteAt = performance.now();
        if (entry.truncated) continue;
        const chunk = decoder.decode(part.value, { stream: true });
        entry.rawText += chunk;
        if (entry.rawText.length > 2 * 1024 * 1024) {
          entry.rawText = entry.rawText.slice(0, 2 * 1024 * 1024);
          entry.truncated = true;
          continue;
        }
        if (entry.firstTokenAt == null) {
          candidate += chunk;
          const boundary = candidate.lastIndexOf('\n');
          if (boundary >= 0) {
            const lines = candidate.slice(0, boundary);
            if (/^event:\s*token\s*$/mu.test(lines) || /^data:.*"type"\s*:\s*"token"/mu.test(lines)) {
              entry.firstTokenAt = performance.now();
            }
            candidate = candidate.slice(boundary + 1);
          }
        }
      }
      if (!entry.truncated) entry.rawText += decoder.decode();
      entry.closed = true;
    } catch (error) {
      entry.transportError = error?.name === 'AbortError' ? 'stream_aborted' : 'stream_disconnected';
    } finally {
      entry.finished = true;
      entry.completedAt = performance.now();
    }
  }

  window.fetch = async (input, init) => {
    const url = new URL(typeof input === 'string' || input instanceof URL ? input : input.url, location.href);
    const method = (init?.method || input?.method || 'GET').toUpperCase();
    const turn = window.__vcTurn;
    if (method !== 'POST' || url.origin !== location.origin || url.pathname !== '/api/chat/stream') {
      return origFetch(input, init);
    }
    if (!turn) {
      if (publicTarget) throw new Error('public_unarmed_request_blocked');
      return origFetch(input, init);
    }
    let data = null;
    try { data = JSON.parse(typeof init?.body === 'string' ? init.body : await input.clone().text()); } catch {}
    const attach = url.searchParams.get('attach') === 'true' || data?.attach === true;
    const matching = !attach && typeof data?.message === 'string' && data.message.trim() === turn.prompt;
    if (matching && turn.searchMode) {
      data.searchMode = turn.searchMode;
      data.useWebSearch = turn.searchMode !== 'OFF';
      init = { ...init, body: JSON.stringify(data) };
    }
    const entry = {
      attach, matching, startedAt: performance.now(),
      requestModel: data?.model ?? data?.modelId ?? null,
      requestSearchMode: data?.searchMode ?? null,
      requestUseRag: typeof data?.useRag === 'boolean' ? data.useRag : null,
      requestUseWebSearch: typeof data?.useWebSearch === 'boolean' ? data.useWebSearch : null,
      requestExecutionMode: data?.executionMode ?? null,
      requestSelectionMode: data?.modelSelectionMode ?? null,
      rawText: '', firstByteAt: null, firstTokenAt: null, finished: false, closed: false,
    };
    turn.requests.push(entry);
    try {
      if (publicTarget && (turn.requests.some(other => other !== entry && other.dispatched) || !matching)) {
        entry.transportError = 'public_replay_blocked';
        throw new Error(entry.transportError);
      }
      if (visitorDefault && /qwen3\.5:9b/iu.test(String(entry.requestModel || ''))) {
        entry.transportError = 'local_default_blocked';
        throw new Error(entry.transportError);
      }
      entry.dispatched = true;
      const response = await origFetch(input, init);
      entry.httpStatus = response.status;
      entry.requestId = response.headers.get('x-request-id') || null;
      if (response.ok && response.body && matching) void consume(response, entry);
      else {
        entry.finished = true;
        entry.closed = !response.ok || !response.body;
        entry.completedAt = performance.now();
      }
      return response;
    } catch (error) {
      entry.transportError ||= error?.name === 'AbortError' ? 'stream_aborted' : 'request_failed';
      entry.finished = true;
      entry.completedAt = performance.now();
      throw error;
    }
  };
}

function streamOutcome(parsed, entry, requestBound, timedOut, stopped) {
  if (stopped || parsed.cancelled) return 'cancelled';
  if (entry?.httpStatus >= 400) return 'http_' + entry.httpStatus;
  if (entry?.transportError) return entry.transportError;
  if (timedOut) return entry ? 'stream_timeout' : 'no_stream_captured';
  if (!requestBound) return 'request_unbound';
  if (parsed.streamError) return parsed.streamError;
  if (entry.truncated) return 'observation_truncated';
  if (parsed.events.filter(event => event.type === 'final').length > 1) return 'duplicate_final';
  if (!completedTurn(parsed, entry, false)) return 'incomplete_stream';
  return null;
}

function observedFacts(finalPayload) {
  const trace = finalPayload.executionTrace;
  const facts = { ...trace?.facts };
  if (!Number.isSafeInteger(facts.webSearchAttemptCount) || facts.webSearchAttemptCount < 0) {
    delete facts.webSearchAttemptCount;
  }
  const rows = [...(Array.isArray(trace?.searches) ? trace.searches : []),
    ...(Array.isArray(finalPayload.pipelineSnapshot?.agentWebSearch?.providers)
      ? finalPayload.pipelineSnapshot.agentWebSearch.providers : [])];
  if (rows.some(row => row?.clientAttemptObserved === true)) facts.webSearchAttemptObserved = true;
  return facts;
}

const ASSISTANT_BUBBLE = '#chatWindow .message.assistant';
const READY_BUBBLE = '[data-state="ready"]:not([data-failure-kind])';
const plainText = text => String(text ?? '').replace(/\s+/gu, ' ').trim();
const wireBody = text => typeof text === 'string' ? text.replace(/\r\n?/gu, '\n').trim() : '';
const exactId = value => (typeof value === 'string' || typeof value === 'number')
  && /^[1-9]\d{0,15}$/u.test(String(value)) && Number.isSafeInteger(Number(value)) ? String(value) : null;

function savedAssistantId(history, live, turn) {
  // Owner history links the system trace to its assistant row without exposing debug pointers.
  const linkedRows = history.messages.filter(row => exactId(row?.traceTurnId) === turn.traceTurnId);
  if (linkedRows.length > 1) return null;
  const [linked] = linkedRows;
  const linkedId = linked?.role === 'assistant' ? exactId(linked.turnId) : null;
  if (linked && (!linkedId || (live.savedTurnId && live.savedTurnId !== linkedId))) return null;
  let savedId = linkedId || live.savedTurnId;

  const pointers = Array.isArray(history.turnTraces) ? history.turnTraces.filter(row =>
    exactId(row?.fields?.traceTurnId) === turn.traceTurnId
    || (savedId && exactId(row?.turnId) === savedId)) : [];
  if (pointers.length > 1) return null;
  if (pointers.length === 1) {
    const [pointer] = pointers;
    const pointerId = exactId(pointer.turnId);
    const fields = pointer.fields;
    if (!pointer.snapshotId || history.turnTraces.filter(row => row?.snapshotId === pointer.snapshotId).length !== 1
        || !pointerId || (savedId && pointerId !== savedId) || exactId(fields?.assistantMessageId) !== pointerId
        || exactId(fields?.sessionId) !== turn.sessionId || exactId(fields?.traceTurnId) !== turn.traceTurnId) return null;
    savedId = pointerId;
  }
  if (savedId && history.messages.some(row => exactId(row?.turnId) === savedId && row.traceTurnId != null
    && exactId(row.traceTurnId) !== turn.traceTurnId)) return null;
  return savedId;
}

function sourceUrl(value) {
  try {
    const url = new URL(value);
    return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password ? url.href : '';
  } catch { return ''; }
}

const evidenceMarker = row => String(row?.marker ?? '').replace(/^\[|\]$/gu, '');

function evidenceSource(rows, marker) {
  const matches = rows.filter(row => evidenceMarker(row) === marker);
  if (matches.length !== 1) return null;
  const [row] = matches;
  const url = sourceUrl(row.source ?? row.url);
  const start = row.lineStart;
  const end = row.lineEnd;
  const lines = Number.isSafeInteger(start) && start > 0
    ? '줄 ' + start + (Number.isSafeInteger(end) && end >= start ? '–' + end : '') : '';
  const location = plainText(row.attachment?.locator) || lines;
  if (!url && !location) return null;
  const identity = JSON.stringify([url || row.source || null, row.filePath ?? null, start ?? null, end ?? null,
    row.attachment?.sourceId ?? null, row.attachment?.revision ?? null, location]);
  return { url, location, identity };
}

function citationsMatch(turn, stored, live, reopened) {
  if (!Array.isArray(stored) || !live.citations.length || live.citations.length !== reopened.citations.length) return false;
  const visibleMarkers = Array.from(live.body.matchAll(/\[([A-Z]?\d{1,6})\]/gu), match => match[1]);
  const onlyEvidenceMarkers = visibleMarkers.filter(marker => turn.evidence.some(row => evidenceMarker(row) === marker));
  if (onlyEvidenceMarkers.length !== live.citations.length) return false;
  return live.citations.every((shown, index) => {
    const expected = evidenceSource(turn.evidence, shown.marker);
    const persisted = evidenceSource(stored, shown.marker);
    const restored = reopened.citations[index];
    return expected && expected.identity === persisted?.identity && onlyEvidenceMarkers[index] === shown.marker
      && restored.marker === shown.marker && shown.url === expected.url && restored.url === expected.url
      && shown.location === expected.location && restored.location === expected.location;
  });
}

async function readCitation(control, timeout) {
  const marker = /^\[([A-Z]?\d{1,6})\]$/u.exec(plainText(await control.innerText()))?.[1] ?? '';
  const panel = control.locator('..').locator(':scope > .citation-popover');
  const href = sourceUrl(await control.getAttribute('href'));
  if (await panel.count() !== 1) return { marker, url: href, location: '' };
  const panelId = await panel.getAttribute('id');
  const isButton = panelId && panelId === await control.getAttribute('popovertarget');
  if (isButton) await control.click({ timeout });
  try {
    if (isButton) await panel.waitFor({ state: 'visible', timeout });
    else if (!href || !panelId || panelId !== await control.getAttribute('aria-controls')) {
      return { marker, url: '', location: '' };
    }
    const link = panel.locator('[data-role="source-original"]');
    const location = panel.locator('[data-role="citation-source-location"]');
    const url = await link.count() === 1 && (!isButton || await link.isVisible())
      ? sourceUrl(await link.getAttribute('href')) : '';
    return { marker, url: href && href !== url ? '' : url,
      location: await location.count() === 1 && (!isButton || await location.isVisible())
        ? plainText(await location.textContent()) : '' };
  } finally {
    if (isButton) await control.press('Escape', { timeout });
  }
}

async function readRestoreBubble(node, timeout) {
  if (!(await node.isVisible())) return null;
  const body = plainText(await visibleAnswerText(node));
  const ids = await node.evaluate(el => ({
    sessionId: el.dataset.sessionId, traceSessionId: el.dataset.answerTraceSessionId,
    savedTurnId: el.dataset.turnId, traceTurnId: el.dataset.answerTraceTurnId,
    hiddenAppendix: Boolean(el.querySelector('[data-graph-source-appendix][hidden]')),
  }));
  const controls = await node.locator('.answer-citation > :is([data-role="inline-citation"], '
    + 'a.answer-citation-link):visible:not(.evidence-rail *)').all();
  const citations = [];
  for (const control of controls) citations.push(await readCitation(control, timeout).catch(() => ({})));
  return { ...ids, body, citations, savedTurnId: exactId(ids.savedTurnId) };
}

async function expectedVisibleBody(page, text, hiddenAppendix) {
  const source = hiddenAppendix ? text.replace(/\r?\n\r?\n---\r?\n### Sources\r?\n(?:- [^\r\n]+(?:\r?\n|$))+\s*$/u, '') : text;
  const rendered = page.locator('[data-vc-expected-body]');
  try {
    await page.evaluate(value => {
      const probe = document.createElement('div');
      probe.setAttribute('data-vc-expected-body', '');
      probe.style.cssText = 'position:fixed;left:-200vw;pointer-events:none';
      document.body.append(probe);
      const clean = typeof window.cleanAssistantProseArtifacts === 'function' ? window.cleanAssistantProseArtifacts(value) : value;
      if (typeof window.ChatAnswerRenderer?.render === 'function') window.ChatAnswerRenderer.render(probe, clean);
      else probe.textContent = clean;
    }, source);
    return plainText(await visibleAnswerText(rendered));
  } finally {
    await rendered.evaluate(el => el.remove(), undefined, { timeout: 300 }).catch(() => {});
  }
}

async function launchContext(chromium, opts) {
  const launchOpts = { headless: !opts.headful };
  if (opts.channel) launchOpts.channel = opts.channel;
  else launchOpts.channel = process.platform === 'win32' ? 'msedge' : undefined;

  if (opts.userDataDir) {
    fs.mkdirSync(opts.userDataDir, { recursive: true });
    try {
      const ctx = await chromium.launchPersistentContext(opts.userDataDir, launchOpts);
      const page = ctx.pages()[0] || await ctx.newPage();
      return { browser: null, context: ctx, page };
    } catch (error) {
      if (opts.channel) throw error;
      delete launchOpts.channel;
      const ctx = await chromium.launchPersistentContext(opts.userDataDir, launchOpts);
      const page = ctx.pages()[0] || await ctx.newPage();
      return { browser: null, context: ctx, page };
    }
  }
  let browser;
  try {
    browser = await chromium.launch(launchOpts);
  } catch (error) {
    if (opts.channel) throw error;
    delete launchOpts.channel;
    browser = await chromium.launch(launchOpts);
  }
  const context = await browser.newContext({ viewport: { width: 1280, height: 860 } });
  const page = await context.newPage();
  return { browser, context, page };
}

class DriverSession {
  constructor(opts) {
    this.opts = opts;
    this.browser = null;
    this.context = null;
    this.page = null;
    this.consoleErrors = [];
    this.pageErrors = [];
    this.tempFiles = [];
    this.modelConfigured = false;
  }

  async init() {
    const chromium = loadChromium();
    const launched = await launchContext(chromium, this.opts);
    this.browser = launched.browser;
    this.context = launched.context;
    this.page = launched.page;
    return this.openPage();
  }

  async openPage() {
    this.runtime = {};
    const runtime = this.runtime;
    this.page.on('response', async response => {
      if (!response.ok()) return;
      const url = new URL(response.url());
      if (url.origin !== new URL(this.opts.url).origin) return;
      try {
        if (url.pathname === '/js/chat.js') {
          runtime.chatJsSha256 = createHash('sha256').update(await response.body()).digest('hex');
        } else if (url.pathname === '/api/chat/ui-heartbeat') {
          const payload = await response.json();
          const buildId = payload.runtimeRelease?.buildId ?? payload.buildId;
          if (typeof buildId === 'string' && /^[A-Za-z0-9_.:-]{1,120}$/u.test(buildId)) runtime.buildId = buildId;
        }
      } catch {}
    });
    this.page.on('console', msg => {
      if (msg.type() === 'error') this.consoleErrors.push(msg.text().slice(0, 240));
    });
    this.page.on('pageerror', err => {
      this.pageErrors.push(String(err?.message || err).slice(0, 240));
    });
    await this.page.addInitScript(observeBrowserStream, {
      visitorDefault: this.opts.visitorDefault, publicTarget: this.opts.publicTarget,
    });
    await this.page.goto(this.opts.url, { waitUntil: 'domcontentloaded', timeout: 30000 });
    if (new URL(this.page.url()).origin !== new URL(this.opts.url).origin) {
      throw new Error('unexpected_chat_origin');
    }
    await this.waitReady();
    return { ok: true, url: this.page.url(), ...runtime };
  }

  async waitReady() {
    await this.page.locator('#chatForm').waitFor({ state: 'visible', timeout: 15000 });
    await this.page.locator('#messageInput').waitFor({ state: 'visible', timeout: 15000 });
    await this.page.waitForFunction(
      () => {
        const sel = document.querySelector('#modelSelect');
        return !sel || sel.dataset.awxSettingsReady === 'ready';
      },
      null,
      { timeout: 12000 }
    ).catch(() => {});
  }

  async newChat() {
    this.lastTurn = null;
    if (this.opts.visitorDefault) {
      await this.context.close();
      this.context = await this.browser.newContext({ viewport: { width: 1280, height: 860 } });
      this.page = await this.context.newPage();
      return this.openPage();
    }
    const btn = this.page.locator('#newChatBtn');
    if (!(await btn.isVisible().catch(() => false))) {
      await this.page.locator('#historyTrigger').click();
      await btn.waitFor({ state: 'visible', timeout: 5000 }).catch(() => {});
    }
    if (await btn.isVisible().catch(() => false)) {
      await btn.click();
    }
    const dlg = this.page.locator('#historyPanel');
    if (await dlg.evaluate(el => Boolean(el && el.open)).catch(() => false)) {
      await this.page.keyboard.press('Escape').catch(() => {});
    }
    return { ok: true };
  }

  async configure(params) {
    const p = params || {};
    if (this.opts.visitorDefault) return { ok: true };
    this.modelConfigured = false;
    if (typeof p.model !== 'string' || !p.model.trim()) return { ok: false, error: 'MODEL_SELECTION_UNAVAILABLE' };
    if (p.executionMode) {
      const eSel = this.page.locator('#executionModeSelect');
      if (await eSel.count() && await eSel.isVisible().catch(() => false)) {
        await eSel.selectOption(p.executionMode, { timeout: 3000 }).catch(() => {});
      }
    }
    const needStrategyPanel = Boolean(p.selectionMode) || typeof p.useRag === 'boolean';
    if (needStrategyPanel) {
      const mBrowser = this.page.locator('#modelBrowser');
      const mTrigger = this.page.locator('#modelBrowserTrigger');
      if (await mBrowser.count() && !(await mBrowser.evaluate(el => Boolean(el && el.open)).catch(() => false))) {
        await mTrigger.click({ timeout: 3000 }).catch(() => {});
      }
      const panel = this.page.locator('#chatStrategyPanel');
      if (await panel.count() && !(await panel.isVisible().catch(() => false))) {
        await this.page.locator('#chatStrategyTrigger').click({ timeout: 3000 }).catch(() => {});
      }
      if (p.selectionMode) {
        const mSel = this.page.locator('#modelSelectionMode');
        if (await mSel.count() && await mSel.isVisible().catch(() => false)) {
          await mSel.selectOption(p.selectionMode, { timeout: 3000 }).catch(() => {});
        }
      }
      if (typeof p.useRag === 'boolean') {
        const rag = this.page.locator('#useRagToggle');
        if (await rag.count() && await rag.isVisible().catch(() => false)) {
          await rag.setChecked(p.useRag, { timeout: 3000 }).catch(() => {});
        }
      }
    }
    const selection = await selectModel(this.page, p.model, { timeout: 5000 }).catch(() => null);
    if (!selection || ![p.model, bareModelId(p.model)].includes(selection.selectedValue)) {
      return { ok: false, error: 'MODEL_SELECTION_UNAVAILABLE' };
    }
    this.modelConfigured = true;
    const dlg = this.page.locator('#modelBrowser');
    if (await dlg.evaluate(el => Boolean(el && el.open)).catch(() => false)) {
      await dlg.locator('[data-model-close]').click({ timeout: 3000 }).catch(() => {});
    }
    return { ok: true };
  }

  async uploadAttachments(params) {
    const items = Array.isArray(params?.attachments) ? params.attachments : [];
    if (!items.length) return { ok: true, uploaded: 0 };
    const tmpDir = path.join(ROOT, 'var', 'virtual-chat-tmp-uploads');
    fs.mkdirSync(tmpDir, { recursive: true });
    const paths = [];
    for (const item of items) {
      const safeName = String(item.name || 'synth.txt').replace(/[^A-Za-z0-9._-]/g, '_');
      const full = path.join(tmpDir, `${Date.now()}_${safeName}`);
      fs.writeFileSync(full, String(item.content || ''), 'utf8');
      this.tempFiles.push(full);
      paths.push(full);
    }
    await this.page.locator('#attachInput').setInputFiles(paths);
    await this.page.locator('#attachList').waitFor({ state: 'visible', timeout: 8000 }).catch(() => {});
    if (params.graphConsent === true) {
      const consent = this.page.locator('#attachmentGraphConsent');
      if (await consent.count()) await consent.check({ force: true }).catch(() => {});
    }
    return { ok: true, uploaded: paths.length };
  }


  async sendTurn(params) {
    this.lastTurn = null;
    const turn = Number(params?.turn || 1);
    const promptText = String(params?.prompt || '');
    const observationSource = 'browser';
    if (!this.modelConfigured && !this.opts.visitorDefault) {
      return { ok: false, turn, observationSource, streamError: 'MODEL_SELECTION_UNAVAILABLE' };
    }
    if (this.opts.publicTarget && !promptText.startsWith('[virtual-chat-test] ')) {
      return { ok: false, turn, observationSource, streamError: 'PUBLIC_TEST_MARKER_MISSING' };
    }
    const searchMode = params?.searchMode ?? null;
    if (searchMode && !['AUTO', 'OFF', 'FORCE_LIGHT', 'FORCE_DEEP'].includes(searchMode)) {
      throw new Error('invalid_scenario_search_mode');
    }
    const selectedModel = await this.page.locator('#modelSelect').inputValue({ timeout: 1500 }).catch(() => null);
    if (this.opts.visitorDefault && /qwen3\.5:9b/iu.test(selectedModel || '')) {
      return { ok: false, turn, observationSource, selectedModel, streamError: 'LOCAL_DEFAULT_BLOCKED' };
    }
    const prevConsoleErrors = this.consoleErrors.length;
    const prevPageErrors = this.pageErrors.length;
    const composer = this.page.locator('#messageInput');
    await composer.fill(promptText);
    const override = this.opts.allowPublic || this.opts.visitorDefault ? null : searchMode;
    await this.page.evaluate(({ prompt, override }) => window.__vcArmTurn(prompt, override),
      { prompt: promptText.trim(), override });
    try {
      const startedAt = Date.now();
      await this.page.locator('#sendBtn').click({ timeout: 6000 });
      const stopped = await this.stopWhenRequested(Number(params?.cancelMidStreamAfterMs || 0));
      const streamTimedOut = !await this.waitForStream(Math.max(1, this.opts.timeoutMs - (Date.now() - startedAt)));
      const { requests, startedAt: browserStartedAt } = await this.page.evaluate(() => {
        const { requests, startedAt } = window.__vcTurn;
        return { requests, startedAt };
      });
      const entry = requests.find(item => item.matching) || requests[0];
      const requestBound = Boolean(entry?.matching && entry.dispatched && requests.filter(item => !item.attach).length === 1);
      const parsed = parseSseFrames(entry?.rawText);
      const streamError = streamOutcome(parsed, entry, requestBound, streamTimedOut, stopped);
      const completed = streamError === null;
      const fp = completed ? parsed.finalPayload : {};
      const traceFacts = observedFacts(fp);
      const traceTurnId = fp.traceTurnId ?? fp.trace_turn_id ?? fp.pipelineSnapshot?.traceTurnId ?? null;
      const presentation = completed
        ? await this.readPresentation(traceTurnId, entry.completedAt, fp.data, parsed.tokensText)
        : {};
      const sessionId = exactId(parsed.sessionId);
      if (sessionId && exactId(traceTurnId) && presentation.status === 'complete') {
        this.lastTurn = { sessionId, traceTurnId: exactId(traceTurnId), serverBody: wireBody(fp.data),
          visibleBody: plainText(presentation.answerText), evidence: Array.isArray(fp.evidence) ? fp.evidence : [] };
      }
      const timeFromClick = value => value == null ? null : Math.max(0, Math.round(value - browserStartedAt));
      return {
        ok: true, turn, promptText, observationSource, requestBound, streamTimedOut, completed,
        transportDropped: ['stream_disconnected', 'request_failed'].includes(entry?.transportError),
        requestCount: requests.filter(item => item.dispatched && !item.attach).length,
        attachRequestCount: requests.filter(item => item.dispatched && item.attach).length,
        answerText: presentation.answerText || '',
        serverAnswerText: typeof fp.data === 'string' ? fp.data : '',
        presentationCompleted: presentation.status === 'complete',
        presentationStatus: presentation.status || 'wire_incomplete',
        presentationLate: presentation.late === true,
        chatSessionId: completed || requestBound ? String(parsed.sessionId ?? '') || null : null,
        traceTurnId, requestId: entry?.requestId ?? null,
        selectedModel, visitorDefault: this.opts.visitorDefault,
        runtimeBuildId: this.runtime.buildId ?? null,
        chatJsSha256: this.runtime.chatJsSha256 ?? null,
        requestSearchMode: entry?.requestSearchMode ?? null,
        requestUseRag: entry?.requestUseRag ?? null,
        requestUseWebSearch: entry?.requestUseWebSearch ?? null,
        requestExecutionMode: entry?.requestExecutionMode ?? null,
        requestSelectionMode: entry?.requestSelectionMode ?? null,
        httpStatus: entry?.httpStatus ?? null,
        errorMessage: entry?.httpStatus >= 400 ? 'http_status_' + entry.httpStatus : null,
        requestedModel: entry?.requestModel ?? null,
        expectedModel: this.opts.visitorDefault ? null : params?.requestedModel || null,
        observedModel: traceFacts.observedModel || null,
        observedProvider: traceFacts.observedProvider || null,
        reportedModel: fp.modelUsed ?? null,
        citations: Array.isArray(fp.evidence) && fp.evidence.length ? fp.evidence : fp.citations || [],
        traceFacts,
        ...await this.readTrace(presentation.node, traceTurnId, traceFacts),
        cancelled: stopped || parsed.cancelled,
        streamError,
        composerStuck: await composer.isDisabled().catch(() => false),
        consoleErrors: this.consoleErrors.length - prevConsoleErrors + this.pageErrors.length - prevPageErrors,
        pageErrors: this.pageErrors.length - prevPageErrors,
        firstByteMs: timeFromClick(entry?.firstByteAt),
        firstTokenMs: timeFromClick(entry?.firstTokenAt),
        firstBodyMs: timeFromClick(await this.page.evaluate(() => window.__vcTurn.firstBodyAt)),
        presentationMs: timeFromClick(presentation.observedAt),
        totalMs: Date.now() - startedAt,
      };
    } finally {
      await this.page.evaluate(() => {
        window.__vcTurn?.observer.disconnect();
        window.__vcTurn = null;
      }).catch(() => {});
    }
  }

  async stopWhenRequested(delay) {
    if (delay <= 0) return false;
    await new Promise(resolve => setTimeout(resolve, delay));
    const button = this.page.locator('#stopBtn');
    if (!await button.isVisible().catch(() => false) || !await button.isEnabled().catch(() => false)) return false;
    await button.click({ timeout: 2000 });
    return true;
  }

  async waitForStream(timeout) {
    try {
      await this.page.waitForFunction(() => {
        const entries = window.__vcTurn.requests;
        const primary = entries.filter(entry => !entry.attach);
        return primary.length > 0 && primary.every(entry => entry.finished);
      }, null, { timeout });
      return true;
    } catch (error) {
      if (error.name !== 'TimeoutError') throw error;
      return false;
    }
  }

  async readPresentation(traceTurnId, wireCompletedAt, serverText, tokenText) {
    if (traceTurnId == null || String(traceTurnId).length === 0) return { status: 'turn_id_missing' };
    const plain = text => text.replace(/\s+/gu, ' ').trim();
    const tokens = plain(tokenText);
    const final = plain(serverText);
    const fragment = tokens && final !== tokens && final.startsWith(tokens) ? tokens : null;
    const expected = { id: String(traceTurnId), fragment };
    const initial = await this.page.evaluate(({ id, fragment }) => window.__vcTurn.display(id, fragment), expected);
    if (initial.status !== 'complete') {
      await this.page.waitForFunction(({ id, fragment }) => window.__vcTurn.display(id, fragment).status === 'complete',
        expected, { timeout: this.opts.presentationTimeoutMs }).catch(error => {
        if (error.name !== 'TimeoutError') throw error;
      });
    }
    const display = await this.page.evaluate(({ id, fragment }) => window.__vcTurn.display(id, fragment), expected);
    if (display.status !== 'complete') return display;
    const node = this.page.locator('#chatWindow .message.assistant').nth(display.index);
    const answerText = await visibleAnswerText(node);
    const stable = await this.page.evaluate(({ id, fragment }) =>
      window.__vcTurn.display(id, fragment).status === 'complete', expected);
    if (!stable || !answerText) return { status: stable ? 'empty' : 'unstable' };
    return { ...display, answerText, node, late: initial.status !== 'complete' && display.observedAt > wireCompletedAt };
  }

  async readTrace(node, traceTurnId, facts) {
    const trace = node ? await inspectAnswerTrace(node).catch(() => null) : null;
    const bound = trace?.panelCount === 1 && trace.receiptCount === 1 && trace.traceTurnId === String(traceTurnId);
    const visibleLines = bound && trace.open && trace.receiptVisible
      ? await trace.receipt.locator(':scope > dd > span:visible').allInnerTexts() : [];
    return {
      traceVisibleInUi: trace?.panelCount > 0,
      currentTurnTracePanelCount: trace?.panelCount ?? 0,
      currentTurnTraceOpen: trace?.open === true,
      currentTurnTraceReceiptVisible: trace?.receiptVisible === true,
      currentTurnTraceBound: bound,
      currentTurnTraceMatchesWire: bound && traceExecutionFactsMatch(facts, visibleLines),
    };
  }

  async reloadSessionDetail(sid, timeout) {
    const page = this.page;
    const reloadOptions = { waitUntil: 'domcontentloaded', timeout: 30000 };
    if (!sid) {
      await page.reload(reloadOptions);
      return null;
    }
    const mainFrame = page.mainFrame();
    const origin = new URL(this.opts.url).origin;
    const detailDocuments = new WeakMap();
    let pendingDocument;
    let document;
    const onRequest = request => {
      const navigation = request.isNavigationRequest();
      const url = new URL(request.url());
      if (!navigation && (request.method() !== 'GET' || url.origin !== origin
          || url.pathname !== '/api/chat/sessions/' + sid)) return;
      try {
        if (request.frame() !== mainFrame) return;
      } catch { return; }
      if (navigation) pendingDocument = request;
      else if (document && !pendingDocument) detailDocuments.set(request, document);
    };
    const onNavigate = frame => {
      if (frame !== mainFrame || !pendingDocument) return;
      document = pendingDocument;
      pendingDocument = null;
    };
    page.on('request', onRequest);
    page.on('framenavigated', onNavigate);
    try {
      // A request already in flight can return while the old document is unloading.
      let reload;
      const detail = page.waitForResponse(async response => {
        const requestDocument = detailDocuments.get(response.request());
        return Boolean(requestDocument && requestDocument === (await reload)?.request());
      }, { timeout }).catch(() => null);
      reload = page.reload(reloadOptions);
      await reload;
      return await detail;
    } finally {
      page.off('request', onRequest);
      page.off('framenavigated', onNavigate);
    }
  }

  async reloadAndVerify(params) {
    const sid = exactId(params?.chatSessionId);
    const turn = this.lastTurn?.sessionId === sid ? this.lastTurn : null;
    const timeout = this.opts.presentationTimeoutMs;
    const live = turn && await this.readLiveRestoreBubble(turn, timeout).catch(() => null);
    const response = await this.reloadSessionDetail(sid, timeout);
    await this.waitReady();
    if (!sid) return { ok: true, citationsPreserved: null, reason: 'missing_session_id' };
    const result = {
      ok: true, detailHttp: response?.status() ?? null, restoredMessageCount: 0, restoredEvidenceCount: 0,
      messagesPreserved: false, citationsPreserved: false, savedTurnBound: false,
    };
    const finish = restoreStatus => ({ ...result, restoreStatus });
    if (!response?.ok()) return finish(response ? 'detail_http_error' : 'detail_unobserved');
    const history = await response.json().catch(() => null);
    if (exactId(history?.id) !== sid || history?.found === false || !Array.isArray(history.messages)) {
      return finish('session_unbound');
    }
    result.restoredMessageCount = history.messages.length;
    if (!live) return finish('live_answer_unverified');
    const savedId = savedAssistantId(history, live, turn);
    if (!savedId || savedId === turn.traceTurnId) return finish('saved_turn_unbound');
    const rows = history.messages.filter(row => exactId(row?.turnId) === savedId);
    if (rows.length !== 1 || rows[0].role !== 'assistant') return finish('saved_turn_missing');
    const [saved] = rows;
    result.savedTurnBound = true;
    result.restoredEvidenceCount = Array.isArray(saved.evidence) ? saved.evidence.length : 0;
    if (wireBody(saved.content) !== turn.serverBody) return finish('saved_body_mismatch');
    const reopened = await this.readReopenedBubble(savedId, sid, turn.traceTurnId, timeout).catch(() => null);
    if (!reopened?.body || reopened.body !== live.body) return finish('restored_body_unverified');
    result.messagesPreserved = true;
    result.citationsPreserved = citationsMatch(turn, saved.evidence, live, reopened);
    return finish(result.citationsPreserved ? 'verified' : 'citations_unverified');
  }

  async readLiveRestoreBubble(turn, timeout) {
    const nodes = this.page.locator(ASSISTANT_BUBBLE + '[data-answer-trace-turn-id="' + turn.traceTurnId + '"]');
    const node = nodes.and(this.page.locator(READY_BUBBLE));
    if (await nodes.count() !== 1 || await node.count() !== 1) return null;
    const live = await readRestoreBubble(node, timeout);
    const boundSession = live && exactId(live.traceSessionId ?? live.sessionId) === turn.sessionId
      && (live.sessionId === undefined || exactId(live.sessionId) === turn.sessionId);
    if (!boundSession || !live.body || live.body !== turn.visibleBody
        || live.body !== await expectedVisibleBody(this.page, turn.serverBody, live.hiddenAppendix)) return null;
    return live;
  }

  async readReopenedBubble(savedId, sessionId, traceId, timeout) {
    const nodes = this.page.locator(ASSISTANT_BUBBLE + '[data-turn-id="' + savedId + '"]');
    const node = nodes.and(this.page.locator(READY_BUBBLE + '[data-session-id="' + sessionId + '"]'));
    await node.first().waitFor({ state: 'visible', timeout });
    if (await nodes.count() !== 1) return null;
    const restored = await readRestoreBubble(node, timeout);
    return restored && (restored.traceTurnId === undefined || restored.traceTurnId === traceId) ? restored : null;
  }

  async deleteSession(params) {
    const sid = params?.chatSessionId;
    if (!sid) return { ok: true, deleted: false };
    const res = await this.page.evaluate(async id => {
      const r = await fetch(`/api/chat/sessions/${encodeURIComponent(id)}`, { method: 'DELETE' });
      return { ok: r.ok, status: r.status };
    }, sid);
    return { ok: true, deleted: res.ok, status: res.status };
  }

  async close() {
    for (const f of this.tempFiles) {
      try { fs.unlinkSync(f); } catch {}
    }
    if (this.context) await this.context.close().catch(() => {});
    if (this.browser) await this.browser.close().catch(() => {});
    return { ok: true };
  }
}

async function runRpc(opts) {
  const driver = new DriverSession(opts);
  const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
  for await (const line of rl) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    let req;
    try {
      req = JSON.parse(trimmed);
    } catch (e) {
      process.stdout.write(JSON.stringify({ ok: false, error: 'bad_json' }) + '\n');
      continue;
    }
    const cmd = req.cmd;
    let resp;
    try {
      if (cmd === 'init') resp = await driver.init();
      else if (cmd === 'new-chat') resp = await driver.newChat();
      else if (cmd === 'configure') resp = await driver.configure(req.params);
      else if (cmd === 'upload') resp = await driver.uploadAttachments(req.params);
      else if (cmd === 'send-turn') resp = await driver.sendTurn(req.params);
      else if (cmd === 'reload-verify') resp = await driver.reloadAndVerify(req.params);
      else if (cmd === 'delete-session') resp = await driver.deleteSession(req.params);
      else if (cmd === 'close') {
        resp = await driver.close();
        process.stdout.write(JSON.stringify(resp) + '\n');
        break;
      } else {
        resp = { ok: false, error: 'unknown_cmd:' + cmd };
      }
    } catch (err) {
      resp = { ok: false, turn: req.params?.turn ?? null, error: String(err?.message || err).slice(0, 240) };
    }
    process.stdout.write(JSON.stringify(resp) + '\n');
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === __filename) (async () => {
  const opts = parseArgs(process.argv.slice(2));
  await runRpc(opts);
})().catch(err => {
  process.stderr.write(String(err?.stack || err) + '\n');
  process.exit(1);
});
