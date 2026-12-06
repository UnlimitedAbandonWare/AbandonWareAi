import { Injectable } from '@nestjs/common';
import * as fs from 'fs';
import { IterationRecord, MetricEvent, RunRecord, Verdict } from '../contracts/types';
import { RbConfigService } from '../config/rb-config.service';
import { classifyFailureCause } from '../policy/api-task-classifier';

type ObservedSource = 'live' | 'harness';
type Source = ObservedSource | 'NOT_OBSERVED';
type ObservationWindow = { sinceIso: string | null; untilIso: string | null };
type Observation = { source?: ObservedSource; observationWindow?: ObservationWindow };
type TelegramBaseline = { sent: number; receivedStuck: number; sendStartedAmbiguous: number; total: number };
type TelegramObservation = Observation & {
  sent: number;
  queuedOrRunning: number;
  deliveryUnknown: number;
  totalValid: number;
  ackLatenciesMs?: number[];
  turnaroundMs?: number[];
};
type OperationalObservation = Observation & {
  /** Count fenced 401/403/429 failures audited and how many were retried. */
  retryAudit?: { fencedFailures: number; retried: number };
  atomicPersistence?: { recovered: number; attempts: number };
};
export type KpiReportOptions = {
  sinceIso?: string;
  runSource?: ObservedSource;
  telegramBaseline?: TelegramBaseline;
  telegramObserved?: TelegramObservation;
  operationalObserved?: OperationalObservation;
};

const historicalTelegram: TelegramBaseline = { sent: 13, receivedStuck: 56, sendStartedAmbiguous: 3, total: 85 };
const unknownWindow: ObservationWindow = { sinceIso: null, untilIso: null };
const tiers = ['local', 'mid', 'high', 'unknown'] as const;
const cancellationErrors = ['run_cancelled', 'cancel_cleanup_unverified', 'cancel_interrupted_cleanup_unverified'];
const interruptionErrors = ['interrupted', 'cancel_interrupted_cleanup_unverified'];
const collaborationFailures = ['provider_rate_limited', 'provider_auth_denied', 'gpu_resource_block', 'budget_exceeded'] as const;
const round = (value: number) => +value.toFixed(3);
type CallReceipt = { branch: string; provider: string; model: string; promptTokens: number; completionTokens: number };

function ratio(numerator: number | null, denominator: number | null) {
  return { numerator, denominator, rate: numerator !== null && denominator ? round(numerator / denominator) : null };
}

function provenance(source: Source, observationWindow: ObservationWindow, baseline: unknown = null) {
  return { source, observationWindow, baseline };
}

function observation(input?: Observation, present = !!input) {
  return provenance(present ? input?.source ?? 'harness' : 'NOT_OBSERVED', input?.observationWindow ?? unknownWindow);
}

function timings(values: number[]) {
  const sorted = values.filter((ms) => Number.isFinite(ms) && ms >= 0).sort((a, b) => a - b);
  const count = sorted.length;
  const sum = sorted.reduce((total, ms) => total + ms, 0);
  // Nearest rank keeps small-sample percentiles on an observed duration.
  const percentile = (p: number) => count ? sorted[Math.ceil(count * p) - 1] : null;
  return { numerator: count ? sum : null, denominator: count, p50Ms: percentile(0.5), p95Ms: percentile(0.95),
    meanMs: count ? round(sum / count) : null };
}

function runTier(run: RunRecord) {
  if (run.modelTier) return run.modelTier;
  for (let n = run.iterations.length - 1; n >= 0; n--) {
    const tier = run.iterations[n].modelTier;
    if (tier) return tier;
  }
  return 'unknown';
}

function callTier({ branch, model, provider }: CallReceipt) {
  if (provider === 'codex-oauth' || /^gpt-6\.[12]-sol(?:@|$)/i.test(model)) return 'high';
  if (provider !== 'ollama') return 'unknown';
  return branch === 'neutral' || /^hermes4:/i.test(model) ? 'mid' : 'local';
}

