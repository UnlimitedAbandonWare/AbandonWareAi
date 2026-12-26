import { execFile, spawn, ChildProcess } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFile, realpath } from 'node:fs/promises';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { promisify } from 'node:util';
import { GpuSamplerService, MUSE, museBudget } from '../metrics/gpu-sampler.service';

const exec = promisify(execFile);
const exeHash = '78b3535503c3a79d6b8cd6eb1ae5819497b31b4ce73eac458a7c0bb1be1130ff';
const idleMs = 90_000;

async function listener(): Promise<string> {
  const { stdout } = await exec('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command',
    "$ErrorActionPreference='Stop'; $rows=@(Get-NetTCPConnection -State Listen | Where-Object LocalPort -eq 11459); " +
    "if (!$rows.Count) { 'idle' } elseif ($rows.Count -eq 1 -and $rows[0].LocalAddress -eq '127.0.0.1') { " +
    "$p=Get-Process -Id $rows[0].OwningProcess; $p.Id.ToString()+'|'+$p.StartTime.Ticks+'|'+$p.Path } else { 'busy' }"],
    { encoding: 'utf8', windowsHide: true, timeout: 8000 });
  if (!stdout.trim()) throw Error('listener');
  return stdout.trim();
}

// One owner per provider. The provider serializes acquisition, inference and idle retirement.
export class MuseSession {
  private child?: ChildProcess;
  private identity?: string;
  private ended?: Promise<boolean>;
  private idle?: NodeJS.Timeout;
  private generation = 0;
  private main = false;
  private draft = false;
  private truncated = false;
  private retained = false;
  private readonly exit = () => { if (this.child?.exitCode === null) this.child.kill(); };

  constructor(private readonly home: string, private readonly gpu: GpuSamplerService) {}

  get warm(): boolean {
    return this.retained && this.child?.exitCode === null && !this.child.killed;
  }

  async acquire(ctx: number, signal: AbortSignal) {
    this.cancelIdle();
    signal.throwIfAborted();
    if (this.child) {
      if (!this.warm || await listener() !== this.identity) throw Error('listener');
      this.retained = false;
    } else {
      const exe = await realpath(join(this.home, 'portable', 'ollama.exe'));
      const store = await realpath(join(this.home, 'store'));
      if (createHash('sha256').update(await readFile(exe)).digest('hex') !== exeHash) throw Error('unavailable');
      if (await listener() !== 'idle') throw Error('listener');
      const card = (await this.gpu.sample(true)).find(s => s.uuid === MUSE.uuid);
      if (!card || card.util || card.temperature <= 0 || card.temperature > 72) throw Error('muse_busy');
      if (card.usedMiB !== 0) throw Error('occupied');
      signal.throwIfAborted();
      const runner = this.child = spawn(exe, ['serve'], { cwd: this.home, windowsHide: true,
        stdio: ['ignore', 'ignore', 'pipe'], env: {
          ...process.env, OLLAMA_HOST: '127.0.0.1:11459', OLLAMA_MODELS: store, OLLAMA_NO_CLOUD: '1',
          CUDA_VISIBLE_DEVICES: MUSE.uuid, OLLAMA_VULKAN: '0', GGML_VK_VISIBLE_DEVICES: '-1',
          OLLAMA_NUM_PARALLEL: '1', OLLAMA_MAX_LOADED_MODELS: '1', OLLAMA_FLASH_ATTENTION: '1',
          OLLAMA_KV_CACHE_TYPE: 'q8_0', OLLAMA_CONTEXT_LENGTH: String(ctx),
          OLLAMA_GPU_OVERHEAD: String((24576 - museBudget(ctx)) * 1048576),
        } });
      process.once('exit', this.exit);
      this.ended = new Promise(resolve => {
        runner.once('error', () => resolve(true));
        runner.once('exit', () => resolve(true));
      });
      let tail = '';
      this.main = this.draft = false;
      runner.stderr.on('data', chunk => {
        if (runner !== this.child) return;
        const line = tail + chunk.toString();
        if (line.includes('offloaded 53/53 layers to GPU')) this.main = true;
        if (line.includes('offloaded 6/6 layers to GPU')) this.draft = true;
        if (/truncating input prompt/i.test(line)) this.truncated = true;
        tail = line.slice(-64);
      });
      const end = Date.now() + 30_000;
      do {
        await delay(350, undefined, { signal });
        const id = await listener();
        if (id === 'idle') continue;
        const [pid, ticks, path] = id.split('|');
        if (Number(pid) !== runner.pid || !ticks || path !== exe) throw Error('listener');
        this.identity = id;
        break;
      } while (Date.now() < end && runner.exitCode === null);
      if (!this.identity) throw Error('listener');
      const response = await fetch(MUSE.baseUrl + '/api/version', {
        redirect: 'error', signal: AbortSignal.any([signal, AbortSignal.timeout(15000)]),
      });
      if ([401, 403, 429].includes(response.status)) throw Error('ollama_no_retry:HTTP ' + response.status);
      if (!response.ok || (await response.json() as {version?: string}).version !== '0.40.25') throw Error('unavailable');
    }
    // The utilization sample may still cover the previous request or CUDA discovery.
    let quiet = 0;
    for (let n = 0; n < 20; n++) {
      signal.throwIfAborted();
      const card = (await this.gpu.sample(true)).find(s => s.uuid === MUSE.uuid);
      if (!card || card.temperature <= 0 || card.temperature >= 81 || card.freeMiB! < MUSE.reserveMiB ||
          card.usedMiB > (this.main ? museBudget(ctx) : 512)) throw Error('muse_busy');
      quiet = card.util === 0 && card.temperature <= 72 && (this.main || !card.usedMiB) ? quiet + 1 : 0;
      if (quiet >= (this.main ? 1 : 3) && this.child.exitCode === null) {
        this.truncated = false;
        return;
      }
      await delay(350, undefined, { signal });
    }
    throw Error('muse_busy');
  }

  async verified() {
    return this.main && this.draft && !this.truncated && this.child?.exitCode === null &&
      await listener() === this.identity && this.child?.exitCode === null;
  }

  retain(ctx: number, serialize: (check: () => Promise<void>) => Promise<void>) {
    this.retained = true;
    const epoch = ++this.generation, until = Date.now() + idleMs;
    const check = async () => {
      if (epoch !== this.generation) return;
      if (!this.warm || Date.now() >= until || !(await this.gpu.museIdleSafe(ctx).catch(() => false))) {
        await this.close();
      } else schedule();
    };
    const schedule = () => {
      this.idle = setTimeout(() => { void serialize(check).catch(() => { this.retained = false; }); },
        Math.min(3000, Math.max(1, until - Date.now())));
      this.idle.unref();
    };
    schedule();
  }

  private cancelIdle() {
    this.generation++;
    if (this.idle) clearTimeout(this.idle);
  }

  async close() {
    this.cancelIdle();
    this.retained = false;
    const runner = this.child;
    if (!runner) return;
    // Terminate only our own child. Never issue another HTTP request after a terminal status.
    if (runner.pid && runner.exitCode === null && !runner.killed && !runner.kill()) throw Error('release');
    const ended = await Promise.race([this.ended, delay(8000, false, { ref: false })]);
    if (!ended || await listener() !== 'idle') throw Error('release');
    for (let n = 0; n < 24; n++) {
      const card = (await this.gpu.sample(true)).find(s => s.uuid === MUSE.uuid);
      if (card?.usedMiB === 0) {
        process.off('exit', this.exit);
        this.child = this.identity = undefined;
        return;
      }
      await delay(500);
    }
    throw Error('release');
  }
}