import { Injectable, Logger } from '@nestjs/common';
import { createHash } from 'node:crypto';
import * as fs from 'fs';
import * as path from 'path';
import { AnalysisAxis, Evidence, FileChange, IterationRecord, ModelTier, NegativeOut, ReverseOut, RbTask, RunRecord } from '../contracts/types';
import { compressIters, failureReframeAssessment, problemRedefinitionGuidance, riskStates } from './ledger';
import { RbConfigService } from '../config/rb-config.service';
import { BranchesService, modelEvidence, selectAxisPlan } from '../branches/branches.service';
import { ArbiterService, qualifyingEvidence, validNegativeOutput } from '../arbiter/arbiter.service';
import { SecretGateService } from '../policy/secret-gate.service';
import { LocalGatekeeper } from '../policy/local-gatekeeper';
import { applyModelRoutingEscalation, classifyFailureCause } from '../policy/api-task-classifier';
import { SandboxRunnerService } from '../tools/sandbox-runner.service';
import { MetricsService } from '../metrics/metrics.service';
import { GpuSamplerService } from '../metrics/gpu-sampler.service';
import { approvedTelegramProfile } from '../tasks/approved-telegram-profile';

export class RunCancellation {
  readonly controller = new AbortController();
  readonly signal = this.controller.signal;
  cleanupUnverified = false;
  settled = false;
  approvedWork = false;

  check(): void {
    if (this.signal.aborted) throw new Error('run_cancel_requested');
  }
}

const TIER_RANK: Record<ModelTier, number> = { local: 0, mid: 1, high: 2 };
const AXIS_ORDER: AnalysisAxis[] = ['positive', 'negative', 'counterexample', 'reverse', 'causal', 'alternative', 'cross_verify', 'synthesis'];

/**
 * Hermes self-fix loop: explore(+) -> implement(=) -> verify(tests) -> critique(-) -> arbitrate(evidence) -> analyze failure -> repeat.
 * Verdicts accumulate in a ledger that every branch reads next iteration.
 */
@Injectable()
export class SelfFixLoopService {
  private readonly log = new Logger('SelfFixLoop');
  constructor(private readonly cfg: RbConfigService, private readonly br: BranchesService, private readonly arb: ArbiterService,
              private readonly gate: SecretGateService, private readonly sandbox: SandboxRunnerService,
              private readonly metrics: MetricsService, private readonly gpu: GpuSamplerService) {}

  persist(run: RunRecord & { localAnalysis?: true; approvedWork?: string }): void {
    const file = this.cfg.dataPath('runs', `${run.runId}.json`);
    const payload = JSON.stringify(run, null, 1);
    if (!run.localAnalysis && !run.approvedWork) {
      fs.writeFileSync(file, payload, 'utf8');
      return;
    }
    // A restart must see a complete receipt, even if it interrupts a status update.
    const pending = `${file}.tmp`;
    const fd = fs.openSync(pending, 'w');
    try {
      fs.writeFileSync(fd, payload, 'utf8');
      fs.fsyncSync(fd);
    } finally {
      fs.closeSync(fd);
    }
    fs.renameSync(pending, file);
  }

