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
Object.defineProperty(exports, "__esModule", { value: true });
exports.TasksService = void 0;
const common_1 = require("@nestjs/common");
const crypto_1 = require("crypto");
const fs = __importStar(require("fs"));
const self_fix_loop_service_1 = require("../loop/self-fix-loop.service");
const rb_config_service_1 = require("../config/rb-config.service");
const secret_gate_service_1 = require("../policy/secret-gate.service");
/**
 * FIFO task queue. Concurrency 1 by default (RB_CONCURRENCY). OllamaProvider serializes per-GPU inference.
 * Bounds (factory defaults, env-tunable): RB_QUEUE_MAX=16 pending entries -> queue_full; RB_QUEUE_WAIT_MS=600000 queued
 * wait cap -> queue_wait_timeout. nested=true runs get a dedicated 1-slot lane; overflow -> nested_wait_deadlock.
 */
let TasksService = class TasksService {
    loop;
    cfg;
    queue = [];
    active = 0;
    concurrency = Math.max(1, Number(process.env.RB_CONCURRENCY || 1));
    queueMax = Math.max(1, Number(process.env.RB_QUEUE_MAX || 16));
    queueWaitMs = Math.max(1000, Number(process.env.RB_QUEUE_WAIT_MS || 600000));
    waiters = new Map();
    nestedIds = new Set();
    nestedActive = 0;
    nestedMax = 1;
    gate;
    sweeper;
    constructor(loop, cfg) {
        this.loop = loop;
        this.cfg = cfg;
        this.gate = new secret_gate_service_1.SecretGateService(cfg);
        this.sweeper = setInterval(() => this.sweepExpired(), Math.min(30000, Math.max(500, this.queueWaitMs / 2)));
        this.sweeper.unref?.();
    }
    onModuleInit() { this.recover(); }
    submit(input) {
        const task = {
            id: (0, crypto_1.randomUUID)(), goal: input.goal, context: input.context, workdir: input.workdir, testCommand: input.testCommand,
            mode: input.mode === 'live' ? 'live' : 'dry', maxIterations: input.maxIterations, source: input.source || 'api',
            requester: input.requester, negativeProvider: input.nested === true ? 'local' : input.negativeProvider || 'auto', createdAt: new Date().toISOString(),
        };
        this.maskTask(task); // SEC-06: never persist raw secrets
        const run = { runId: `rb-${Date.now().toString(36)}-${task.id.slice(0, 6)}`, task, status: 'queued', iterations: [], startedAt: new Date().toISOString() };
        if (input.nested === true) {
            if (this.nestedActive + this.queue.filter((r) => this.nestedIds.has(r.runId) && r.status === 'queued').length >= this.nestedMax) {
                return this.reject(run, 'nested_wait_deadlock');
            }
            this.nestedIds.add(run.runId);
            this.queue.push(run);
            this.persistSafe(run);
            setImmediate(() => this.pumpNested());
            return run;
        }
        if (this.queue.filter((r) => !this.nestedIds.has(r.runId)).length >= this.queueMax)
            return this.reject(run, 'queue_full');
        this.persistSafe(run);
        this.queue.push(run);
        setImmediate(() => this.pump());
        return run;
    }
    wait(runId) {
        const r = this.get(runId);
        if (r.finishedAt)
            return Promise.resolve(r);
        return new Promise((res) => { const a = this.waiters.get(runId) || []; a.push(res); this.waiters.set(runId, a); });
    }
    get(runId) {
        const q = this.queue.find((r) => r.runId === runId);
        if (q)
            return q;
        const f = this.cfg.dataPath('runs', `${runId}.json`);
        if (!/^rb-[a-z0-9-]+$/.test(runId) || !fs.existsSync(f))
            throw new common_1.NotFoundException(runId);
        const r = JSON.parse(fs.readFileSync(f, 'utf8'));
        this.maskTask(r.task); // SEC-06 projection for legacy raw records
        return r;
    }
    list(limit = 20) {
        const dir = this.cfg.dataPath('runs', '.x').replace(/[\\/]\.x$/, '');
        if (!fs.existsSync(dir))
            return [];
        return fs.readdirSync(dir).filter((f) => f.endsWith('.json')).map((f) => fs.statSync(`${dir}/${f}`).mtimeMs + '|' + f).sort().reverse().slice(0, limit)
            .map((s) => { const r = JSON.parse(fs.readFileSync(`${dir}/${s.split('|')[1]}`, 'utf8')); return { runId: r.runId, status: r.status, error: r.error, source: r.task.source, goal: this.gate.redact(r.task.goal || '').text.slice(0, 120), iterations: r.iterations.length, startedAt: r.startedAt, finishedAt: r.finishedAt }; });
    }
    stats() {
        const queued = this.queue.filter((r) => r.status === 'queued');
        return {
            queued: queued.length, active: this.active, concurrency: this.concurrency, queueMax: this.queueMax,
            nestedActive: this.nestedActive, nestedQueued: queued.filter((r) => this.nestedIds.has(r.runId)).length,
            gpuSerialized: true,
        };
    }
    /** ARCH-12: re-queue disk 'queued' records; mark 'running' as interrupted (their process died with the last boot). */
    recover() {
        const dir = this.cfg.dataPath('runs', '.x').replace(/[\\/]\.x$/, '');
        if (!fs.existsSync(dir))
            return;
        for (const f of fs.readdirSync(dir).filter((x) => x.endsWith('.json')).sort()) {
            let r;
            try {
                r = JSON.parse(fs.readFileSync(`${dir}/${f}`, 'utf8'));
            }
            catch {
                continue;
            }
            if (!r || !/^rb-[a-z0-9-]+$/.test(r.runId || '') || this.queue.some((q) => q.runId === r.runId))
                continue;
            if (r.status === 'queued' || r.status === 'running')
                this.maskTask(r.task);
            if (r.status === 'queued') {
                if (this.queue.filter((q) => !this.nestedIds.has(q.runId)).length >= this.queueMax) {
                    this.reject(r, 'queue_full');
                    continue;
                }
                this.queue.push(r);
            }
            else if (r.status === 'running') {
                this.reject(r, 'interrupted');
            }
        }
        setImmediate(() => { this.pump(); this.pumpNested(); });
    }
    reject(run, reason) {
        run.status = 'error';
        run.error = reason;
        run.finishedAt = new Date().toISOString();
        this.persistSafe(run);
        return run;
    }
    persistSafe(r) { try {
        this.loop.persist(r);
    }
    catch { /* keep serving */ } }
    maskTask(t) {
        if (!t)
            return;
        t.goal = this.gate.redact(t.goal || '').text;
        if (t.context)
            t.context = this.gate.redact(t.context).text;
        if (t.testCommand)
            t.testCommand = this.gate.redact(t.testCommand).text;
    }
    finish(r, err) {
        if (err && !r.error) {
            r.status = 'error';
            r.error = err;
        }
        r.finishedAt = r.finishedAt || new Date().toISOString();
        this.queue = this.queue.filter((x) => x.runId !== r.runId);
        this.nestedIds.delete(r.runId);
        this.persistSafe(r);
        (this.waiters.get(r.runId) || []).forEach((w) => w(r));
        this.waiters.delete(r.runId);
    }
    sweepExpired() {
        const now = Date.now();
        for (const r of [...this.queue]) {
            if (r.status === 'queued' && now - Date.parse(r.startedAt) > this.queueWaitMs)
                this.finish(r, 'queue_wait_timeout');
        }
    }
    drive(r, lane) {
        // Reserve synchronously: the pump may fill another slot before execute() starts.
        r.status = 'running';
        const settle = (done, err) => {
            if (lane === 'main')
                this.active--;
            else
                this.nestedActive--;
            this.finish(done, err);
            if (lane === 'main')
                this.pump();
            else
                this.pumpNested();
        };
        Promise.resolve().then(() => this.loop.execute(r))
            .then((done) => settle(done), () => settle(r, 'execute_rejected'));
    }
    pump() {
        this.sweepExpired();
        while (this.active < this.concurrency) {
            const next = this.queue.find((r) => r.status === 'queued' && !this.nestedIds.has(r.runId));
            if (!next)
                return;
            this.active++;
            this.drive(next, 'main');
        }
    }
    pumpNested() {
        while (this.nestedActive < this.nestedMax) {
            const next = this.queue.find((r) => r.status === 'queued' && this.nestedIds.has(r.runId));
            if (!next)
                return;
            this.nestedActive++;
            this.drive(next, 'nested');
        }
    }
};
exports.TasksService = TasksService;
exports.TasksService = TasksService = __decorate([
    (0, common_1.Injectable)(),
    __metadata("design:paramtypes", [self_fix_loop_service_1.SelfFixLoopService, rb_config_service_1.RbConfigService])
], TasksService);
//# sourceMappingURL=tasks.service.js.map