import { Injectable, Optional } from '@nestjs/common';
import { setTimeout as wait } from 'node:timers/promises';
import { LlmResult } from '../contracts/types';
import { RbConfigService } from '../config/rb-config.service';
import type { RunCancellation } from '../loop/self-fix-loop.service';
import { DEFAULT_WEIGHTS_MIB, GpuAdmissionOptions, GpuSamplerService } from '../metrics/gpu-sampler.service';
import { classifyFailureTaxonomy, extractAuthOrRateStatus } from '../policy/api-task-classifier';
import { resolveSafeOllamaCtx } from '../reasoning/gpu-readiness-probe';

export function classifyProviderError(error?: string):
  'provider_auth_denied' | 'provider_rate_limited' | 'gpu_resource_block' | 'model_timeout' |
  'run_budget_exceeded' | 'run_cancelled' | 'provider_unavailable' | undefined {
  if (!error) return undefined;
  const status = extractAuthOrRateStatus(error);
  if (status === 429) return 'provider_rate_limited';
  if (status) return 'provider_auth_denied';
  const { category } = classifyFailureTaxonomy(error);
  if (category === 'budget_exceeded') return 'run_budget_exceeded';
  if (category === 'provider_auth_denied' || category === 'provider_rate_limited' || category === 'gpu_resource_block') return category;
  if (/\b(?:model_timeout|codex_(?:exec|gate)_timeout|timeout(?:error)?|timed[ _-]out|ETIMEDOUT)\b/i.test(error)) return 'model_timeout';
  if (/\b(?:run_cancel_requested|run_cancelled|cancelled|canceled|aborted|AbortError)\b/i.test(error)) return 'run_cancelled';
  return 'provider_unavailable';
}

export interface ChatMsg { role: 'system' | 'user' | 'assistant'; content: string }

export interface OllamaOpts extends GpuAdmissionOptions {
  baseUrl: string; model: string; temperature: number; topP?: number;
  json?: boolean | Record<string, unknown>; timeoutMs?: number; keepAlive?: string; enforceGpuAdmission?: boolean; deadline?: number;
  control?: RunCancellation;
}

export interface OllamaLlmResult extends LlmResult { loadDurationMs?: number }

interface OllamaResponse {
  message?: { content?: string };
  prompt_eval_count?: number;
  eval_count?: number;
  load_duration?: number;
  models?: { model?: string; name?: string; size?: number; size_vram?: number; context_length?: number }[];
  error?: string;
}

interface ResidentModel { name: string; gpuContext?: number }

class OllamaTerminalHttpError extends Error {
  constructor(status: number) { super('ollama_no_retry:HTTP ' + status); }
}

function gpuBlockError(reason?: string): Error {
  const suffix = reason || 'admission_denied';
  return new Error(suffix.startsWith('gpu_resource_block:') ? suffix : 'gpu_resource_block:' + suffix);
}

const inferenceTails = new Map<string, Promise<void>>();
const normalizeModel = (name: string) => name.split('/').pop()?.includes(':') ? name : name + ':latest';
const normalizeUrl = (baseUrl: string) => baseUrl.replace(/\/+$/, '');

async function serializeInference<T>(keys: string[], infer: () => Promise<T>): Promise<T> {
  const ready = Promise.all(keys.map((key) => inferenceTails.get(key)));
  let release!: () => void;
  const tail = new Promise<void>((resolve) => { release = resolve; });
  for (const key of keys) inferenceTails.set(key, tail);
  try {
    await ready;
    return await infer();
  } finally {
    for (const key of keys) if (inferenceTails.get(key) === tail) inferenceTails.delete(key);
    release();
  }
}

@Injectable()
export class OllamaProvider {
  private readonly terminalRequests = new WeakMap<ChatMsg[], Map<string, OllamaTerminalHttpError>>();

  constructor(@Optional() private readonly gpu?: GpuSamplerService, @Optional() private readonly cfg?: RbConfigService) {}