  async execute(run: RunRecord & { localAnalysis?: true; approvedWork?: string }, control?: RunCancellation): Promise<RunRecord> {
    const task = run.task; const L = this.cfg.cfg.loop;
    const maxIt = Math.min(task.maxIterations || L.maxIterations, 8);
    const t0 = Date.now(); // ARCH-06: whole-run wall-clock budget (config loop.runBudgetMs, default 30 min)
    const budgetMs = Number((L as { runBudgetMs?: number }).runBudgetMs) || 30 * 60 * 1000;
    const deadline = t0 + budgetMs;
    const stage = <T>(begin: () => Promise<T>) => this.withBudget(begin, deadline, control);
    const applied = new Map<string, string>(); // ARCH-04: cumulative patch state carried across iterations
    const seenFailures = new Set<string>();
    const reverseCoveredKeys = new Set<string>();
    let reversePendingKey: string | undefined;
    let reverseTriggerReasons: string[] = [];
    let correction: { signature: string; hint: string } | undefined;
    let workspaceHint: string | undefined;
    const tracker = this.gpu.track(2000);
    run.solVerified = 'not_run';
    delete run.failureCategory;
    run.status = 'running'; this.persist(run);
    this.metrics.emit({ runId: run.runId, type: 'run_start', data: { source: task.source, mode: task.mode, hasTest: !!task.testCommand } });
    try {
      control?.check();
      const approved = run.approvedWork ? approvedTelegramProfile(this.cfg, run.approvedWork) : undefined;
      if (approved) {
        if (!control || task.goal !== approved.goal || task.workdir !== approved.workdir || task.testCommand !== approved.testCommand) {
          throw new Error('approved_profile_drift');
        }
        control.approvedWork = true;
      }
      if ((run.localAnalysis || approved) && !(['positive', 'neutral'] as const).every((branch) => {
        const agent = this.cfg.cfg.agents[branch];
        try {
          const url = new URL(agent.baseUrl || '');
          return agent.provider === 'ollama' && url.protocol === 'http:' &&
            ['127.0.0.1', '[::1]'].includes(url.hostname);
        } catch { return false; }
      })) {
        run.status = 'blocked'; run.error = 'local_provider_required'; return run;
      }
      const { decision: g } = new LocalGatekeeper(this.gate).evaluateTask(task); run.gate = g;
      this.metrics.emit({ runId: run.runId, type: 'gate', data: { sensitive: g.sensitive, allowed: g.allowed, needsUserOk: g.needsUserOk, reasons: g.reasons } });
      if (!g.allowed) { run.status = 'blocked'; run.error = g.reasons.join('; '); return run; }
      if (g.needsUserOk) { run.status = 'blocked'; run.error = `needs_user_ok: ${g.reasons.join('; ')}`; return run; }
      if (g.sensitive) {
        const op = await stage(() => this.br.localPermissionOpinion(g.redactedGoal, deadline, control));
        this.metrics.emit({ runId: run.runId, type: 'gate', data: { localGatekeeper: op.allow, reason: op.reason.slice(0, 300) } });
        if (/\bollama_no_retry\b/i.test(op.llm?.error || '')) { run.status = 'escalated'; run.error = op.llm.error; return run; }
        if (!op.allow) { run.status = 'blocked'; run.error = `local_gatekeeper_denied: ${op.reason}`; return run; }
      }
      const goal = g.redactedGoal + (g.redactedContext ? `\n\nCONTEXT:\n${g.redactedContext}` : '');
      let lastNeg: NegativeOut | null = null;
      let remoteFenced = g.localOnly;
      for (let n = 1; n <= maxIt; n++) {
        if (Date.now() >= deadline) { run.status = 'escalated'; run.error = `run_budget_exceeded:${budgetMs}ms`; break; }
        const it: IterationRecord = { n }; run.iterations.push(it);
        const priorIterations = run.iterations.slice(0, -1);
        const priors = compressIters(priorIterations); // ARCH-05: bounded ledger view w/ risk-state line
        const axisPlan = selectAxisPlan(goal, n - 1, priorIterations);
        const pendingReverseKey = reversePendingKey;
        const reverseWhy = reverseTriggerReasons;
        reversePendingKey = undefined;
        reverseTriggerReasons = [];
        let reverseKey = pendingReverseKey;
        let reverseReasons = reverseWhy;
        if (reverseKey === undefined && axisPlan.axes.includes('reverse')) {
          reverseKey = `axis:${[...seenFailures].sort().join('|')}`;
          reverseReasons = ['axis_plan'];
        }
        const reverseRemoteFence = g.localOnly && axisPlan.escalateToHighTier;
        const runReverse = reverseKey !== undefined && !reverseCoveredKeys.has(reverseKey) && !reverseRemoteFence;
        if (runReverse) reverseCoveredKeys.add(reverseKey!);
        const axes = this.axesForIteration(axisPlan.axes.filter((axis) => axis !== 'reverse' || !reverseRemoteFence), runReverse);
        const routing = applyModelRoutingEscalation(axisPlan.modelTier, {
          depth: n - 1,
          failureCount: axisPlan.failureCount,
          repeatedFailure: reverseReasons.includes('seenFailures'),
          reframeRequired: reverseReasons.includes('arbiter_reframeRequired'),
          uncertainty: axisPlan.uncertainty,
          complexityScore: axisPlan.complexityScore,
        });
        this.recordAxisTelemetry(run, it, axes, routing.tier, [...reverseReasons, ...routing.triggers, ...axisPlan.reasons]);
        // (+) positive explore — web search only with redacted text, never for sensitive tasks
        const p = await stage(() => this.br.positive(task, goal, priors, !g.sensitive && !run.localAnalysis && !approved, deadline, control));
        it.positive = p.out; this.emitBranch(run.runId, n, it.positive);
        if (/\bollama_no_retry\b/i.test(it.positive?.llm?.error || '')) { run.status = 'escalated'; run.error = it.positive.llm.error; break; }
        let reverseHint: string | undefined;
        let reverseForArbiter: ReverseOut | undefined;
        if (runReverse) {
          const reverseMethod = (this.br as unknown as { reverse?: BranchesService['reverse'] }).reverse;
          if (reverseMethod) {
            const reverseOut = await stage(() => reverseMethod.call(this.br, goal, n - 1, priorIterations, deadline, control));
            this.emitBranch(run.runId, n, reverseOut, 'reverse');
            if (/\bollama_no_retry\b/i.test(reverseOut.llm?.error || '')) { run.status = 'escalated'; run.error = reverseOut.llm.error; break; }
            if (/no_retry|auth_or_rate/.test(reverseOut.llm?.error || '')) remoteFenced = true;
            if (reverseOut.parsed) {
              it.reverse = reverseOut.parsed;
              reverseForArbiter = reverseOut.parsed;
              reverseHint = this.reverseProblemHint(reverseOut.parsed, priorIterations, reverseReasons);
            } else {
              reverseForArbiter = reverseOut as unknown as ReverseOut;
            }
          }
        }
        // (=) neutral implement — sees original files plus the cumulative patch state (ARCH-04)
        const files = this.relevantFiles(task) + this.cumulativeBlock(applied);
        const hint = [reverseHint, correction?.hint, workspaceHint].filter(Boolean).join('\n');
        it.neutral = await stage(() => this.br.neutral(task, goal, priors, p.out.parsed, lastNeg, files, hint || undefined, deadline, control));
        const { files: proposed, addressedRisks } = it.neutral.parsed || {};
        if (proposed !== undefined && (!Array.isArray(proposed) ||
          proposed.some((f) => !f || typeof f.content !== 'string'))) {
          it.neutral = { ...it.neutral, parsed: null, parseError: 'neutral_files_invalid_schema' };
        } else if (addressedRisks !== undefined && !Array.isArray(addressedRisks)) {
          it.neutral = { ...it.neutral, parsed: null, parseError: 'json_format_error:neutral_addressed_risks_schema' };
        }
        this.emitBranch(run.runId, n, it.neutral);
        if (/\bollama_no_retry\b/i.test(it.neutral?.llm?.error || '')) { run.status = 'escalated'; run.error = it.neutral.llm.error; break; }
        const neuParsed = it.neutral?.parsed ?? null;
        // verify: execute
        const evidence: Evidence[] = [];
        const patchErrors: string[] = [];
        let policyBlocked: string | undefined;
        if (task.mode === 'live' && task.workdir && task.testCommand) {
          const chk = this.gate.checkCommand(task.testCommand);
          if (!chk.ok) policyBlocked = chk.reason || 'rb_policy_block';
          else {
            const dir = this.sandbox.prepare(run.runId, n, task.workdir);
            const changes = neuParsed?.files ?? [];
            if (approved && (changes.length > 1 || changes.some((f) => f.path !== approved.allowedFile || Buffer.byteLength(f.content) > 128))) {
              run.status = 'blocked'; run.error = 'approved_patch_out_of_scope'; break;
            }
            const remainingSeconds = () => Math.max(1, Math.min(300, Math.floor((deadline - Date.now()) / 1000)));
            if (approved) {
              const baseline = await this.sandbox.runApprovedChecker(task.testCommand, dir, remainingSeconds(), control!.signal);
              if (!baseline.cleanupVerified) control!.cleanupUnverified = true;
              control!.check();
              if (!baseline.cleanupVerified || baseline.exitCode !== 1) {
                run.status = 'escalated'; run.error = 'approved_baseline_unverified'; break;
              }
              evidence.push({ kind: 'static', ok: true, summary: 'approved_fixture_baseline_exit:1', exitCode: 1 });
            }
            const candidate = new Map(applied);
            const pathKey = (name: string) => process.platform === 'win32' ? name.toLowerCase() : name;
            const knownPaths = new Map([...candidate.keys()].map((name) => [pathKey(name), name]));
            for (const f of changes) {
              if (typeof f.path !== 'string' || !f.path.trim()) patchErrors.push('missing_file_path');
              else {
                const name = path.posix.normalize(f.path.replace(/\\/g, '/'));
                const key = pathKey(name);
                const previous = knownPaths.get(key);
                if (previous !== undefined && previous !== name) candidate.delete(previous);
                candidate.set(name, f.content);
                knownPaths.set(key, name);
              }
            }
            const cumulative: FileChange[] = [...candidate].map(([path, content]) => ({ path, content }));
            const written = this.sandbox.apply(dir, cumulative);
            if (written.length < cumulative.length) patchErrors.push('missing_file_path:patch_rejected');
            applied.clear();
            for (const p of written) applied.set(p, candidate.get(p)!);
            const patchEvidence: Evidence & { appliedPaths: string[] } = {
              kind: 'static', ok: written.length > 0, appliedPaths: written,
              summary: `applied ${written.length} file(s) cumulatively: ${written.join(', ')}`,
            };
            evidence.push(patchEvidence);
            let test: Evidence;
            const remainSec = remainingSeconds();
            if (approved) {
              const checked = await this.sandbox.runApprovedChecker(task.testCommand, dir, remainSec, control!.signal);
              if (!checked.cleanupVerified) control!.cleanupUnverified = true;
              control!.check();
              if (!checked.cleanupVerified) {
                run.status = 'escalated'; run.error = 'approved_checker_cleanup_unverified'; break;
              }
              test = checked;
            } else {
              const checked = await stage(() => this.sandbox.run(task.testCommand!, dir, remainSec));
              if (checked.timedOut) {
                run.status = 'escalated'; run.error = 'test_timeout'; break;
              }
              test = checked;
            }
            evidence.push(test);
            workspaceHint = test.ok ? undefined : `The sandbox test failed. Files actually written relative to the workspace root: ${JSON.stringify(written.slice(0, 25))}. Match these against the exact ### headings in WORKSPACE FILES before revising. Update the file the test uses and keep the test unchanged.`;
          }
        } else {
          evidence.push({ kind: 'static', ok: !!neuParsed, summary: neuParsed ? 'neutral output parsed' : `neutral parse error: ${it.neutral?.parseError}` });
        }
        // (-) negative critique with execution evidence
        it.negative = await stage(() => this.br.negative(task, goal, priors, neuParsed, this.evidenceSummary(evidence), remoteFenced, false, deadline, control));
        this.emitBranch(run.runId, n, it.negative); lastNeg = it.negative?.parsed || null;
        if (/\bollama_no_retry\b/i.test(it.negative?.llm?.error || '')) { run.status = 'escalated'; run.error = it.negative.llm.error; break; }
        if (/no_retry|auth_or_rate/.test(it.negative?.llm?.error || '')) remoteFenced = true;
        // arbitrate
        const parseErrors = [it.positive, it.neutral, it.negative]
          .filter((b) => b && (!b.llm.ok || !b.parsed)).map((b) => `${b!.branch}_parse:${b!.parseError}`);
        parseErrors.push(...patchErrors);
        it.verdict = this.arb.judge({ iteration: n, maxIterations: maxIt, acceptScore: L.acceptScore, pos: it.positive?.parsed || null, neu: neuParsed, neg: it.negative?.parsed || null, evidence, hasTest: !!(task.mode === 'live' && task.testCommand && task.workdir), policyBlocked, parseErrors, reverse: reverseForArbiter, priorIterations });
        this.metrics.emit({ runId: run.runId, type: 'verdict', data: { n, decision: it.verdict.decision, score: it.verdict.score, failureCauses: it.verdict.failureCauses, confirmed: it.verdict.confirmedRisks, discounted: it.verdict.discountedRisks, riskStates: riskStates(run.iterations).map((s) => `${s.id}:${s.state}`), elapsedMs: Date.now() - t0, budgetMs } });
        this.persist(run);
        if (it.verdict.decision === 'accept') { run.status = 'accepted'; break; }
        if (it.verdict.decision === 'reject') { run.status = 'failed'; break; }
        const signature = this.failureSignature(it, applied);
        if (correction?.signature === signature) {
          run.status = 'escalated'; run.error = 'repeated_failure_after_correction'; break;
        }
        if (it.verdict.decision === 'escalate') { run.status = 'escalated'; break; }
        const reframeVerdict = it.verdict as IterationRecord['verdict'] & { reframeRequired?: boolean; repeatedFailureCauses?: string[] };
        const repeatedFailure = seenFailures.has(signature);
        const reframeRequired = reframeVerdict?.reframeRequired === true;
        correction = repeatedFailure ? { signature, hint: this.repeatedFailureHint(it) } : undefined;
        seenFailures.add(signature);
        if (repeatedFailure || reframeRequired) {
          const repeatedCauses = reframeVerdict?.repeatedFailureCauses?.length
            ? reframeVerdict.repeatedFailureCauses
            : (reframeVerdict?.failureCauses || []);
          const triggerKey = JSON.stringify([repeatedFailure ? signature : '', reframeRequired ? repeatedCauses : []]);
          if (!reverseCoveredKeys.has(triggerKey)) {
            reversePendingKey = triggerKey;
            reverseTriggerReasons = [repeatedFailure ? 'seenFailures' : '', reframeRequired ? 'arbiter_reframeRequired' : ''].filter(Boolean);
          }
        }
        const fa = await stage(() => this.br.failureAnalysis(goal, it, correction?.hint, deadline, control));
        if (/\bollama_no_retry\b/i.test(fa?.llm?.error || '')) { run.status = 'escalated'; run.error = fa.llm.error; break; }
        it.failureAnalysis = [correction?.hint, fa.text].filter(Boolean).join('\n');
      }
      // independent final verification by SOL (skipped for local-only/sensitive work, and never replays a prior auth/rate no_retry)
      const last = run.iterations[run.iterations.length - 1];
      const priorRemoteNoRetry = run.iterations.find((it) => /no_retry|auth_or_rate/.test(it.negative?.llm.error || ''))?.negative?.llm.error;
      if (run.status === 'accepted' && L.finalVerifyWithSol && !g.localOnly && task.negativeProvider !== 'local') {
        if (priorRemoteNoRetry) {
          run.solVerified = false;
          run.status = 'escalated';
          run.error = `final_verify_sol_not_performed:${priorRemoteNoRetry}`;
        } else {
          const solution = last?.neutral?.parsed ?? null;
          const verifiedSolution = solution && task.mode === 'live' && task.workdir && task.testCommand
            ? { ...solution, files: [...applied].map(([path, content]) => ({ path, content })) }
            : solution;
          const evidence = this.evidenceSummary(last?.verdict?.evidence ?? []);
          run.finalVerify = await stage(() => this.br.negative(task, goal, compressIters(run.iterations), verifiedSolution, evidence, false, true, deadline, control));
          this.recordFinalVerification(run, run.finalVerify, !!approved);
        }
      }
      if (approved && run.status === 'accepted' && !run.finalVerify) {
        run.status = 'escalated'; run.error = 'final_verify_sol_not_performed';
      }
      if (run.status === 'running') run.status = 'escalated';
    } catch (e: any) {
      run.status = e instanceof RunBudgetExceeded ? 'escalated' : 'error';
      run.error = String(e?.message || e).slice(0, 500);
    } finally {
      try { run.gpuPeakMiB = await tracker.stop(); }
      catch (error) {
        if (!control?.signal.aborted) throw error;
        control.cleanupUnverified = true;
      }
      if (!control?.signal.aborted) {
        if (['blocked', 'failed', 'escalated', 'error'].includes(run.status)) run.failureCategory = this.failureCategory(run);
        run.finishedAt = new Date().toISOString();
        this.persist(run);
        this.metrics.emit({ runId: run.runId, type: 'run_end', data: { status: run.status, iterations: run.iterations.length, gpuPeakMiB: run.gpuPeakMiB, solVerified: run.solVerified, failureCategory: run.failureCategory } });
      }
    }
    return run;
  }

