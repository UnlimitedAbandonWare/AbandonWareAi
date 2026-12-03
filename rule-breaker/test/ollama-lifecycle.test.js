const test = require('node:test');
const assert = require('node:assert/strict');
const { Test } = require('@nestjs/testing');
const { OllamaProvider } = require('../dist/llm/ollama.provider');
const { LlmModule } = require('../dist/llm/llm.module');
const { GpuSamplerService } = require('../dist/metrics/gpu-sampler.service');
const { MetricsService } = require('../dist/metrics/metrics.service');
const { BranchesService } = require('../dist/branches/branches.service');
const { RbConfigService } = require('../dist/config/rb-config.service');

const base = 'http://127.0.0.1:11438';
const messages = [{ role: 'user', content: 'fixture' }];
const options = { baseUrl: base, model: 'example:latest', temperature: 0.2, numCtx: 8192 };
const ok = (data) => ({ ok: true, status: 200, json: async () => data });
const model = (name) => ({ name });
const completion = () => ok({ message: { content: 'done' }, prompt_eval_count: 4, eval_count: 1, load_duration: 25_000_000 });

function admissionEnv(t, value) {
  const old = process.env.RB_GPU_PRECHECK;
  t.after(() => {
    if (old === undefined) delete process.env.RB_GPU_PRECHECK;
    else process.env.RB_GPU_PRECHECK = old;
  });
  if (value === undefined) delete process.env.RB_GPU_PRECHECK;
  else process.env.RB_GPU_PRECHECK = value;
}

test('Nest wires the sampler, optional SMI binary and metrics without a dependency cycle', async () => {
  const module = await Test.createTestingModule({ imports: [LlmModule] }).compile();
  try {
    const provider = module.get(OllamaProvider);
    const sampler = module.get(GpuSamplerService);
    assert.equal(provider.gpu, sampler);
    assert.equal(provider.cfg instanceof RbConfigService, true);
    assert.equal(sampler.metrics, module.get(MetricsService));
    assert.equal(sampler.smiBin, 'nvidia-smi');
  } finally {
    await module.close();
  }
});

test('zero-arg calls unload a different resident model and verify it cleared before chat', async (t) => {
  admissionEnv(t);
  const calls = [];
  let afterUnload = false;
  let delayedClear = true;
  t.mock.method(GpuSamplerService.prototype, 'sample', async () => {
    assert.fail('default zero-arg OllamaProvider must not run live GPU admission');
  });
  t.mock.method(global, 'fetch', async (url, request) => {
    calls.push(url);
    if (url.endsWith('/ps')) {
      if (!afterUnload) return ok({ models: [model('old:latest')] });
      if (delayedClear) {
        delayedClear = false;
        return ok({ models: [model('old:latest')] });
      }
      return ok({ models: [] });
    }
    if (url.endsWith('/generate')) {
      assert.deepEqual(JSON.parse(request.body), { model: 'old:latest', keep_alive: 0 });
      afterUnload = true;
      return ok({ done: true });
    }
    assert.equal(url, base + '/api/chat');
    const body = JSON.parse(request.body);
    assert.equal(body.model, options.model);
    assert.equal(body.options.num_ctx, 8192);
    return completion();
  });
  const result = await new OllamaProvider().chat(messages, { ...options, json: true });
  assert.equal(result.ok, true, result.error);
  assert.equal(result.content, 'done');
  assert.equal(result.loadDurationMs, 25);
  assert.deepEqual(calls, ['/api/ps', '/api/generate', '/api/ps', '/api/ps', '/api/chat'].map((endpoint) => base + endpoint));
});

test('a retained old model prevents inference and the next request can enter', async (t) => {
  admissionEnv(t);
  let retainOld = true;
  let chatCount = 0;
  t.mock.method(global, 'fetch', async (url) => {
    if (url.endsWith('/ps')) return ok({ models: [model(retainOld ? 'old' : 'example')] });
    if (url.endsWith('/generate')) return ok({});
    chatCount++;
    return completion();
  });
  const provider = new OllamaProvider();
  const blocked = await provider.chat(messages, options);
  assert.equal(blocked.error, 'ollama_unload_unverified');
  assert.equal(chatCount, 0);
  retainOld = false;
  assert.equal((await provider.chat(messages, options)).ok, true);
  assert.equal(chatCount, 1);
});

