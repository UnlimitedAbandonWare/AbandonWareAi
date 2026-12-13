import type { Risk, Severity } from '../contracts/types';
import { terminalStatusFromError, type TerminalNoRetryStatus } from './adaptive-budget-guard';

export const PARALLEL_RACE_LOCAL_TIMEOUT_CAP_MS = 12_000;
export const PARALLEL_RACE_DEFAULT_GRACE_MS = 1_500;

export type ParallelRaceLane = 'sol' | 'local';
export type ParallelRaceClock = () => number;

export interface ParallelRaceLaneControl {
  controller: AbortController;
  signal: AbortSignal;
  check(): void;
}

export interface ParallelRaceLaneContext {
  lane: ParallelRaceLane;
  signal: AbortSignal;
  controller?: AbortController;
  control?: ParallelRaceLaneControl;
  parentSignal?: AbortSignal;
  deadline?: number;
  startedAt: number;
}

export type ParallelRaceOperation<T> = (context: ParallelRaceLaneContext) => T | Promise<T>;

export interface ParallelRaceCoordinatorOptions<TSol = unknown, TLocal = unknown> {
  solSynthesis?: ParallelRaceOperation<TSol>;
  sol?: ParallelRaceOperation<TSol>;
  primarySolSynthesis?: ParallelRaceOperation<TSol>;
  localProbe?: ParallelRaceOperation<TLocal> | null;
  localCounterexampleProbe?: ParallelRaceOperation<TLocal> | null;
  warmLocalProbe?: ParallelRaceOperation<TLocal> | null;
  local?: ParallelRaceOperation<TLocal> | null;
  parentSignal?: AbortSignal;
  signal?: AbortSignal;
  deadline?: number;
  localTimeoutMs?: number;
  graceMs?: number;
  now?: ParallelRaceClock;
  existingCounterexamples?: unknown;
  extractCounterexamples?: (value: unknown, lane: ParallelRaceLane) => unknown;
  mergeCounterexamples?: (existing: Risk[], incoming: Risk[]) => Risk[];
  attachCounterexamples?: (sol: TSol, attached: Risk[], merged: Risk[]) => TSol;
}

export interface ParallelRaceNoRetryEvent {
  lane: ParallelRaceLane;
  status: TerminalNoRetryStatus;
  error: string;
}

export type ParallelRaceLocalStatus =
  | 'disabled'
  | 'skipped_no_budget'
  | 'attached'
  | 'no_new_high_critical'
  | 'failed'
  | 'timeout'
  | 'cancelled'
  | 'terminal_no_retry'
  | 'aborted_after_grace'
  | 'aborted_after_sol_failure'
  | 'aborted_after_sol_no_retry';

export interface ParallelRaceLocalOutcome<TLocal = unknown> {
  status: ParallelRaceLocalStatus;
  value?: TLocal;
  error?: string;
  terminalStatus?: TerminalNoRetryStatus;
  startedAt?: number;
  finishedAt?: number;
  durationMs?: number;
  aborted: boolean;
  abortReason?: string;
  withinGrace: boolean;
  counterexamples: Risk[];
  novelCounterexamples: Risk[];
}

export interface ParallelRaceReviewAttachment {
  source: 'warm_local_probe';
  attached: boolean;
  counterexamples: Risk[];
  mergedCounterexamples: Risk[];
}

export interface ParallelRaceTiming {
  solStartedAt: number;
  solFinishedAt: number;
  solDurationMs: number;
  localStartedAt?: number;
  localFinishedAt?: number;
  localDurationMs?: number;
  graceWaitMs: number;
  returnedAt: number;
  totalDurationMs: number;
}

export interface ParallelRaceResult<TSol = unknown, TLocal = unknown> {
  status: 'ok' | 'terminal_no_retry';
  sol: TSol;
  primarySol: TSol;
  localProbe: ParallelRaceLocalOutcome<TLocal>;
  attachedCounterexamples: Risk[];
  mergedCounterexamples: Risk[];
  counterexamples: Risk[];
  review: ParallelRaceReviewAttachment;
  noRetryEvents: ParallelRaceNoRetryEvent[];
  timing: ParallelRaceTiming;
}

