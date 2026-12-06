import { ConflictException, Injectable, NotFoundException, OnModuleInit, ServiceUnavailableException } from '@nestjs/common';
import { createHash, randomUUID, timingSafeEqual } from 'crypto';
import * as fs from 'fs';
import * as path from 'node:path';
import { IterationRecord, ModelTier, RbTask, ReverseOut, Risk, RunRecord } from '../contracts/types';
import { selectAxisPlan } from '../branches/branches.service';
import { RunCancellation, SelfFixLoopService } from '../loop/self-fix-loop.service';
import { RbConfigService } from '../config/rb-config.service';
import { SecretGateService } from '../policy/secret-gate.service';
import { approvedTelegramProfile } from './approved-telegram-profile';

type StoredRun = RunRecord & { localAnalysis?: true; approvedWork?: string; nested?: true; cancelDigest?: string; cancelRequestedAt?: string };

/**
 * FIFO task queue. Concurrency 1 by default (RB_CONCURRENCY). OllamaProvider serializes per-GPU inference.
 * Bounds (factory defaults, env-tunable): RB_QUEUE_MAX=16 pending entries -> queue_full; RB_QUEUE_WAIT_MS=600000 queued
 * wait cap -> queue_wait_timeout. nested=true runs get a dedicated 1-slot lane; overflow -> nested_wait_deadlock.
 */
@Injectable()
export class TasksService implements OnModuleInit {
  private queue: StoredRun[] = []; private active = 0;
  private readonly concurrency = Math.max(1, Number(process.env.RB_CONCURRENCY || 1));
  private readonly queueMax = Math.max(1, Number(process.env.RB_QUEUE_MAX || 16));
  private readonly queueWaitMs = Math.max(1000, Number(process.env.RB_QUEUE_WAIT_MS || 600000));
  private waiters = new Map<string, ((r: RunRecord) => void)[]>();
  private nestedIds = new Set<string>(); private nestedActive = 0;
  private readonly nestedMax = 1;
  private readonly gate: SecretGateService;
  private readonly cancellable = new Map<string, RunCancellation>();
  private sweeper?: NodeJS.Timeout;
  constructor(private readonly loop: SelfFixLoopService, private readonly cfg: RbConfigService) {
    this.gate = new SecretGateService(cfg);
    this.sweeper = setInterval(() => this.sweepExpired(), Math.min(30000, Math.max(500, this.queueWaitMs / 2)));
    this.sweeper.unref?.();
  }

  onModuleInit(): void { this.recover(); }

  submit(input: Partial<RbTask> & { goal: string; nested?: boolean }): RunRecord {
    return this.enqueue(input);
  }

  submitLocalAnalysis(requestId: string, goal: string, capability?: string): RunRecord {
    const runId = `rb-local-${requestId}`;
    try {
      return this.get(runId);
    } catch (err) {
      if (!(err instanceof NotFoundException)) throw err;
    }
    const cancelDigest = capability && createHash('sha256').update(capability).digest('hex');
    return this.publicRun(this.enqueue({ goal, mode: 'dry', source: 'api', requester: 'local-analysis',
      maxIterations: 1, negativeProvider: 'local' }, runId, cancelDigest));
  }

  submitApprovedWork(requestId: string, profileId: string, capability: string) {
    const runId = `rb-work-${requestId}`;
    let existing: StoredRun | undefined;
    try { existing = this.readRun(runId); }
    catch (error) { if (!(error instanceof NotFoundException)) throw error; }
    if (existing) {
      if (existing.approvedWork !== profileId) throw new ConflictException('approved_profile_mismatch');
      this.assertCancelOwner(existing, capability);
      return this.telegramReceipt(existing);
    }
    if (!this.cfg.cfg.loop.finalVerifyWithSol) throw new ServiceUnavailableException('approved_verifier_unavailable');
    const python = process.env.RB_TELEGRAM_PYTHON_EXE;
    if (process.platform !== 'win32' || !python || !path.isAbsolute(python) ||
        !fs.statSync(python, { throwIfNoEntry: false })?.isFile() ||
        !['owned-rb-check.py', 'owned_windows_process.py'].every((name) =>
          fs.statSync(path.join(this.cfg.root, 'ops', name), { throwIfNoEntry: false })?.isFile())) {
      throw new ServiceUnavailableException('approved_checker_unavailable');
    }
    const profile = approvedTelegramProfile(this.cfg, profileId);
    const digest = createHash('sha256').update(capability).digest('hex');
    const run = this.enqueue({ goal: profile.goal, workdir: profile.workdir, testCommand: profile.testCommand,
      mode: 'live', source: 'api', requester: 'approved-telegram-work' }, runId, digest, profileId);
    return this.telegramReceipt(run);
  }