function telegramKpis(opts: KpiReportOptions) {
  const b = opts.telegramBaseline ?? historicalTelegram;
  const t = opts.telegramObserved;
  const meta = observation(t);
  const ackLatency = { ...timings(t?.ackLatenciesMs ?? []), ...observation(t, t?.ackLatenciesMs !== undefined) };
  return {
    telegramReplySuccessRate: {
      ...ratio(t?.sent ?? null, t?.totalValid ?? null), ...meta,
      baseline: { ...ratio(b.sent, b.total), sendStartedAmbiguous: ratio(b.sendStartedAmbiguous, b.total) },
    },
    requestStallAndAckLatency: {
      ...ratio(t?.queuedOrRunning ?? null, t?.totalValid ?? null), ...meta,
      baseline: ratio(b.receivedStuck, b.total),
      p50Ms: ackLatency.p50Ms, p95Ms: ackLatency.p95Ms, ackLatency,
    },
  };
}

function turnaround(finished: RunRecord[], runMeta: ReturnType<typeof provenance>, telegram?: TelegramObservation) {
  const duration = (run: RunRecord) => Date.parse(run.finishedAt!) - Date.parse(run.startedAt);
  const telegramTimes = telegram?.turnaroundMs ?? [];
  const telegramStats = timings(telegramTimes);
  const telegramMeta = observation(telegram, telegramStats.denominator > 0);
  const runStats = timings(finished.map(duration));
  const sources = [runStats.denominator ? runMeta.source : 'NOT_OBSERVED', telegramMeta.source];
  const source = sources.includes('harness') ? 'harness' : sources.includes('live') ? 'live' : 'NOT_OBSERVED';
  const combinedWindow = runStats.denominator && telegramStats.denominator ? unknownWindow
    : runStats.denominator ? runMeta.observationWindow : telegramMeta.observationWindow;
  return {
    ...timings([...finished.map(duration), ...telegramTimes]), ...provenance(source, combinedWindow),
    persistedRuns: { ...runStats, ...runMeta },
    telegram: { ...telegramStats, ...telegramMeta },
    byModelTier: Object.fromEntries(tiers.map((tier) => [
      tier, timings(finished.filter((run) => runTier(run) === tier).map(duration)),
    ])),
  };
}

function resolution(finished: RunRecord[]) {
  const withTest = finished.filter((run) => run.iterations.some((it) =>
    it.verdict?.evidence?.some((e) => e.kind === 'test')));
  const verified = withTest.filter((run) => run.status === 'accepted' && run.iterations.some((it) =>
    it.verdict?.evidence?.some((e) => e.kind === 'test' && e.ok && e.exitCode === 0)));
  const tested = new Set(withTest);
  const withoutTest = finished.filter((run) => !tested.has(run));
  return { ...ratio(verified.length, withTest.length),
    dryOrAdvisoryCompletion: ratio(withoutTest.filter((run) => run.status === 'accepted').length, withoutTest.length) };
}

function critique(iterations: IterationRecord[]) {
  const critiques = iterations.filter((it) => it.negative);
  const caught = critiques.filter((it) => (it.verdict?.confirmedRisks?.length ?? 0) > 0);
  const discounted = critiques.reduce((sum, it) => sum + (it.verdict?.discountedRisks?.length ?? 0), 0);
  // Older receipts may retain only the verdict's adjudicated risks.
  const raised = critiques.reduce((sum, it) => sum + Math.max(it.negative?.parsed?.risks?.length ?? 0,
    (it.verdict?.confirmedRisks?.length ?? 0) + (it.verdict?.discountedRisks?.length ?? 0)), 0);
  return { ...ratio(caught.length, critiques.length), overGuardDiscountRate: ratio(discounted, raised) };
}

