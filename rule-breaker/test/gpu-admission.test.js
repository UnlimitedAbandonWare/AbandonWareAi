const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { GpuSamplerService } = require('../dist/metrics/gpu-sampler.service');

const row = (index, usedMiB, totalMiB) => ({
  index, usedMiB, totalMiB, name: 'fixture GPU', util: 0, temperature: 0, power: 0,
});
const makeSampler = (samples = [row(0, 1500, 12288), row(1, 1000, 24576)], host = {
  physicalFreeMiB: 8192, commitFreeMiB: 12288,
}) => {
  const sampler = new GpuSamplerService();
  sampler.sample = async () => samples;
  sampler.hostHeadroom = async () => host;
  return sampler;
};
const precheck = (sampler, opts) => sampler.precheckAdmission({
  gpuIndex: 1, competing11434Models: [], ...opts,
});

test('missing GPU data and above-cap configuration fail closed on both cards', async () => {
  assert.equal((await precheck(makeSampler([]), {})).reason, 'gpu_resource_block:gpu_probe_unavailable');
  assert.equal((await precheck(makeSampler([row(0, 1000, 12288)]), {})).reason, 'gpu_resource_block:gpu_probe_unavailable');
  for (const [gpuIndex, cap] of [[0, 9500], [1, 18000]]) {
    assert.equal((await precheck(makeSampler(), { gpuIndex, vramBudgetMiB: cap })).ok, true);
    assert.equal((await precheck(makeSampler(), { gpuIndex, vramBudgetMiB: cap + 1 })).reason, 'gpu_resource_block:invalid_vram_budget');
  }
  assert.deepEqual(GpuSamplerService.parse('0, legacy, 500, 12288, 40\n1, invalid, N/A, 24576, 40'), [
    { ...row(0, 500, 12288), name: 'legacy', util: 40 },
  ]);
});

test('budget, actual card capacity and 11434 activity are enforced without double-counting', async (t) => {
  const sampler = makeSampler([row(1, 4000, 24576)]);
  const vram = await precheck(sampler, { estimatedWeightMiB: 13600, numCtx: 8192 });
  assert.equal(vram.reason, 'gpu_resource_block:vram_headroom');
  t.mock.method(global, 'fetch', async (url) => {
    assert.equal(url, 'http://127.0.0.1:11434/api/ps');
    return { ok: true, json: async () => ({ models: [
      { name: 'competitor', size_vram: 3000 * 1024 ** 2 }, { name: 'cpu-only', size_vram: 0 },
    ] }) };
  });
  const competing = await sampler.precheckAdmission({ gpuIndex: 1, estimatedWeightMiB: 13600, numCtx: 8192 });
  assert.equal(competing.reason, 'gpu_resource_block:vram_with_competing_11434');
  assert.deepEqual(competing.details.competing11434Models, ['competitor']);
  assert.equal(competing.details.projectedMiB, vram.details.projectedMiB);
  assert.equal((await sampler.precheckAdmission({ gpuIndex: 1, estimatedWeightMiB: 10000 })).ok, true);
  const littleCard = await precheck(makeSampler([row(1, 3500, 6000)]), { estimatedWeightMiB: 2000 });
  assert.equal(littleCard.reason, 'gpu_resource_block:vram_headroom');
});

test('physical RAM and Windows commit floors reject independently', async () => {
  const samples = [row(1, 1000, 24576)];
  const commit = makeSampler(samples, { physicalFreeMiB: 8000, commitFreeMiB: 8191 });
  const ram = makeSampler(samples, { physicalFreeMiB: 4095, commitFreeMiB: 12000 });
  const exact = makeSampler(samples, { physicalFreeMiB: 4096, commitFreeMiB: 8192 });
  assert.equal((await precheck(commit, {})).reason, 'gpu_resource_block:windows_commit_headroom');
  assert.equal((await precheck(ram, {})).reason, 'gpu_resource_block:physical_ram_headroom');
  assert.equal((await precheck(exact, {})).ok, true);
});

