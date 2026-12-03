import { Injectable, NotFoundException, OnModuleInit } from '@nestjs/common';
import { randomUUID } from 'crypto';
import * as fs from 'fs';
import { RbTask, RunRecord } from '../contracts/types';
import { SelfFixLoopService } from '../loop/self-fix-loop.service';
import { RbConfigService } from '../config/rb-config.service';
import { SecretGateService } from '../policy/secret-gate.service';

/**
 * FIFO task queue. Concurrency 1 by default (RB_CONCURRENCY). OllamaProvider serializes per-GPU inference.
 * Bounds (factory defaults, env-tunable): RB_QUEUE_MAX=16 pending entries -> queue_full; RB_QUEUE_WAIT_MS=600000 queued
 * wait cap -> queue_wait_timeout. nested=true runs get a dedicated 1-slot lane; overflow -> nested_wait_deadlock.
 */
@Injectable()
export class TasksService implements OnModuleInit {
  private queue: RunRecord[] = []; private active = 0;
  private readonly concurrency = Math.max(1, Number(process.env.RB_CONCURRENCY || 1));
  private readonly queueMax = Math.max(1, Number(process.env.RB_QUEUE_MAX || 16));
  private readonly queueWaitMs = Math.max(1000, Number(process.env.RB_QUEUE_WAIT_MS || 600000));
  private waiters = new Map<string, ((r: RunRecord) => void)[]>();
  private nestedIds = new Set<string>(); private nestedActive = 0;
  private readonly nestedMax = 1;
  private readonly gate: SecretGateService;
  private sweeper?: NodeJS.Timeout;
  constructor(private readonly loop: SelfFixLoopService, private readonly cfg: RbConfigService) {
    this.gate = new SecretGateService(cfg);
    this.sweeper = setInterval(() => this.sweepExpired(), Math.min(30000, Math.max(500, this.queueWaitMs / 2)));
    this.sweeper.unref?.();
  }

  onModuleInit(): void { this.recover(); }