  private recordFinalVerification(run: RunRecord, final: NonNullable<RunRecord['finalVerify']>, approved: boolean): void {
    const { llm, parsed } = final;
    let error: string | undefined;
    run.solVerified = false;
    if (!llm.ok || !parsed) error = 'final_verify_unavailable';
    else if (!validNegativeOutput(parsed)) error = 'final_verify_invalid_schema';
    else if (approved && (llm.provider !== 'codex-oauth' || !/^gpt-6\.2-sol(?:@|$)/i.test(llm.model || ''))) error = 'final_verify_sol_not_performed';
    else if (String(llm.provider || '').startsWith('ollama-local-negative')) {
      run.solVerified = 'local_fallback_only';
      error = 'final_verify_sol_not_performed';
    } else if (llm.provider !== 'codex-oauth' && llm.provider !== 'mock') {
      error = 'final_verify_sol_not_performed';
    } else if (llm.provider === 'codex-oauth' && llm.model !== 'fixture' && !/^gpt-6\.2-sol(?:@|$)/i.test(String(llm.model || ''))) {
      error = 'final_verify_sol_not_performed';
    } else {
      run.solVerified = true;
      const critical = parsed.risks.filter((r) => r.severity === 'critical' && (r.evidence || qualifyingEvidence(r)));
      if (critical.length) error = `final_verify_critical:${critical.map((r) => r.id).join(',')}`;
    }
    if (error) { run.status = 'escalated'; run.error = error; }
  }