type Settled<T> =
  | { status: 'fulfilled'; value: T; finishedAt: number }
  | { status: 'rejected'; reason: unknown; finishedAt: number };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function errorText(error: unknown): string {
  if (error instanceof Error) return error.message;
  try {
    return String(error);
  } catch {
    return 'unknown_error';
  }
}

function nonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}

function cleanOptional(value: unknown): string | undefined {
  return nonEmptyString(value) ? value.trim() : undefined;
}

function normalizeSeverity(value: unknown): Severity {
  const text = typeof value === 'string' ? value.trim().toLowerCase() : '';
  if (text === 'critical' || text === 'high' || text === 'med' || text === 'low') return text;
  return 'med';
}

function normalizeRisk(value: unknown, index: number): Risk | null {
  if (nonEmptyString(value)) {
    return { id: `local-${index + 1}`, claim: value.trim(), severity: 'med' };
  }
  if (!isRecord(value)) return null;
  const condition = cleanOptional(value.condition);
  const consequence = cleanOptional(value.consequence);
  const joinedCondition = [condition, consequence].filter(Boolean).join(' ');
  const claim = cleanOptional(value.claim)
    ?? cleanOptional(value.hypothesis)
    ?? cleanOptional(value.text)
    ?? cleanOptional(value.summary)
    ?? (joinedCondition || undefined);
  if (!claim) return null;
  const risk: Risk = {
    id: cleanOptional(value.id) ?? `local-${index + 1}`,
    claim,
    severity: normalizeSeverity(value.severity),
  };
  const repro = cleanOptional(value.repro);
  const evidence = cleanOptional(value.evidence);
  const fix = cleanOptional(value.fix);
  if (repro) risk.repro = repro;
  if (evidence) risk.evidence = evidence;
  if (fix) risk.fix = fix;
  return risk;
}

function collectRiskLike(value: unknown, output: Risk[], depth: number): void {
  if (depth > 4 || value == null) return;
  if (Array.isArray(value)) {
    value.forEach((entry) => collectRiskLike(entry, output, depth + 1));
    return;
  }
  const direct = normalizeRisk(value, output.length);
  if (direct && (nonEmptyString(value) || !isRecord(value) || value.claim !== undefined || value.condition !== undefined || value.hypothesis !== undefined || value.text !== undefined || value.summary !== undefined)) {
    output.push(direct);
    return;
  }
  if (!isRecord(value)) return;
  for (const key of ['counterexamples', 'counterExamples', 'risks', 'hypotheses', 'findings'] as const) {
    if (key in value) collectRiskLike(value[key], output, depth + 1);
  }
  for (const key of ['parsed', 'negative', 'counterexample', 'output', 'result', 'value'] as const) {
    if (key in value) collectRiskLike(value[key], output, depth + 1);
  }
}

function canonicalRiskText(text: string): string {
  return text.toLowerCase().replace(/[^a-z0-9가-힣]+/giu, ' ').trim().replace(/\s+/g, ' ');
}

function riskKeys(risk: Risk): string[] {
  const keys = [`claim:${canonicalRiskText(risk.claim)}`];
  if (risk.id.trim()) keys.push(`id:${risk.id.trim().toLowerCase()}`);
  return keys;
}

function dedupeRisks(risks: Risk[]): Risk[] {
  const seen = new Set<string>();
  const output: Risk[] = [];
  for (const risk of risks) {
    const keys = riskKeys(risk);
    if (keys.some((key) => seen.has(key))) continue;
    for (const key of keys) seen.add(key);
    output.push(risk);
  }
  return output;
}

export function extractParallelRaceCounterexamples(value: unknown): Risk[] {
  const output: Risk[] = [];
  collectRiskLike(value, output, 0);
  return dedupeRisks(output);
}

