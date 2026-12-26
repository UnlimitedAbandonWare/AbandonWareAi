const test = require('node:test');
const assert = require('node:assert/strict');
const { OllamaProvider } = require('../dist/llm/ollama.provider');
const { GpuSamplerService, MUSE } = require('../dist/metrics/gpu-sampler.service');
const { BranchesService } = require('../dist/branches/branches.service');
const model = 'muse-glimmer-1.5:30b-q4_K';
const baseUrl = 'http://127.0.0.1:11459';
const opts = { model, baseUrl, numCtx: 8192, gpuIndex: 1, temperature: 0.1, museAnalysis: true };
const card = { index: 1, name: 'NVIDIA GeForce RTX 3090', totalMiB: 24576, usedMiB: 0,
  freeMiB: 24325, temperature: 40, util: 0, uuid: 'GPU-4032bebe-fd12-b9cb-77fa-d4ac53a0e586' };
function rig(t, patch = {}) {
  const gpu = new GpuSamplerService();
  let posted = false;
  const requests = [];
  gpu.sample = async () => [{ ...card, ...patch.card, ...(posted ? { usedMiB: 19000, freeMiB: 5325, ...patch.after } : {}) }];
  gpu.hostHeadroom = async () => ({ physicalFreeMiB: 12288, commitFreeMiB: 16384, ...patch.host });
  const tag = { name: model, size: 19234564765, digest: MUSE?.digest };
  const loaded = { ...tag, size_vram: tag.size, context_length: patch.ctx ?? 8192 };
  t.mock.method(global, 'fetch', async (url, init) => {
    const body = init?.body && JSON.parse(init.body);
    requests.push({ url, body });
    const reply = (json, status = 200) => ({ ok: status === 200, status, json: async () => json });
    if (url.includes(':11434/')) return reply({ models: patch.competitors || [] });
    if (url.endsWith('/api/tags')) return reply({ models: patch.tags ?? [tag] }, patch.status);
    if (url.endsWith('/api/ps')) return reply({ models: posted ? [{ ...loaded, ...patch.post }] : patch.before || [] });
    if (url.endsWith('/api/chat')) {
      posted = true;
      if (patch.stall) return new Promise((_, reject) => init.signal.addEventListener('abort', () => reject(Error('cancelled'))));
      return reply({ model, message: { content: 'observed' }, done_reason: 'stop', ...patch.answer });
    }
    throw Error('unexpected request');
  });
  return { gpu, provider: new OllamaProvider(gpu), requests };
}
test('manual Muse analysis routes exactly one request, with no change to the normal neutral config', async t => {
  const { provider, requests } = rig(t);
  const neutral = { model: 'qwen3.6-27b-coding:q4_k_m', baseUrl: 'http://127.0.0.1:11438' };
  const branch = new BranchesService({ cfg: { agents: { neutral } } }, provider);
  const r = await branch.failureAnalysis('diagnose', { verdict: { evidence: [] } }, undefined, undefined, undefined, { model: 'muse', numCtx: 8192 });
  assert.equal(r.llm.ok, true);
  assert.equal(r.llm.model, model);
  assert.equal(r.text, 'observed');
  assert.equal(neutral.model, 'qwen3.6-27b-coding:q4_k_m');
  const calls = requests.filter(r => r.body);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, baseUrl + '/api/chat');
  assert.equal(calls[0].body.think, 'low');
  assert.equal(calls[0].body.options.num_ctx, 8192);
});
test('no automatic relaxation, and no admission bypass or stale eviction', async t => {
  const { provider, requests } = rig(t);
  for (const extra of [{ model: 'other' }, { gpuIndex: 0 }, { numCtx: 32768 }, { numCtx: 0 },
    { baseUrl: 'http://127.0.0.1:11438' }, { baseUrl: 'http://example.invalid' },
    { estimatedWeightMiB: 1 }, { ggufPath: 'other' }, { competing11434Models: [] }, { vramBudgetMiB: 99999 }]) {
    assert.equal((await provider.chat([], { ...opts, ...extra, enforceGpuAdmission: false })).ok, false);
  }
  assert.equal(requests.filter(r => r.body).length, 0);
});
for (const [why, patch] of Object.entries({
  hot: { card: { temperature: 73 } }, missing: { card: { temperature: 0 } }, busy: { card: { util: 80 } },
  uuid: { card: { uuid: 'other' } }, free: { card: { freeMiB: 21800 } }, commit: { host: { commitFreeMiB: 8191 } },
  ram: { host: { physicalFreeMiB: 4095 } }, resident: { before: [{ name: 'foreign' }] },
  partial: { before: [{ name: model, size_vram: 10, size: 20, context_length: 8192 }] },
  absent: { tags: [] }, digest: { tags: [{ name: model, size: 19234564765, digest: 'other' }] },
  competition: { competitors: [{ name: 'concurrent', size_vram: 300 }] },
})) test('reject before post: ' + why, async t => {
  const { provider, requests } = rig(t, patch);
  const r = await provider.chat([], { ...opts, enforceGpuAdmission: false });
  assert.equal(r.ok, false);
  assert.equal(requests.filter(r => r.body).length, 0);
});
for (const status of [401,403,429]) test('Muse terminal status ' + status + ' is not replayed', async t => {
  const { provider, requests } = rig(t, { status });
  const msgs = [];
  for (let n = 0; n < 2; n++) assert.equal((await provider.chat(msgs, opts)).error, 'ollama_no_retry:HTTP ' + status);
  assert.equal(requests.filter(r => r.url.endsWith('/api/tags')).length, 1);
});
for (const [key, patch] of Object.entries({ context: { post: { context_length: 1024 } },
  afterHot: { after: { temperature: 81 } }, afterFull: { after: { freeMiB: 3071 } },
  afterWrongCard: { after: { uuid: 'other' } }, overflow: { after: { usedMiB: 20001, freeMiB: 4000 } },
  offload: { post: { size_vram: 128 } }, mismatch: { answer: { model: 'other' } },
  truncated: { answer: { done_reason: 'length' } }, empty: { answer: { message: { content: ' ' } } }
})) test('invalid Muse response fails once: ' + key, async t => {
  const { provider, requests } = rig(t, patch);
  const r = await provider.chat([], opts);
  assert.equal(r.ok, false);
  assert.equal(r.content, '');
  assert.equal(requests.filter(r => r.body).length, 1);
});
test('loopback alias, cancellation and deadline do not touch the server', async t => {
  const { provider, requests } = rig(t);
  for (const extra of [
    { model: 'other', baseUrl: 'http://localhost:11459', museAnalysis: false },
    { model: model.toLowerCase(), baseUrl: 'http://127.0.0.1:11438', museAnalysis: false },
    { control: { signal: AbortSignal.abort() } }, { deadline: Date.now() - 1 },
  ]) assert.equal((await provider.chat([], { ...opts, ...extra })).ok, false);
  assert.equal(requests.length, 0);
});
test('mid-call thermal trip aborts once and returns no advice', async t => {
  const { provider, requests } = rig(t, { stall: true, after: { temperature: 81 } });
  const result = await provider.chat([], { ...opts, timeoutMs: 3500 });
  assert.equal(result.error, 'gpu_resource_block:muse_runtime');
  assert.equal(result.content, '');
  assert.equal(requests.filter(r => r.body).length, 1);
});
test('timeout does not replay', async t => {
  const { provider, requests } = rig(t, { stall: true });
  const result = await provider.chat([], { ...opts, timeoutMs: 75 });
  assert.equal(result.error, 'model_timeout');
  assert.equal(requests.filter(r => r.body).length, 1);
});
for (const [ctx, need] of [[4096, 19368], [8192, 19880], [16384, 20904]]) {
  test('reserve at exact threshold ' + ctx, async t => {
    const { provider } = rig(t, { ctx, card: { freeMiB: need + 3072 } });
    assert.equal((await provider.chat([], { ...opts, numCtx: ctx })).ok, true);
  });
  test('one MiB short of reserve ' + ctx, async t => {
    const { provider, requests } = rig(t, { ctx, card: { freeMiB: need + 3071 } });
    assert.equal((await provider.chat([], { ...opts, numCtx: ctx })).error, 'gpu_resource_block:vram_headroom');
    assert.equal(requests.filter(r => r.body).length, 0);
  });
}