  approvedWorkReceipt(runId: string, capability: string) {
    const run = this.readRun(runId);
    if (!run.approvedWork) throw new NotFoundException();
    this.assertCancelOwner(run, capability);
    return this.telegramReceipt(run);
  }

  private assertCancelOwner(run: StoredRun, capability: string): void {
    const digest = run.cancelDigest;
    const submitted = createHash('sha256').update(capability).digest();
    if (!digest || !/^[0-9a-f]{64}$/.test(digest) ||
        !timingSafeEqual(Buffer.from(digest, 'hex'), submitted)) {
      throw new NotFoundException();
    }
  }

  cancelLocalAnalysis(runId: string, capability: string, approved = false) {
    const run = this.readRun(runId);
    if (approved ? !run.approvedWork : !run.localAnalysis) throw new NotFoundException();
    this.assertCancelOwner(run, capability);
    const receipt = () => this.telegramReceipt(this.readRun(runId));
    if (run.status === 'error' && ['run_cancelled', 'cancel_cleanup_unverified', 'cancel_interrupted_cleanup_unverified'].includes(run.error || '') && run.finishedAt) {
      return receipt();
    }
    const control = this.cancellable.get(runId);
    if (control && !run.finishedAt) {
      if (!control.signal.aborted) {
        const cancelRequestedAt = new Date().toISOString();
        this.persistCancellation({ ...run, status: 'running', cancelRequestedAt });
        run.cancelRequestedAt = cancelRequestedAt;
        control.controller.abort();
      }
      if (control.settled) this.finishCancellation(run, control);
      return receipt();
    }
    if (run.status !== 'queued' || !this.queue.includes(run)) throw new ConflictException('run_not_cancellable');

    const cancelled: StoredRun = { ...run, status: 'error', error: 'run_cancelled', finishedAt: new Date().toISOString() };
    this.persistCancellation(cancelled);
    this.release(cancelled);
    return receipt();
  }

  localAnalysisReceipt(runId: string) {
    const run = this.get(runId) as StoredRun;
    if (!run.localAnalysis) throw new NotFoundException();
    return this.telegramReceipt(run, runId);
  }

  private telegramReceipt(run: StoredRun, runId = run.runId) {
    const { status, finishedAt } = run;
    const iterations = this.iterationsOf(run);
    const last = iterations.at(-1);
    const cancelling = !finishedAt && this.cancellable.get(runId)?.signal.aborted === true;
    const progressStage = this.progressStage(run, cancelling);
    const maxIterations = this.receiptMaxIterations(run);
    const modelTier = this.receiptModelTier(run, last);
    const base = {
      runId,
      status: cancelling ? 'cancelling' : status === 'queued' ? 'queued' : 'running',
      progressStage,
      progress: {
        stage: progressStage,
        iteration: last?.n ?? 0,
        completedIterations: iterations.filter((it) => !!it?.verdict).length,
        ...(maxIterations !== undefined ? { maxIterations } : {}),
      },
      ...this.receiptSummaries(run),
      ...(modelTier ? { modelTier } : {}),
      solVerified: run.solVerified ?? 'not_run',
    };
    if (!finishedAt) return base;
    const reason = this.receiptFailureReason(run, last);
    const failureReason = reason || run.failureCategory;
    const candidates = last?.positive?.llm?.ok ? last.positive.parsed?.candidates : undefined;
    const risks = last?.negative?.llm?.ok ? last.negative.parsed?.risks : undefined;
    const section = (title: string, lines: unknown[]) => {
      const summaries = lines.flatMap((value) => {
        if (typeof value !== 'string' || !value.trim()) return [];
        const text = this.cleanSummaryText(value, 145);
        return text ? [`- ${text}`] : [];
      });
      return summaries.length ? [title, ...summaries].join('\n') : '';
    };
    const details = [
      section('검토한 후보', Array.isArray(candidates) ? candidates.slice(0, 2).map((item) => item?.idea) : []),
      section('반례 및 검증 관점', Array.isArray(risks) ? risks.slice(0, 2).map((item) => item?.claim) : []),
    ].filter(Boolean);
    const plan = last?.neutral?.parsed?.plan;
    const truncate = (value: string, limit: number) => value.slice(0, limit).replace(/[\uD800-\uDBFF]$/, '');
    const recommendation = typeof plan === 'string' ? truncate(this.gate.redact(plan).text, details.length ? 700 : 1400) : '';
    const verified = run.approvedWork && run.solVerified === true && run.finalVerify ? {
      solVerified: true, provider: run.finalVerify.llm.provider, model: run.finalVerify.llm.model,
    } : undefined;
    return { ...base, status, finishedAt, reason,
      ...(failureReason ? { failureReason } : {}),
      ...(run.failureCategory ? { failureCategory: run.failureCategory } : {}),
      ...(verified ? { verified } : {}),
      plan: [recommendation, ...details].filter(Boolean).join('\n\n') || undefined };
  }

