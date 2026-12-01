'use strict';
// chat_practice_browser — /chat practice/test runs with policy-chosen models.
// Part of configs/agent-test-model-policy.yaml tooling
// (DEMO1-DEVIN-CHAT-PRACTICE-MODEL-POLICY-20261002).
//
// Flow per question: `test_model_policy.py plan` (auto classify -> resolve) ->
// new conversation when the selected model changes -> selectModel via
// browser_model_select.js -> send -> observed-model `check` -> `record`.
// Report: data/agent-handoff/test-model-policy/practice-<ts>.md (no answer text).
//
//   node scripts/chat_practice_browser.js --prompts q.json|q.txt
//     [--base http://127.0.0.1:18180] [--driver browser|sync] [--max-calls 10]
//     [--run <ledgerId>] [--public] [--headful] [--prompt "text"]
//
// Public URL only with --public (adds [devin-test] prefix, caps sends at 3).
// 401/403/429 stop this run on the chat path; no re-resolve or extra transmission.
// Driver `browser` needs playwright; when absent the run reports NOT_RUN.
const fs = require('node:fs');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { createHash } = require('node:crypto');

const ROOT = path.resolve(__dirname, '..');
const POLICY = path.join(ROOT, 'scripts', 'test_model_policy.py');
const LEDGER = path.join(ROOT, 'data', 'agent-handoff', 'test-model-policy');
const LOCAL_DEFAULT = 'http://127.0.0.1:18180';
const PUBLIC_MAX_SENDS = 3;
const PUBLIC_PREFIX = '[devin-test] ';
const AUTH_QUOTA = new Set([401, 403, 429]);
// 디버그 기간 채팅 대기 상한 = chat.run.max-duration-seconds + 20s 여유.
const CHAT_RUN_MAX_MS = (() => { const s = Number(process.env.CHAT_RUN_MAX_DURATION_SECONDS); return Number.isFinite(s) && s > 0 ? s * 1000 : 600000; })();
const ANSWER_WAIT_MS = CHAT_RUN_MAX_MS + 20000;

function parseArgs(argv) {
  const a = { prompts: null, prompt: null, base: LOCAL_DEFAULT, public: false,
              maxCalls: 10, run: null, driver: 'browser', headful: false };
  for (let i = 0; i < argv.length; i++) {
    const k = argv[i];
    if (k === '--prompts') a.prompts = argv[++i];
    else if (k === '--prompt') a.prompt = argv[++i];
    else if (k === '--base') a.base = argv[++i];
    else if (k === '--public') a.public = true;
    else if (k === '--max-calls') a.maxCalls = Number(argv[++i]);
    else if (k === '--run') a.run = argv[++i];
    else if (k === '--driver') a.driver = argv[++i];
    else if (k === '--headful') a.headful = true;
    else throw Error('unknown_arg:' + k);
  }
  if (!a.prompts && !a.prompt) throw Error('prompts_required');
  const url = new URL(a.base);
  const loopback = ['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname);
  if (!loopback && !a.public) throw Error('PUBLIC_REQUIRES_FLAG');
  if (!['http:', 'https:'].includes(url.protocol)) throw Error('bad_scheme');
  if (url.username || url.password || (url.pathname !== '/' && url.pathname !== ''))
    throw Error('base_must_be_origin');
  if (!Number.isInteger(a.maxCalls) || a.maxCalls < 1 || a.maxCalls > 50)
    throw Error('invalid_max_calls');
  if (a.public) a.maxCalls = Math.min(a.maxCalls, PUBLIC_MAX_SENDS);
  if (!['browser', 'sync'].includes(a.driver)) throw Error('invalid_driver');
  a.base = url.origin;
  return a;
}

function loadPromptRows(file) {
  const raw = fs.readFileSync(file, 'utf8');
  if (file.toLowerCase().endsWith('.json')) {
    const data = JSON.parse(raw);
    if (!Array.isArray(data)) throw Error('prompts_json_must_be_array');
    return data.map(r => typeof r === 'string'
      ? { text: r, attachment: false }
      : { text: String(r.text || r.prompt || r.question || ''),
          attachment: !!(r.attachment || r.hasAttachment) });
  }
  return raw.split(/\r?\n/).filter(l => l.trim())
    .map(l => ({ text: l.trim(), attachment: false }));
}

function policyCli(args) {
  const out = spawnSync('python', ['-B', POLICY].concat(args),
    { encoding: 'utf8', cwd: ROOT });
  const lines = (out.stdout || '').trim().split('\n').filter(Boolean);
  let parsed = {};
  try { parsed = lines.length ? JSON.parse(lines[lines.length - 1]) : {}; }
  catch (e) { parsed = { verdict: 'PARSE_ERROR', error: String(e).slice(0, 120) }; }
  return { parsed, status: out.status };
}

function planItems(args) {
  let file = args.prompts;
  if (args.prompt) {
    fs.mkdirSync(LEDGER, { recursive: true });
    file = path.join(LEDGER, '.practice-prompt-' + Date.now() + '.json');
    fs.writeFileSync(file, JSON.stringify([{ text: args.prompt, attachment: false }]));
  }
  return policyCli(['plan', '--prompts-file', file, '--base', args.base]).parsed;
}

function budgetOk(run) {
  return policyCli(['budget', '--run', run]).parsed.verdict !== 'BUDGET_EXCEEDED';
}

function recordRow(run, purpose, model, code) {
  policyCli(['record', '--agent', 'devin-practice', '--purpose', purpose,
    '--model', model, '--code', String(code), '--run', run]);
}

// A requested selector/header is not evidence of the provider that answered.
function observedLabel(value) {
  if (typeof value !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9._:/+@-]{0,199}$/.test(value)) return null;
  if (/^(unknown|null|none)$/i.test(value) || /^(sk-|gsk_|bearer|eyJ)/i.test(value)) return null;
  return value;
}