  private evidenceSummary(evidence: Evidence[]): string {
    return evidence.map((e) => `${e.kind} ok=${e.ok} exit=${e.exitCode ?? '-'}\n${modelEvidence(e)}`).join('\n---\n');
  }

  private failureSignature(it: IterationRecord, applied: Map<string, string>): string {
    const byPathAndContent = ([pathA, contentA]: [string, string], [pathB, contentB]: [string, string]) =>
      pathA.localeCompare(pathB) || contentA.localeCompare(contentB);
    const proposed = (it.neutral?.parsed?.files || []).map(({ path, content }): [string, string] =>
      [typeof path === 'string' ? path : '', content]);
    const fileState = [proposed.sort(byPathAndContent), [...applied].sort(byPathAndContent)];
    const fileHash = createHash('sha256').update(JSON.stringify(fileState)).digest('hex');
    return JSON.stringify([[...(it.verdict?.failureCauses || [])].sort(), fileHash]);
  }

  private axesForIteration(selected: AnalysisAxis[], reverseActive: boolean): AnalysisAxis[] {
    const wanted = new Set(selected);
    if (reverseActive) {
      wanted.add('reverse');
      wanted.add('causal');
      wanted.add('alternative');
    }
    if (wanted.size > 1) wanted.add('synthesis');
    return AXIS_ORDER.filter((axis) => wanted.has(axis));
  }

