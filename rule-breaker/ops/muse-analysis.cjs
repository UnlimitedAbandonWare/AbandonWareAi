'use strict';
// Windows, local only. Invoke with node ops/muse-analysis.cjs <portable-home> [4096|8192|16384].
// stdin: one JSON object {goal, evidence} containing a sanitized failing test summary.
// Output is advisory text. No command, file, queue, approval, or self-fix action is taken.
const { spawn, execFileSync } = require('node:child_process');
const { readFileSync, realpathSync } = require('node:fs');
const { join } = require('node:path');
const { createHash } = require('node:crypto');
const { setTimeout: delay } = require('node:timers/promises');
const { GpuSamplerService, MUSE, museBudget } = require('../dist/metrics/gpu-sampler.service');
const { OllamaProvider } = require('../dist/llm/ollama.provider');
const { BranchesService } = require('../dist/branches/branches.service');

function listener() {
  const probe = execFileSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command',
    "$ErrorActionPreference='Stop'; $rows=@(Get-NetTCPConnection -State Listen | Where-Object LocalPort -eq 11459); " +
    "if (!$rows.Count) { 'idle' } elseif ($rows.Count -eq 1 -and $rows[0].LocalAddress -eq '127.0.0.1') { " +
    "$p=Get-Process -Id $rows[0].OwningProcess; $p.Id.ToString()+'|'+$p.StartTime.Ticks+'|'+$p.Path } else { 'busy' }"],
    { encoding: 'utf8', windowsHide: true, timeout: 8000 }).trim();
  if (!probe) throw Error('listener');
  return probe;
}

async function identity(runner, exe, signal) {
  const until = Date.now() + 30000;
  do {
    await delay(400);
    signal.throwIfAborted();
    const id = listener();
    if (id === 'idle') continue;
    const [pid, ticks, path] = id.split('|');
    if (Number(pid) !== runner.pid || !ticks || path !== exe) throw Error('listener');
    return id;
  } while (Date.now() < until);
  throw Error('listener');
}

async function release(runner, ended, id, result, gpu) {
  try {
    // Only expire a model served by this process. Never replay a terminal HTTP status.
    if (id && result?.llm.ok && runner.exitCode === null && listener() === id) {
      const r = await fetch(MUSE.baseUrl + '/api/generate', { redirect: 'error', method: 'POST',
        body: JSON.stringify({ model: MUSE.model, keep_alive: 0 }), signal: AbortSignal.timeout(8000) });
      if (!r.ok) throw Error('release');
      await r.json();
    }
  } finally {
    if (runner.pid && runner.exitCode === null && !runner.kill()) throw Error('release');
    const exited = await Promise.race([ended, delay(8000, false, { ref: false })]);
    if (!exited || listener() !== 'idle') throw Error('release');
    for (let n = 0; n < 24; n++) {
      const card = (await gpu.sample(true)).find(s => s.uuid === MUSE.uuid);
      if (card?.usedMiB === 0) break;
      if (n === 23) throw Error('release');
      await delay(500);
    }
  }
}

async function ready(gpu, id, signal) {
  // CUDA discovery briefly allocates memory on a cold server. Do not post during that probe.
  const response = await fetch(MUSE.baseUrl + '/api/version', { redirect: 'error', signal: AbortSignal.timeout(15000) });
  if (!response.ok || (await response.json()).version !== '0.40.25') throw Error('version');
  let quiet = 0;
  for (let n = 0; n < 16; n++) {
    signal.throwIfAborted();
    const card = (await gpu.sample(true)).find(s => s.uuid === MUSE.uuid);
    if (!card || card.usedMiB > 512 || card.temperature > 72) throw Error('busy');
    quiet = card.usedMiB === 0 && card.util === 0 ? quiet + 1 : 0;
    if (quiet >= 3 && listener() === id) return;
    await delay(350);
  }
  throw Error('busy');
}

