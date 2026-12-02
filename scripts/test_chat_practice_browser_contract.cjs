'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const argument = process.argv.indexOf('--target');
if (argument < 0 || !process.argv[argument + 1]) throw Error('--target required');
const TARGET = path.resolve(process.argv[argument + 1]);
const SELECTED = 'chatgpt-oauth:synthetic-model';
const actual = 'synthetic-model';
const good = () => ({ content: 'SYNTHETIC_ANSWER_SENTINEL', modelUsed: SELECTED,
  observedModel: actual, observedProvider: 'chatgpt_oauth', traceTurnId: 17 });
const sse = (...events) => events.map(e => 'data: ' + JSON.stringify(e) + '\n\n').join('');

function fixture(spec = {}, entry = false) {
  const state = { wire: 0, policy: [], writes: [], readObserved: 0, stdout: '', stderr: '', closed: 0 };
  const module = { exports: {} };
  let responseIndex = 0;
  const responses = spec.responses || [spec];
  const next = () => responses[Math.min(responseIndex, responses.length - 1)] || {};
  const headers = item => ({ 'content-type': item.sse !== undefined ? 'text/event-stream' : 'application/json',
    ...(item.headers || {}) });
  function syncResponse(item) {
    return { status: item.http || 200, headers: { get: k => headers(item)[k.toLowerCase()] || null },
      json: async () => { if (item.malformed) throw Error('synthetic JSON'); return item.body || {}; } };
  }
  // One stable Request object per issued request; old response events have no new request event.
  const requestCache = new WeakMap(), responseCache = new WeakMap();
  const listeners = new Set(), waiters = [];
  function browserRequest(item) {
    if (!requestCache.has(item)) requestCache.set(item, {
      method: () => item.method || 'POST',
      url: () => item.url || 'http://127.0.0.1:18180/api/chat/stream',
      postDataJSON: () => item.requestBody || { model: SELECTED, message: 'synthetic question' },
      response: async () => item.noResponse ? null : browserResponse(item),
    });
    return requestCache.get(item);
  }
  function browserResponse(item) {
    if (!responseCache.has(item)) responseCache.set(item, {
      url: () => item.responseUrl || item.url || 'http://127.0.0.1:18180/api/chat/stream',
      status: () => item.http || 200, headers: () => headers(item),
      body: async () => {
        if (item.bodyReject) throw Error('synthetic body failure');
        return Buffer.from(item.sse !== undefined ? item.sse : JSON.stringify(item.body || {}));
      },
      request: () => browserRequest(item.responseFromOtherRequest || item),
    });
    return responseCache.get(item);
  }
  const page = { route: async () => {}, goto: async () => {}, waitForTimeout: async () => {},
    on: (event, listener) => { assert.equal(event, 'request'); listeners.add(listener); },
    removeListener: (event, listener) => { assert.equal(event, 'request'); listeners.delete(listener); },
    waitForRequest: predicate => new Promise((resolve, reject) => waiters.push({ predicate, resolve, reject })),
    // R3 baseline receives old/current response candidates in order, as in the independent review fixture.
    waitForResponse: async predicate => {
      for (const item of next().responseCandidates || [next()]) {
        const response = browserResponse(item); if (predicate(response)) return response;
      }
      throw Error('no synthetic request-bound response');
    },
    locator: selector => ({ fill: async () => {}, click: async () => {
      if (selector === '#sendBtn') {
        const item = next(), candidates = item.responseCandidates || [item];
        // Only the final candidate is newly issued by this click; earlier entries are old responses.
        const issued = item.emittedRequests || [candidates[candidates.length - 1]];
        state.wire++; responseIndex++;
        for (const entry of issued) {
          const request = browserRequest(entry);
          for (const listener of listeners) listener(request);
          for (const waiter of waiters) if (!waiter.done && waiter.predicate(request)) {
            waiter.done = true; waiter.resolve(request);
          }
        }
        for (const waiter of waiters) if (!waiter.done) { waiter.done = true; waiter.reject(Error('no synthetic matching request')); }
      }
    } }) };
  const browser = { newContext: async () => ({ newPage: async () => page }), close: async () => { state.closed++; } };
  const fakeFs = { mkdirSync: () => {}, writeFileSync: (file, value) => state.writes.push(String(value)),
    readFileSync: () => JSON.stringify([{ text: 'synthetic question' }]) };
  const spawnSync = (program, args) => {
    assert.equal(program, 'python');
    const op = args[2]; state.policy.push({ op, args });
    let result;
    if (op === 'plan') result = { verdict: 'PLANNED', mode: 'api_first', items: [
      { index: 0, promptSummary: 'synthetic', purpose: 'conversation', verdict: 'RESOLVED', selected: SELECTED, newConversation: true }] };
    else if (op === 'budget') result = { verdict: 'OK' };
    else if (op === 'record') result = { verdict: 'RECORDED' };
    else if (op === 'resolve') result = { verdict: 'RESOLVED', selected: 'llmrouter.synthetic-other' };
    else if (op === 'check') {
      const selected = args[args.indexOf('--selected') + 1];
      const observed = args[args.indexOf('--observed') + 1];
      result = { verdict: selected.replace(/^chatgpt-oauth:/, '') === observed.replace(/^chatgpt-oauth:/, '') ? 'OK' : 'SILENT_FALLBACK' };
    } else throw Error('unexpected policy op ' + op);
    if (op === 'plan' && spec.planItems) result.items = spec.planItems;
    return { status: 0, stdout: JSON.stringify(result) + '\n' };
  };
  const fakeRequire = name => {
    if (name === 'node:fs') return fakeFs;
    if (name === 'node:path') return path;
    if (name === 'node:crypto') return require('node:crypto');
    if (name === 'node:child_process') return { spawnSync };
    if (name === './browser_model_select.js') return {
      bareModelId: require(path.join(process.cwd(), 'scripts/browser_model_select.js')).bareModelId,
      selectModel: async () => ({ applied: true, selectedValue: SELECTED }),
      readObservedModel: async () => { state.readObserved++; return SELECTED; } };
    if (name === 'playwright') {
      if (spec.missingPlaywright) throw Error('synthetic missing dependency');
      return { chromium: { launch: async () => browser } };
    }
    throw Error('unexpected require: ' + name);
  };
  // Model Node's entry lookup separately from loading an installed package.
  fakeFs.lstatSync = () => { throw Object.assign(new Error('synthetic absent entry'), { code: 'ENOENT' }); };
  fakeRequire.resolve = name => {
    if (name === 'playwright' && !spec.missingPlaywright) return name;
    throw Object.assign(new Error('synthetic missing entry'), { code: 'MODULE_NOT_FOUND' });
  };
  fakeRequire.resolve.paths = () => [];
  fakeRequire.main = entry ? module : {};
  const proc = { env: {}, argv: ['node', TARGET, '--prompt', 'synthetic question', '--driver', spec.driver || 'sync'],
    stdout: { write: s => { state.stdout += s; } }, stderr: { write: s => { state.stderr += s; } } };
  const context = { require: fakeRequire, module, exports: module.exports, __dirname: path.dirname(TARGET),
    process: proc, URL, Date, Buffer, Promise, setTimeout, clearTimeout,
    console: { error: s => { state.stderr += s; } },
    fetch: async () => { const item = next(); state.wire++; responseIndex++; return syncResponse(item); } };
  vm.runInNewContext(fs.readFileSync(TARGET, 'utf8') + '\nmodule.exports.__run = runOnce;', context, { filename: TARGET });
  return { state, process: proc, run: driver => module.exports.__run({ prompts: 'synthetic.json', base: 'http://127.0.0.1:18180',
    public: false, driver: driver || spec.driver || 'sync', maxCalls: 10, run: 'synthetic-run', headful: false }) };
}