function cancelledSignal(data) {
  return data?.statusSignal?.cancelled === true
    || ['cancelled', 'canceled', 'stopped'].includes(String(data?.statusSignal?.code || '').toLowerCase());
}

function providerIdentity(provider) {
  return provider === 'chatgpt-oauth' ? 'chatgpt_oauth' : provider;
}

function responseEvidence(data, terminal, answerPresent, headerModel = null) {
  data = data && typeof data === 'object' ? data : {};
  const provider = observedLabel(data.observedProvider);
  const alias = observedLabel(data.providerUsed);
  const providerConflict = provider && alias && providerIdentity(provider) !== providerIdentity(alias);
  const status = typeof data.status === 'string' ? data.status.toLowerCase() : '';
  const failed = cancelledSignal(data) || data.generationTermination != null || data.error != null
    || (status && !['completed', 'complete', 'done', 'final', 'succeeded', 'success', 'ok'].includes(status));
  const serverHash = data.traceSignal?.traceIdHash;
  const traceHash = typeof serverHash === 'string' && /^hash:[a-f0-9]{12}$/i.test(serverHash)
    ? serverHash.toLowerCase()
    : Number.isSafeInteger(data.traceTurnId) && data.traceTurnId > 0
      ? 'hash:' + createHash('sha256').update(String(data.traceTurnId)).digest('hex').slice(0, 12) : null;
  return {
    observed: observedLabel(data.observedModel),
    observedProvider: providerConflict ? 'UNKNOWN' : provider || alias || 'UNKNOWN',
    reportedModel: observedLabel(data.modelUsed), headerReportedModel: observedLabel(headerModel),
    complete: !!terminal && !!answerPresent && !failed, answerPresent: !!answerPresent,
    traceHash,
    httpLayer: 'application_chat', providerHttp: 'UNKNOWN',
    reason: failed ? 'terminal_failure' : providerConflict ? 'provider_receipt_conflict' : null,
  };
}