  private recordAxisTelemetry(run: RunRecord, it: IterationRecord, axes: AnalysisAxis[], tier: ModelTier, reasons: string[]): void {
    it.axes = axes;
    it.modelTier = tier;
    const prior = run.modelTier;
    if (!prior) {
      run.modelTier = tier;
      return;
    }
    if (TIER_RANK[tier] <= TIER_RANK[prior]) return;
    run.modelTier = tier;
    const axis = axes.includes('reverse') ? 'reverse' : axes.includes('causal') ? 'causal' : axes[axes.length - 1] || 'synthesis';
    const reason = [...new Set(reasons.filter(Boolean))].slice(0, 8).join('+') || 'axis_plan';
    run.escalations = [...(run.escalations || []), {
      fromTier: prior, toTier: tier, reason, ts: new Date().toISOString(), axis, iteration: it.n,
    }];
  }

  private reverseProblemHint(reverse: ReverseOut, priorIterations: IterationRecord[], reasons: string[]): string {
    const repeated = failureReframeAssessment(priorIterations, [], reverse).repeatedCauses;
    const causal = reverse.causalChain.slice(0, 3).map((link, index) =>
      `Causal ${index + 1}: ${link.cause} -> ${link.effect}${link.evidence ? ` (evidence: ${link.evidence})` : ''}`);
    return [
      'Reverse problem-redefinition before neutral synthesis; preserve LocalGatekeeper, sandbox isolation, timeout fences, cancellation, and the configured test.',
      ...problemRedefinitionGuidance(repeated.length ? repeated : reasons, reverse),
      ...causal,
    ].join('\n');
  }