  private iterationsOf(run: StoredRun): IterationRecord[] {
    return Array.isArray(run.iterations) ? run.iterations : [];
  }

  private progressStage(run: StoredRun, cancelling: boolean): string {
    if (cancelling) return 'cancelling';
    if (run.finishedAt) return 'finished';
    if (run.status === 'queued') return 'queued';
    const last = this.iterationsOf(run).at(-1);
    if (!last) return 'positive';
    if (run.finalVerify) return 'final_verify';
    if (!last.positive) return 'positive';
    if (!last.neutral) return 'neutral';
    if (!last.negative) {
      return run.task?.mode === 'live' && run.task?.workdir && run.task?.testCommand ? 'verification' : 'negative';
    }
    if (!last.verdict) return 'verdict';
    if (run.status === 'accepted') return 'final_verify';
    if (last.verdict.decision === 'revise' && !last.failureAnalysis) return 'failure_analysis';
    return 'iteration_review';
  }

  private receiptMaxIterations(run: StoredRun): number | undefined {
    const requested = Number(run.task?.maxIterations);
    const configured = Number(this.cfg.cfg?.loop?.maxIterations);
    const raw = Number.isFinite(requested) && requested > 0 ? requested
      : Number.isFinite(configured) && configured > 0 ? configured : undefined;
    return raw === undefined ? undefined : Math.min(Math.max(1, Math.floor(raw)), 8);
  }

  private receiptSummaries(run: StoredRun): { positiveSummary?: string; negativeSummary?: string; counterexampleSummary?: string; reverseSummary?: string } {
    const iterations = this.iterationsOf(run);
    const latestPositive = [...iterations].reverse().find((it) => Array.isArray(it.positive?.parsed?.candidates));
    const latestNegative = [...iterations].reverse().find((it) => Array.isArray(it.negative?.parsed?.risks));
    const candidates = latestPositive?.positive?.parsed?.candidates || [];
    const risks = latestNegative?.negative?.parsed?.risks || [];
    const blocking = latestNegative?.negative?.parsed?.blocking;
    const positiveSummary = this.summaryLines(candidates.map((item) => item?.idea));
    const negativeSummary = this.summaryLines([
      ...risks.map((item) => item?.claim),
      ...(Array.isArray(blocking) ? blocking : []),
    ]);
    const dedicatedCounterexamples = this.counterexampleRisks(iterations);
    const counterexampleSource = dedicatedCounterexamples.length ? dedicatedCounterexamples
      : risks.filter((risk) => (typeof risk?.repro === 'string' && !!risk.repro.trim()) || !!risk?.evidence);
    const counterexampleSummary = this.summaryLines(counterexampleSource.map((risk) => {
      const claim = typeof risk?.claim === 'string' ? risk.claim.trim() : '';
      const repro = typeof risk?.repro === 'string' ? risk.repro.trim() : '';
      if (!claim) return '';
      if (repro) return `${claim}; repro: ${repro}`;
      return risk?.evidence ? `${claim}; evidence-backed` : claim;
    }));
    const reverse = this.reverseOutput(iterations);
    const reverseValues: string[] = [];
    if (reverse) {
      if (Array.isArray(reverse.invertedAssumptions)) reverseValues.push(...reverse.invertedAssumptions);
      if (Array.isArray(reverse.sequenceInversion)) reverseValues.push(...reverse.sequenceInversion);
      if (Array.isArray(reverse.causalChain)) {
        for (const link of reverse.causalChain) {
          if (typeof link?.cause === 'string' && typeof link?.effect === 'string') reverseValues.push(`${link.cause} -> ${link.effect}`);
        }
      }
      if (typeof reverse.problemReframe?.reframed === 'string') reverseValues.push(`reframed: ${reverse.problemReframe.reframed}`);
      if (Array.isArray(reverse.alternativePaths)) reverseValues.push(...reverse.alternativePaths);
    }
    const reverseSummary = this.summaryLines(reverseValues, 4);
    return {
      ...(positiveSummary ? { positiveSummary } : {}),
      ...(negativeSummary ? { negativeSummary } : {}),
      ...(counterexampleSummary ? { counterexampleSummary } : {}),
      ...(reverseSummary ? { reverseSummary } : {}),
    };
  }