async function main() {
  const ctx = Number(process.argv[3] ?? 8192);
  if (process.platform !== 'win32' || ![4096, 8192, 16384].includes(ctx)) throw Error('context');
  const { goal, evidence } = JSON.parse(readFileSync(0, 'utf8'));
  if (![goal, evidence].every(x => typeof x === 'string' && x.trim() && x.length <= 600)) throw Error('input');
  const home = realpathSync(process.argv[2]);
  const exe = join(home, 'portable', 'ollama.exe');
  const store = realpathSync(join(home, 'store'));
  if (createHash('sha256').update(readFileSync(exe)).digest('hex') !==
      '78b3535503c3a79d6b8cd6eb1ae5819497b31b4ce73eac458a7c0bb1be1130ff') throw Error('binary');
  if (listener() !== 'idle') throw Error('port_occupied');
  const gpu = new GpuSamplerService();
  const runner = spawn(exe, ['serve'], { cwd: home, windowsHide: true, stdio: ['ignore', 'ignore', 'pipe'],
    env: { ...process.env, OLLAMA_HOST: '127.0.0.1:11459', OLLAMA_MODELS: store, OLLAMA_NO_CLOUD: '1',
      CUDA_VISIBLE_DEVICES: MUSE.uuid, OLLAMA_VULKAN: '0', GGML_VK_VISIBLE_DEVICES: '-1',
      OLLAMA_NUM_PARALLEL: '1', OLLAMA_MAX_LOADED_MODELS: '1', OLLAMA_FLASH_ATTENTION: '1',
      OLLAMA_KV_CACHE_TYPE: 'q8_0', OLLAMA_CONTEXT_LENGTH: String(ctx),
      OLLAMA_GPU_OVERHEAD: String((24576 - museBudget(ctx)) * 1048576) } });
  const control = new AbortController();
  let interrupted = false;
  const cancel = () => { interrupted = true; control.abort(); };
  const ended = new Promise(resolve => {
    runner.once('error', () => { control.abort(); resolve(true); });
    runner.once('exit', () => { control.abort(); resolve(true); });
  });
  process.once('SIGINT', cancel);
  process.once('SIGTERM', cancel);
  let layers = '', result, id;
  runner.stderr.on('data', chunk => {
    // Match counts across stream chunks without persisting server logs.
    const line = layers.slice(-64) + chunk.toString();
    if (line.includes('offloaded 53/53 layers to GPU')) runner.mainLoaded = true;
    if (line.includes('offloaded 6/6 layers to GPU')) runner.draftLoaded = true;
    layers = line.slice(-64);
  });
  try {
    id = await identity(runner, exe, control.signal);
    control.signal.throwIfAborted();
    await ready(gpu, id, control.signal);
    const it = { verdict: { decision: 'revise', evidence: [{ kind: 'test', ok: false, summary: evidence }],
      failureCauses: ['test_failed'] } };
    const branch = new BranchesService({}, new OllamaProvider(gpu));
    result = await branch.failureAnalysis(goal, it, undefined, Date.now() + 180000,
      { signal: control.signal }, { model: 'muse', numCtx: ctx });
    if (!result.llm.ok) {
      const reason = result.llm.error || '';
      if (/^(gpu_resource_block:[a-z0-9_]+|ollama_no_retry:HTTP (401|403|429)|model_timeout|run_cancelled)$/.test(reason))
        console.error(reason);
      throw Error('inference');
    }
    if (control.signal.aborted || listener() !== id || !runner.mainLoaded || !runner.draftLoaded ||
        result.text.split(/\r?\n/).filter(x => x.trim()).length > 6) throw Error('unverified');
  } finally {
    try { await release(runner, ended, id, result, gpu); }
    finally {
      process.off('SIGINT', cancel);
      process.off('SIGTERM', cancel);
    }
  }
  if (interrupted) throw Error('cancelled');
  console.log(JSON.stringify({ advisory: true, model: result.llm.model, ctx, text: result.text }));
}
main().catch(error => {
  const code = ['input', 'binary', 'context', 'port_occupied', 'listener', 'unverified', 'release', 'version', 'busy', 'inference'].includes(error.message)
    ? error.message : 'unavailable';
  console.error('Muse advisory stopped: ' + code);
  process.exitCode = 1;
});