  private repeatedFailureHint(it: IterationRecord): string {
    const causes = it.verdict?.failureCauses || [];
    const prefix = 'Structural correction for an unchanged failure: ';
    if (classifyFailureCause(...causes) === 'json_format_error') {
      return prefix + 'return one valid JSON object matching the persona schema. Use quoted keys and escape file contents as JSON strings.';
    }
    if (causes.some((cause) => cause.startsWith('missing_file_path')) ||
      it.verdict?.evidence.some((e) => e.kind === 'static' && !e.ok)) {
      return prefix + 'use the exact project-relative file paths from the relevant files and provide their full contents in files[].';
    }
    if (causes.some((cause) => cause.startsWith('test_failed'))) {
      return prefix + 'use the failing assertion or exit evidence in the ledger and change the implementation that produced it. Preserve the test.';
    }
    return prefix + 'address the repeated verdict evidence with a concrete change before resubmitting.';
  }

  private failureCategory(run: RunRecord): NonNullable<RunRecord['failureCategory']> {
    const last = run.iterations[run.iterations.length - 1];
    const causes = last?.verdict?.failureCauses || [];
    const failedBranches = ([['pos', last?.positive], ['neu', last?.neutral], ['neg', last?.negative]] as const)
      .filter(([role, branch]) => branch && (!branch.llm.ok || !branch.parsed || causes.includes('branch_invalid:' + role)));
    const final = run.finalVerify;
    const finalParseError = final?.llm.ok && !final.parsed ? 'json_format_error:final_verify_parse' : undefined;
    const observed = classifyFailureCause(
      run.error,
      final?.llm.error,
      finalParseError,
      ...failedBranches.flatMap(([, branch]) => [branch?.llm.error, branch?.llm.content, branch?.parseError]),
      ...run.iterations.map((it) => it.negative?.llm.error),
      ...causes,
      ...(last?.verdict?.evidence.filter((e) => !e.ok && e.kind === 'test').map((e) => e.summary) || []),
    );
    return observed || (run.status === 'blocked' ? 'rb_policy_block' : 'test_failure');
  }