  private reverseOutput(iterations: IterationRecord[]): ReverseOut | undefined {
    for (const iteration of [...iterations].reverse()) {
      const holder = iteration as unknown as Record<string, unknown>;
      for (const key of ['reverse', 'reverseOut', 'reverseOutput'] as const) {
        const reverse = this.reverseFromUnknown(holder[key]);
        if (reverse) return reverse;
      }
    }
    return undefined;
  }

  private reverseFromUnknown(value: unknown): ReverseOut | undefined {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined;
    const record = value as Record<string, unknown>;
    const parsed = record.parsed && typeof record.parsed === 'object'
      ? record.parsed as Record<string, unknown> : record;
    const reverse = parsed as unknown as ReverseOut;
    return Array.isArray(reverse.invertedAssumptions) || Array.isArray(reverse.sequenceInversion) ||
      Array.isArray(reverse.causalChain) || !!reverse.problemReframe || Array.isArray(reverse.alternativePaths)
      ? reverse : undefined;
  }

  private counterexampleRisks(iterations: IterationRecord[]): Risk[] {
    for (const iteration of [...iterations].reverse()) {
      const holder = iteration as unknown as Record<string, unknown>;
      for (const key of ['counterexample', 'counterexamples', 'counterexampleOut', 'counterexamplesOut', 'counterexampleOutput'] as const) {
        const risks = this.risksFromUnknown(holder[key]);
        if (risks.length) return risks;
      }
    }
    return [];
  }

  private risksFromUnknown(value: unknown): Risk[] {
    const unwrap = (candidate: unknown): unknown[] => {
      if (Array.isArray(candidate)) return candidate;
      if (!candidate || typeof candidate !== 'object') return [];
      const record = candidate as Record<string, unknown>;
      const parsed = record.parsed && typeof record.parsed === 'object'
        ? record.parsed as Record<string, unknown> : record;
      if (Array.isArray(parsed.risks)) return parsed.risks;
      if (Array.isArray(parsed.counterexamples)) return parsed.counterexamples;
      return [];
    };
    return unwrap(value).filter((risk): risk is Risk =>
      !!risk && typeof risk === 'object' && typeof (risk as Risk).claim === 'string');
  }

  private summaryLines(values: unknown[], maxItems = 3): string | undefined {
    const lines = values.flatMap((value) => {
      if (typeof value !== 'string') return [];
      const text = this.cleanSummaryText(value, 145);
      return text ? [`- ${text}`] : [];
    }).slice(0, maxItems);
    return lines.length ? lines.join('\n') : undefined;
  }

  private cleanSummaryText(value: string, limit: number): string {
    const redacted = this.gate.redact(value).text.replace(/\s+/g, ' ').trim();
    return redacted.slice(0, limit).replace(/[\uD800-\uDBFF]$/, '');
  }

  private receiptModelTier(run: StoredRun, last?: IterationRecord): ModelTier | undefined {
    const explicit = run.modelTier ?? [...this.iterationsOf(run)].reverse().find((it) => it.modelTier)?.modelTier ?? last?.modelTier;
    if (explicit === 'local' || explicit === 'mid' || explicit === 'high') return explicit;
    if (!run.task?.goal) return undefined;
    return selectAxisPlan(run.task.goal, 0, this.iterationsOf(run)).modelTier;
  }