export function terminalStatusFromRaceValue(value: unknown, depth = 0): TerminalNoRetryStatus | undefined {
  const direct = terminalStatusFromError(value);
  if (direct) return direct;
  const directText = value instanceof Error ? value.message : typeof value === 'string' ? value : '';
  if (/\b(?:codex_auth_or_rate_limit_no_retry|provider_rate_limited|provider_rate_limit)\b/i.test(directText)) return 429;
  if (/\b(?:provider_auth_denied|provider_auth)\b/i.test(directText)) return 401;
  if (depth >= 3 || !isRecord(value)) return undefined;
  for (const key of ['error', 'message', 'reason'] as const) {
    const text = value[key];
    if (typeof text === 'string') {
      const status = terminalStatusFromRaceValue(text, depth + 1);
      if (status) return status;
    }
  }
  for (const key of ['llm', 'cause', 'error', 'result', 'output'] as const) {
    if (value[key] && typeof value[key] === 'object') {
      const status = terminalStatusFromRaceValue(value[key], depth + 1);
      if (status) return status;
    }
  }
  return undefined;
}

function raceErrorText(value: unknown, depth = 0): string {
  if (value instanceof Error) return value.message;
  if (typeof value === 'string') return value;
  if (depth >= 3 || !isRecord(value)) return errorText(value);
  for (const key of ['error', 'message', 'reason'] as const) {
    if (nonEmptyString(value[key])) return value[key].trim();
  }
  for (const key of ['llm', 'cause', 'error', 'result', 'output'] as const) {
    if (value[key] && typeof value[key] === 'object') {
      const nested = raceErrorText(value[key], depth + 1);
      if (nested && nested !== '[object Object]') return nested;
    }
  }
  return errorText(value);
}

function boundedMs(value: number | undefined, fallback: number, cap: number, field: string): number {
  const resolved = value ?? fallback;
  if (!Number.isFinite(resolved) || resolved < 0) throw new TypeError(`${field}_must_be_non_negative_finite_ms`);
  return Math.min(Math.floor(resolved), cap);
}

function invokeOperation<T>(operation: ParallelRaceOperation<T>, context: ParallelRaceLaneContext): Promise<T> {
  try {
    return Promise.resolve(operation(context));
  } catch (error) {
    return Promise.reject(error);
  }
}

function settledPromise<T>(promise: Promise<T>, finishedAt: () => number): Promise<Settled<T>> {
  return promise.then(
    (value) => ({ status: 'fulfilled' as const, value, finishedAt: finishedAt() }),
    (reason) => ({ status: 'rejected' as const, reason, finishedAt: finishedAt() }),
  );
}

function unrefTimer(timer: NodeJS.Timeout): void {
  if (typeof timer.unref === 'function') timer.unref();
}

function abortController(controller: AbortController, reason: string): void {
  if (!controller.signal.aborted) controller.abort(reason);
}

function isTimeoutError(error: unknown): boolean {
  return /\b(?:timeout|timed[ _-]out|ETIMEDOUT|local_probe_timeout)\b/i.test(errorText(error));
}

function isAbortLike(error: unknown): boolean {
  if (error instanceof Error && error.name === 'AbortError') return true;
  return /\b(?:abort(?:ed)?|cancel(?:led|ed)|run_cancel(?:led|_requested)?)\b/i.test(errorText(error));
}

function defaultAttachCounterexamples<TSol>(sol: TSol, attached: Risk[], merged: Risk[]): TSol {
  if (!attached.length || !isRecord(sol)) return sol;
  const priorRace = isRecord(sol.parallelRace) ? sol.parallelRace : {};
  return {
    ...sol,
    counterexamples: merged,
    reviewCounterexamples: attached,
    parallelRace: {
      ...priorRace,
      source: 'warm_local_probe',
      attachedCounterexamples: attached,
      mergedCounterexamples: merged,
    },
  } as TSol;
}