  /** Ends orchestration on expiry; it does not cancel an already-started provider operation. */
  private async withBudget<T>(start: () => Promise<T>, deadline: number, control?: RunCancellation): Promise<T> {
    control?.check();
    const remain = deadline - Date.now();
    if (remain <= 0) throw new RunBudgetExceeded();
    let timer: NodeJS.Timeout | undefined;
    const timeout = new Promise<never>((_, reject) => { timer = setTimeout(() => reject(new RunBudgetExceeded()), remain); });
    try {
      const result = await Promise.race([start(), timeout]);
      control?.check();
      if (Date.now() >= deadline) throw new RunBudgetExceeded();
      return result;
    } catch (error) {
      if (control && error instanceof RunBudgetExceeded) control.cleanupUnverified = true;
      throw error;
    } finally { if (timer) clearTimeout(timer); }
  }

  /** Shows neutral the cumulative patch state already applied to the sandbox so it preserves earlier fixes (ARCH-04). */
  private cumulativeBlock(applied: Map<string, string>): string {
    if (!applied.size) return '';
    const parts = ['\n\nCUMULATIVE PATCH STATE (already applied to the sandbox; keep these changes unless intentionally reverting):'];
    let budget = 16000;
    for (const [p, c] of applied) {
      const s = c.slice(0, 6000);
      if (budget - s.length < 0) break;
      parts.push(`### ${p}\n${s}`); budget -= s.length;
    }
    return parts.join('\n');
  }