test('admission starts before the residency request and never double-counts the active model', async (t) => {
  admissionEnv(t);
  const calls = [];
  const sampler = new GpuSamplerService();
  sampler.hostHeadroom = async () => ({ physicalFreeMiB: 8192, commitFreeMiB: 8192 });
  sampler.sample = async () => {
    calls.push('gpu');
    return [{ index: 1, usedMiB: 17800, totalMiB: 24576 }];
  };
  t.mock.method(global, 'fetch', async (url) => {
    if (url.endsWith('/ps')) {
      calls.push('ps');
      return ok({ models: [{ ...model('example'), context_length: 8192, size_vram: 16000 * 1024 ** 2 }] });
    }
    assert.equal(url, base + '/api/chat');
    calls.push('chat');
    return completion();
  });
  const provider = new OllamaProvider(sampler);
  const result = await provider.chat(messages, { ...options, estimatedWeightMiB: 9000, competing11434Models: [] });
  assert.equal(result.ok, true, result.error);
  assert.deepEqual(calls, ['gpu', 'ps', 'chat']);

  admissionEnv(t);
  sampler.sample = async () => [];
  calls.length = 0;
  const blocked = await provider.chat(messages, { ...options, enforceGpuAdmission: true, competing11434Models: [] });
  assert.equal(blocked.error, 'gpu_resource_block:gpu_probe_unavailable');
  assert.deepEqual(calls, []);
});

test('an injected admission probe failure closes before any Ollama call', async (t) => {
  admissionEnv(t);
  const calls = [];
  const sampler = new GpuSamplerService();
  sampler.precheckAdmission = async () => { throw new Error('probe exploded'); };
  t.mock.method(global, 'fetch', async (url) => {
    calls.push(url);
    return ok({ models: [] });
  });
  const result = await new OllamaProvider(sampler).chat(messages, options);
  assert.equal(result.error, 'gpu_resource_block:admission_probe_failed');
  sampler.precheckAdmission = async () => ({ ok: false, reason: 'vram_headroom' });
  const denied = await new OllamaProvider(sampler).chat(messages, options);
  assert.equal(denied.error, 'gpu_resource_block:vram_headroom');
  assert.deepEqual(calls, []);
});

test('a terminal admission probe error is not replayed after residency wrapping', async (t) => {
  admissionEnv(t);
  const calls = [];
  const sampler = new GpuSamplerService();
  sampler.precheckAdmission = async (_opts, inspectModel) => {
    try { await inspectModel(); } catch { return { ok: false, reason: 'gpu_resource_block:model_residency_probe_unavailable' }; }
    return { ok: true };
  };
  t.mock.method(global, 'fetch', async (url) => {
    calls.push(url);
    return { ok: false, status: 429, json: async () => ({}) };
  });
  const provider = new OllamaProvider(sampler);
  const msgs = [{ role: 'user', content: 'terminal-admission' }];
  assert.equal((await provider.chat(msgs, options)).error, 'ollama_no_retry:HTTP 429');
  assert.equal((await provider.chat(msgs, options)).error, 'ollama_no_retry:HTTP 429');
  assert.deepEqual(calls, [base + '/api/ps']);
});

test('cold replacement rechecks measured capacity after unload using installed model size', async (t) => {
  admissionEnv(t);
  const calls = [];
  let oldResident = true;
  const sampler = new GpuSamplerService();
  sampler.hostHeadroom = async () => ({ physicalFreeMiB: 8192, commitFreeMiB: 8192 });
  sampler.sample = async () => {
    calls.push('gpu');
    return [{ index: 1, usedMiB: oldResident ? 10000 : 1000, totalMiB: 24576 }];
  };
  t.mock.method(global, 'fetch', async (url) => {
    calls.push(url.slice(base.length));
    if (url.endsWith('/ps')) return ok({ models: oldResident ? [model('old')] : [] });
    if (url.endsWith('/tags')) return ok({ models: [{ name: 'example', size: 12000 * 1024 ** 2 }] });
    if (url.endsWith('/generate')) { oldResident = false; return ok({}); }
    return completion();
  });
  const result = await new OllamaProvider(sampler).chat(messages, {
    ...options, enforceGpuAdmission: true, competing11434Models: [],
  });
  assert.equal(result.ok, true, result.error);
  assert.deepEqual(calls, ['gpu', '/api/ps', '/api/tags', '/api/generate', '/api/ps', 'gpu', '/api/tags', '/api/chat']);
});

