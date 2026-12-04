"use strict";
var __decorate = (this && this.__decorate) || function (decorators, target, key, desc) {
    var c = arguments.length, r = c < 3 ? target : desc === null ? desc = Object.getOwnPropertyDescriptor(target, key) : desc, d;
    if (typeof Reflect === "object" && typeof Reflect.decorate === "function") r = Reflect.decorate(decorators, target, key, desc);
    else for (var i = decorators.length - 1; i >= 0; i--) if (d = decorators[i]) r = (c < 3 ? d(r) : c > 3 ? d(target, key, r) : d(target, key)) || r;
    return c > 3 && r && Object.defineProperty(target, key, r), r;
};
var __metadata = (this && this.__metadata) || function (k, v) {
    if (typeof Reflect === "object" && typeof Reflect.metadata === "function") return Reflect.metadata(k, v);
};
var __param = (this && this.__param) || function (paramIndex, decorator) {
    return function (target, key) { decorator(target, key, paramIndex); }
};
Object.defineProperty(exports, "__esModule", { value: true });
exports.OllamaProvider = void 0;
const common_1 = require("@nestjs/common");
const promises_1 = require("node:timers/promises");
const rb_config_service_1 = require("../config/rb-config.service");
const gpu_sampler_service_1 = require("../metrics/gpu-sampler.service");
class OllamaTerminalHttpError extends Error {
    constructor(status) { super('ollama_no_retry:HTTP ' + status); }
}
function gpuBlockError(reason) {
    const suffix = reason || 'admission_denied';
    return new Error(suffix.startsWith('gpu_resource_block:') ? suffix : 'gpu_resource_block:' + suffix);
}
const inferenceTails = new Map();
const normalizeModel = (name) => name.split('/').pop()?.includes(':') ? name : name + ':latest';
const normalizeUrl = (baseUrl) => baseUrl.replace(/\/+$/, '');
async function serializeInference(keys, infer) {
    const ready = Promise.all(keys.map((key) => inferenceTails.get(key)));
    let release;
    const tail = new Promise((resolve) => { release = resolve; });
    for (const key of keys)
        inferenceTails.set(key, tail);
    try {
        await ready;
        return await infer();
    }
    finally {
        for (const key of keys)
            if (inferenceTails.get(key) === tail)
                inferenceTails.delete(key);
        release();
    }
}
let OllamaProvider = class OllamaProvider {
    gpu;
    cfg;
    terminalRequests = new WeakMap();
    constructor(gpu, cfg) {
        this.gpu = gpu;
        this.cfg = cfg;
    }
    async chat(msgs, o) {
        const t0 = Date.now();
        try {
            const baseUrl = normalizeUrl(o.baseUrl);
            const url = new URL(baseUrl);
            const isLoopback = ['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname);
            const mappedGpu = this.findGpu(baseUrl, isLoopback ? url.port : '');
            const gpuIndex = mappedGpu ?? o.gpuIndex;
            const keys = ['url:' + baseUrl];
            if (gpuIndex !== undefined)
                keys.push('gpu:' + gpuIndex);
            return await serializeInference(keys, async () => {
                // BranchesService passes the same messages to a fallback model on the same endpoint.
                const terminal = this.terminalRequests.get(msgs)?.get(baseUrl);
                if (terminal)
                    throw terminal;
                const remaining = (o.deadline ?? Infinity) - Date.now();
                if (remaining <= 0)
                    throw new Error('run_budget_exceeded');
                const ctl = new AbortController();
                const timer = setTimeout(() => ctl.abort(), Math.min(o.timeoutMs ?? 300_000, remaining));
                try {
                    const defaultEnforce = Boolean(this.gpu) && isLoopback && (url.port === '11437' || url.port === '11438');
                    const enforce = o.enforceGpuAdmission ?? (process.env.RB_GPU_PRECHECK === '0' ? false : (process.env.RB_GPU_PRECHECK === '1' || defaultEnforce));
                    if (enforce && gpuIndex === undefined)
                        throw new Error('gpu_resource_block:gpu_mapping_unavailable');
                    if (enforce && mappedGpu !== undefined && o.gpuIndex !== undefined && o.gpuIndex !== mappedGpu) {
                        throw new Error('gpu_resource_block:gpu_mapping_conflict');
                    }
                    const requested = normalizeModel(o.model);
                    const target = (model) => normalizeModel(model.name) === requested;
                    let snapshot;
                    const inspect = () => snapshot ??= this.residentModels(baseUrl, ctl.signal);
                    if (enforce) {
                        const result = await this.admission(baseUrl, gpuIndex, o, inspect, ctl.signal);
                        const noRetry = result.reason?.match(/^ollama_no_retry:HTTP (401|403|429)$/);
                        if (noRetry)
                            throw new OllamaTerminalHttpError(Number(noRetry[1]));
                        // Reclaim a stale model on this listener only when the local VRAM check is the blocker.
                        if (!result.ok && !(result.reason === 'gpu_resource_block:vram_headroom' && snapshot &&
                            (await snapshot).some((model) => !target(model)))) {
                            throw gpuBlockError(result.reason);
                        }
                    }
                    const stale = (await inspect()).filter((model) => !target(model));
                    if (stale.length) {
                        for (const { name } of stale)
                            await this.request(baseUrl, '/api/generate', ctl.signal, { model: name, keep_alive: 0 });
                        const remaining = await this.verifyUnload(baseUrl, target, ctl.signal);
                        if (enforce) {
                            const result = await this.admission(baseUrl, gpuIndex, o, () => Promise.resolve(remaining), ctl.signal);
                            const noRetry = result.reason?.match(/^ollama_no_retry:HTTP (401|403|429)$/);
                            if (noRetry)
                                throw new OllamaTerminalHttpError(Number(noRetry[1]));
                            if (!result.ok)
                                throw gpuBlockError(result.reason);
                        }
                    }
                    ctl.signal.throwIfAborted();
                    const body = {
                        model: o.model, messages: msgs, stream: false, think: false, keep_alive: o.keepAlive ?? '10m',
                        options: { temperature: o.temperature, top_p: o.topP ?? 0.9, num_ctx: o.numCtx ?? 8192 },
                    };
                    if (o.json)
                        body.format = o.json === true ? 'json' : o.json;
                    const j = await this.request(baseUrl, '/api/chat', ctl.signal, body);
                    return {
                        provider: 'ollama', model: o.model, content: j?.message?.content ?? '', latencyMs: Date.now() - t0, ok: true,
                        usage: { promptTokens: j?.prompt_eval_count ?? 0, completionTokens: j?.eval_count ?? 0, estimated: false },
                        ...(typeof j?.load_duration === 'number' ? { loadDurationMs: j.load_duration / 1e6 } : {}),
                    };
                }
                catch (error) {
                    if (error instanceof OllamaTerminalHttpError) {
                        const endpoints = this.terminalRequests.get(msgs) ?? new Map();
                        endpoints.set(baseUrl, error);
                        this.terminalRequests.set(msgs, endpoints);
                    }
                    throw error;
                }
                finally {
                    clearTimeout(timer);
                }
            });
        }
        catch (e) {
            return { provider: 'ollama', model: o.model, content: '', latencyMs: Date.now() - t0, ok: false,
                error: e instanceof Error ? e.message : String(e), usage: { promptTokens: 0, completionTokens: 0, estimated: true } };
        }
    }
    findGpu(baseUrl, loopbackPort) {
        if (loopbackPort === '11437')
            return 0;
        if (loopbackPort === '11438')
            return 1;
        const agents = this.cfg?.cfg.agents;
        if (agents?.positive.baseUrl && normalizeUrl(agents.positive.baseUrl) === baseUrl)
            return 0;
        if (agents?.neutral.baseUrl && normalizeUrl(agents.neutral.baseUrl) === baseUrl)
            return 1;
        return undefined;
    }
    async admission(baseUrl, gpuIndex, o, inspect, signal) {
        const gpu = this.gpu ?? new gpu_sampler_service_1.GpuSamplerService();
        const agents = this.cfg?.cfg.agents;
        const agent = gpuIndex === 0 ? agents?.positive : agents?.neutral;
        const requested = normalizeModel(o.model);
        let terminal;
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
                        !Object.prototype.hasOwnProperty.call(gpu_sampler_service_1.DEFAULT_WEIGHTS_MIB, o.model)) {
                        const tags = await this.request(baseUrl, '/api/tags', signal);
                        const entry = Array.isArray(tags?.models) ? tags.models.find((model) => {
                            const name = model?.name || model?.model;
                            return typeof name === 'string' && normalizeModel(name) === requested;
                        }) : undefined;
                        if (typeof entry?.size === 'number' && entry.size > 0)
                            estimatedWeightMiB = Math.ceil(entry.size / (1024 ** 2));
                    }
                    return { alreadyResident, estimatedWeightMiB, residentCtx: resident?.gpuContext };
                }
                catch (error) {
                    if (error instanceof OllamaTerminalHttpError)
                        terminal = error;
                    throw error;
                }
            });
            if (terminal)
                return { ok: false, reason: terminal.message };
            if (!result.ok && result.reason && !result.reason.startsWith('gpu_resource_block:') &&
                !result.reason.startsWith('ollama_no_retry:')) {
                return { ...result, reason: 'gpu_resource_block:' + result.reason };
            }
            return result;
        }
        catch (error) {
            if (terminal)
                return { ok: false, reason: terminal.message };
            const message = error instanceof Error ? error.message : String(error);
            const noRetry = message.match(/^ollama_no_retry:HTTP (401|403|429)$/);
            if (noRetry)
                return { ok: false, reason: 'ollama_no_retry:HTTP ' + noRetry[1] };
            return { ok: false, reason: 'gpu_resource_block:admission_probe_failed' };
        }
    }
    async verifyUnload(baseUrl, isTarget, signal) {
        // Ollama acknowledges expiration before the runner leaves the scheduler's loaded set.
        for (let attempt = 0; attempt < 6; attempt++) {
            if (attempt)
                await (0, promises_1.setTimeout)(100, undefined, { signal });
            const remaining = await this.residentModels(baseUrl, signal);
            if (remaining.every(isTarget))
                return remaining;
        }
        throw new Error('ollama_unload_unverified');
    }
    async residentModels(baseUrl, signal) {
        const data = await this.request(baseUrl, '/api/ps', signal);
        if (!Array.isArray(data?.models))
            throw new Error('ollama_residency_unavailable');
        return data.models.map((model) => {
            const name = model?.name || model?.model;
            if (typeof name !== 'string' || !name)
                throw new Error('ollama_residency_unavailable');
            const context = model.context_length;
            const gpuContext = (model.size_vram ?? 0) > 0 && typeof context === 'number' && Number.isInteger(context) && context > 0
                ? context : undefined;
            return { name, gpuContext };
        });
    }
    async request(baseUrl, endpoint, signal, body) {
        const r = await fetch(baseUrl + endpoint, {
            signal, redirect: 'error',
            ...(body && { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) }),
        });
        if ([401, 403, 429].includes(r.status))
            throw new OllamaTerminalHttpError(r.status);
        const json = await r.json();
        if (!r.ok)
            throw new Error(json?.error || 'HTTP ' + r.status);
        return json;
    }
    async ps(baseUrl) {
        try {
            return await this.request(normalizeUrl(baseUrl), '/api/ps', AbortSignal.timeout(2000));
        }
        catch (e) {
            return { error: e instanceof Error ? e.message : String(e) };
        }
    }
};
exports.OllamaProvider = OllamaProvider;
exports.OllamaProvider = OllamaProvider = __decorate([
    (0, common_1.Injectable)(),
    __param(0, (0, common_1.Optional)()),
    __param(1, (0, common_1.Optional)()),
    __metadata("design:paramtypes", [gpu_sampler_service_1.GpuSamplerService, rb_config_service_1.RbConfigService])
], OllamaProvider);
//# sourceMappingURL=ollama.provider.js.map