test('resident weights count once and a cold GGUF size contributes to the projection', async (t) => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'rb-gguf-test-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const ggufPath = path.join(dir, 'model.gguf');
  fs.writeFileSync(ggufPath, Buffer.alloc(128));
  const sampler = makeSampler([row(1, 15000, 24576)]);
  const resident = await precheck(sampler, { model: 'test', alreadyResident: true, estimatedWeightMiB: 14000, numCtx: 8192 });
  assert.equal(resident.ok, true);
  assert.equal(resident.details.weightMiB, 0);
  assert.equal(resident.details.projectedMiB, 16536);
  const cold = await precheck(sampler, { model: 'test', estimatedWeightMiB: 14000, numCtx: 8192 });
  assert.equal(cold.reason, 'gpu_resource_block:vram_headroom');
  const file = await precheck(sampler, { model: 'test', ggufPath });
  assert.equal(file.details.weightMiB, 1);
  assert.equal((await precheck(sampler, { ggufPath: ggufPath + '.absent' })).reason, 'gpu_resource_block:gguf_size_unavailable');
  assert.equal((await precheck(sampler, { model: 'unknown-model' })).reason, 'gpu_resource_block:model_weight_unavailable');
});

test('q8_0 KV projections grow with the three context stages', async () => {
  const sampler = makeSampler();
  const result = [];
  for (const numCtx of [8192, 16384, 32768]) {
    const admitted = await precheck(sampler, { numCtx });
    assert.equal(admitted.ok, true);
    result.push(admitted.details.kvCacheMiB);
  }
  assert.deepEqual(result, [1024, 2048, 4096]);
  assert.equal((await precheck(sampler, { numCtx: 32769 })).reason, 'gpu_resource_block:invalid_context');
});

test('Windows commit probe failure fails closed instead of admitting blindly', async () => {
  const failedCommit = makeSampler([row(1, 1000, 24576)], { physicalFreeMiB: 8192, commitProbeFailed: true });
  assert.equal((await precheck(failedCommit, {})).reason, 'gpu_resource_block:windows_commit_headroom');
  const throwingHost = makeSampler([row(1, 1000, 24576)]);
  throwingHost.hostHeadroom = async () => { throw new Error('commit probe unavailable'); };
  assert.equal((await precheck(throwingHost, {})).reason, 'gpu_resource_block:windows_commit_headroom');
});

test('target residency probe failures fail closed and resident weights are not double-counted', async () => {
  const sampler = makeSampler([row(1, 15000, 24576)]);
  const resident = await sampler.precheckAdmission({
    gpuIndex: 1, model: 'test', estimatedWeightMiB: 14000, numCtx: 8192, competing11434Models: [],
  }, async () => ({ alreadyResident: true, estimatedWeightMiB: 14000, residentCtx: 8192 }));
  assert.equal(resident.ok, true);
  assert.equal(resident.details.weightMiB, 0);
  assert.equal(resident.details.projectedMiB, 15000);
  const failed = await sampler.precheckAdmission({ gpuIndex: 1, competing11434Models: [] }, async () => {
    throw new Error('/api/ps unavailable');
  });
  assert.equal(failed.reason, 'gpu_resource_block:model_residency_probe_unavailable');
});

test('competing :11434 probe failure fails closed; HTTP 429 remains terminal', async (t) => {
  const sampler = makeSampler([row(1, 1000, 24576)]);
  t.mock.method(global, 'fetch', async () => { throw new Error('socket reset'); });
  const blocked = await sampler.precheckAdmission({ gpuIndex: 1, estimatedWeightMiB: 6000 });
  assert.equal(blocked.reason, 'gpu_resource_block:competing_11434_probe_unavailable');
});

test('competing :11434 HTTP 429 returns terminal ollama_no_retry:HTTP 429', async (t) => {
  const sampler = makeSampler([row(1, 1000, 24576)]);
  t.mock.method(global, 'fetch', async () => ({ ok: false, status: 429, json: async () => ({}) }));
  const res = await sampler.precheckAdmission({ gpuIndex: 1, estimatedWeightMiB: 6000 });
  assert.equal(res.ok, false);
  assert.equal(res.reason, 'ollama_no_retry:HTTP 429');
});