  submit(input: Partial<RbTask> & { goal: string; nested?: boolean }): RunRecord {
    const task: RbTask = {
      id: randomUUID(), goal: input.goal, context: input.context, workdir: input.workdir, testCommand: input.testCommand,
      mode: input.mode === 'live' ? 'live' : 'dry', maxIterations: input.maxIterations, source: input.source || 'api',
      requester: input.requester, negativeProvider: input.nested === true ? 'local' : input.negativeProvider || 'auto', createdAt: new Date().toISOString(),
    };
    this.maskTask(task); // SEC-06: never persist raw secrets
    const run: RunRecord = { runId: `rb-${Date.now().toString(36)}-${task.id.slice(0, 6)}`, task, status: 'queued', iterations: [], startedAt: new Date().toISOString() };
    if (input.nested === true) {
      if (this.nestedActive + this.queue.filter((r) => this.nestedIds.has(r.runId) && r.status === 'queued').length >= this.nestedMax) {
        return this.reject(run, 'nested_wait_deadlock');
      }
      this.nestedIds.add(run.runId); this.queue.push(run); this.persistSafe(run); setImmediate(() => this.pumpNested());
      return run;
    }
    if (this.queue.filter((r) => !this.nestedIds.has(r.runId)).length >= this.queueMax) return this.reject(run, 'queue_full');
    this.persistSafe(run); this.queue.push(run); setImmediate(() => this.pump());
    return run;
  }
  wait(runId: string): Promise<RunRecord> {
    const r = this.get(runId);
    if (r.finishedAt) return Promise.resolve(r);
    return new Promise((res) => { const a = this.waiters.get(runId) || []; a.push(res); this.waiters.set(runId, a); });
  }
  get(runId: string): RunRecord {
    const q = this.queue.find((r) => r.runId === runId); if (q) return q;
    const f = this.cfg.dataPath('runs', `${runId}.json`);
    if (!/^rb-[a-z0-9-]+$/.test(runId) || !fs.existsSync(f)) throw new NotFoundException(runId);
    const r: RunRecord = JSON.parse(fs.readFileSync(f, 'utf8'));
    this.maskTask(r.task); // SEC-06 projection for legacy raw records
    return r;
  }
  list(limit = 20): unknown[] {
    const dir = this.cfg.dataPath('runs', '.x').replace(/[\\/]\.x$/, '');
    if (!fs.existsSync(dir)) return [];
    return fs.readdirSync(dir).filter((f) => f.endsWith('.json')).map((f) => fs.statSync(`${dir}/${f}`).mtimeMs + '|' + f).sort().reverse().slice(0, limit)
      .map((s) => { const r: RunRecord = JSON.parse(fs.readFileSync(`${dir}/${s.split('|')[1]}`, 'utf8')); return { runId: r.runId, status: r.status, error: r.error, source: r.task.source, goal: this.gate.redact(r.task.goal || '').text.slice(0, 120), iterations: r.iterations.length, startedAt: r.startedAt, finishedAt: r.finishedAt }; });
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
  recover(): void {
    const dir = this.cfg.dataPath('runs', '.x').replace(/[\\/]\.x$/, '');
    if (!fs.existsSync(dir)) return;
    for (const f of fs.readdirSync(dir).filter((x) => x.endsWith('.json')).sort()) {
      let r: RunRecord; try { r = JSON.parse(fs.readFileSync(`${dir}/${f}`, 'utf8')); } catch { continue; }
      if (!r || !/^rb-[a-z0-9-]+$/.test(r.runId || '') || this.queue.some((q) => q.runId === r.runId)) continue;
      if (r.status === 'queued' || r.status === 'running') this.maskTask(r.task);
      if (r.status === 'queued') {
        if (this.queue.filter((q) => !this.nestedIds.has(q.runId)).length >= this.queueMax) { this.reject(r, 'queue_full'); continue; }
        this.queue.push(r);
      } else if (r.status === 'running') { this.reject(r, 'interrupted'); }
    }
    setImmediate(() => { this.pump(); this.pumpNested(); });
  }

  private reject(run: RunRecord, reason: string): RunRecord {
    run.status = 'error'; run.error = reason; run.finishedAt = new Date().toISOString();
    this.persistSafe(run);
    return run;
  }
  private persistSafe(r: RunRecord): void { try { this.loop.persist(r); } catch { /* keep serving */ } }
  private maskTask(t: RbTask): void {
    if (!t) return;
    t.goal = this.gate.redact(t.goal || '').text;
    if (t.context) t.context = this.gate.redact(t.context).text;
    if (t.testCommand) t.testCommand = this.gate.redact(t.testCommand).text;
  }
  private finish(r: RunRecord, err?: string): void {
    if (err && !r.error) { r.status = 'error'; r.error = err; }
    r.finishedAt = r.finishedAt || new Date().toISOString();
    this.queue = this.queue.filter((x) => x.runId !== r.runId);
    this.nestedIds.delete(r.runId);
    this.persistSafe(r);
    (this.waiters.get(r.runId) || []).forEach((w) => w(r)); this.waiters.delete(r.runId);
  }
  private sweepExpired(): void {
    const now = Date.now();
    for (const r of [...this.queue]) {
      if (r.status === 'queued' && now - Date.parse(r.startedAt) > this.queueWaitMs) this.finish(r, 'queue_wait_timeout');
    }
  }
  private drive(r: RunRecord, lane: 'main' | 'nested'): void {
    // Reserve synchronously: the pump may fill another slot before execute() starts.
    r.status = 'running';
    const settle = (done: RunRecord, err?: string) => {
      if (lane === 'main') this.active--; else this.nestedActive--;
      this.finish(done, err);
      if (lane === 'main') this.pump(); else this.pumpNested();
    };
    Promise.resolve().then(() => this.loop.execute(r))
      .then((done) => settle(done), () => settle(r, 'execute_rejected'));
  }
  private pump(): void {
    this.sweepExpired();
    while (this.active < this.concurrency) {
      const next = this.queue.find((r) => r.status === 'queued' && !this.nestedIds.has(r.runId)); if (!next) return;
      this.active++; this.drive(next, 'main');
    }
  }
  private pumpNested(): void {
    while (this.nestedActive < this.nestedMax) {
      const next = this.queue.find((r) => r.status === 'queued' && this.nestedIds.has(r.runId)); if (!next) return;
      this.nestedActive++; this.drive(next, 'nested');
    }
  }
}
