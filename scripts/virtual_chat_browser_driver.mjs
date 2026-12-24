#!/usr/bin/env node
'use strict';
// Playwright browser driver for AbandonWareAi virtual-user multi-turn chat testing.
// Supports interactive NDJSON RPC over stdin/stdout so Python's adaptive persona engine
// can read each assistant reply + AnswerExecutionTrace before generating the next turn.
import fs from 'node:fs';
import path from 'node:path';
import readline from 'node:readline';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { inspectAnswerTrace, traceExecutionFactsMatch } from './chat_public_browser_verify.mjs';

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
  };
  for (let i = 0; i < argv.length; i++) {
    const k = argv[i];
    if (k === '--url') opts.url = argv[++i];
    else if (k === '--public') opts.allowPublic = true;
    else if (k === '--user-data-dir') opts.userDataDir = path.resolve(ROOT, argv[++i]);
    else if (k === '--browser-channel') opts.channel = argv[++i];
    else if (k === '--headful') opts.headful = true;
    else if (k === '--timeout-ms') opts.timeoutMs = Number(argv[++i]);
    else if (k === '--rpc') opts.rpc = true;
    else throw new Error('unknown_arg:' + k);
  }
  if (opts.channel && !ALLOWED_CHANNELS.has(opts.channel)) {
    throw new Error('invalid_browser_channel');
  }
  opts.url = validateTargetUrl(opts.url, opts.allowPublic);
  return opts;
}

function parseSseFrames(rawBody) {
  const normalized = String(rawBody || '').replace(/\r\n?/g, '\n');
  const blocks = normalized.split('\n\n');
  const events = [];
  let finalPayload = null;
  let streamError = null;
  let cancelled = false;
  let sessionId = null;
  let tokensText = '';

  for (const block of blocks) {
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
    if (payload?.sessionId != null) sessionId = payload.sessionId;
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
      finalPayload = payload;
    }
  }
  return { events, finalPayload, streamError, cancelled, sessionId, tokensText };
}

