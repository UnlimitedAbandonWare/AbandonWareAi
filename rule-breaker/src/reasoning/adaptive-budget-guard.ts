import { classifyFailureTaxonomy, extractAuthOrRateStatus } from '../policy/api-task-classifier';

export type TerminalNoRetryStatus = 401 | 403 | 429;
export type ReasoningStageStatus = 'ok' | 'degraded_timeout' | 'terminal_no_retry' | 'cancelled' | 'error'
  | 'skipped_budget_exceeded' | 'rejected_non_read_only';
export type Clock = () => number;

export interface ChildDeadlineOptions {
  reserveMs?: number;
  timeoutMs?: number;
  now?: Clock;
}

export interface BudgetContext {
  parentDeadline: number;
  deadline: number;
  remainingMs: number;
  signal: AbortSignal;
}

export type StageOperation<T> = (context: BudgetContext) => Promise<T> | T;

export interface StageRunOptions<T> {
  timeoutMs?: number;
  signal?: AbortSignal;
  fallback?: StageOperation<T>;
}

export interface StageOutcome<T = unknown> {
  name: string;
  status: ReasoningStageStatus;
  ok: boolean;
  degraded: boolean;
  degradedReason?: 'timeout';
  value?: T;
  error?: string;
  terminalStatus?: TerminalNoRetryStatus;
  retries: 0;
  attempts: number;
  fallbackUsed: boolean;
  startedAt: number;
  finishedAt: number;
  deadline: number;
  remainingMsAtStart: number;
}

export interface AdaptiveBudgetGuardOptions {
  parentDeadline: number;
  reserveMs?: number;
  now?: Clock;
  maxConcurrency?: number;
}

export interface ReadOnlyBranch<T = unknown> {
  name: string;
  readOnly: true;
  run: StageOperation<T>;
  fallback?: StageOperation<T>;
  timeoutMs?: number;
  gpuKey?: string | number;
  gpuIndex?: number;
}

export interface ParallelBranchOptions {
  maxConcurrency?: number;
  maxConcurrencyCap?: number;
  signal?: AbortSignal;
}

export class ParentBudgetExceededError extends Error {
  constructor() {
    super('run_budget_exceeded');
    this.name = 'ParentBudgetExceededError';
  }
}

export class RunCancelledError extends Error {
  constructor() {
    super('run_cancelled');
    this.name = 'RunCancelledError';
  }
}

function nonNegativeFinite(value: number | undefined, fallback: number, field: string): number {
  const resolved = value ?? fallback;
  if (!Number.isFinite(resolved) || resolved < 0) throw new TypeError(field + '_must_be_non_negative_finite_ms');
  return resolved;
}

function positiveInteger(value: number, field: string): number {
  if (!Number.isFinite(value) || value < 1) throw new TypeError(field + '_must_be_a_positive_integer');
  return Math.floor(value);
}

/** Derives the child deadline as a clamp inside the parent deadline; a child never receives a fresh parent-length clock. */
export function deriveChildDeadline(parentDeadline: number, options: ChildDeadlineOptions = {}): number {
  if (!Number.isFinite(parentDeadline)) throw new TypeError('parent_deadline_must_be_finite_epoch_ms');
  const reserveMs = nonNegativeFinite(options.reserveMs, 0, 'reserve_ms');
  const timeoutMs = options.timeoutMs === undefined ? undefined : nonNegativeFinite(options.timeoutMs, 0, 'timeout_ms');
  const startedAt = (options.now ?? Date.now)();
  const parentBound = parentDeadline - reserveMs;
  return timeoutMs === undefined ? parentBound : Math.min(parentBound, startedAt + timeoutMs);
}

export function remainingBudgetMs(deadline: number, now: Clock = Date.now): number {
  return Math.max(0, deadline - now());
}

function asStatus(value: unknown): TerminalNoRetryStatus | undefined {
  const numeric = typeof value === 'number' ? value : typeof value === 'string' && /^\d+$/.test(value) ? Number(value) : NaN;
  return numeric === 401 || numeric === 403 || numeric === 429 ? numeric : undefined;
}

function errorText(error: unknown): string {
  if (error instanceof Error) return error.message;
  try {
    return String(error);
  } catch {
    return 'unknown_error';
  }
}

/** Extracts the hard terminal provider status without treating ordinary elapsed milliseconds as an HTTP status. */
export function terminalStatusFromError(error: unknown): TerminalNoRetryStatus | undefined {
  if (error && typeof error === 'object') {
    const record = error as Record<string, unknown>;
    for (const key of ['status', 'statusCode', 'httpStatus'] as const) {
      const direct = asStatus(record[key]);
      if (direct) return direct;
    }
    if ('cause' in record) {
      const nested = terminalStatusFromError(record.cause);
      if (nested) return nested;
    }
  }
  return extractAuthOrRateStatus(errorText(error));
}