async function notPass(spec, driver = 'sync') {
  const f = fixture(spec); const result = await f.run(driver);
  assert.notEqual(result.verdict, 'ALL_OK');
  assert.notEqual(result.items[0].result, 'OK');
  assert.equal(f.state.wire, 1);
  return { f, result };
}

test('sync 200 pending is not an answered turn', async () => {
  await notPass({ body: { ...good(), status: 'RUNNING' } });
});
test('sync 200 header with empty content is not success', async () => {
  await notPass({ headers: { 'x-model-used': SELECTED }, body: { modelUsed: SELECTED, content: '' } });
});
test('observed model outranks legacy requested/reported model', async () => {
  const { result } = await notPass({ body: { ...good(), observedModel: 'different-model' } });
  assert.equal(result.items[0].observed, 'different-model');
});
test('missing provider remains UNKNOWN and never passes', async () => {
  const body = good(); delete body.observedProvider;
  const { result } = await notPass({ body });
  assert.equal(result.items[0].observedProvider, 'UNKNOWN');
});
test('a configured generic provider is not an observed provider receipt', async () => {
  const body = good(); delete body.observedProvider; body.provider = 'groq';
  await notPass({ body });
});
test('legacy model header cannot replace actual model evidence', async () => {
  const body = good(); delete body.observedModel;
  await notPass({ body, headers: { 'x-model-used': SELECTED } });
});
test('malformed 200 JSON with matching header cannot pass', async () => {
  await notPass({ malformed: true, headers: { 'x-model-used': SELECTED } });
});
test('non-2xx matching model is still an HTTP failure', async () => {
  await notPass({ http: 500, body: good() });
});
test('sync completion preserves policy alias checks and reports only evidence metadata', async () => {
  const f = fixture({ body: good() }); const result = await f.run(); const row = result.items[0];
  assert.equal(result.verdict, 'ALL_OK'); assert.equal(row.result, 'OK');
  assert.equal(row.selected, SELECTED); assert.equal(row.observed, actual);
  assert.equal(row.observedProvider, 'chatgpt_oauth');
  assert.equal(row.http, 200); assert.equal(row.httpLayer, 'application_chat');
  assert.equal(row.complete, true); assert.equal(row.answerPresent, true);
  assert.equal(row.providerHttp, 'UNKNOWN'); assert.match(row.traceHash, /^hash:[a-f0-9]{12}$/);
  const check = f.state.policy.find(p => p.op === 'check');
  assert.equal(check.args[check.args.indexOf('--provider') + 1], 'chatgpt_oauth');
  assert.equal(JSON.stringify(result).includes('SYNTHETIC_ANSWER_SENTINEL'), false);
  assert.equal(f.state.writes.join('').includes('SYNTHETIC_ANSWER_SENTINEL'), false);
});
test('terminal generation failure is never promoted by answer text', async () => {
  await notPass({ body: { ...good(), generationTermination: { status: 'incomplete', reason: 'synthetic' } } });
});
for (const traceTurnId of ['UNKNOWN', { untrusted: true }]) {
  test('unverified trace input is UNKNOWN rather than a fabricated trace hash: ' + typeof traceTurnId, async () => {
    const f = fixture({ body: { ...good(), traceTurnId } }); const result = await f.run();
    assert.equal(result.items[0].traceHash, null);
  });
}
test('conflicting observed provider receipts cannot pass', async () => {
  const { result } = await notPass({ body: { ...good(), providerUsed: 'groq' } });
  assert.equal(result.items[0].observedProvider, 'UNKNOWN');
});
test('browser JSON sync receipt preserves the existing server trace hash', async () => {
  const body = good(); delete body.traceTurnId; body.traceSignal = { traceIdHash: 'hash:abcdef123456' };
  const f = fixture({ body }); const result = await f.run('browser');
  assert.equal(result.verdict, 'ALL_OK'); assert.equal(result.items[0].traceHash, 'hash:abcdef123456');
});
test('browser header and stale model pill without terminal event cannot pass', async () => {
  await notPass({ sse: sse({ type: 'token', data: 'synthetic partial' }), headers: { 'x-model-used': SELECTED } }, 'browser');
});
test('browser final actual receipt succeeds without requested-model DOM inference', async () => {
  const f = fixture({ sse: sse({ ...good(), type: 'final', data: 'SYNTHETIC_ANSWER_SENTINEL' }) });
  const result = await f.run('browser');
  assert.equal(result.verdict, 'ALL_OK'); assert.equal(result.items[0].complete, true);
  assert.equal(result.items[0].observed, actual); assert.equal(f.state.readObserved, 0);
  assert.equal(f.state.closed, 1); assert.equal(f.state.wire, 1);
});
test('browser unknown provider at final stays UNKNOWN', async () => {
  const body = good(); delete body.observedProvider;
  const { result } = await notPass({ sse: sse({ ...body, type: 'final', data: 'synthetic' }) }, 'browser');
  assert.equal(result.items[0].observedProvider, 'UNKNOWN');
});
test('browser streamed tokens plus done is a completed answer with actual evidence', async () => {
  const f = fixture({ sse: sse({ type: 'token', data: 'synthetic answer' },
    { type: 'done', observedModel: actual, observedProvider: 'chatgpt_oauth' }) });
  const result = await f.run('browser'); assert.equal(result.verdict, 'ALL_OK');
});
test('late terminal error invalidates a previous final frame', async () => {
  await notPass({ sse: sse({ ...good(), type: 'final', data: 'synthetic' }, { type: 'error', data: 'synthetic failure' }) }, 'browser');
});
for (const driver of ['sync', 'browser']) for (const status of [401, 403, 429]) {
  test(`${driver} ${status} stops after one transmission and never re-resolves`, async () => {
    const f = fixture({ responses: [{ http: status }, { body: good() }] });
    const result = await f.run(driver);
    assert.equal(result.items[0].result, 'BLOCKED_API');
    assert.equal(f.state.wire, 1); assert.equal(result.calls, 1);
    assert.equal(f.state.policy.filter(p => p.op === 'resolve').length, 0);
  });
}
test('CLI mixed/incomplete result retains a nonzero failure exit', async () => {
  const f = fixture({ body: { ...good(), status: 'RUNNING' } }, true);
  for (let i = 0; i < 30 && !f.state.stdout && !f.state.stderr; i++) await new Promise(setImmediate);
  assert.notEqual(f.state.stdout, ''); assert.equal(f.process.exitCode, 6);
});
test('missing browser dependency still exits NOT_RUN 5 without a transmission', async () => {
  const f = fixture({ driver: 'browser', missingPlaywright: true }, true);
  for (let i = 0; i < 30 && !f.state.stdout && !f.state.stderr; i++) await new Promise(setImmediate);
  assert.equal(JSON.parse(f.state.stdout).verdict, 'NOT_RUN');
  assert.equal(f.process.exitCode, 5); assert.equal(f.state.wire, 0);
});

test('a matching bare model cannot hide a wrong OAuth provider lane', async () => {
  const { result } = await notPass({ body: { ...good(), observedProvider: 'groq' } });
  assert.equal(result.items[0].result, 'MODEL_PROVIDER_MISMATCH');
  assert.equal(result.items[0].observedProvider, 'groq');
});