  private receiptFailureReason(run: StoredRun, last?: IterationRecord): string | undefined {
    const reasons = ['queue_full', 'queue_wait_timeout', 'interrupted', 'local_provider_required', 'run_cancelled',
      'cancel_cleanup_unverified', 'cancel_interrupted_cleanup_unverified'];
    const approvedReasons = ['approved_patch_out_of_scope', 'approved_baseline_unverified',
      'approved_checker_cleanup_unverified', 'final_verify_sol_not_performed'];
    const error = run.error || '';
    let reason = [...reasons, ...(run.approvedWork ? approvedReasons : [])]
      .find((code) => error === code || error.startsWith(`${code}:`));
    const errors = [run.error, last?.positive?.llm.error, last?.neutral?.llm.error, last?.negative?.llm.error,
      run.finalVerify?.llm.error].filter(Boolean).join(' ');
    if (!reason && run.status !== 'accepted') {
      if (/ollama_no_retry:HTTP 429/.test(errors)) reason = 'provider_rate_limit';
      else if (/ollama_no_retry:HTTP (401|403)/.test(errors)) reason = 'provider_auth';
      else if (/timeout|aborted|run_budget_exceeded/i.test(errors)) reason = 'model_timeout';
      else if (errors && run.status !== 'blocked') reason = 'model_error';
    }
    return reason || run.failureCategory;
  }

  private enqueue(input: Partial<RbTask> & { goal: string; nested?: boolean }, localRunId?: string, cancelDigest?: string,
                  approvedWork?: string): StoredRun {
    const task: RbTask = {
      id: randomUUID(), goal: input.goal, context: input.context, workdir: input.workdir, testCommand: input.testCommand,
      mode: input.mode === 'live' ? 'live' : 'dry', maxIterations: input.maxIterations, source: input.source || 'api',
      requester: input.requester, negativeProvider: input.nested === true ? 'local' : input.negativeProvider || 'auto', createdAt: new Date().toISOString(),
    };
    this.maskTask(task); // SEC-06: never persist raw secrets
    const run: StoredRun = {
      runId: localRunId || `rb-${Date.now().toString(36)}-${task.id.slice(0, 6)}`,
      task, status: 'queued', iterations: [], startedAt: new Date().toISOString(),
      ...(approvedWork ? { approvedWork } : localRunId ? { localAnalysis: true } : {}),
      ...(input.nested === true ? { nested: true } : {}),
      ...(cancelDigest ? { cancelDigest } : {}),
    };
    if (input.nested === true) {
      if (this.nestedActive + this.queue.filter((r) => this.nestedIds.has(r.runId) && r.status === 'queued').length >= this.nestedMax) {
        return this.reject(run, 'nested_wait_deadlock');
      }
      this.nestedIds.add(run.runId); this.queue.push(run); this.persistSafe(run); setImmediate(() => this.pumpNested());
      return run;
    }
    if (this.queue.filter((r) => !this.nestedIds.has(r.runId)).length >= this.queueMax) {
      return this.reject(run, 'queue_full', !!approvedWork);
    }
    if (localRunId) this.loop.persist(run); // Persist the stable receipt before starting work.
    else this.persistSafe(run);
    this.queue.push(run); setImmediate(() => this.pump());
    return run;
  }
  wait(runId: string): Promise<RunRecord> {
    const r = this.get(runId);
    if (r.finishedAt) return Promise.resolve(r);
    return new Promise((res) => { const a = this.waiters.get(runId) || []; a.push(res); this.waiters.set(runId, a); });
  }
  get(runId: string): RunRecord {
    const run = this.readRun(runId);
    if (run.approvedWork) throw new NotFoundException();
    return this.publicRun(run);
  }

  private publicRun(run: StoredRun): RunRecord {
    if (!run.cancelDigest) return run;
    const { cancelDigest, cancelRequestedAt, ...receipt } = run;
    if (cancelRequestedAt && !run.finishedAt) return { ...receipt, status: 'running' };
    return receipt;
  }