async function installStreamObserver(page) {
  await page.addInitScript(() => {
    if (window.__vcStreamPatched) return;
    window.__vcStreamPatched = true;
    window.__vcStreams = [];
    const origFetch = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const urlStr = typeof input === 'string' ? input : (input?.url || location.href);
      const parsed = new URL(urlStr, location.href);
      const method = (init?.method || input?.method || 'GET').toUpperCase();
      const chatPost = method === 'POST' && parsed.origin === location.origin && parsed.pathname === '/api/chat/stream';
      let requestSearchMode = null;
      let requestModel = null;
      if (chatPost && parsed.searchParams.get('attach') !== 'true' && typeof init?.body === 'string') {
        const data = JSON.parse(init.body);
        const scenarioSearchMode = window.__vcScenarioSearchMode;
        if (scenarioSearchMode) {
          data.searchMode = scenarioSearchMode;
          data.useWebSearch = scenarioSearchMode !== 'OFF';
          init = { ...init, body: JSON.stringify(data) };
        }
        requestSearchMode = data.searchMode ?? null;
        requestModel = data.model ?? data.modelId ?? null;
      }
      const startedAt = performance.now();
      const resp = await origFetch(input, init);
      if (chatPost) {
        const entry = {
          startedAt,
          requestSearchMode,
          requestModel,
          httpStatus: resp.status,
          requestId: resp.headers.get('x-request-id') || null,
          firstByteAt: resp.status >= 400 ? performance.now() : null,
          firstTokenAt: null,
          completedAt: resp.status >= 400 ? performance.now() : null,
          rawText: '',
          closed: resp.status >= 400,
        };
        window.__vcStreams.push(entry);
        if (resp.body && resp.status < 400) {
          const origGetReader = resp.body.getReader.bind(resp.body);
          const decoder = new TextDecoder();
          resp.body.getReader = (...args) => {
            const reader = origGetReader(...args);
            const origRead = reader.read.bind(reader);
            const origCancel = reader.cancel.bind(reader);
            reader.read = async (...rArgs) => {
              const part = await origRead(...rArgs);
              const now = performance.now();
              if (part.done) {
                entry.closed = true;
                entry.completedAt = entry.completedAt || now;
              } else if (part.value) {
                if (entry.firstByteAt === null) entry.firstByteAt = now;
                const chunk = decoder.decode(part.value, { stream: true });
                if (entry.firstTokenAt === null && chunk.includes('event: token')) {
                  entry.firstTokenAt = now;
                }
                if (entry.rawText.length < 2 * 1024 * 1024) entry.rawText += chunk;
              }
              return part;
            };
            reader.cancel = async (...cArgs) => {
              entry.closed = true;
              entry.completedAt = performance.now();
              return origCancel(...cArgs);
            };
            return reader;
          };
        }
      }
      return resp;
    };
  });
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
    this.page.on('console', msg => {
      if (msg.type() === 'error') this.consoleErrors.push(msg.text().slice(0, 240));
    });
    this.page.on('pageerror', err => {
      this.pageErrors.push(String(err?.message || err).slice(0, 240));
    });
    await installStreamObserver(this.page);
    await this.page.goto(this.opts.url, { waitUntil: 'domcontentloaded', timeout: 30000 });
    if (new URL(this.page.url()).origin !== new URL(this.opts.url).origin) {
      throw new Error('unexpected_chat_origin');
    }
    await this.waitReady();
    return { ok: true, url: this.page.url() };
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
    if (!this.modelConfigured) return { ok: false, turn: params?.turn ?? null, streamError: 'MODEL_SELECTION_UNAVAILABLE' };
    const promptText = String(params?.prompt || '');
    const turnNum = Number(params?.turn || 1);
    const cancelAfterMs = Number(params?.cancelMidStreamAfterMs || 0);
    const prevErrCount = this.consoleErrors.length + this.pageErrors.length;
    const streamStartIdx = await this.page.evaluate(() => (window.__vcStreams || []).length);
    const prevAssistantCount = await this.page.locator('#chatWindow .message.assistant').count();
    const scenarioSearchMode = params?.searchMode ?? null;
    if (scenarioSearchMode && !['AUTO', 'OFF', 'FORCE_LIGHT', 'FORCE_DEEP'].includes(scenarioSearchMode)) {
      throw new Error('invalid_scenario_search_mode');
    }
    await this.page.evaluate(mode => { window.__vcScenarioSearchMode = mode; }, this.opts.allowPublic ? null : scenarioSearchMode);

    const input = this.page.locator('#messageInput');
    await input.fill(promptText);
    await this.page.waitForFunction(
      () => {
        const btn = document.querySelector('#sendBtn');
        return Boolean(btn && !btn.disabled);
      },
      null,
      { timeout: 6000 }
    ).catch(() => {});
    const sendBtn = this.page.locator('#sendBtn');
    const t0 = Date.now();
    await sendBtn.click({ timeout: 6000 });

    let cancelled = false;
    if (cancelAfterMs > 0) {
      await this.page.waitForTimeout(cancelAfterMs);
      const stopBtn = this.page.locator('#stopBtn');
      if (await stopBtn.isVisible().catch(() => false) && await stopBtn.isEnabled().catch(() => false)) {
        await stopBtn.click();
        cancelled = true;
      }
      await this.page.waitForTimeout(600);
    } else {
      await this.page.waitForFunction(
        idx => {
          const arr = window.__vcStreams || [];
          if (arr.length <= idx) return false;
          const slice = arr.slice(idx);
          const last = slice[slice.length - 1];
          if (last.httpStatus >= 400) return true;
          if (!last.closed) return false;
          const hasTerminalFrame = slice.some(s => {
            const raw = String(s.rawText || '');
            return /event:\s*(?:final|error|stream_failed)\b/.test(raw)
              || /"type"\s*:\s*"(?:final|error|stream_failed)"/.test(raw)
              || /"cancelled"\s*:\s*true/.test(raw);
          });
          if (hasTerminalFrame) return true;
          const stopEl = document.querySelector('#stopBtn');
          const stopStyle = stopEl ? window.getComputedStyle(stopEl) : null;
          const stopVisible = Boolean(stopEl && !stopEl.hidden && stopStyle && stopStyle.display !== 'none' && stopStyle.visibility !== 'hidden');
          const sendEl = document.querySelector('#sendBtn');
          const sendReady = Boolean(sendEl && !sendEl.disabled);
          return !stopVisible && sendReady;
        },
        streamStartIdx,
        { timeout: this.opts.timeoutMs }
      ).catch(() => {});
      await this.page.waitForTimeout(250);
    }

    const totalMs = Date.now() - t0;
    const streamData = await this.page.evaluate(idx => {
      const slice = (window.__vcStreams || []).slice(idx);
      if (!slice.length) return null;
      const first = slice[0];
      const last = slice[slice.length - 1];
      const firstByteAt = slice.map(s => s.firstByteAt).find(v => v != null) ?? null;
      const firstTokenAt = slice.map(s => s.firstTokenAt).find(v => v != null) ?? null;
      return {
        startedAt: first.startedAt,
        requestSearchMode: first.requestSearchMode,
        requestModel: first.requestModel,
        httpStatus: last.httpStatus,
        requestId: last.requestId ?? first.requestId ?? null,
        firstByteAt,
        firstTokenAt,
        completedAt: last.completedAt,
        rawText: slice.map(s => s.rawText || '').join('\n\n'),
        closed: Boolean(last.closed),
      };
    }, streamStartIdx);
    const parsed = streamData ? parseSseFrames(streamData.rawText) : {
      events: [], finalPayload: null, streamError: 'no_stream_captured', cancelled: false, sessionId: null, tokensText: '',
    };

    const domAssistants = await this.page.locator('#chatWindow .message.assistant').allInnerTexts().catch(() => []);
    const lastDomText = domAssistants.length > prevAssistantCount ? domAssistants[domAssistants.length - 1] : (domAssistants.at(-1) || '');
    const answerText = (parsed.finalPayload && typeof parsed.finalPayload.data === 'string' && parsed.finalPayload.data)
      || parsed.tokensText
      || lastDomText
      || '';

    const composerDisabled = await this.page.locator('#messageInput').isDisabled().catch(() => false);
    const traceVisible = (await this.page.locator('#chatWindow details[data-chat-mechanism]').count().catch(() => 0)) > 0;
    const sessionId = parsed.sessionId || await this.page.evaluate(() => {
      try { return window.sessionStorage.getItem('chat.currentSessionId'); } catch { return null; }
    }).catch(() => null);

    const newErrs = this.consoleErrors.length + this.pageErrors.length - prevErrCount;
    const hasFinalPayload = Boolean(parsed.finalPayload);
    const fp = parsed.finalPayload || {};
    const currentTrace = domAssistants.length === prevAssistantCount + 1
      ? await inspectAnswerTrace(this.page.locator('#chatWindow .message.assistant').nth(prevAssistantCount)).catch(() => null)
      : null;
    const currentTraceBound = currentTrace?.panelCount === 1 && currentTrace.receiptCount === 1
      && fp.traceTurnId != null && currentTrace.traceTurnId === String(fp.traceTurnId);
    const visibleTraceLines = currentTraceBound && currentTrace.open && currentTrace.receiptVisible
      ? await currentTrace.receipt.locator(':scope > dd > span:visible').allInnerTexts().catch(() => [])
      : [];
    const wireEvidence = Array.isArray(fp.evidence) && fp.evidence.length
      ? fp.evidence
      : (Array.isArray(fp.citations) ? fp.citations : []);
    const isHttpErr = typeof streamData?.httpStatus === 'number' && streamData.httpStatus >= 400;
    return {
      ok: true,
      turn: turnNum,
      promptText,
      answerText,
      chatSessionId: sessionId != null ? String(sessionId) : null,
      traceTurnId: fp.traceTurnId ?? null,
      requestId: streamData?.requestId ?? null,
      requestSearchMode: streamData?.requestSearchMode ?? null,
      httpStatus: streamData?.httpStatus ?? null,
      errorMessage: isHttpErr ? ('http_status_' + streamData.httpStatus) : null,
      requestedModel: streamData?.requestModel ?? null,
      expectedModel: params?.requestedModel || null,
      observedModel: fp.executionTrace?.facts?.observedModel || fp.observedModel || fp.modelUsed || null,
      observedProvider: fp.executionTrace?.facts?.observedProvider || fp.observedProvider || null,
      citations: wireEvidence,
      traceFacts: fp.executionTrace?.facts || {},
      traceVisibleInUi: traceVisible,
      currentTurnTracePanelCount: currentTrace?.panelCount ?? 0,
      currentTurnTraceOpen: currentTrace?.open === true,
      currentTurnTraceReceiptVisible: currentTrace?.receiptVisible === true,
      currentTurnTraceBound: currentTraceBound,
      currentTurnTraceMatchesWire: traceExecutionFactsMatch(fp.executionTrace?.facts, visibleTraceLines),
      completed: Boolean(hasFinalPayload && !isHttpErr && !parsed.streamError && streamData?.closed),
      cancelled: cancelled || parsed.cancelled,
      streamError: parsed.streamError || (isHttpErr ? ('http_' + streamData.httpStatus) : null),
      composerStuck: composerDisabled,
      consoleErrors: newErrs,
      pageErrors: this.pageErrors.length,
      firstByteMs: streamData?.firstByteAt != null ? Math.round(streamData.firstByteAt - streamData.startedAt) : null,
      firstTokenMs: streamData?.firstTokenAt != null ? Math.round(streamData.firstTokenAt - streamData.startedAt) : null,
      totalMs,
    };
  }

  async reloadAndVerify(params) {
    const sid = params?.chatSessionId;
    await this.page.reload({ waitUntil: 'domcontentloaded', timeout: 30000 });
    await this.waitReady();
    if (!sid) {
      return { ok: true, citationsPreserved: null, reason: 'missing_session_id' };
    }
    const detail = await this.page.evaluate(async id => {
      const r = await fetch(`/api/chat/sessions/${encodeURIComponent(id)}?restoreProbe=true`, { cache: 'no-store' });
      if (!r.ok) return { ok: false, status: r.status };
      return { ok: true, status: r.status, body: await r.json() };
    }, sid);
    if (!detail.ok) {
      return { ok: true, citationsPreserved: false, detailHttp: detail.status };
    }
    const msgs = Array.isArray(detail.body?.messages) ? detail.body.messages : [];
    const assts = msgs.filter(m => m.role === 'assistant');
    const evCount = assts.reduce((acc, m) => acc + (Array.isArray(m.evidence) ? m.evidence.length : 0), 0);
    return {
      ok: true,
      detailHttp: detail.status,
      restoredMessageCount: msgs.length,
      restoredEvidenceCount: evCount,
      messagesPreserved: msgs.length > 0,
      citationsPreserved: evCount > 0,
    };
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

(async () => {
  const opts = parseArgs(process.argv.slice(2));
  await runRpc(opts);
})().catch(err => {
  process.stderr.write(String(err?.stack || err) + '\n');
  process.exit(1);
});
