"use strict";
var __createBinding = (this && this.__createBinding) || (Object.create ? (function(o, m, k, k2) {
    if (k2 === undefined) k2 = k;
    var desc = Object.getOwnPropertyDescriptor(m, k);
    if (!desc || ("get" in desc ? !m.__esModule : desc.writable || desc.configurable)) {
      desc = { enumerable: true, get: function() { return m[k]; } };
    }
    Object.defineProperty(o, k2, desc);
}) : (function(o, m, k, k2) {
    if (k2 === undefined) k2 = k;
    o[k2] = m[k];
}));
var __setModuleDefault = (this && this.__setModuleDefault) || (Object.create ? (function(o, v) {
    Object.defineProperty(o, "default", { enumerable: true, value: v });
}) : function(o, v) {
    o["default"] = v;
});
var __decorate = (this && this.__decorate) || function (decorators, target, key, desc) {
    var c = arguments.length, r = c < 3 ? target : desc === null ? desc = Object.getOwnPropertyDescriptor(target, key) : desc, d;
    if (typeof Reflect === "object" && typeof Reflect.decorate === "function") r = Reflect.decorate(decorators, target, key, desc);
    else for (var i = decorators.length - 1; i >= 0; i--) if (d = decorators[i]) r = (c < 3 ? d(r) : c > 3 ? d(target, key, r) : d(target, key)) || r;
    return c > 3 && r && Object.defineProperty(target, key, r), r;
};
var __importStar = (this && this.__importStar) || (function () {
    var ownKeys = function(o) {
        ownKeys = Object.getOwnPropertyNames || function (o) {
            var ar = [];
            for (var k in o) if (Object.prototype.hasOwnProperty.call(o, k)) ar[ar.length] = k;
            return ar;
        };
        return ownKeys(o);
    };
    return function (mod) {
        if (mod && mod.__esModule) return mod;
        var result = {};
        if (mod != null) for (var k = ownKeys(mod), i = 0; i < k.length; i++) if (k[i] !== "default") __createBinding(result, mod, k[i]);
        __setModuleDefault(result, mod);
        return result;
    };
})();
var __metadata = (this && this.__metadata) || function (k, v) {
    if (typeof Reflect === "object" && typeof Reflect.metadata === "function") return Reflect.metadata(k, v);
};
var __param = (this && this.__param) || function (paramIndex, decorator) {
    return function (target, key) { decorator(target, key, paramIndex); }
};
var GpuSamplerService_1;
Object.defineProperty(exports, "__esModule", { value: true });
exports.GpuSamplerService = exports.DEFAULT_WEIGHTS_MIB = void 0;
const common_1 = require("@nestjs/common");
const child_process_1 = require("child_process");
const fs = __importStar(require("fs/promises"));
const os_1 = require("os");
const metrics_service_1 = require("./metrics.service");
const MIB = 1024 ** 2;
const GPU_BUDGET_MIB = { 0: 9500, 1: 18000 };
const WARNING_MIB = { 0: 10500, 1: 22000 };
const MIN_PHYSICAL_FREE_MIB = 4096;
const MIN_WINDOWS_COMMIT_FREE_MIB = 8192;
// Measured default weights, rounded up. Custom models require size metadata or a GGUF path.
exports.DEFAULT_WEIGHTS_MIB = {
    'qwen3.5:9b': 6000,
    'hermes4:14b-q5': 11000,
    'hermes4:14b-q5-64k': 11000,
    'qwen3.8-27b-coding:ud-q4_k_m': 14850,
    'qwen3.6-27b-coding:q4_k_m': 15400,
};
function execProbe(bin, args, timeout) {
    return new Promise((resolve, reject) => {
        (0, child_process_1.execFile)(bin, args, { windowsHide: true, timeout }, (err, out) => {
            if (err)
                reject(err);
            else
                resolve(out);
        });
    });
}
let GpuSamplerService = GpuSamplerService_1 = class GpuSamplerService {
    metrics;
    smiBin;
    warned = new Set();
    constructor(metrics, smiBin = 'nvidia-smi') {
        this.metrics = metrics;
        this.smiBin = smiBin;
    }
    static parse(csv) {
        const samples = [];
        for (const line of csv.split(/\r?\n/)) {
            const columns = line.split(',').map((field) => field.trim());
            if (columns.length !== 5 && columns.length !== 7)
                continue;
            const [i, name, u, t, g, temperature, power] = columns;
            const [index, usedMiB, totalMiB] = [i, u, t].map((value) => value ? Number(value) : NaN);
            if (!name || !Number.isInteger(index) || index < 0 || !Number.isFinite(usedMiB) ||
                !Number.isFinite(totalMiB) || usedMiB < 0 || totalMiB <= 0 || usedMiB > totalMiB)
                continue;
            const meter = (value) => Number.isFinite(Number(value)) ? Number(value) : 0;
            samples.push({ index, name, usedMiB, totalMiB, util: meter(g), temperature: meter(temperature), power: meter(power) });
        }
        return samples;
    }
    async sample() {
        let out;
        try {
            out = await execProbe(this.smiBin, [
                '--query-gpu=index,name,memory.used,memory.total,utilization.gpu,temperature.gpu,power.draw',
                '--format=csv,noheader,nounits',
            ], 10_000);
        }
        catch {
            return [];
        }
        const samples = GpuSamplerService_1.parse(out);
        this.checkThresholds(samples);
        return samples;
    }
    checkThresholds(samples) {
        for (const { index, usedMiB } of samples) {
            const thresholdMiB = WARNING_MIB[index];
            if (thresholdMiB === undefined)
                continue;
            if (usedMiB <= thresholdMiB)
                this.warned.delete(index);
            else if (!this.warned.has(index)) {
                this.warned.add(index);
                try {
                    this.metrics?.emit({ runId: 'system', type: 'gpu', data: { warn: true, index, usedMiB, thresholdMiB } });
                }
                catch { /* Telemetry I/O must not invalidate the GPU reading. */ }
            }
        }
    }
    async precheckAdmission(opts, inspectModel) {
        const gpuIndex = opts.gpuIndex ?? 1;
        const maxBudgetMiB = GPU_BUDGET_MIB[gpuIndex];
        const vramBudgetMiB = opts.vramBudgetMiB ?? maxBudgetMiB;
        const details = { gpuIndex, vramBudgetMiB };
        const block = (reason) => ({ ok: false, reason: 'gpu_resource_block:' + reason, details });
        if (maxBudgetMiB === undefined || !Number.isFinite(vramBudgetMiB) || vramBudgetMiB <= 0 || vramBudgetMiB > maxBudgetMiB) {
            return block('invalid_vram_budget');
        }
        const [samples, host] = await Promise.all([
            this.sample().catch(() => []),
            this.hostHeadroom().catch(() => ({ physicalFreeMiB: Number.NaN, commitProbeFailed: true })),
        ]);
        const gpu = samples.find((s) => s.index === gpuIndex);
        if (!gpu)
            return block('gpu_probe_unavailable');
        Object.assign(details, host, { usedMiB: gpu.usedMiB, freeVramMiB: gpu.totalMiB - gpu.usedMiB });
        if (host.commitProbeFailed || (process.platform === 'win32' && host.commitFreeMiB === undefined) ||
            (host.commitFreeMiB !== undefined && host.commitFreeMiB < MIN_WINDOWS_COMMIT_FREE_MIB)) {
            return block('windows_commit_headroom');
        }
        if (!Number.isFinite(host.physicalFreeMiB) || host.physicalFreeMiB < MIN_PHYSICAL_FREE_MIB)
            return block('physical_ram_headroom');
        const numCtx = opts.numCtx ?? 8192;
        if (!Number.isInteger(numCtx) || numCtx <= 0 || numCtx > 32768)
            return block('invalid_context');
        let modelState;
        try {
            modelState = inspectModel ? await inspectModel() : opts;
        }
        catch {
            return block('model_residency_probe_unavailable');
        }
        if (!modelState || typeof modelState !== 'object')
            return block('model_residency_probe_unavailable');
        let weightMiB = 0;
        if (!modelState.alreadyResident) {
            if (opts.ggufPath) {
                const file = await fs.stat(opts.ggufPath).catch(() => undefined);
                if (!file?.isFile() || file.size <= 0)
                    return block('gguf_size_unavailable');
                weightMiB = Math.ceil(file.size / MIB);
            }
            const knownWeight = opts.model && Object.prototype.hasOwnProperty.call(exports.DEFAULT_WEIGHTS_MIB, opts.model)
                ? exports.DEFAULT_WEIGHTS_MIB[opts.model] : undefined;
            const estimated = modelState.estimatedWeightMiB ?? knownWeight;
            if (estimated !== undefined && (!Number.isFinite(estimated) || estimated < 0))
                return block('invalid_weight_estimate');
            weightMiB = Math.max(weightMiB, estimated ?? 0);
            if (opts.model && !weightMiB)
                return block('model_weight_unavailable');
        }
        let competing11434Models;
        try {
            competing11434Models = opts.competing11434Models ?? await this.competingModels();
        }
        catch (err) {
            const msg = err instanceof Error ? err.message : String(err);
            const terminal = msg.match(/no_retry:HTTP (401|403|429)\b/);
            if (terminal)
                return { ok: false, reason: 'ollama_no_retry:HTTP ' + terminal[1], details };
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
        // The sampled usage already includes GPU allocations from :11434.
        if (projectedMiB > vramBudgetMiB || additionalMiB > gpu.totalMiB - gpu.usedMiB) {
            return block(competing11434Models.length ? 'vram_with_competing_11434' : 'vram_headroom');
        }
        return { ok: true, details };
    }
    async hostHeadroom() {
        const physicalFreeMiB = Math.floor((0, os_1.freemem)() / MIB);
        if (process.platform !== 'win32')
            return { physicalFreeMiB };
        try {
            const out = await execProbe('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command',
                '$m = Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory -ErrorAction Stop; [decimal]$m.CommitLimit - [decimal]$m.CommittedBytes',
            ], 5000);
            const bytes = Number(out.trim());
            if (out.trim() && Number.isFinite(bytes) && bytes >= 0)
                return { physicalFreeMiB, commitFreeMiB: Math.floor(bytes / MIB) };
        }
        catch { /* Fail closed on Windows when commit headroom cannot be verified. */ }
        return { physicalFreeMiB, commitProbeFailed: true };
    }
    async competingModels() {
        try {
            const response = await fetch('http://127.0.0.1:11434/api/ps', {
                signal: AbortSignal.timeout(2000), redirect: 'error',
            });
            if ([401, 403, 429].includes(response.status))
                throw new Error('competing_11434_no_retry:HTTP ' + response.status);
            if (!response.ok)
                throw new Error('competing Ollama status unavailable');
            const data = await response.json();
            if (!Array.isArray(data?.models))
                throw new Error('invalid competing Ollama status');
            return data.models.filter((m) => m?.size_vram !== 0)
                .map((m) => m?.name || m?.model || '(unknown)');
        }
        catch (error) {
            if (error?.cause?.code === 'ECONNREFUSED')
                return [];
            throw error;
        }
    }
    /** Samples every intervalMs until stop() is called; returns peak used MiB per GPU index. */
    track(intervalMs = 2000) {
        const peak = {};
        let alive = true;
        const loop = async () => { while (alive) {
            for (const s of await this.sample())
                peak[String(s.index)] = Math.max(peak[String(s.index)] || 0, s.usedMiB);
            await new Promise((r) => setTimeout(r, intervalMs));
        } };
        const p = loop();
        return { stop: async () => { alive = false; await p; return peak; } };
    }
};
exports.GpuSamplerService = GpuSamplerService;
exports.GpuSamplerService = GpuSamplerService = GpuSamplerService_1 = __decorate([
    (0, common_1.Injectable)(),
    __param(0, (0, common_1.Optional)()),
    __param(0, (0, common_1.Inject)(metrics_service_1.MetricsService)),
    __param(1, (0, common_1.Optional)()),
    __param(1, (0, common_1.Inject)('RB_NVIDIA_SMI_BIN')),
    __metadata("design:paramtypes", [Object, String])
], GpuSamplerService);
//# sourceMappingURL=gpu-sampler.service.js.map