function streamEvidence(body, headerModel) {
  const { bareModelId } = require('./browser_model_select.js');
  let terminal = null, tokensPresent = false, failed = false, conflict = false;
  for (const frame of String(body).split(/\r?\n\r?\n/)) {
    const lines = frame.split(/\r?\n/);
    const raw = lines.filter(line => line.startsWith('data:')).map(line => line.slice(5).trimStart()).join('\n');
    if (!raw || raw === '[DONE]') continue;
    let data;
    try { data = JSON.parse(raw); } catch { failed = true; continue; }
    if (!data || typeof data !== 'object') { failed = true; continue; }
    const name = lines.find(line => line.startsWith('event:'))?.slice(6).trim();
    const type = data.type || name;
    if (type === 'token' || type === 'message') tokensPresent ||= typeof data.data === 'string' && !!data.data.trim();
    if (['error', 'stream_failed', 'cancelled', 'stopped'].includes(type)
        || cancelledSignal(data) || data.generationTermination != null) failed = true;
    if (type === 'final' || type === 'done') {
      tokensPresent ||= typeof data.data === 'string' && !!data.data.trim();
      const next = responseEvidence(data, true, tokensPresent, headerModel);
      failed ||= next.reason === 'terminal_failure' || next.reason === 'provider_receipt_conflict';
      if (terminal) {
        conflict ||= !!(terminal.observed && next.observed && bareModelId(terminal.observed) !== bareModelId(next.observed))
          || (terminal.observedProvider !== 'UNKNOWN' && next.observedProvider !== 'UNKNOWN'
            && providerIdentity(terminal.observedProvider) !== providerIdentity(next.observedProvider))
          || !!(terminal.traceHash && next.traceHash && terminal.traceHash !== next.traceHash);
        next.observed ||= terminal.observed;
        if (next.observedProvider === 'UNKNOWN') next.observedProvider = terminal.observedProvider;
        next.traceHash ||= terminal.traceHash;
      }
      terminal = next;
    }
  }
  const evidence = terminal || responseEvidence(null, false, tokensPresent, headerModel);
  if (failed) { evidence.complete = false; evidence.reason = 'terminal_failure'; }
  if (conflict) {
    evidence.complete = false; evidence.reason = 'terminal_identity_conflict';
    evidence.observed = null; evidence.observedProvider = 'UNKNOWN'; evidence.traceHash = null;
  }
  return evidence;
}

async function sendSync(base, model, message) {
  const t0 = Date.now();
  try {
    const resp = await fetch(base + '/api/chat/sync', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
      body: JSON.stringify({ message, question: message, model,
        strictModelSelection: true, useRag: false, useWebSearch: false,
        searchMode: 'OFF', maxTokens: 64 }),
    });
    const headerModel = resp.headers.get('x-model-used');
    let evidence = responseEvidence(null, false, false, headerModel);
    if (resp.status >= 200 && resp.status < 300) {
      try {
        const data = await resp.json();
        evidence = responseEvidence(data, true, typeof data.content === 'string' && !!data.content.trim(), headerModel);
      } catch { evidence.reason = 'malformed_response'; }
    }
    return { http: resp.status, ...evidence, ms: Date.now() - t0 };
  } catch (e) {
    return { http: 'ERR:' + e.name, ...responseEvidence(null, false, false), ms: Date.now() - t0 };
  }
}

async function sendBrowser(page, base, model, message) {
  const { selectModel } = require('./browser_model_select.js');
  const select = await selectModel(page, model);
  await page.locator('#messageInput').fill(message);
  const t0 = Date.now(), requests = new Set();
  const isChatRequest = request => request.method() === 'POST'
    && [base + '/api/chat/stream', base + '/api/chat/sync'].includes(request.url());
  const remember = request => { if (isChatRequest(request)) requests.add(request); };
  page.on('request', remember);
  let timer, response, evidence = responseEvidence(null, false, false);
  // Subscribe before clicking, then obtain the response through that exact Request.
  // Body/model equality filters candidates; only Request identity proves the binding.
  const requestPromise = page.waitForRequest(request => {
    if (!isChatRequest(request)) return false;
    try {
      const body = request.postDataJSON();
      return body && body.model === (select.selectedValue || model)
        && (body.message === message || body.question === message);
    } catch { return false; }
  }, { timeout: ANSWER_WAIT_MS });
  try {
    const [, request] = await Promise.all([page.locator('#sendBtn').click(), requestPromise]);
    const timeout = new Promise((resolve, reject) => {
      timer = setTimeout(() => reject(new Error('response_completion_timeout')),
        Math.max(1, ANSWER_WAIT_MS - (Date.now() - t0)));
    });
    response = await Promise.race([request.response(), timeout]);
    if (!response || response.request() !== request || response.url() !== request.url()) {
      evidence.reason = 'request_identity_unverified';
    } else {
      const headers = response.headers();
      evidence = responseEvidence(null, false, false, headers['x-model-used']);
      if (response.status() >= 200 && response.status() < 300) {
        const body = await Promise.race([response.body(), timeout]);
        if (String(headers['content-type'] || '').includes('text/event-stream')) {
          evidence = streamEvidence(body.toString('utf8'), headers['x-model-used']);
        } else {
          const data = JSON.parse(body.toString('utf8'));
          evidence = responseEvidence(data, true, typeof data.content === 'string' && !!data.content.trim(), headers['x-model-used']);
        }
      }
    }
    if (requests.size !== 1 || !requests.has(request)) {
      evidence = { ...responseEvidence(null, false, false), reason: 'request_identity_ambiguous' };
    }
  } catch { evidence.reason = 'response_completion_unverified'; }
  finally { clearTimeout(timer); page.removeListener('request', remember); }
  return { http: response ? response.status() : 'ERR:UnverifiedResponse', ...evidence, ms: Date.now() - t0, select };
}

