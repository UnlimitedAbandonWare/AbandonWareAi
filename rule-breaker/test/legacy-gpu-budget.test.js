const test = require('node:test');
const assert = require('node:assert/strict');
const { GpuSamplerService } = require('../dist/metrics/gpu-sampler.service');

const row = (index, usedMiB, totalMiB) => ({
  index, usedMiB, totalMiB, name: 'fixture GPU', util: 0, temperature: 0, power: 0,
});
const makeSampler = (usedMiB) => {
  const sampler = new GpuSamplerService();
  sampler.sample = async () => [row(1, usedMiB, 24576)];
  sampler.hostHeadroom = async () => ({ physicalFreeMiB: 8192, commitFreeMiB: 12288 });
  return sampler;
};
const precheck = (sampler, opts) => sampler.precheckAdmission({ gpuIndex: 1, ...opts });

test('legacy caller without opt-in: cold muse-glimmer 30b is blocked at the default GPU1 budget', async () => {
  const result = await precheck(makeSampler(0), {
    model: 'muse-glimmer-1.5:30b-q4_k',
    estimatedWeightMiB: 18344,
    numCtx: 4096,
    competing11434Models: [],
  });
  assert.equal(result.ok, false);
  assert.equal(result.reason, 'gpu_resource_block:vram_headroom');
  assert.equal(result.details.vramBudgetMiB, 18000);
  assert.equal(result.details.weightMiB, 18344);
  assert.equal(result.details.kvCacheMiB, 512);
  assert.equal(result.details.runtimeMiB, 512);
  assert.equal(result.details.additionalMiB, 19368);
  assert.equal(result.details.projectedMiB, 19368);
  assert.deepEqual(result.details.competing11434Models, []);
});

test('qwen3.6 exact default-boundary admission and one-MiB overflow with competing GPU1 workload', async () => {
  const model = 'qwen3.6-27b-coding:q4_k_m';
  const competing = ['gpu1-competitor'];
  const boundary = await precheck(makeSampler(1917), {
    model, numCtx: 4096, competing11434Models: competing,
  });
  assert.equal(boundary.ok, true);
  assert.equal(boundary.details.vramBudgetMiB, 18000);
  assert.equal(boundary.details.weightMiB, 15400);
  assert.equal(boundary.details.kvCacheMiB, 171);
  assert.equal(boundary.details.runtimeMiB, 512);
  assert.equal(boundary.details.additionalMiB, 16083);
  assert.equal(boundary.details.projectedMiB, 18000);
  assert.deepEqual(boundary.details.competing11434Models, competing);

  const overflow = await precheck(makeSampler(1918), {
    model, numCtx: 4096, competing11434Models: competing,
  });
  assert.equal(overflow.ok, false);
  assert.equal(overflow.reason, 'gpu_resource_block:vram_with_competing_11434');
  assert.equal(overflow.details.projectedMiB, 18001);
});

test('qwen3.6 resident caller pays only the context delta against competing GPU1 workload', async () => {
  const model = 'qwen3.6-27b-coding:q4_k_m';
  const competing = ['gpu1-competitor'];
  const sampler = makeSampler(1917);
  const grown = await precheck(sampler, {
    model, numCtx: 4096, alreadyResident: true, residentCtx: 2048,
    estimatedWeightMiB: 15400, competing11434Models: competing,
  });
  assert.equal(grown.ok, true);
  assert.equal(grown.details.weightMiB, 0);
  assert.equal(grown.details.kvCacheMiB, 171);
  assert.equal(grown.details.incrementalKvMiB, 86);
  assert.equal(grown.details.runtimeMiB, 512);
  assert.equal(grown.details.additionalMiB, 598);
  assert.equal(grown.details.projectedMiB, 2515);

  const unchanged = await precheck(sampler, {
    model, numCtx: 4096, alreadyResident: true, residentCtx: 4096,
    estimatedWeightMiB: 15400, competing11434Models: competing,
  });
  assert.equal(unchanged.ok, true);
  assert.equal(unchanged.details.weightMiB, 0);
  assert.equal(unchanged.details.incrementalKvMiB, 0);
  assert.equal(unchanged.details.runtimeMiB, 0);
  assert.equal(unchanged.details.additionalMiB, 0);
  assert.equal(unchanged.details.projectedMiB, 1917);
});