  async chat(msgs: ChatMsg[], o: OllamaOpts): Promise<OllamaLlmResult> {
    const t0 = Date.now();
    try {
      if ((o.deadline ?? Infinity) - Date.now() <= 0) throw new Error('run_budget_exceeded');
      const parentSignal = o.control?.signal;
      if (parentSignal?.aborted) throw new Error('run_cancelled');
      const baseUrl = normalizeUrl(o.baseUrl);
      const url = new URL(baseUrl);
      const isLoopback = ['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname);
      const mappedGpu = this.findGpu(baseUrl, isLoopback ? url.port : '');
      const gpuIndex = mappedGpu ?? o.gpuIndex;
      const keys = ['url:' + baseUrl];
      if (gpuIndex !== undefined) keys.push('gpu:' + gpuIndex);

      return await serializeInference(keys, async () => {
        const remaining = (o.deadline ?? Infinity) - Date.now();
        if (remaining <= 0) throw new Error('run_budget_exceeded');
        if (parentSignal?.aborted) throw new Error('run_cancelled');
        // BranchesService passes the same messages to a fallback model on the same endpoint.
        const terminal = this.terminalRequests.get(msgs)?.get(baseUrl);
        if (terminal) throw terminal;
        const ctl = new AbortController();
        const timeoutMs = o.timeoutMs ?? 300_000;
        const deadlineAbort = remaining <= timeoutMs;
        let timedOut = false;
        const timer = setTimeout(() => {
          timedOut = true;
          ctl.abort();
        }, Math.min(timeoutMs, remaining));
        const onAbort = () => {
          clearTimeout(timer);
          ctl.abort();
        };
        parentSignal?.addEventListener('abort', onAbort, { once: true });
        const post = async (endpoint: string, body: Record<string, unknown>) => {
          ctl.signal.throwIfAborted();
          // Retain the serialization owner until the client-side request settles.
          try {
            const result = await this.request(baseUrl, endpoint, ctl.signal, body);
            ctl.signal.throwIfAborted();
            return result;
          }
          catch (error) {
            if (o.control && !(error instanceof OllamaTerminalHttpError)) o.control.cleanupUnverified = true;
            throw error;
          }
        };
        try {
          const defaultEnforce = Boolean(this.gpu) && isLoopback && (url.port === '11437' || url.port === '11438');
          const enforce = o.enforceGpuAdmission ?? (
            process.env.RB_GPU_PRECHECK === '0' ? false : (process.env.RB_GPU_PRECHECK === '1' || defaultEnforce)
          );
          if (enforce && gpuIndex === undefined) throw new Error('gpu_resource_block:gpu_mapping_unavailable');
          if (enforce && mappedGpu !== undefined && o.gpuIndex !== undefined && o.gpuIndex !== mappedGpu) {
            throw new Error('gpu_resource_block:gpu_mapping_conflict');
          }

          const effectiveNumCtx = isLoopback && url.port === '11438'
            ? resolveSafeOllamaCtx(baseUrl, o.numCtx ?? 8192)
            : (o.numCtx ?? 8192);
          const effectiveOpts: OllamaOpts = { ...o, numCtx: effectiveNumCtx };
          const requested = normalizeModel(o.model);
          const target = (model: ResidentModel) => normalizeModel(model.name) === requested;
          let snapshot: Promise<ResidentModel[]> | undefined;
          const inspect = () => snapshot ??= this.residentModels(baseUrl, ctl.signal);
          if (enforce) {
            const result = await this.admission(baseUrl, gpuIndex!, effectiveOpts, inspect, ctl.signal);
            const noRetry = result.reason?.match(/^ollama_no_retry:HTTP (401|403|429)$/);
            if (noRetry) throw new OllamaTerminalHttpError(Number(noRetry[1]));
            // Reclaim a stale model on this listener only when the local VRAM check is the blocker.
            if (!result.ok && !(result.reason === 'gpu_resource_block:vram_headroom' && snapshot &&
                (await snapshot).some((model) => !target(model)))) {
              throw gpuBlockError(result.reason);
            }
          }

          const stale = (await inspect()).filter((model) => !target(model));
          if (stale.length) {
            for (const { name } of stale) await post('/api/generate', { model: name, keep_alive: 0 });
            const remaining = await this.verifyUnload(baseUrl, target, ctl.signal);
            if (enforce) {
              const result = await this.admission(baseUrl, gpuIndex!, effectiveOpts, () => Promise.resolve(remaining), ctl.signal);
              const noRetry = result.reason?.match(/^ollama_no_retry:HTTP (401|403|429)$/);
              if (noRetry) throw new OllamaTerminalHttpError(Number(noRetry[1]));
              if (!result.ok) throw gpuBlockError(result.reason);
            }
          }
          ctl.signal.throwIfAborted();

          const body: Record<string, unknown> = {
            model: o.model, messages: msgs, stream: false, think: false, keep_alive: o.keepAlive ?? '10m',
            options: { temperature: o.temperature, top_p: o.topP ?? 0.9, num_ctx: effectiveNumCtx },
          };
          if (o.json) body.format = o.json === true ? 'json' : o.json;
          const j = await post('/api/chat', body);
          return {
            provider: 'ollama', model: o.model, content: j?.message?.content ?? '', latencyMs: Date.now() - t0, ok: true,
            usage: { promptTokens: j?.prompt_eval_count ?? 0, completionTokens: j?.eval_count ?? 0, estimated: false },
            ...(typeof j?.load_duration === 'number' ? { loadDurationMs: j.load_duration / 1e6 } : {}),
          };
        } catch (error) {
          if (error instanceof OllamaTerminalHttpError) {
            const endpoints = this.terminalRequests.get(msgs) ?? new Map();
            endpoints.set(baseUrl, error);
            this.terminalRequests.set(msgs, endpoints);
          } else {
            if (timedOut) throw new Error(deadlineAbort ? 'run_budget_exceeded' : 'model_timeout');
            if (parentSignal?.aborted) throw new Error('run_cancelled');
          }
          throw error;
        } finally {
          clearTimeout(timer);
          parentSignal?.removeEventListener('abort', onAbort);
        }
      });
    } catch (e) {
      return { provider: 'ollama', model: o.model, content: '', latencyMs: Date.now() - t0, ok: false,
        error: e instanceof Error ? e.message : String(e), usage: { promptTokens: 0, completionTokens: 0, estimated: true } };
    }
  }

  private findGpu(baseUrl: string, loopbackPort: string): number | undefined {
    if (loopbackPort === '11437') return 0;
    if (loopbackPort === '11438') return 1;
    const agents = this.cfg?.cfg.agents;
    if (agents?.positive.baseUrl && normalizeUrl(agents.positive.baseUrl) === baseUrl) return 0;
    if (agents?.neutral.baseUrl && normalizeUrl(agents.neutral.baseUrl) === baseUrl) return 1;
    return undefined;
  }

  private async admission(baseUrl: string, gpuIndex: number, o: OllamaOpts, inspect: () => Promise<ResidentModel[]>, signal: AbortSignal) {
    const gpu = this.gpu ?? new GpuSamplerService();
    const agents = this.cfg?.cfg.agents;
    const agent = gpuIndex === 0 ? agents?.positive : agents?.neutral;
    const requested = normalizeModel(o.model);
    let terminal: OllamaTerminalHttpError | undefined;
    try {
      const result = await gpu.precheckAdmission({
        gpuIndex, vramBudgetMiB: o.vramBudgetMiB ?? agent?.vramBudgetMiB, model: o.model,
        numCtx: o.numCtx, competing11434Models: o.competing11434Models, ggufPath: o.ggufPath,
      }, async () => {
        try {
          const resident = (await inspect()).find(({ name }) => normalizeModel(name) === requested);
          const alreadyResident = resident !== undefined;
          let estimatedWeightMiB = o.estimatedWeightMiB;
          if (!alreadyResident && estimatedWeightMiB === undefined && !o.ggufPath &&
              !Object.prototype.hasOwnProperty.call(DEFAULT_WEIGHTS_MIB, o.model)) {
            const tags = await this.request(baseUrl, '/api/tags', signal);
            const entry = Array.isArray(tags?.models) ? tags.models.find((model) => {
              const name = model?.name || model?.model;
              return typeof name === 'string' && normalizeModel(name) === requested;
            }) : undefined;
            if (typeof entry?.size === 'number' && entry.size > 0) estimatedWeightMiB = Math.ceil(entry.size / (1024 ** 2));
          }
          return { alreadyResident, estimatedWeightMiB, residentCtx: resident?.gpuContext };
        } catch (error) {
          if (error instanceof OllamaTerminalHttpError) terminal = error;
          throw error;
        }
      });
      if (terminal) return { ok: false, reason: terminal.message };
      if (!result.ok && result.reason && !result.reason.startsWith('gpu_resource_block:') &&
          !result.reason.startsWith('ollama_no_retry:')) {
        return { ...result, reason: 'gpu_resource_block:' + result.reason };
      }
      return result;
    } catch (error) {
      if (terminal) return { ok: false, reason: terminal.message };
      const message = error instanceof Error ? error.message : String(error);
      const noRetry = message.match(/^ollama_no_retry:HTTP (401|403|429)$/);
      if (noRetry) return { ok: false, reason: 'ollama_no_retry:HTTP ' + noRetry[1] };
      return { ok: false, reason: 'gpu_resource_block:admission_probe_failed' };
    }
  }

  private async verifyUnload(baseUrl: string, isTarget: (model: ResidentModel) => boolean, signal: AbortSignal) {
    // Ollama acknowledges expiration before the runner leaves the scheduler's loaded set.
    for (let attempt = 0; attempt < 6; attempt++) {
      if (attempt) await wait(100, undefined, { signal });
      const remaining = await this.residentModels(baseUrl, signal);
      if (remaining.every(isTarget)) return remaining;
    }
    throw new Error('ollama_unload_unverified');
  }

  private async residentModels(baseUrl: string, signal: AbortSignal): Promise<ResidentModel[]> {
    const data = await this.request(baseUrl, '/api/ps', signal);
    if (!Array.isArray(data?.models)) throw new Error('ollama_residency_unavailable');
    return data.models.map((model) => {
      const name = model?.name || model?.model;
      if (typeof name !== 'string' || !name) throw new Error('ollama_residency_unavailable');
      const context = model.context_length;
      const gpuContext = (model.size_vram ?? 0) > 0 && typeof context === 'number' && Number.isInteger(context) && context > 0
        ? context : undefined;
      return { name, gpuContext };
    });
  }

  private async request(baseUrl: string, endpoint: string, signal: AbortSignal, body?: Record<string, unknown>): Promise<OllamaResponse> {
    const r = await fetch(baseUrl + endpoint, {
      signal, redirect: 'error',
      ...(body && { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) }),
    });
    if ([401, 403, 429].includes(r.status)) throw new OllamaTerminalHttpError(r.status);
    const json = await r.json() as OllamaResponse;
    if (!r.ok) throw new Error(json?.error || 'HTTP ' + r.status);
    return json;
  }

  async ps(baseUrl: string): Promise<unknown> {
    try { return await this.request(normalizeUrl(baseUrl), '/api/ps', AbortSignal.timeout(2000)); }
    catch (e) { return { error: e instanceof Error ? e.message : String(e) }; }
  }
}
