// Default visitor path for synthetic scenarios on a task-owned loopback server.
// One click per turn. No model selection, account reuse, API replay or sync request.
import { loadChromium, sha256, visibleAnswerText, redact } from './chat_public_browser_verify.mjs';
import { parseSseFrames, completedTurn } from './virtual_chat_browser_driver.mjs';

const selector = '#chatWindow .message.assistant';
const stop = new Set([401, 403, 429]);
const clean = v => typeof v === 'string' && /^[\w.:-]{1,120}$/u.test(v) ? v : null;

export function visitorOutcome(turn) {
  if (stop.has(turn.http)) return 'access_boundary';
  if (turn.posts !== 1) return 'request_count';
  if (!turn.completed) return 'incomplete_stream';
  if (!turn.answer?.trim()) return 'empty_answer';
  if (!turn.bound || !turn.visible?.trim()) return 'render_missing';
  if (!turn.model || /(?:^|:)fallback(?:$|:)/.test(turn.model)) return 'model_unobserved';
  if (turn.evidenceCount == null || turn.evidenceCount !== turn.visibleEvidence) return 'evidence_mismatch';
  return 'observed'; // Semantic acceptance requires grading BOTH bodies against the scenario.
}

async function openPage(ctx, origin, build) {
  const page = await ctx.newPage();
  const asset = page.waitForResponse(r => new URL(r.url()).pathname === '/js/chat.js',
    { timeout: 20000 }).catch(() => null);
  const nav = await page.goto(origin + '/chat', { waitUntil: 'domcontentloaded' });
  if (!nav?.ok() || new URL(page.url()).origin !== origin) throw Error('navigation_' + nav?.status());
  const runtime = await ctx.request.get(origin + '/api/chat/ui-heartbeat', { maxRedirects: 0, maxRetries: 0 });
  if (!runtime.ok()) throw Error('heartbeat_' + runtime.status());
  if ((await runtime.json()).runtimeRelease?.buildId !== build) throw Error('wrong_build');
  const js = await asset;
  if (!js?.ok()) throw Error('missing_chat_js');
  await page.locator('#messageInput').waitFor({state:'visible'});
  await page.waitForFunction(() => {
    const sel = document.querySelector('#modelSelect');
    return !sel || sel.dataset.awxSettingsReady === 'ready';
  }, null, {timeout:15000});
  const model = await page.locator('#modelSelect').evaluate(el => el.value).catch(() => null);
  if (/qwen3\.5:9b/i.test(model || '')) throw Error('local_default_blocked');
  return {page, js:sha256(await js.body()), selected:clean(model)};
}

export function collectFinal(turn, fp) {
  const facts = fp.executionTrace?.facts || {};
  turn.model = clean(facts.observedModel);
  turn.reportedModel = clean(fp.modelUsed);
  turn.route = clean(facts['rag.dynamic.route']);
  turn.webDocs = Number.isInteger(facts['prompt.webCount']) ? facts['prompt.webCount'] : null;
  turn.searchRows = Array.isArray(fp.executionTrace?.searches) ? fp.executionTrace.searches.length : null;
  const receiptRows = [...(Array.isArray(fp.executionTrace?.searches) ? fp.executionTrace.searches : []),
    ...(Array.isArray(fp.pipelineSnapshot?.agentWebSearch?.providers) ? fp.pipelineSnapshot.agentWebSearch.providers : [])];
  const attempts = receiptRows.filter(row => row?.clientAttemptObserved === true);
  turn.webAttemptObserved = attempts.length > 0 || null;
  // Deduplicate receipts locally. Never persist IDs or count rows as requests.
  turn.distinctAttemptLowerBound = new Set(attempts.map(row => row.providerAttemptId).filter(Boolean)).size || null;
  turn.providerReceiptObserved = receiptRows.some(row => row?.providerReceiptObserved === true) || null;
  for (const key of ['searchCalls', 'agentCalls', 'kgCalls']) {
    const count = facts['rag.dynamic.' + key];
    turn[key] = Number.isSafeInteger(count) && count >= 0 ? count : null;
  }
  turn.webAttempts = Number.isInteger(facts.webSearchAttemptCount) && facts.webSearchAttemptCount >= 0
    ? facts.webSearchAttemptCount : null;
  turn.answer = redact(fp.data, 16000);
  turn.turnHash = fp.traceTurnId == null ? null : sha256(String(fp.traceTurnId));
  turn.evidenceCount = Array.isArray(fp.evidence) ? fp.evidence.length : null;
  turn.facts = {};
  for (const [k,v] of Object.entries(facts)) {
    if (!/^(?:finalAnswer\.(?:verificationStatus|releaseStatus|releaseReason|originalReleaseReason|releaseAllowed|publicEvidenceCount|memorySaveAllowed|presentationHeld)|observedProvider|serverElapsedMs|(?:search|web|rag|llm|model|agent)\.[\w.]+(?:ount|alled|xecuted|ttempts|eason))$/.test(k)) continue;
    turn.facts[k] = typeof v === 'boolean' || typeof v === 'number' ? v : clean(v);
  }
}