test('HTTP 401, 403 and 429 end the residency transaction without retry', async (t) => {
  admissionEnv(t);
  const calls = [];
  let status = 0;
  t.mock.method(global, 'fetch', async (url) => {
    calls.push(url);
    return { ok: false, status, json: async () => ({}) };
  });
  const provider = new OllamaProvider();
  for (status of [401, 403, 429]) {
    const result = await provider.chat([...messages], options);
    assert.equal(result.error, 'ollama_no_retry:HTTP ' + status);
  }
  assert.deepEqual(calls, Array(3).fill(base + '/api/ps'));
});

test('the production neutral fallback cannot replay a terminal Ollama request', async (t) => {
  admissionEnv(t);
  const calls = [];
  t.mock.method(global, 'fetch', async (url) => {
    calls.push(url);
    if (url.endsWith('/ps')) return ok({ models: [] });
    return { ok: false, status: 429, json: async () => ({}) };
  });
  const cfg = {
    cfg: { agents: { neutral: { ...options, fallbackModel: 'fallback' } } },
    persona: () => '',
  };
  const branch = new BranchesService(cfg, new OllamaProvider());
  const result = await branch.neutral({ mode: 'dry' }, 'fixture', [], null, null, '');
  assert.equal(result.llm.error, 'ollama_no_retry:HTTP 429');
  assert.deepEqual(calls, [base + '/api/ps', base + '/api/chat']);
});

test('response body remains timed and a same-GPU alias can proceed after abort', { timeout: 3000 }, async (t) => {
  admissionEnv(t);
  const calls = [];
  let notifyBody;
  const bodyStarted = new Promise((resolve) => { notifyBody = resolve; });
  t.mock.method(global, 'fetch', async (url, opts) => {
    calls.push(url);
    if (url.endsWith('/ps')) return ok({ models: [] });
    if (url === base + '/api/chat') {
      return {
        ok: true, status: 200,
        json: () => new Promise((resolve, reject) => {
          opts.signal.addEventListener('abort', () => reject(opts.signal.reason), { once: true });
          notifyBody();
        }),
      };
    }
    return completion();
  });
  const first = new OllamaProvider().chat(messages, { ...options, timeoutMs: 80 });
  await bodyStarted;
  const alias = 'http://localhost:11438';
  const second = new OllamaProvider().chat(messages, { ...options, baseUrl: alias });
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(calls, [base + '/api/ps', base + '/api/chat']);
  assert.equal((await first).ok, false);
  assert.equal((await second).ok, true);
  assert.deepEqual(calls, [base + '/api/ps', base + '/api/chat', alias + '/api/ps', alias + '/api/chat']);
});

test('same-GPU aliases enter inference in FIFO arrival order', { timeout: 3000 }, async (t) => {
  admissionEnv(t);
  const starts = [];
  let notifyFirstStarted;
  let releaseFirst;
  const firstStarted = new Promise((resolve) => { notifyFirstStarted = resolve; });
  const firstGate = new Promise((resolve) => { releaseFirst = resolve; });
  t.mock.method(global, 'fetch', async (url, request) => {
    if (url.endsWith('/ps')) return ok({ models: [] });
    const who = JSON.parse(request.body).messages[0].content;
    starts.push(who);
    if (who === 'first') {
      notifyFirstStarted();
      await firstGate;
    }
    return completion();
  });
  const provider = new OllamaProvider();
  const alias = 'http://localhost:11438';
  const chat = (who, baseUrl) => provider.chat([{ role: 'user', content: who }], { ...options, baseUrl });
  const first = chat('first', base);
  await firstStarted;
  const second = chat('second', alias);
  const third = chat('third', base);
  releaseFirst();
  const results = await Promise.all([first, second, third]);
  assert.deepEqual(results.map((result) => result.ok), [true, true, true]);
  assert.deepEqual(starts, ['first', 'second', 'third']);
});