type ReframeVerdict = Verdict & { reframeRequired?: boolean; repeatedFailureCauses?: string[] };
function hasRepeatedCause(run: RunRecord) {
  const seen = new Set<string>();
  return run.iterations.some((it) => {
    const verdict: ReframeVerdict | undefined = it.verdict;
    if (verdict?.repeatedFailureCauses?.length) return true;
    const causes = new Set(verdict?.failureCauses?.map((cause) => cause.split(/[(:]/, 1)[0]).filter(Boolean));
    const repeated = [...causes].some((cause) => seen.has(cause));
    for (const cause of causes) seen.add(cause);
    return repeated;
  });
}

function recordedBranches(run: RunRecord) {
  return [...run.iterations.flatMap((it) => [it.positive, it.negative, it.neutral]), run.finalVerify];
}

function efficiency(runs: RunRecord[], iterations: IterationRecord[], reverseCalls: CallReceipt[]) {
  const byModelTier = Object.fromEntries(tiers.map((tier) => {
    const tierRuns = runs.filter((run) => runTier(run) === tier);
    return [tier, { runs: tierRuns.length, calls: 0, tokens: { prompt: 0, completion: 0 }, escalations: 0,
      averageIterations: ratio(tierRuns.reduce((total, run) => total + run.iterations.length, 0), tierRuns.length).rate,
      reworkRate: ratio(tierRuns.filter((run) => run.iterations.length > 1).length, tierRuns.length) }];
  }));
  const countCall = (call: CallReceipt) => {
    const stats = byModelTier[callTier(call)];
    stats.calls++;
    stats.tokens.prompt += call.promptTokens;
    stats.tokens.completion += call.completionTokens;
  };
  for (const call of reverseCalls) countCall(call);
  for (const run of runs) {
    for (const escalation of run.escalations ?? []) {
      const tier = byModelTier[escalation.toTier] ?? byModelTier.unknown;
      tier.escalations++;
    }
    for (const call of recordedBranches(run)) {
      if (!call?.llm?.usage) continue;
      countCall({ branch: call.branch, provider: call.llm.provider, model: call.llm.model, ...call.llm.usage });
    }
  }
  const reworkRate = ratio(runs.filter((run) => run.iterations.length > 1).length, runs.length);
  return { ...reworkRate, reworkRate, byModelTier, recordedReverseCalls: reverseCalls.length,
    averageIterations: ratio(iterations.length, runs.length).rate,
    repeatedCauseRunCount: runs.filter(hasRepeatedCause).length,
    reframeActivationCount: iterations.filter((it) => it.reverse
      || (it.verdict as ReframeVerdict | undefined)?.reframeRequired
      || (it as IterationRecord & { reframeRequired?: boolean }).reframeRequired).length };
}

function collaboration(runs: RunRecord[], operational?: OperationalObservation) {
  const failures = Object.fromEntries(collaborationFailures.map((category) => [category, 0]));
  const solVerified = { true: 0, false: 0, local_fallback_only: 0, not_run: 0 };
  for (const run of runs) {
    const status = run.solVerified;
    solVerified[typeof status === 'boolean' ? (status ? 'true' : 'false') : status ?? 'not_run']++;
    const categories = new Set([run.failureCategory, classifyFailureCause(run.error),
      ...recordedBranches(run).map((branch) => classifyFailureCause(branch?.llm?.error))]);
    for (const category of collaborationFailures) if (categories.has(category)) failures[category]++;
  }
  const audit = operational?.retryAudit;
  return {
    ...ratio(solVerified.true, runs.length),
    provider_rate_limited: failures.provider_rate_limited, provider_auth_denied: failures.provider_auth_denied,
    gpu_resource_block: failures.gpu_resource_block, budget_exceeded: failures.budget_exceeded, solVerified,
    retryAmplification: { ...ratio(audit?.retried ?? null, audit?.fencedFailures ?? null),
      ...observation(operational, !!audit), zeroRetryVerified: audit?.fencedFailures ? audit.retried === 0 : null },
  };
}

function recovery(terminal: RunRecord[], finished: RunRecord[], opts: KpiReportOptions) {
  const cancelled = finished.filter((run) => cancellationErrors.includes(run.error ?? '')).length;
  const restartInterrupted = finished.filter((run) => interruptionErrors.includes(run.error ?? '')).length;
  const atomic = opts.operationalObserved?.atomicPersistence;
  const telegram = opts.telegramObserved;
  return {
    ...ratio(finished.length - restartInterrupted, terminal.length),
    finished: finished.length, terminalCompletion: ratio(finished.length, terminal.length), cancelled, restartInterrupted,
    atomicPersistenceRecovery: {
      ...ratio(atomic?.recovered ?? null, atomic?.attempts ?? null), ...observation(opts.operationalObserved, !!atomic),
    },
    duplicateSendSuppression: {
      ...ratio(telegram?.deliveryUnknown ?? null, telegram?.totalValid ?? null), ...observation(telegram),
      evidenceBasis: 'DELIVERY_UNKNOWN receipts subject to the no-resend policy',
    },
  };
}

/** Append-only JSONL metric store (var/metrics/events.jsonl) + summary over persisted runs (var/runs/*.json). */
@Injectable()
export class MetricsService {
  maxEventLogBytes = 10 * 1024 * 1024;

  constructor(private readonly cfg: RbConfigService) {}

  emit(ev: Omit<MetricEvent, 'ts'>): void {
    const ts = new Date().toISOString();
    const line = JSON.stringify({ ts, ...ev }) + '\n';
    const file = this.cfg.dataPath('metrics', 'events.jsonl');
    const stat = fs.statSync(file, { throwIfNoEntry: false });
    if (stat && stat.size + Buffer.byteLength(line, 'utf8') > this.maxEventLogBytes) {
      const prefix = this.cfg.dataPath('metrics', 'events-' + ts.slice(0, 10));
      let archive = prefix + '.jsonl';
      for (let n = 1; fs.existsSync(archive); n++) archive = prefix + '-' + n + '.jsonl';
      fs.renameSync(file, archive);
    }
    fs.appendFileSync(file, line, 'utf8');
  }

  summary(sinceIso?: string, bucket?: string): Record<string, unknown> {
    const rs = this.readRuns(sinceIso);
    const finished = rs.filter((r) => r.finishedAt);
    let posTotal = 0, posAdopted = 0, tests = 0, testsOk = 0, selfFix = 0;
    const causes: Record<string, number> = {}; const tokens: Record<string, { prompt: number; completion: number; calls: number }> = {};
    const gpuPeak: Record<string, number> = {};
    const daily = new Map<string, { runs: number; finished: number; accepted: number; selfFixCount: number }>();
    for (const r of rs) {
      const fixes = Math.max(0, r.iterations.length - 1);
      selfFix += fixes;
      if (bucket === 'day') {
        const date = r.startedAt.slice(0, 10);
        const day = daily.get(date) ?? { runs: 0, finished: 0, accepted: 0, selfFixCount: 0 };
        day.runs++;
        day.finished += Number(!!r.finishedAt);
        day.accepted += Number(r.status === 'accepted');
        day.selfFixCount += fixes;
        daily.set(date, day);
      }
      for (const [k, v] of Object.entries(r.gpuPeakMiB || {})) gpuPeak[k] = Math.max(gpuPeak[k] || 0, v);
      for (const it of r.iterations) {
        if (it.positive) { posTotal++; if ((it.neutral?.parsed?.chosen || []).length) posAdopted++; }
        for (const e of it.verdict?.evidence || []) if (e.kind === 'test') { tests++; if (e.ok) testsOk++; }
        for (const c of it.verdict?.failureCauses || []) { const k = c.split('(')[0].split(':')[0]; causes[k] = (causes[k] || 0) + 1; }
        for (const b of [it.positive, it.neutral, it.negative]) {
          if (!b) continue; const k = `${b.branch}:${b.llm.provider}:${b.llm.model}`;
          tokens[k] = tokens[k] || { prompt: 0, completion: 0, calls: 0 };
          tokens[k].prompt += b.llm.usage.promptTokens; tokens[k].completion += b.llm.usage.completionTokens; tokens[k].calls++;
        }
      }
    }
    const rate = (a: number, b: number) => (b ? +(a / b).toFixed(3) : null);
    return {
      runs: rs.length, finished: finished.length,
      completionRate: rate(rs.filter((r) => r.status === 'accepted').length, finished.length),
      explorationSuccessRate: rate(posAdopted, posTotal),
      codeVerificationPassRate: rate(testsOk, tests),
      selfFixCount: selfFix, avgIterations: rate(rs.reduce((s, r) => s + r.iterations.length, 0), rs.length),
      failureCauses: causes, tokens, gpuPeakMiB: gpuPeak,
      ...(bucket === 'day' && {
        trend: Array.from(daily.keys()).sort().map((date) => {
          const { runs, finished, accepted, selfFixCount } = daily.get(date)!;
          return { date, runs, completionRate: rate(accepted, finished), selfFixCount };
        }),
      }),
      byStatus: rs.reduce((m: Record<string, number>, r) => { m[r.status] = (m[r.status] || 0) + 1; return m; }, {}),
    };
  }

  /** Quantify persisted receipts and explicitly supplied observations. Each window filters runs by startedAt. */
  kpiReport(opts: KpiReportOptions = {}) {
    const runs = this.readRuns(opts.sinceIso);
    const terminal = runs.filter((run) => run.status !== 'running' && run.status !== 'queued');
    const finished = terminal.filter((run) => run.finishedAt);
    const iterations = runs.flatMap((run) => run.iterations);
    const runMeta = provenance(runs.length ? opts.runSource ?? 'live' : 'NOT_OBSERVED',
      { sinceIso: opts.sinceIso ?? null, untilIso: null });
    return {
      ...telegramKpis(opts),
      totalTurnaroundTime: turnaround(finished, runMeta, opts.telegramObserved),
      verifiedProblemResolutionRate: { ...resolution(finished), ...runMeta },
      counterexampleDefectCatchRate: { ...critique(iterations), ...runMeta },
      modelTierEfficiency: { ...efficiency(runs, iterations, this.readReverseCalls(runs)), ...runMeta },
      agentCollaborationHealth: { ...collaboration(runs, opts.operationalObserved), ...runMeta },
      faultAndRestartRecoveryRate: { ...recovery(terminal, finished, opts), ...runMeta },
    };
  }

  recommendAgentMix(kpis: ReturnType<MetricsService['kpiReport']>) {
    const recommendations: { action: string; adjustment: string }[] = [];
    const { counterexampleDefectCatchRate, modelTierEfficiency, agentCollaborationHealth } = kpis;
    if ((counterexampleDefectCatchRate.overGuardDiscountRate.rate ?? 0) > 0.5) {
      recommendations.push({ action: 'tighten_qualifying_evidence',
        adjustment: 'Require reproducible qualifyingEvidence before a critique can block the run.' });
    }
    if ((modelTierEfficiency.reworkRate.rate ?? 0) > 0.4 && modelTierEfficiency.repeatedCauseRunCount > 0) {
      recommendations.push({ action: 'activate_reverse_earlier',
        adjustment: 'Trigger reverse problem redefinition when a failure cause first repeats.' });
    }
    if (agentCollaborationHealth.provider_rate_limited > 0 || agentCollaborationHealth.provider_auth_denied > 0) {
      recommendations.push({ action: 'isolate_provider_lane',
        adjustment: 'Fence the failed lane without retry. Route initial triage and counterexamples to admitted local Ollama.' });
    }
    return recommendations;
  }

  private readRuns(sinceIso?: string): RunRecord[] {
    const dir = this.cfg.dataPath('runs', '.x').replace(/[\\/]\.x$/, '');
    if (!fs.existsSync(dir)) return [];
    const runs: RunRecord[] = [];
    for (const file of fs.readdirSync(dir).filter((name) => name.endsWith('.json'))) {
      try {
        const run: RunRecord | null = JSON.parse(fs.readFileSync(`${dir}/${file}`, 'utf8'));
        if (run && (!sinceIso || run.startedAt >= sinceIso)) runs.push(run);
      } catch { /* Skip unreadable receipts. */ }
    }
    return runs;
  }

  private readReverseCalls(runs: RunRecord[]): CallReceipt[] {
    // Reverse token usage is emitted only to JSONL. Other branch receipts are already in the run.
    const runIds = new Set(runs.filter((run) => run.iterations.some((it) =>
      it.reverse || it.axes?.includes('reverse'))).map((run) => run.runId));
    if (!runIds.size) return [];
    const dir = this.cfg.dataPath('metrics', '.x').replace(/[\\/]\.x$/, '');
    if (!fs.existsSync(dir)) return [];
    const calls = new Map<string, CallReceipt>();
    for (const file of fs.readdirSync(dir).filter((name) => /^events(?:-\d{4}-\d{2}-\d{2}(?:-\d+)?)?\.jsonl$/.test(name))) {
      let lines: string[];
      try { lines = fs.readFileSync(`${dir}/${file}`, 'utf8').split('\n'); }
      catch { continue; } // Rotation may move the active file during a report.
      for (const line of lines) {
        if (!line.includes('"reverse"')) continue;
        let event: MetricEvent;
        try { event = JSON.parse(line); } catch { continue; }
        if (event?.type !== 'branch' || !runIds.has(event.runId) || event.data?.branch !== 'reverse') continue;
        const { n, provider, model, promptTokens, completionTokens } = event.data;
        if (typeof n !== 'number' || typeof provider !== 'string' || typeof model !== 'string'
          || typeof promptTokens !== 'number' || typeof completionTokens !== 'number') continue;
        calls.set(`${event.runId}:${n}`, { branch: 'reverse', provider, model, promptTokens, completionTokens });
      }
    }
    return [...calls.values()];
  }
}
