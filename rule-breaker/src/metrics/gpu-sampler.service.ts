import { Inject, Injectable, Optional } from '@nestjs/common';
import { execFile } from 'child_process';
import * as fs from 'fs/promises';
import { freemem } from 'os';
import { MetricsService } from './metrics.service';

// Only verified Muse requests may use this dedicated listener and package.
export const MUSE = Object.freeze({
  model: 'muse-glimmer-1.5:30b-q4_K', baseUrl: 'http://127.0.0.1:11459',
  digest: '3f2693b5ab12fd2daa553a1ea6f1866cde3c0e3687283c31a637ffdff82e2edf',
  uuid: 'GPU-4032bebe-fd12-b9cb-77fa-d4ac53a0e586', weightMiB: 18344, reserveMiB: 3072,
  packageBytes: 19234564765,
});

export function museBudget(ctx = 8192): number {
  return ctx === 16384 ? 20904 : 20000;
}

export interface GpuSample {
  uuid?: string; freeMiB?: number;
  index: number; name: string; usedMiB: number; totalMiB: number; util: number;
  temperature: number; power: number;
}

export interface GpuAdmissionOptions {
  museAnalysis?: boolean;
  gpuIndex?: number; vramBudgetMiB?: number; model?: string; estimatedWeightMiB?: number;
  numCtx?: number; alreadyResident?: boolean; competing11434Models?: string[]; ggufPath?: string;
}

interface HostHeadroom { physicalFreeMiB: number; commitFreeMiB?: number; commitProbeFailed?: boolean }
interface GpuModelState { alreadyResident?: boolean; estimatedWeightMiB?: number; residentCtx?: number }

const MIB = 1024 ** 2;
const GPU_BUDGET_MIB: Readonly<Record<number, number>> = { 0: 9500, 1: 18000 };
const WARNING_MIB: Readonly<Record<number, number>> = { 0: 10500, 1: 22000 };
const MIN_PHYSICAL_FREE_MIB = 4096;
const MIN_WINDOWS_COMMIT_FREE_MIB = 8192;
// Measured default weights, rounded up. Custom models require size metadata or a GGUF path.
export const DEFAULT_WEIGHTS_MIB: Readonly<Record<string, number>> = {
  'qwen3.5:9b': 6000,
  'hermes4:14b-q5': 11000,
  'hermes4:14b-q5-64k': 11000,
  'qwen3.8-27b-coding:ud-q4_k_m': 14850,
  'qwen3.6-27b-coding:q4_k_m': 15400,
};

function execProbe(bin: string, args: string[], timeout: number): Promise<string> {
  return new Promise((resolve, reject) => {
    execFile(bin, args, { windowsHide: true, timeout }, (err, out) => {
      if (err) reject(err);
      else resolve(out);
    });
  });
}

@Injectable()
export class GpuSamplerService {
  private readonly warned = new Set<number>();

  constructor(
    @Optional() @Inject(MetricsService) private readonly metrics?: Pick<MetricsService, 'emit'> | null,
    @Optional() @Inject('RB_NVIDIA_SMI_BIN') private readonly smiBin: string = 'nvidia-smi',
  ) {}

  static parse(csv: string): GpuSample[] {
    const samples: GpuSample[] = [];
    for (const line of csv.split(/\r?\n/)) {
      const columns = line.split(',').map((field) => field.trim());
      if (columns.length !== 5 && columns.length !== 7 && columns.length !== 9) continue;
      const [i, name, u, t, g, temperature, power, uuid, free] = columns;
      const [index, usedMiB, totalMiB] = [i, u, t].map((value) => value ? Number(value) : NaN);
      if (!name || !Number.isInteger(index) || index < 0 || !Number.isFinite(usedMiB) ||
          !Number.isFinite(totalMiB) || usedMiB < 0 || totalMiB <= 0 || usedMiB > totalMiB) continue;
      const meter = (value?: string) => Number.isFinite(Number(value)) ? Number(value) : 0;
      if (columns.length === 9 && (!uuid || !free || !g || !Number.isFinite(Number(g)) || !Number.isFinite(Number(free)))) continue;
      samples.push({ index, name, usedMiB, totalMiB, util: meter(g), temperature: meter(temperature), power: meter(power),
        ...(uuid && { uuid, freeMiB: Number(free) }) });
    }
    return samples;
  }

  async sample(extended = false): Promise<GpuSample[]> {
    let out: string;
    try {
      out = await execProbe(this.smiBin, [
        '--query-gpu=index,name,memory.used,memory.total,utilization.gpu,temperature.gpu,power.draw' + (extended ? ',uuid,memory.free' : ''),
        '--format=csv,noheader,nounits',
      ], 10_000);
    } catch {
      return [];
    }
    const samples = GpuSamplerService.parse(out);
    this.checkThresholds(samples);
    return samples;
  }