function resolveInvocation<TSol, TLocal>(
  first: ParallelRaceCoordinatorOptions<TSol, TLocal> | ParallelRaceOperation<TSol>,
  second?: ParallelRaceOperation<TLocal> | null,
  third?: Partial<ParallelRaceCoordinatorOptions<TSol, TLocal>>,
): {
  solOperation: ParallelRaceOperation<TSol>;
  localOperation?: ParallelRaceOperation<TLocal> | null;
  options: ParallelRaceCoordinatorOptions<TSol, TLocal>;
} {
  if (typeof first === 'function') {
    return {
      solOperation: first,
      localOperation: second,
      options: { ...(third || {}) } as ParallelRaceCoordinatorOptions<TSol, TLocal>,
    };
  }
  if (!isRecord(first)) throw new TypeError('sol_synthesis_operation_required');
  const options = first as ParallelRaceCoordinatorOptions<TSol, TLocal>;
  const solOperation = options.solSynthesis ?? options.sol ?? options.primarySolSynthesis;
  if (typeof solOperation !== 'function') throw new TypeError('sol_synthesis_operation_required');
  const localOperation = options.localProbe ?? options.localCounterexampleProbe ?? options.warmLocalProbe ?? options.local;
  return { solOperation, localOperation, options };
}

async function executeParallelRace<TSol, TLocal>(
  solOperation: ParallelRaceOperation<TSol>,
  localOperation: ParallelRaceOperation<TLocal> | null | undefined,
  options: ParallelRaceCoordinatorOptions<TSol, TLocal>,
): Promise<ParallelRaceResult<TSol, TLocal>> {
  const now = options.now ?? Date.now;
  const parentSignal = options.parentSignal ?? options.signal;
  const graceMs = boundedMs(options.graceMs, PARALLEL_RACE_DEFAULT_GRACE_MS, PARALLEL_RACE_DEFAULT_GRACE_MS, 'grace_ms');
  const requestedLocalTimeoutMs = boundedMs(options.localTimeoutMs, PARALLEL_RACE_LOCAL_TIMEOUT_CAP_MS, PARALLEL_RACE_LOCAL_TIMEOUT_CAP_MS, 'local_timeout_ms');
  if (options.deadline !== undefined && !Number.isFinite(options.deadline)) throw new TypeError('deadline_must_be_finite_epoch_ms');

  const startedAt = now();
  const solStartedAt = startedAt;
  const solSignal = parentSignal ?? new AbortController().signal;
  const localController = new AbortController();
  let localAbortReason: string | undefined;
  const abortLocal = (reason: string) => {
    if (!localAbortReason) localAbortReason = reason;
    abortController(localController, reason);
  };
  const onParentAbort = () => abortLocal('parent_abort');
  if (parentSignal) {
    if (parentSignal.aborted) onParentAbort();
    else parentSignal.addEventListener('abort', onParentAbort, { once: true });
  }

  const solContext: ParallelRaceLaneContext = {
    lane: 'sol',
    signal: solSignal,
    ...(parentSignal ? { parentSignal } : {}),
    ...(options.deadline !== undefined ? { deadline: options.deadline } : {}),
    startedAt,
  };
  const solPromise = invokeOperation(solOperation, solContext);
  const solSettledPromise = settledPromise(solPromise, now);

  let localStartedAt: number | undefined;
  let localSettledPromise: Promise<Settled<TLocal>> | undefined;
  let localTimer: NodeJS.Timeout | undefined;
  let localFinished = false;
  let localTimeoutFired = false;
  let localStartedRealtime = 0;
  let effectiveLocalTimeoutMs = requestedLocalTimeoutMs;

  if (typeof localOperation === 'function') {
    if (options.deadline !== undefined) {
      effectiveLocalTimeoutMs = Math.max(0, Math.min(effectiveLocalTimeoutMs, Math.floor(options.deadline - startedAt)));
    }
    if (effectiveLocalTimeoutMs > 0) {
      localStartedAt = now();
      localStartedRealtime = Date.now();
      localTimer = setTimeout(() => {
        localTimeoutFired = true;
        abortLocal('local_probe_timeout');
      }, effectiveLocalTimeoutMs);
      unrefTimer(localTimer);
      const localControl: ParallelRaceLaneControl = {
        controller: localController,
        signal: localController.signal,
        check() {
          if (localController.signal.aborted) throw new Error('run_cancel_requested');
        },
      };
      const localContext: ParallelRaceLaneContext = {
        lane: 'local',
        signal: localController.signal,
        controller: localController,
        control: localControl,
        ...(parentSignal ? { parentSignal } : {}),
        ...(options.deadline !== undefined ? { deadline: Math.min(options.deadline, startedAt + effectiveLocalTimeoutMs) } : {}),
        startedAt: localStartedAt,
      };
      const localPromise = invokeOperation(localOperation, localContext);
      localSettledPromise = localPromise.then(
        (value) => {
          localFinished = true;
          if (localTimer) clearTimeout(localTimer);
          return { status: 'fulfilled' as const, value, finishedAt: now() };
        },
        (reason) => {
          localFinished = true;
          if (localTimer) clearTimeout(localTimer);
          abortLocal(localTimeoutFired ? 'local_probe_timeout' : 'local_probe_failed');
          return { status: 'rejected' as const, reason, finishedAt: now() };
        },
      );
    }
  }

  const cleanup = () => {
    if (parentSignal) parentSignal.removeEventListener('abort', onParentAbort);
    if (localTimer) clearTimeout(localTimer);
  };

  const solSettled = await solSettledPromise;
  const solFinishedAt = solSettled.finishedAt;

  if (solSettled.status === 'rejected') {
    abortLocal('sol_failed');
    cleanup();
    throw solSettled.reason;
  }

  const solValue = solSettled.value;
  const solTerminalStatus = terminalStatusFromRaceValue(solValue);
  const noRetryEvents: ParallelRaceNoRetryEvent[] = [];
  if (solTerminalStatus) {
    noRetryEvents.push({ lane: 'sol', status: solTerminalStatus, error: raceErrorText(solValue).slice(0, 500) });
  }

  let graceWaitMs = 0;
  let finalLocalSettled: Settled<TLocal> | undefined;
  let localCompletion: 'disabled' | 'skipped' | 'settled' | 'within_grace' | 'expired' | 'terminal_stop' = 'disabled';

  if (localSettledPromise && localStartedAt !== undefined) {
    if (localFinished) {
      finalLocalSettled = await localSettledPromise;
      localCompletion = 'settled';
    } else if (localTimeoutFired) {
      abortLocal('local_probe_timeout');
      localCompletion = 'expired';
    } else if (solTerminalStatus) {
      abortLocal('sol_terminal_no_retry');
      localCompletion = 'terminal_stop';
    } else {
      const localElapsedRealtime = Date.now() - localStartedRealtime;
      const remainingToLocalCap = Math.max(0, effectiveLocalTimeoutMs - localElapsedRealtime);
      const waitMs = Math.min(graceMs, remainingToLocalCap);
      if (waitMs > 0) {
        const waitStartedRealtime = Date.now();
        let graceTimer: NodeJS.Timeout | undefined;
        const expired = new Promise<false>((resolve) => {
          graceTimer = setTimeout(() => resolve(false), waitMs);
          unrefTimer(graceTimer);
        });
        const won = await Promise.race([
          localSettledPromise.then(() => true),
          expired,
        ]);
        if (graceTimer) clearTimeout(graceTimer);
        graceWaitMs = Math.max(0, Date.now() - waitStartedRealtime);
        if (won) {
          finalLocalSettled = await localSettledPromise;
          localCompletion = 'within_grace';
        } else {
          abortLocal('local_probe_grace_expired');
          localCompletion = 'expired';
        }
      } else {
        abortLocal(graceMs === 0 ? 'local_probe_grace_expired' : 'local_probe_timeout');
        localCompletion = 'expired';
      }
    }
  } else if (typeof localOperation === 'function') {
    localCompletion = 'skipped';
  }

  const extract = (value: unknown, lane: ParallelRaceLane): Risk[] => {
    const extracted = options.extractCounterexamples ? options.extractCounterexamples(value, lane) : value;
    return extractParallelRaceCounterexamples(extracted);
  };

  const existingCounterexamples = dedupeRisks([
    ...extract(options.existingCounterexamples || [], 'sol'),
    ...extract(solValue, 'sol'),
  ]);

  let localCounterexamples: Risk[] = [];
  let novelCounterexamples: Risk[] = [];
  let localStatus: ParallelRaceLocalStatus = localCompletion === 'skipped' ? 'skipped_no_budget' : 'disabled';
  let localError: string | undefined;
  let localTerminalStatus: TerminalNoRetryStatus | undefined;
  let localValue: TLocal | undefined;
  let localFinishedAt: number | undefined;

  if (finalLocalSettled) {
    localFinishedAt = finalLocalSettled.finishedAt;
    const terminalSource = finalLocalSettled.status === 'fulfilled' ? finalLocalSettled.value : finalLocalSettled.reason;
    localTerminalStatus = terminalStatusFromRaceValue(terminalSource);
    if (localTerminalStatus) {
      noRetryEvents.push({ lane: 'local', status: localTerminalStatus, error: raceErrorText(terminalSource).slice(0, 500) });
    }
    if (finalLocalSettled.status === 'fulfilled') {
      localValue = finalLocalSettled.value;
      localCounterexamples = extract(finalLocalSettled.value, 'local');
      const severe = localCounterexamples.filter((risk) => risk.severity === 'high' || risk.severity === 'critical');
      const existingKeys = new Set(existingCounterexamples.flatMap(riskKeys));
      novelCounterexamples = severe.filter((risk) => !riskKeys(risk).some((key) => existingKeys.has(key)));
      if (localTerminalStatus) localStatus = 'terminal_no_retry';
      else localStatus = novelCounterexamples.length ? 'attached' : 'no_new_high_critical';
    } else {
      localError = raceErrorText(finalLocalSettled.reason).slice(0, 500);
      if (localTerminalStatus) localStatus = 'terminal_no_retry';
      else if (localTimeoutFired || isTimeoutError(finalLocalSettled.reason)) localStatus = 'timeout';
      else if (parentSignal?.aborted || isAbortLike(finalLocalSettled.reason)) localStatus = 'cancelled';
      else localStatus = 'failed';
    }
  } else if (localSettledPromise) {
    if (localCompletion === 'terminal_stop') localStatus = 'aborted_after_sol_no_retry';
    else if (localCompletion === 'expired' && (localTimeoutFired || localAbortReason === 'local_probe_timeout')) localStatus = 'timeout';
    else if (localCompletion === 'expired') localStatus = 'aborted_after_grace';
    else localStatus = 'aborted_after_grace';
    localError = localAbortReason;
  }

  const mergedCounterexamples = options.mergeCounterexamples
    ? options.mergeCounterexamples(existingCounterexamples, novelCounterexamples)
    : dedupeRisks([...existingCounterexamples, ...novelCounterexamples]);
  const attachedSol = novelCounterexamples.length
    ? (options.attachCounterexamples
      ? options.attachCounterexamples(solValue, novelCounterexamples, mergedCounterexamples)
      : defaultAttachCounterexamples(solValue, novelCounterexamples, mergedCounterexamples))
    : solValue;

  const returnedAt = now();
  const localDurationMs = localStartedAt !== undefined && localFinishedAt !== undefined
    ? Math.max(0, localFinishedAt - localStartedAt)
    : undefined;
  const localOutcome: ParallelRaceLocalOutcome<TLocal> = {
    status: localStatus,
    ...(localValue !== undefined ? { value: localValue } : {}),
    ...(localError ? { error: localError } : {}),
    ...(localTerminalStatus ? { terminalStatus: localTerminalStatus } : {}),
    ...(localStartedAt !== undefined ? { startedAt: localStartedAt } : {}),
    ...(localFinishedAt !== undefined ? { finishedAt: localFinishedAt } : {}),
    ...(localDurationMs !== undefined ? { durationMs: localDurationMs } : {}),
    aborted: localController.signal.aborted,
    ...(localAbortReason ? { abortReason: localAbortReason } : {}),
    withinGrace: localCompletion === 'within_grace' || (localCompletion === 'settled' && finalLocalSettled !== undefined),
    counterexamples: localCounterexamples,
    novelCounterexamples,
  };

  cleanup();
  return {
    status: solTerminalStatus ? 'terminal_no_retry' : 'ok',
    sol: attachedSol,
    primarySol: attachedSol,
    localProbe: localOutcome,
    attachedCounterexamples: novelCounterexamples,
    mergedCounterexamples,
    counterexamples: mergedCounterexamples,
    review: {
      source: 'warm_local_probe',
      attached: novelCounterexamples.length > 0,
      counterexamples: novelCounterexamples,
      mergedCounterexamples,
    },
    noRetryEvents,
    timing: {
      solStartedAt,
      solFinishedAt,
      solDurationMs: Math.max(0, solFinishedAt - solStartedAt),
      ...(localStartedAt !== undefined ? { localStartedAt } : {}),
      ...(localFinishedAt !== undefined ? { localFinishedAt } : {}),
      ...(localDurationMs !== undefined ? { localDurationMs } : {}),
      graceWaitMs,
      returnedAt,
      totalDurationMs: Math.max(0, returnedAt - startedAt),
    },
  };
}