export function boundDocumentMarkers(evidence, chips) {
  const visible = new Set(chips);
  if (!Array.isArray(evidence)) return 0;
  return new Set(evidence.map(item => item?.marker)
    .filter(marker => /^D[1-9]\d*$/.test(marker) && visible.has('[' + marker + ']'))).size;
}

export async function visibleDocumentMarkers(node) {
  return node.locator('.answer-citation[data-marker] > button[data-role="inline-citation"]:visible')
    .evaluateAll(buttons => buttons.filter(b => b.textContent.trim() === b.parentElement.dataset.marker)
      .map(b => b.parentElement.dataset.marker));
}

async function captureBody(page, count, turn, fp, screenshot) {
  if (!turn.turnHash) {turn.display = 'missing_wire_identity'; return;}
  const node = page.locator(selector).nth(count);
  await page.waitForFunction(({sel, count, id}) => {
    const nodes = document.querySelectorAll(sel);
    return nodes.length === count+1 && nodes[count].dataset.state === 'ready'
      && nodes[count].dataset.answerTraceTurnId === id && nodes[count].getClientRects().length > 0;
  }, {sel:selector, count, id:String(fp.traceTurnId)}, {timeout:10000});
  turn.display = 'ready';
  turn.visible = redact(await visibleAnswerText(node), 16000);
  turn.renderMs = Date.now() - turn.started;
  turn.bound = (await node.getAttribute('data-answer-trace-turn-id')) === String(fp.traceTurnId)
    && (await page.locator(selector).count()) === count+1;
  const rail = node.locator('[data-role="evidence"][data-count]').first();
  turn.railEvidence = await rail.isVisible() ? Number(await rail.getAttribute('data-count')) : 0;
  const chips = await visibleDocumentMarkers(node);
  turn.inlineEvidence = boundDocumentMarkers(fp.evidence, chips);
  turn.visibleEvidence = turn.railEvidence || turn.inlineEvidence;
  if (screenshot && turn.bound) await node.screenshot({path:screenshot,
    mask:[node.locator('button:not([data-role="inline-citation"]),.message-debug-fx,[data-chat-mechanism],[data-answer-only-diagnostics]')]});
}

export function isVisitorStream(url, origin, method) {
  const target = new URL(url);
  return method === 'POST' && target.origin === origin && target.pathname === '/api/chat/stream'
    && !target.searchParams.has('attach');
}