export function classifyStageError(error: unknown): Pick<StageOutcome, 'status' | 'terminalStatus'> {
  const terminalStatus = terminalStatusFromError(error);
  if (terminalStatus) return { status: 'terminal_no_retry', terminalStatus };
  const message = errorText(error);
  const taxonomy = classifyFailureTaxonomy(message);
  if (taxonomy.category === 'budget_exceeded' || /\b(?:model_timeout|timeout(?:error)?|timed[ _-]out|ETIMEDOUT)\b/i.test(message)) {
    return { status: 'degraded_timeout' };
  }
  if ((error instanceof Error && error.name === 'AbortError')
      || /\b(?:run_cancel_requested|run_cancelled|cancelled|canceled|aborted|AbortError)\b/i.test(message)) {
    return { status: 'cancelled' };
  }
  return { status: 'error' };
}

function makeOutcome<T>(init: {
  name: string;
  status: ReasoningStageStatus;
  startedAt: number;
  finishedAt: number;
  deadline: number;
  remainingMsAtStart: number;
  attempts: number;
  fallbackUsed: boolean;
  value?: T;
  error?: unknown;
  terminalStatus?: TerminalNoRetryStatus;
}): StageOutcome<T> {
  return {
    name: init.name,
    status: init.status,
    ok: init.status === 'ok',
    degraded: init.status === 'degraded_timeout',
    ...(init.status === 'degraded_timeout' ? { degradedReason: 'timeout' as const } : {}),
    ...(init.status === 'ok' ? { value: init.value as T } : {}),
    ...(init.error !== undefined ? { error: errorText(init.error).slice(0, 500) } : {}),
    ...(init.terminalStatus ? { terminalStatus: init.terminalStatus } : {}),
    retries: 0,
    attempts: init.attempts,
    fallbackUsed: init.fallbackUsed,
    startedAt: init.startedAt,
    finishedAt: init.finishedAt,
    deadline: init.deadline,
    remainingMsAtStart: Math.max(0, init.remainingMsAtStart),
  };
}

class AsyncSemaphore {
  private active = 0;
  private readonly waiters: (() => void)[] = [];

  constructor(private readonly limit: number) {}

  async acquire(): Promise<void> {
    if (this.active < this.limit) {
      this.active += 1;
      return;
    }
    await new Promise<void>((resolve) => this.waiters.push(resolve));
  }

  release(): void {
    const next = this.waiters.shift();
    if (next) next();
    else this.active -= 1;
  }
}

async function serializedByLane<T>(lanes: Map<string, Promise<void>>, key: string, run: () => Promise<T>): Promise<T> {
  const prior = (lanes.get(key) ?? Promise.resolve()).then(() => undefined, () => undefined);
  let release!: () => void;
  const mine = new Promise<void>((resolve) => { release = resolve; });
  const tail = prior.then(() => mine);
  lanes.set(key, tail);
  await prior;
  try {
    return await run();
  } finally {
    release();
    if (lanes.get(key) === tail) lanes.delete(key);
  }
}

function laneKey<T>(branch: ReadOnlyBranch<T>): string | undefined {
  const key = branch.gpuKey ?? branch.gpuIndex;
  if (key === undefined) return undefined;
  return typeof key === 'number' ? 'gpu:' + key : 'lane:' + key;
}

function boundedConcurrency(requested: number, cap: number): number {
  return Math.min(positiveInteger(requested, 'max_concurrency'), positiveInteger(cap, 'max_concurrency_cap'));
}

export class AdaptiveBudgetGuard {
  readonly parentDeadline: number;
  private readonly reserveMs: number;
  private readonly now: Clock;
  private readonly defaultMaxConcurrency: number;

  constructor(options: AdaptiveBudgetGuardOptions) {
    if (!Number.isFinite(options.parentDeadline)) throw new TypeError('parent_deadline_must_be_finite_epoch_ms');
    this.parentDeadline = options.parentDeadline;
    this.reserveMs = nonNegativeFinite(options.reserveMs, 0, 'reserve_ms');
    this.now = options.now ?? Date.now;
    this.defaultMaxConcurrency = positiveInteger(options.maxConcurrency ?? 3, 'max_concurrency');
  }

  get deadline(): number {
    return this.parentDeadline - this.reserveMs;
  }

  remainingMs(): number {
    return remainingBudgetMs(this.deadline, this.now);
  }

  childDeadline(timeoutMs?: number): number {
    return deriveChildDeadline(this.parentDeadline, { reserveMs: this.reserveMs, timeoutMs, now: this.now });
  }

  classifyError(error: unknown): Pick<StageOutcome, 'status' | 'terminalStatus'> {
    return classifyStageError(error);
  }

  async runStage<T>(name: string, operation: StageOperation<T>, options: StageRunOptions<T> = {}): Promise<StageOutcome<T>> {
    if (typeof operation !== 'function') throw new TypeError('stage_operation_must_be_function');
    const deadline = this.childDeadline(options.timeoutMs);
    const first = await this.executeOnce(name, operation, deadline, false, options.signal);
    if (first.status !== 'error' || !options.fallback) return first;
    return this.executeOnce(name, options.fallback, deadline, true, options.signal, first.attempts);
  }