  private emitBranch(runId: string, n: number, b: { branch: string; llm: any; parsed: unknown; temperature: number }, axis?: string): void {
    this.metrics.emit({ runId, type: 'branch', data: { n, branch: axis || b.branch, provider: b.llm.provider, model: b.llm.model, ok: b.llm.ok, parsed: !!b.parsed, temperature: b.temperature, promptTokens: b.llm.usage.promptTokens, completionTokens: b.llm.usage.completionTokens, latencyMs: b.llm.latencyMs, error: b.llm.error } });
  }

  private relevantFiles(task: RbTask): string {
    if (!task.workdir || !fs.existsSync(task.workdir)) return '';
    const out: string[] = []; let budget = 24000;
    const walk = (d: string, depth: number) => {
      if (depth > 3 || budget <= 0) return;
      for (const e of fs.readdirSync(d, { withFileTypes: true })) {
        if (['node_modules', '.git', 'dist', 'var', 'build', '.gradle', 'target'].includes(e.name) || e.name.startsWith('.env')) continue;
        const p = path.join(d, e.name);
        if (e.isDirectory()) walk(p, depth + 1);
        else if (e.isFile() && /\.(ts|tsx|js|mjs|cjs|json|java|kt|kts|gradle|py|ps1|yml|yaml|properties|xml|md)$/.test(e.name) &&
          fs.statSync(p).size < 12000 && budget > 0) {
          const rel = path.relative(task.workdir!, p).split(path.sep).join('/'); const c = fs.readFileSync(p, 'utf8');
          const red = this.gate.redact(c).text; out.push(`### ${rel}\n${red}`); budget -= red.length;
        }
      }
    };
    walk(task.workdir, 0);
    return out.join('\n\n');
  }
}

/** Separates deadline expiry from policy denial and ordinary execution failures. */
class RunBudgetExceeded extends Error {
  constructor() { super('run_budget_exceeded'); }
}