// A visible draft can be replaced at verification. Only time prefixes of the
// final answer on the same turn, never a diagnostic or a search banner.
export function firstVisibleBodyMs(samples, turn) {
  if (!turn.bound || !turn.visible) return null;
  if (turn.facts?.['finalAnswer.releaseAllowed'] === false
      || turn.facts?.['finalAnswer.releaseStatus'] === 'HOLD'
      || turn.facts?.['finalAnswer.presentationHeld'] === true) return null;
  const normalize = text => text.trim().replace(/\s+/gu,' ');
  const final = normalize(turn.visible);
  const status = /^(?:확인 중|답변 생성 중|생각 중|검색 중|[.…]+$|\[(?:웹 검색 미확인|검증 미완료)|>?\s*⚠)/u;
  if (!final || status.test(final)) return null;
  for (const {ms, text} of samples) {
    const prefix = normalize(text);
    if (prefix && ms <= turn.renderMs && !status.test(prefix) && final.startsWith(prefix)
        && (prefix === final || /[\p{L}\p{N}]{2}/u.test(prefix))) return ms;
  }
  return null;
}

async function send(page, q, turn, screenshot, timeout) {
  const count = await page.locator(selector).count();
  const origin = new URL(page.url()).origin;
  turn.stage = 'send';
  const match = r => isVisitorStream(r.url(),origin,r.method());
  const onRequest = r => { if (match(r)) turn.posts++; };
  const input = page.locator('#messageInput');
  await input.fill(q);
  page.on('request',onRequest);
  turn.started = Date.now();
  const samples = [];
  const node = page.locator(selector).nth(count);
  let observing = true;
  const sample = async () => {
    while (observing && Date.now() - turn.started < timeout && samples.length < 256) {
      if (await node.isVisible()) {
        const text = (await visibleAnswerText(node)).trim().slice(0,160);
        if (text && text !== samples.at(-1)?.text) samples.push({ms:Date.now()-turn.started, text});
      }
      await new Promise(resolve => setTimeout(resolve, 40));
    }
  };
  void sample().catch(() => { observing = false; });
  try {
    const [response] = await Promise.all([
      page.waitForResponse(r => match(r.request()), {timeout:Math.min(timeout,30000)}), page.locator('#sendBtn').click()
    ]);
    turn.http = response.status();
    turn.debug = new URL(response.url()).searchParams.has('debug');
    if (!response.ok()) return;
    turn.stage = 'request';
    const req = response.request();
    let original;
    // File uploads use a multipart request. Read only the synthetic message part.
    if (req.headers()['content-type']?.startsWith('multipart/form-data')) {
      const parts = (req.postDataBuffer()?.toString('utf8') || '').split(/\r?\n--[^\r\n]+\r?\n/);
      const part = parts.find(x => /name="(?:request|payload|message)"/.test(x));
      const content = part?.split(/\r?\n\r?\n/).at(-1)?.trim();
      original = content?.startsWith('{') ? JSON.parse(content) : {message:content};
    } else original = req.postDataJSON();
    if (original.message !== q) throw Error('wrong_request');
    turn.requested = clean(original.model);
    turn.searchMode = clean(original.searchMode);
    turn.stage = 'stream';
    const raw = await response.text();
    const parsed = parseSseFrames(raw);
    turn.completed = completedTurn(parsed, {closed:true,httpStatus:turn.http}, false);
    if (!turn.completed) return;
    collectFinal(turn, parsed.finalPayload);
    turn.stage = 'display';
    await captureBody(page, count, turn, parsed.finalPayload, screenshot);
    if (turn.visible) {
      samples.push({ms:turn.renderMs, text:turn.visible});
      turn.firstBodyMs = firstVisibleBodyMs(samples, turn);
    }
  } finally {
    observing = false;
    page.off('request',onRequest);
  }
}

export async function runVisitors({origin,build,cases,record,screenshot,timeout=120000}) {
  if (!/^http:\/\/127\.0\.0\.1:1819\d$/.test(origin) || !build) throw Error('owned_loopback_required');
  const browser = await loadChromium().launch({channel:'msedge',headless:true});
  let ctx, current;
  try {
    for (const item of cases) {
      if (!item.follow) {
        await ctx?.close();
        ctx = await browser.newContext({viewport:{width:1200,height:900},serviceWorkers:'block'});
        current = await openPage(ctx,origin,build);
      }
      if (!current) {
        await record({id:item.id,build,status:'missing_prior_turn',posts:0});
        continue;
      }
      const {page,js,selected} = current;
      const turn = {id:item.id, build, js, selected, posts:0, promptHash:sha256(item.q)};
      let timer;
      if (item.memo) {
        await page.locator('#attachInput').setInputFiles({name:'hours.txt', mimeType:'text/plain',buffer:Buffer.from(item.memo)});
        await page.locator('#attachList').waitFor({state:'visible',timeout:8000});
      }
      try {
        await Promise.race([send(page,item.q,turn,screenshot?.(item.id),timeout),
          new Promise((_,reject) => {timer=setTimeout(()=>reject(Error('deadline')),timeout);})]);
      } catch (e) {
        turn.error = e.name === 'TimeoutError' || e.message === 'deadline' ? 'timeout'
          : /ERR_|Protocol error|connection closed/i.test(e.message) ? 'transport_error'
          : e.message === 'wrong_request' ? 'wrong_request' : 'browser_error';
        turn.errorType = clean(e.name);
      } finally {
        clearTimeout(timer);
      }
      turn.status = turn.error || visitorOutcome(turn);
      if (turn.error) await ctx.close();
      await record(turn);
      if (stop.has(turn.http) || turn.posts > 1) break;
      if (!turn.bound || !turn.completed || turn.error) current = null;
    }
  } finally {
    await browser.close();
  }
}