  /** Runs declared read-only branches concurrently in bounded global slots while serializing branches sharing one GPU/lane key. */
  async runReadOnlyBranches<T = unknown>(branches: readonly ReadOnlyBranch<T>[], options: ParallelBranchOptions = {}): Promise<StageOutcome<T>[]> {
    const limit = boundedConcurrency(options.maxConcurrency ?? this.defaultMaxConcurrency, options.maxConcurrencyCap ?? 8);
    const semaphore = new AsyncSemaphore(limit);
    const lanes = new Map<string, Promise<void>>();

    const executeBranch = async (branch: ReadOnlyBranch<T>): Promise<StageOutcome<T>> => {
      const startedAt = this.now();
      const deadline = this.childDeadline(branch.timeoutMs);
      if (branch.readOnly !== true) {
        return makeOutcome<T>({
          name: branch.name, status: 'rejected_non_read_only', startedAt, finishedAt: this.now(), deadline,
          remainingMsAtStart: deadline - startedAt, attempts: 0, fallbackUsed: false, error: 'read_only_declaration_required',
        });
      }
      const invoke = async (): Promise<StageOutcome<T>> => {
        await semaphore.acquire();
        try {
          return await this.runStage(branch.name, branch.run, {
            timeoutMs: branch.timeoutMs,
            signal: options.signal,
            fallback: branch.fallback,
          });
        } finally {
          semaphore.release();
        }
      };
      const key = laneKey(branch);
      return key ? serializedByLane(lanes, key, invoke) : invoke();
    };

    return Promise.all(branches.map((branch) => executeBranch(branch)));
  }

  private async executeOnce<T>(
    name: string,
    operation: StageOperation<T>,
    deadline: number,
    fallbackUsed: boolean,
    parentSignal: AbortSignal | undefined,
    priorAttempts = 0,
  ): Promise<StageOutcome<T>> {
    const startedAt = this.now();
    const remainingMsAtStart = deadline - startedAt;
    if (remainingMsAtStart <= 0) {
      return makeOutcome<T>({
        name, status: 'skipped_budget_exceeded', startedAt, finishedAt: this.now(), deadline,
        remainingMsAtStart, attempts: priorAttempts, fallbackUsed, error: 'run_budget_exceeded',
      });
    }
    if (parentSignal?.aborted) {
      return makeOutcome<T>({
        name, status: 'cancelled', startedAt, finishedAt: this.now(), deadline,
        remainingMsAtStart, attempts: priorAttempts, fallbackUsed, error: 'run_cancelled',
      });
    }

    const controller = new AbortController();
    let timedOut = false;
    let externallyAborted = false;
    let rejectTimeout!: (error: Error) => void;
    let rejectAbort!: (error: Error) => void;
    const timeoutPromise = new Promise<never>((_, reject) => { rejectTimeout = reject; });
    const abortPromise = new Promise<never>((_, reject) => { rejectAbort = reject; });
    const expire = () => {
      timedOut = true;
      const error = new ParentBudgetExceededError();
      controller.abort(error);
      rejectTimeout(error);
    };
    let timer: NodeJS.Timeout | undefined;
    const armTimer = (remainingMs: number) => {
      timer = setTimeout(() => {
        const remaining = deadline - this.now();
        if (remaining <= 0) expire();
        else armTimer(remaining);
      }, Math.min(remainingMs, 2_147_483_647));
    };
    armTimer(remainingMsAtStart);
    const onParentAbort = () => {
      externallyAborted = true;
      const error = new RunCancelledError();
      controller.abort(error);
      rejectAbort(error);
    };
    parentSignal?.addEventListener('abort', onParentAbort, { once: true });

    const context: BudgetContext = {
      parentDeadline: this.parentDeadline,
      deadline,
      remainingMs: remainingMsAtStart,
      signal: controller.signal,
    };
    const operationPromise = Promise.resolve().then(() => operation(context));
    void operationPromise.catch(() => undefined);

    try {
      const value = await Promise.race([operationPromise, timeoutPromise, abortPromise]);
      if (this.now() >= deadline) throw new ParentBudgetExceededError();
      const finishedAt = this.now();
      return makeOutcome<T>({
        name, status: 'ok', startedAt, finishedAt, deadline, remainingMsAtStart,
        attempts: priorAttempts + 1, fallbackUsed, value,
      });
    } catch (error) {
      const classified = classifyStageError(error);
      const status: ReasoningStageStatus = timedOut || error instanceof ParentBudgetExceededError
        ? 'degraded_timeout'
        : externallyAborted || error instanceof RunCancelledError
          ? 'cancelled'
          : classified.status;
      const finishedAt = this.now();
      return makeOutcome<T>({
        name, status, startedAt, finishedAt, deadline, remainingMsAtStart,
        attempts: priorAttempts + 1, fallbackUsed, error,
        ...(classified.terminalStatus ? { terminalStatus: classified.terminalStatus } : {}),
      });
    } finally {
      clearTimeout(timer);
      parentSignal?.removeEventListener('abort', onParentAbort);
    }
  }
}