  checkThresholds(samples: GpuSample[]): void {
    for (const { index, usedMiB } of samples) {
      const thresholdMiB = WARNING_MIB[index];
      if (thresholdMiB === undefined) continue;
      if (usedMiB <= thresholdMiB) this.warned.delete(index);
      else if (!this.warned.has(index)) {
        this.warned.add(index);
        try { this.metrics?.emit({ runId: 'system', type: 'gpu', data: { warn: true, index, usedMiB, thresholdMiB } }); }
        catch { /* Telemetry I/O must not invalidate the GPU reading. */ }
      }
    }
  }

  // Dedicated Muse device only. Sensor errors deny both in-flight inference and the final result.
  async museSafe(numCtx: number, loaded = false): Promise<boolean> {
    const card = (await this.sample(true)).find(s => s.index === 1);
    return !!card && card.uuid === MUSE.uuid && card.totalMiB === 24576 && card.name.includes('RTX 3090') &&
      card.temperature > 0 && card.temperature < 81 && card.freeMiB! >= MUSE.reserveMiB &&
      card.usedMiB + card.freeMiB! <= card.totalMiB && card.usedMiB <= museBudget(numCtx) &&
      (!loaded || card.usedMiB >= MUSE.weightMiB);
  }

  async museIdleSafe(numCtx: number) {
    if (!await this.museSafe(numCtx, true)) return false;
    const card = (await this.sample(true)).find(s => s.uuid === MUSE.uuid);
    return card?.util === 0 && !(await this.competingModels()).length;
  }