  private readRun(runId: string): StoredRun {
    const q = this.queue.find((r) => r.runId === runId); if (q) return q;
    const f = this.cfg.dataPath('runs', `${runId}.json`);
    if (!/^rb-[a-z0-9-]+$/.test(runId) || !fs.existsSync(f)) throw new NotFoundException(runId);
    const r: StoredRun = JSON.parse(fs.readFileSync(f, 'utf8'));
    this.maskTask(r.task); // SEC-06 projection for legacy raw records
    return r;
  }
  list(limit = 20): unknown[] {
    const dir = this.cfg.dataPath('runs', '.x').replace(/[\\/]\.x$/, '');
    if (!fs.existsSync(dir)) return [];
    return fs.readdirSync(dir).filter((f) => f.endsWith('.json') && !f.startsWith('rb-work-')).map((f) => fs.statSync(`${dir}/${f}`).mtimeMs + '|' + f).sort().reverse().slice(0, limit)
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
      let r: StoredRun; try { r = JSON.parse(fs.readFileSync(`${dir}/${f}`, 'utf8')); } catch { continue; }
      if (!r || !/^rb-[a-z0-9-]+$/.test(r.runId || '') || this.queue.some((q) => q.runId === r.runId)) continue;
      if (r.status === 'queued' || r.status === 'running') this.maskTask(r.task);
      if (r.cancelRequestedAt && !r.finishedAt) {
        this.reject(r, 'cancel_interrupted_cleanup_unverified');
      } else if (r.status === 'queued') {
        if (r.nested === true) {
          if (this.nestedIds.size >= this.nestedMax) { this.reject(r, 'nested_wait_deadlock'); continue; }
          this.nestedIds.add(r.runId);
        } else if (this.queue.filter((q) => !this.nestedIds.has(q.runId)).length >= this.queueMax) {
          this.reject(r, 'queue_full'); continue;
        }
        this.queue.push(r);
      } else if (r.status === 'running') { this.reject(r, 'interrupted'); }
    }
    setImmediate(() => { this.pump(); this.pumpNested(); });
  }

  private reject(run: StoredRun, reason: string, requireSaved = false): StoredRun {
    run.status = 'error'; run.error = reason; run.finishedAt = new Date().toISOString();
    if (requireSaved) this.loop.persist(run);
    else this.persistSafe(run);
    return run;
  }
  private persistSafe(r: RunRecord): void { try { this.loop.persist(r); } catch { /* keep serving */ } }
  private persistCancellation(run: StoredRun): void {
    try { this.loop.persist(run); }
    catch { throw new ServiceUnavailableException('cancellation_not_saved'); }
  }

  private finishCancellation(run: StoredRun, control: RunCancellation): void {
    const cancelled: StoredRun = {
      ...run, status: 'error', error: control.cleanupUnverified ? 'cancel_cleanup_unverified' : 'run_cancelled',
      finishedAt: new Date().toISOString(), solVerified: 'not_run', finalVerify: undefined,
    };
    this.persistCancellation(cancelled);
    this.cancellable.delete(run.runId);
    this.release(cancelled);
  }
  private maskTask(t: RbTask): void {
    if (!t) return;
    t.goal = this.gate.redact(t.goal || '').text;
    if (t.context) t.context = this.gate.redact(t.context).text;
    if (t.testCommand) t.testCommand = this.gate.redact(t.testCommand).text;
  }
  private finish(r: RunRecord, err?: string): void {
    if (err && !r.error) { r.status = 'error'; r.error = err; }
    r.finishedAt = r.finishedAt || new Date().toISOString();
    this.persistSafe(r);
    this.release(r);
  }
  private release(r: StoredRun): void {
    this.queue = this.queue.filter((x) => x.runId !== r.runId);
    this.nestedIds.delete(r.runId);
    const publicRun = this.publicRun(r);
    (this.waiters.get(r.runId) || []).forEach((w) => w(publicRun)); this.waiters.delete(r.runId);
  }
  private sweepExpired(): void {
    const now = Date.now();
    for (const r of [...this.queue]) {
      if (r.status === 'queued' && now - Date.parse(r.startedAt) > this.queueWaitMs) this.finish(r, 'queue_wait_timeout');
    }
  }
  private drive(r: StoredRun, lane: 'main' | 'nested'): void {
    // Reserve synchronously: the pump may fill another slot before execute() starts.
    r.status = 'running';
    const control = r.cancelDigest ? new RunCancellation() : undefined;
    if (control) this.cancellable.set(r.runId, control);
    const settle = (done: StoredRun, err?: string) => {
      if (lane === 'main') this.active--; else this.nestedActive--;
      if (control?.signal.aborted) {
        control.settled = true;
        try { this.finishCancellation(r, control); }
        catch { /* Keep the durable intent visible. An owner retry can commit the terminal state. */ }
      } else {
        this.cancellable.delete(r.runId);
        this.finish(done, err);
      }
      if (lane === 'main') this.pump(); else this.pumpNested();
    };
    Promise.resolve().then(() => this.loop.execute(r, control))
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