async function runOnce(args) {
  const run = args.run || ('practice-' + Date.now());
  const rows = args.prompts ? loadPromptRows(args.prompts)
                            : [{ text: args.prompt, attachment: false }];
  const planned = planItems(args);
  const out = { tool: 'chat_practice_browser', base: args.base, run,
    driver: args.driver, public: args.public, maxCalls: args.maxCalls,
    plan: planned.verdict, mode: planned.mode, calls: 0, items: [] };
  if (planned.verdict !== 'PLANNED') { out.verdict = planned.verdict; return out; }
  if (!Array.isArray(planned.items) || planned.items.length === 0) {
    out.verdict = 'NOT_RUN';
    out.reason = Array.isArray(planned.items) ? 'NO_PLANNED_ITEMS' : 'INVALID_PLANNED_ITEMS';
    return out;
  }

  let calls = 0, browser = null, page = null, pageReady = false, terminalHttp = null;
  if (args.driver === 'browser') {
    let chromium;
    // Reuse the installed paths supported by mrbd_visual_gate.py; never install here.
    const candidates = [path.join(ROOT, 'var', 'input-verify', 'node_modules', 'playwright-core'),
      path.join(ROOT, 'node_modules', 'playwright-core'), path.join(ROOT, 'node_modules', 'playwright')];
    if (process.env.APPDATA) candidates.push(path.join(process.env.APPDATA,
      'npm', 'node_modules', 'openclaw', 'node_modules', 'playwright-core'));
    candidates.push('playwright-core', 'playwright');
    for (const candidate of candidates) {
      let entry;
      try { entry = require.resolve(candidate); }
      catch (e) {
        if (e.code !== 'MODULE_NOT_FOUND' || e.path) throw e;
        const probes = path.isAbsolute(candidate) ? [candidate] :
          (require.resolve.paths(candidate) || []).map(dir => path.join(dir, candidate));
        for (const probe of probes) {
          try { fs.lstatSync(probe); }
          catch (lookupError) {
            if (['ENOENT', 'ENOTDIR'].includes(lookupError.code)) continue;
            throw lookupError;
          }
          throw e; // Present package/directory with an unusable entry point.
        }
        continue;
      }
      // A denied or broken installed package must stop, rather than try another copy.
      const installed = require(entry);
      if (!installed.chromium || typeof installed.chromium.launch !== 'function')
        throw Error('PLAYWRIGHT_INVALID_EXPORT');
      chromium = installed.chromium;
      break;
    }
    if (!chromium) { out.verdict = 'NOT_RUN'; out.reason = 'PLAYWRIGHT_MISSING'; return out; }
    browser = await chromium.launch({ channel: 'msedge', headless: !args.headful });
    const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
    page = await context.newPage();
    await page.route('**/*', route => {   // hard send budget at the wire
      const req = route.request();
      if (req.method() === 'POST' &&
          /\/api\/chat\/(?:stream|sync)$/.test(new URL(req.url()).pathname) &&
          (terminalHttp !== null || calls >= args.maxCalls)) return route.abort('blockedbyclient');
      return route.continue();
    });
  }

  try {
    for (const item of planned.items) {
      const row = { index: item.index, prompt: item.promptSummary,
        purpose: item.purpose, autoReason: item.autoReason,
        selected: item.selected, newConversation: item.newConversation };
      out.items.push(row);
      if (item.verdict !== 'RESOLVED' || !item.selected) { row.result = item.verdict === 'OK' ? 'NO_SEND' : item.verdict; continue; }
      if (terminalHttp !== null) {
        row.result = 'NOT_RUN_BLOCKED_PATH'; row.blockedByHttp = terminalHttp;
        row.http = 'NOT_RUN'; row.httpLayer = 'application_chat'; row.providerHttp = 'UNKNOWN';
        row.observedProvider = 'UNKNOWN'; row.complete = false; row.answerPresent = false;
        row.reason = 'earlier_auth_or_quota_on_chat_path';
        continue;
      }
      const text = rows[item.index] ? rows[item.index].text : item.promptSummary;
      const message = (args.public ? PUBLIC_PREFIX : '') + text;

      let attempts = 0, done = false;
      while (attempts < 2 && !done) {
        attempts++;
        if (calls >= args.maxCalls || !budgetOk(run)) { row.result = 'BUDGET_EXCEEDED'; break; }
        let sent;
        if (args.driver === 'browser') {
          if (!pageReady) { await page.goto(args.base + '/chat'); pageReady = true; }
          else if (row.newConversation) { await page.locator('#newChatBtn').click(); await page.waitForTimeout(500); }
          try { sent = await sendBrowser(page, args.base, item.selected, message); }
          catch (e) { sent = { http: 'ERR:' + e.name, observed: null, ms: 0 }; }
        } else {
          sent = await sendSync(args.base, item.selected, message);
        }
        calls++;
        recordRow(run, item.purpose, item.selected, sent.http);
        row.http = sent.http; row.ms = sent.ms; row.observed = sent.observed || null;
        row.observedProvider = sent.observedProvider || 'UNKNOWN';
        row.reportedModel = sent.reportedModel || null; row.headerReportedModel = sent.headerReportedModel || null;
        row.httpLayer = 'application_chat'; row.providerHttp = 'UNKNOWN';
        row.complete = sent.complete === true; row.answerPresent = sent.answerPresent === true;
        row.traceHash = sent.traceHash || null; row.reason = sent.reason || null;
        if (AUTH_QUOTA.has(sent.http)) {
          terminalHttp = sent.http;
          row.authOrQuota = sent.http;
          row.result = 'BLOCKED_API';
          break;
        }
        if (!(sent.http >= 200 && sent.http < 300)) row.result = 'HTTP_FAILURE';
        else if (!row.complete || !row.answerPresent) row.result = 'INCOMPLETE_RESPONSE';
        else if (!row.observed) row.result = 'UNOBSERVED';
        else if (row.observedProvider === 'UNKNOWN') row.result = 'UNOBSERVED_PROVIDER';
        else if (String(item.selected).startsWith('chatgpt-oauth:')
            && !['chatgpt_oauth', 'chatgpt-oauth'].includes(row.observedProvider)) row.result = 'MODEL_PROVIDER_MISMATCH';
        else row.result = policyCli(['check', '--selected', item.selected,
          '--observed', row.observed, '--provider', row.observedProvider]).parsed.verdict;
        done = true;
      }
      if (!row.result) row.result = 'NO_SEND';
    }
  } finally {
    if (browser) await browser.close();
  }

  out.calls = calls;
  out.verdict = calls > 0 && out.items.every(i => i.result === 'OK') ? 'ALL_OK' : 'MIXED';
  fs.mkdirSync(LEDGER, { recursive: true });
  const stamp = new Date().toISOString().replace(/[:.]/g, '-');
  const reportPath = path.join(LEDGER, 'practice-' + stamp + '.md');
  const lines = ['# practice ' + stamp, '',
    'base=' + args.base + ' run=' + run + ' driver=' + args.driver +
    ' mode=' + planned.mode + ' calls=' + calls + '/' + args.maxCalls, '',
    '| # | prompt(40) | purpose | auto | selected | observed | provider | appHTTP | complete | traceHash | ms | newConv | result |',
    '|---|---|---|---|---|---|---|---|---|---|---|---|---|'];
  for (const i of out.items)
    lines.push('| ' + i.index + ' | ' + String(i.prompt).replace(/\|/g, '/') +
      ' | ' + i.purpose + ' | ' + (i.autoReason || '') + ' | ' + (i.selected || '-') +
      ' | ' + (i.observed || '-') + ' | ' + (i.observedProvider || 'UNKNOWN') +
      ' | ' + (i.http || '-') + ' | ' + i.complete + ' | ' + (i.traceHash || 'UNKNOWN') + ' | ' + (i.ms || '-') +
      ' | ' + i.newConversation + ' | ' + i.result + ' |');
  fs.writeFileSync(reportPath, lines.join('\n') + '\n');
  out.report = reportPath;
  return out;
}

module.exports = { parseArgs, loadPromptRows };
if (require.main === module) {
  runOnce(parseArgs(process.argv.slice(2)))
    .then(out => {
      process.stdout.write(JSON.stringify(out) + '\n');
      if (out.verdict === 'NOT_RUN') process.exitCode = 5;
      else if (out.verdict !== 'ALL_OK') process.exitCode = 6;
    })
    .catch(e => { console.error(e.name + ': ' + e.message); process.exitCode = 1; });
}