  async precheckAdmission(
    opts: GpuAdmissionOptions,
    inspectModel?: () => Promise<GpuModelState>,
  ): Promise<{ ok: boolean; reason?: string; details?: Record<string, unknown> }> {
    const gpuIndex = opts.gpuIndex ?? 1;
    const advisory = opts.museAnalysis === true;
    const maxBudgetMiB = advisory ? museBudget(opts.numCtx) : GPU_BUDGET_MIB[gpuIndex];
    const vramBudgetMiB = opts.vramBudgetMiB ?? maxBudgetMiB;
    const details: Record<string, unknown> = { gpuIndex, vramBudgetMiB };
    const block = (reason: string) => ({ ok: false, reason: 'gpu_resource_block:' + reason, details });
    if (advisory && (opts.competing11434Models !== undefined || opts.ggufPath !== undefined || gpuIndex !== 1 || opts.model !== MUSE.model || !inspectModel ||
        ![4096, 8192, 16384].includes(opts.numCtx ?? 0))) return block('invalid_muse_request');
    if (maxBudgetMiB === undefined || !Number.isFinite(vramBudgetMiB) || vramBudgetMiB <= 0 || vramBudgetMiB > maxBudgetMiB) {
      return block('invalid_vram_budget');
    }

    const [samples, host] = await Promise.all([
      this.sample(advisory).catch(() => []),
      this.hostHeadroom().catch((): HostHeadroom => ({ physicalFreeMiB: Number.NaN, commitProbeFailed: true })),
    ]);
    const gpu = samples.find((s) => s.index === gpuIndex);
    if (!gpu) return block('gpu_probe_unavailable');
    Object.assign(details, host, { usedMiB: gpu.usedMiB, freeVramMiB: gpu.totalMiB - gpu.usedMiB });
    if (host.commitProbeFailed || (process.platform === 'win32' && host.commitFreeMiB === undefined) ||
        (host.commitFreeMiB !== undefined && host.commitFreeMiB < MIN_WINDOWS_COMMIT_FREE_MIB)) {
      return block('windows_commit_headroom');
    }
    if (!Number.isFinite(host.physicalFreeMiB) || host.physicalFreeMiB < MIN_PHYSICAL_FREE_MIB) return block('physical_ram_headroom');

    const numCtx = opts.numCtx ?? 8192;
    if (!Number.isInteger(numCtx) || numCtx <= 0 || numCtx > 32768) return block('invalid_context');
    let modelState: GpuModelState;
    try {
      modelState = inspectModel ? await inspectModel() : opts;
    } catch {
      return block('model_residency_probe_unavailable');
    }
    if (!modelState || typeof modelState !== 'object') return block('model_residency_probe_unavailable');
    let weightMiB = 0;
    if (!modelState.alreadyResident) {
      if (opts.ggufPath) {
        const file = await fs.stat(opts.ggufPath).catch(() => undefined);
        if (!file?.isFile() || file.size <= 0) return block('gguf_size_unavailable');
        weightMiB = Math.ceil(file.size / MIB);
      }
      const knownWeight = opts.model && Object.prototype.hasOwnProperty.call(DEFAULT_WEIGHTS_MIB, opts.model)
        ? DEFAULT_WEIGHTS_MIB[opts.model] : undefined;
      const estimated = modelState.estimatedWeightMiB ?? knownWeight;
      if (estimated !== undefined && (!Number.isFinite(estimated) || estimated < 0)) return block('invalid_weight_estimate');
      weightMiB = Math.max(weightMiB, estimated ?? 0);
      if (opts.model && !weightMiB) return block('model_weight_unavailable');
    }

    let competing11434Models: string[];
    try { competing11434Models = opts.competing11434Models ?? await this.competingModels(); }
    catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      const terminal = msg.match(/no_retry:HTTP (401|403|429)\b/);
      if (terminal) return { ok: false, reason: 'ollama_no_retry:HTTP ' + terminal[1], details };
      return block('competing_11434_probe_unavailable');
    }
    // Conservative q8_0 allowance: 128 KiB/token standard; Qwen3.5/3.6/3.8 3:1 hybrid DeltaNet uses ~42 KiB/token + RS buffer.
    const kvDivisor = opts.model && /^qwen3\.[568]\b/i.test(opts.model) ? 24 : 8;
    const kvCacheMiB = Math.ceil(numCtx / kvDivisor);
    const residentCtx = modelState.alreadyResident ? modelState.residentCtx ?? 0 : 0;
    const incrementalKvMiB = Math.ceil(Math.max(0, numCtx - residentCtx) / kvDivisor);
    const runtimeMiB = residentCtx >= numCtx ? 0 : 512;
    const additionalMiB = weightMiB + incrementalKvMiB + runtimeMiB;
    const projectedMiB = gpu.usedMiB + additionalMiB;
    Object.assign(details, { weightMiB, kvCacheMiB, incrementalKvMiB, runtimeMiB, additionalMiB, projectedMiB, competing11434Models });
    if (advisory) {
      if (gpu.uuid !== MUSE.uuid || gpu.totalMiB !== 24576 || !gpu.name.includes('RTX 3090') ||
          !Number.isFinite(gpu.freeMiB) || gpu.freeMiB! < MUSE.reserveMiB ||
          gpu.freeMiB! + gpu.usedMiB > gpu.totalMiB) return block('muse_device');
      if (!(gpu.temperature > 0 && gpu.temperature <= 72) || gpu.util !== 0 ||
          competing11434Models.length || (!modelState.alreadyResident && gpu.usedMiB > 0)) return block('muse_busy');
      if (modelState.alreadyResident ? residentCtx !== numCtx || gpu.usedMiB < MUSE.weightMiB
        : weightMiB !== MUSE.weightMiB) return block('muse_residency');
      // NVIDIA reports driver-reserved memory separately. Subtract the reserve from actual free space.
      const effectiveMiB = Math.min(vramBudgetMiB, gpu.usedMiB + gpu.freeMiB! - MUSE.reserveMiB);
      Object.assign(details, { effectiveMiB, freeVramMiB: gpu.freeMiB });
      if (projectedMiB > effectiveMiB) return block('vram_headroom');
    }
    // The sampled usage already includes GPU allocations from :11434.
    if (projectedMiB > vramBudgetMiB || additionalMiB > gpu.totalMiB - gpu.usedMiB) {
      return block(competing11434Models.length ? 'vram_with_competing_11434' : 'vram_headroom');
    }
    return { ok: true, details };
  }

  protected async hostHeadroom(): Promise<HostHeadroom> {
    const physicalFreeMiB = Math.floor(freemem() / MIB);
    if (process.platform !== 'win32') return { physicalFreeMiB };
    try {
      const out = await execProbe('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command',
        '$m = Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory -ErrorAction Stop; [decimal]$m.CommitLimit - [decimal]$m.CommittedBytes',
      ], 5000);
      const bytes = Number(out.trim());
      if (out.trim() && Number.isFinite(bytes) && bytes >= 0) return { physicalFreeMiB, commitFreeMiB: Math.floor(bytes / MIB) };
    } catch { /* Fail closed on Windows when commit headroom cannot be verified. */ }
    return { physicalFreeMiB, commitProbeFailed: true };
  }

  private async competingModels(): Promise<string[]> {
    try {
      const response = await fetch('http://127.0.0.1:11434/api/ps', {
        signal: AbortSignal.timeout(2000), redirect: 'error',
      });
      if ([401, 403, 429].includes(response.status)) throw new Error('competing_11434_no_retry:HTTP ' + response.status);
      if (!response.ok) throw new Error('competing Ollama status unavailable');
      const data = await response.json() as { models?: { name?: string; model?: string; size_vram?: number }[] };
      if (!Array.isArray(data?.models)) throw new Error('invalid competing Ollama status');
      return data.models.filter((m: { size_vram?: number }) => m?.size_vram !== 0)
        .map((m: { name?: string; model?: string }) => m?.name || m?.model || '(unknown)');
    } catch (error) {
      if ((error as { cause?: { code?: string } })?.cause?.code === 'ECONNREFUSED') return [];
      throw error;
    }
  }

  /** Samples every intervalMs until stop() is called; returns peak used MiB per GPU index. */
  track(intervalMs = 2000): { stop: () => Promise<Record<string, number>> } {
    const peak: Record<string, number> = {}; let alive = true;
    const loop = async () => { while (alive) { for (const s of await this.sample()) peak[String(s.index)] = Math.max(peak[String(s.index)] || 0, s.usedMiB); await new Promise((r) => setTimeout(r, intervalMs)); } };
    const p = loop();
    return { stop: async () => { alive = false; await p; return peak; } };
  }
}