export class ParallelRaceCoordinator {
  constructor(private readonly defaults: ParallelRaceCoordinatorOptions = {}) {}

  async runParallelLocalAndSol<TSol = unknown, TLocal = unknown>(
    first: ParallelRaceCoordinatorOptions<TSol, TLocal> | ParallelRaceOperation<TSol>,
    second?: ParallelRaceOperation<TLocal> | null,
    third?: Partial<ParallelRaceCoordinatorOptions<TSol, TLocal>>,
  ): Promise<ParallelRaceResult<TSol, TLocal>> {
    const invocation = resolveInvocation(first, second, third);
    const options = { ...this.defaults, ...invocation.options } as ParallelRaceCoordinatorOptions<TSol, TLocal>;
    const localOperation = invocation.localOperation ?? options.localProbe ?? options.localCounterexampleProbe ?? options.warmLocalProbe ?? options.local;
    return executeParallelRace(invocation.solOperation, localOperation, options);
  }

  static async runParallelLocalAndSol<TSol = unknown, TLocal = unknown>(
    first: ParallelRaceCoordinatorOptions<TSol, TLocal> | ParallelRaceOperation<TSol>,
    second?: ParallelRaceOperation<TLocal> | null,
    third?: Partial<ParallelRaceCoordinatorOptions<TSol, TLocal>>,
  ): Promise<ParallelRaceResult<TSol, TLocal>> {
    const invocation = resolveInvocation(first, second, third);
    return executeParallelRace(invocation.solOperation, invocation.localOperation, invocation.options);
  }
}

export async function runParallelLocalAndSol<TSol = unknown, TLocal = unknown>(
  first: ParallelRaceCoordinatorOptions<TSol, TLocal> | ParallelRaceOperation<TSol>,
  second?: ParallelRaceOperation<TLocal> | null,
  third?: Partial<ParallelRaceCoordinatorOptions<TSol, TLocal>>,
): Promise<ParallelRaceResult<TSol, TLocal>> {
  return ParallelRaceCoordinator.runParallelLocalAndSol(first, second, third);
}
