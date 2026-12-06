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
exports.SelfFixLoopService = void 0;
const common_1 = require("@nestjs/common");
const node_crypto_1 = require("node:crypto");
const fs = __importStar(require("fs"));
const path = __importStar(require("path"));
const ledger_1 = require("./ledger");
const rb_config_service_1 = require("../config/rb-config.service");
const branches_service_1 = require("../branches/branches.service");
const arbiter_service_1 = require("../arbiter/arbiter.service");
const secret_gate_service_1 = require("../policy/secret-gate.service");
const local_gatekeeper_1 = require("../policy/local-gatekeeper");
const api_task_classifier_1 = require("../policy/api-task-classifier");
const sandbox_runner_service_1 = require("../tools/sandbox-runner.service");
const metrics_service_1 = require("../metrics/metrics.service");
const gpu_sampler_service_1 = require("../metrics/gpu-sampler.service");
/**
 * Hermes self-fix loop: explore(+) -> implement(=) -> verify(tests) -> critique(-) -> arbitrate(evidence) -> analyze failure -> repeat.
 * Verdicts accumulate in a ledger that every branch reads next iteration.
 */
let SelfFixLoopService = class SelfFixLoopService {
    cfg;
    br;
    arb;
    gate;
    sandbox;
    metrics;
    gpu;
    log = new common_1.Logger('SelfFixLoop');
    constructor(cfg, br, arb, gate, sandbox, metrics, gpu) {
        this.cfg = cfg;
        this.br = br;
        this.arb = arb;
        this.gate = gate;
        this.sandbox = sandbox;
        this.metrics = metrics;
        this.gpu = gpu;
    }
    persist(run) {
        const file = this.cfg.dataPath('runs', `${run.runId}.json`);
        const payload = JSON.stringify(run, null, 1);
        if (!run.localAnalysis) {
            fs.writeFileSync(file, payload, 'utf8');
            return;
        }
        // A restart must see a complete receipt, even if it interrupts a status update.
        const pending = `${file}.tmp`;
        const fd = fs.openSync(pending, 'w');
        try {
            fs.writeFileSync(fd, payload, 'utf8');
            fs.fsyncSync(fd);
        }
        finally {
            fs.closeSync(fd);
        }
        fs.renameSync(pending, file);
    }
    async execute(run) {
        const task = run.task;
        const L = this.cfg.cfg.loop;
        const maxIt = Math.min(task.maxIterations || L.maxIterations, 8);
        const t0 = Date.now(); // ARCH-06: whole-run wall-clock budget (config loop.runBudgetMs, default 30 min)
        const budgetMs = Number(L.runBudgetMs) || 30 * 60 * 1000;
        const deadline = t0 + budgetMs;
        const applied = new Map(); // ARCH-04: cumulative patch state carried across iterations
        const seenFailures = new Set();
        let correction;
        let workspaceHint;
        const tracker = this.gpu.track(2000);
        run.solVerified = 'not_run';
        delete run.failureCategory;
        run.status = 'running';
        this.persist(run);
        this.metrics.emit({ runId: run.runId, type: 'run_start', data: { source: task.source, mode: task.mode, hasTest: !!task.testCommand } });
        try {
            if (run.localAnalysis && !['positive', 'neutral'].every((branch) => {
                const agent = this.cfg.cfg.agents[branch];
                try {
                    const url = new URL(agent.baseUrl || '');
                    return agent.provider === 'ollama' && url.protocol === 'http:' &&
                        ['127.0.0.1', '[::1]'].includes(url.hostname);
                }
                catch {
                    return false;
                }
            })) {
                run.status = 'blocked';
                run.error = 'local_provider_required';
                return run;
            }
            const { decision: g } = new local_gatekeeper_1.LocalGatekeeper(this.gate).evaluateTask(task);
            run.gate = g;
            this.metrics.emit({ runId: run.runId, type: 'gate', data: { sensitive: g.sensitive, allowed: g.allowed, needsUserOk: g.needsUserOk, reasons: g.reasons } });
            if (!g.allowed) {
                run.status = 'blocked';
                run.error = g.reasons.join('; ');
                return run;
            }
            if (g.needsUserOk) {
                run.status = 'blocked';
                run.error = `needs_user_ok: ${g.reasons.join('; ')}`;
                return run;
            }
            if (g.sensitive) {
                const op = await this.withBudget(() => this.br.localPermissionOpinion(g.redactedGoal, deadline), deadline);
                this.metrics.emit({ runId: run.runId, type: 'gate', data: { localGatekeeper: op.allow, reason: op.reason.slice(0, 300) } });
                if (/\bollama_no_retry\b/i.test(op.llm?.error || '')) {
                    run.status = 'escalated';
                    run.error = op.llm.error;
                    return run;
                }
                if (!op.allow) {
                    run.status = 'blocked';
                    run.error = `local_gatekeeper_denied: ${op.reason}`;
                    return run;
                }
            }
            const goal = g.redactedGoal + (g.redactedContext ? `\n\nCONTEXT:\n${g.redactedContext}` : '');
            let lastNeg = null;
            let remoteFenced = g.localOnly;
            for (let n = 1; n <= maxIt; n++) {
                if (Date.now() >= deadline) {
                    run.status = 'escalated';
                    run.error = `run_budget_exceeded:${budgetMs}ms`;
                    break;
                }
                const it = { n };
                run.iterations.push(it);
                const priors = (0, ledger_1.compressIters)(run.iterations.slice(0, -1)); // ARCH-05: bounded ledger view w/ risk-state line
                // (+) positive explore — web search only with redacted text, never for sensitive tasks
                const p = await this.withBudget(() => this.br.positive(task, goal, priors, !g.sensitive && !run.localAnalysis, deadline), deadline);
                it.positive = p.out;
                this.emitBranch(run.runId, n, it.positive);
                if (/\bollama_no_retry\b/i.test(it.positive?.llm?.error || '')) {
                    run.status = 'escalated';
                    run.error = it.positive.llm.error;
                    break;
                }
                // (=) neutral implement — sees original files plus the cumulative patch state (ARCH-04)
                const files = this.relevantFiles(task) + this.cumulativeBlock(applied);
                const hint = [correction?.hint, workspaceHint].filter(Boolean).join('\n');
                it.neutral = await this.withBudget(() => this.br.neutral(task, goal, priors, p.out.parsed, lastNeg, files, hint || undefined, deadline), deadline);
                const { files: proposed, addressedRisks } = it.neutral.parsed || {};
                if (proposed !== undefined && (!Array.isArray(proposed) ||
                    proposed.some((f) => !f || typeof f.content !== 'string'))) {
                    it.neutral = { ...it.neutral, parsed: null, parseError: 'neutral_files_invalid_schema' };
                }
                else if (addressedRisks !== undefined && !Array.isArray(addressedRisks)) {
                    it.neutral = { ...it.neutral, parsed: null, parseError: 'json_format_error:neutral_addressed_risks_schema' };
                }
                this.emitBranch(run.runId, n, it.neutral);
                if (/\bollama_no_retry\b/i.test(it.neutral?.llm?.error || '')) {
                    run.status = 'escalated';
                    run.error = it.neutral.llm.error;
                    break;
                }
                const neuParsed = it.neutral?.parsed ?? null;
                // verify: execute
                const evidence = [];
                const patchErrors = [];
                let policyBlocked;
                if (task.mode === 'live' && task.workdir && task.testCommand) {
                    const chk = this.gate.checkCommand(task.testCommand);
                    if (!chk.ok)
                        policyBlocked = chk.reason || 'rb_policy_block';
                    else {
                        const dir = this.sandbox.prepare(run.runId, n, task.workdir);
                        const candidate = new Map(applied);
                        const pathKey = (name) => process.platform === 'win32' ? name.toLowerCase() : name;
                        const knownPaths = new Map([...candidate.keys()].map((name) => [pathKey(name), name]));
                        for (const f of neuParsed?.files || []) {
                            if (typeof f.path !== 'string' || !f.path.trim())
                                patchErrors.push('missing_file_path');
                            else {
                                const name = path.posix.normalize(f.path.replace(/\\/g, '/'));
                                const key = pathKey(name);
                                const previous = knownPaths.get(key);
                                if (previous !== undefined && previous !== name)
                                    candidate.delete(previous);
                                candidate.set(name, f.content);
                                knownPaths.set(key, name);
                            }
                        }
                        const cumulative = [...candidate].map(([path, content]) => ({ path, content }));
                        const written = this.sandbox.apply(dir, cumulative);
                        if (written.length < cumulative.length)
                            patchErrors.push('missing_file_path:patch_rejected');
                        applied.clear();
                        for (const p of written)
                            applied.set(p, candidate.get(p));
                        const patchEvidence = {
                            kind: 'static', ok: written.length > 0, appliedPaths: written,
                            summary: `applied ${written.length} file(s) cumulatively: ${written.join(', ')}`,
                        };
                        evidence.push(patchEvidence);
                        const remainSec = Math.max(1, Math.min(300, Math.floor((deadline - Date.now()) / 1000)));
                        const test = await this.withBudget(() => this.sandbox.run(task.testCommand, dir, remainSec), deadline);
                        if (test.timedOut) {
                            // A timed-out verifier may still own descendant processes. Leave this run terminal.
                            run.status = 'escalated';
                            run.error = 'test_timeout';
                            break;
                        }
                        evidence.push(test);
                        workspaceHint = test.ok ? undefined : `The sandbox test failed. Files actually written relative to the workspace root: ${JSON.stringify(written.slice(0, 25))}. Match these against the exact ### headings in WORKSPACE FILES before revising. Update the file the test uses and keep the test unchanged.`;
                    }
                }
                else {
                    evidence.push({ kind: 'static', ok: !!neuParsed, summary: neuParsed ? 'neutral output parsed' : `neutral parse error: ${it.neutral?.parseError}` });
                }
                // (-) negative critique with execution evidence
                it.negative = await this.withBudget(() => this.br.negative(task, goal, priors, neuParsed, this.evidenceSummary(evidence), remoteFenced, false, deadline), deadline);
                this.emitBranch(run.runId, n, it.negative);
                lastNeg = it.negative?.parsed || null;
                if (/\bollama_no_retry\b/i.test(it.negative?.llm?.error || '')) {
                    run.status = 'escalated';
                    run.error = it.negative.llm.error;
                    break;
                }
                if (/no_retry|auth_or_rate/.test(it.negative?.llm?.error || ''))
                    remoteFenced = true;
                // arbitrate
                const parseErrors = [it.positive, it.neutral, it.negative]
                    .filter((b) => b && (!b.llm.ok || !b.parsed)).map((b) => `${b.branch}_parse:${b.parseError}`);
                parseErrors.push(...patchErrors);
                it.verdict = this.arb.judge({ iteration: n, maxIterations: maxIt, acceptScore: L.acceptScore, pos: it.positive?.parsed || null, neu: neuParsed, neg: it.negative?.parsed || null, evidence, hasTest: !!(task.mode === 'live' && task.testCommand && task.workdir), policyBlocked, parseErrors });
                this.metrics.emit({ runId: run.runId, type: 'verdict', data: { n, decision: it.verdict.decision, score: it.verdict.score, failureCauses: it.verdict.failureCauses, confirmed: it.verdict.confirmedRisks, discounted: it.verdict.discountedRisks, riskStates: (0, ledger_1.riskStates)(run.iterations).map((s) => `${s.id}:${s.state}`), elapsedMs: Date.now() - t0, budgetMs } });
                this.persist(run);
                if (it.verdict.decision === 'accept') {
                    run.status = 'accepted';
                    break;
                }
                if (it.verdict.decision === 'reject') {
                    run.status = 'failed';
                    break;
                }
                const signature = this.failureSignature(it, applied);
                if (correction?.signature === signature) {
                    run.status = 'escalated';
                    run.error = 'repeated_failure_after_correction';
                    break;
                }
                if (it.verdict.decision === 'escalate') {
                    run.status = 'escalated';
                    break;
                }
                correction = seenFailures.has(signature) ? { signature, hint: this.repeatedFailureHint(it) } : undefined;
                seenFailures.add(signature);
                const fa = await this.withBudget(() => this.br.failureAnalysis(goal, it, correction?.hint, deadline), deadline);
                if (/\bollama_no_retry\b/i.test(fa?.llm?.error || '')) {
                    run.status = 'escalated';
                    run.error = fa.llm.error;
                    break;
                }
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
                }
                else {
                    const solution = last?.neutral?.parsed ?? null;
                    const verifiedSolution = solution && task.mode === 'live' && task.workdir && task.testCommand
                        ? { ...solution, files: [...applied].map(([path, content]) => ({ path, content })) }
                        : solution;
                    const evidence = this.evidenceSummary(last?.verdict?.evidence ?? []);
                    run.finalVerify = await this.withBudget(() => this.br.negative(task, goal, (0, ledger_1.compressIters)(run.iterations), verifiedSolution, evidence, false, true, deadline), deadline);
                    this.recordFinalVerification(run, run.finalVerify);
                }
            }
            if (run.status === 'running')
                run.status = 'escalated';
        }
        catch (e) {
            run.status = e instanceof RunBudgetExceeded ? 'escalated' : 'error';
            run.error = String(e?.message || e).slice(0, 500);
        }
        finally {
            if (['blocked', 'failed', 'escalated', 'error'].includes(run.status)) {
                run.failureCategory = this.failureCategory(run);
            }
            run.gpuPeakMiB = await tracker.stop();
            run.finishedAt = new Date().toISOString();
            this.persist(run);
            this.metrics.emit({ runId: run.runId, type: 'run_end', data: { status: run.status, iterations: run.iterations.length, gpuPeakMiB: run.gpuPeakMiB, solVerified: run.solVerified, failureCategory: run.failureCategory } });
        }
        return run;
    }
    recordFinalVerification(run, final) {
        const { llm, parsed } = final;
        let error;
        run.solVerified = false;
        if (!llm.ok || !parsed)
            error = 'final_verify_unavailable';
        else if (!(0, arbiter_service_1.validNegativeOutput)(parsed))
            error = 'final_verify_invalid_schema';
        else if (String(llm.provider || '').startsWith('ollama-local-negative')) {
            run.solVerified = 'local_fallback_only';
            error = 'final_verify_sol_not_performed';
        }
        else if (llm.provider !== 'codex-oauth' && llm.provider !== 'mock') {
            error = 'final_verify_sol_not_performed';
        }
        else if (llm.provider === 'codex-oauth' && llm.model !== 'fixture' && !/^gpt-6\.2-sol(?:@|$)/i.test(String(llm.model || ''))) {
            error = 'final_verify_sol_not_performed';
        }
        else {
            run.solVerified = true;
            const critical = parsed.risks.filter((r) => r.severity === 'critical' && (r.evidence || (0, arbiter_service_1.qualifyingEvidence)(r)));
            if (critical.length)
                error = `final_verify_critical:${critical.map((r) => r.id).join(',')}`;
        }
        if (error) {
            run.status = 'escalated';
            run.error = error;
        }
    }
    evidenceSummary(evidence) {
        return evidence.map((e) => `${e.kind} ok=${e.ok} exit=${e.exitCode ?? '-'}\n${(0, branches_service_1.modelEvidence)(e)}`).join('\n---\n');
    }
    failureSignature(it, applied) {
        const byPathAndContent = ([pathA, contentA], [pathB, contentB]) => pathA.localeCompare(pathB) || contentA.localeCompare(contentB);
        const proposed = (it.neutral?.parsed?.files || []).map(({ path, content }) => [typeof path === 'string' ? path : '', content]);
        const fileState = [proposed.sort(byPathAndContent), [...applied].sort(byPathAndContent)];
        const fileHash = (0, node_crypto_1.createHash)('sha256').update(JSON.stringify(fileState)).digest('hex');
        return JSON.stringify([[...(it.verdict?.failureCauses || [])].sort(), fileHash]);
    }
    repeatedFailureHint(it) {
        const causes = it.verdict?.failureCauses || [];
        const prefix = 'Structural correction for an unchanged failure: ';
        if ((0, api_task_classifier_1.classifyFailureCause)(...causes) === 'json_format_error') {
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
    failureCategory(run) {
        const last = run.iterations[run.iterations.length - 1];
        const causes = last?.verdict?.failureCauses || [];
        const failedBranches = [['pos', last?.positive], ['neu', last?.neutral], ['neg', last?.negative]]
            .filter(([role, branch]) => branch && (!branch.llm.ok || !branch.parsed || causes.includes('branch_invalid:' + role)));
        const final = run.finalVerify;
        const finalParseError = final?.llm.ok && !final.parsed ? 'json_format_error:final_verify_parse' : undefined;
        const observed = (0, api_task_classifier_1.classifyFailureCause)(run.error, final?.llm.error, finalParseError, ...failedBranches.flatMap(([, branch]) => [branch?.llm.error, branch?.llm.content, branch?.parseError]), ...run.iterations.map((it) => it.negative?.llm.error), ...causes, ...(last?.verdict?.evidence.filter((e) => !e.ok && e.kind === 'test').map((e) => e.summary) || []));
        return observed || (run.status === 'blocked' ? 'rb_policy_block' : 'test_failure');
    }
    /** Ends orchestration on expiry; it does not cancel an already-started provider operation. */
    async withBudget(start, deadline) {
        const remain = deadline - Date.now();
        if (remain <= 0)
            throw new RunBudgetExceeded();
        let timer;
        const timeout = new Promise((_, reject) => { timer = setTimeout(() => reject(new RunBudgetExceeded()), remain); });
        try {
            const result = await Promise.race([start(), timeout]);
            if (Date.now() >= deadline)
                throw new RunBudgetExceeded();
            return result;
        }
        finally {
            if (timer)
                clearTimeout(timer);
        }
    }
    /** Shows neutral the cumulative patch state already applied to the sandbox so it preserves earlier fixes (ARCH-04). */
    cumulativeBlock(applied) {
        if (!applied.size)
            return '';
        const parts = ['\n\nCUMULATIVE PATCH STATE (already applied to the sandbox; keep these changes unless intentionally reverting):'];
        let budget = 16000;
        for (const [p, c] of applied) {
            const s = c.slice(0, 6000);
            if (budget - s.length < 0)
                break;
            parts.push(`### ${p}\n${s}`);
            budget -= s.length;
        }
        return parts.join('\n');
    }
    emitBranch(runId, n, b) {
        this.metrics.emit({ runId, type: 'branch', data: { n, branch: b.branch, provider: b.llm.provider, model: b.llm.model, ok: b.llm.ok, parsed: !!b.parsed, temperature: b.temperature, promptTokens: b.llm.usage.promptTokens, completionTokens: b.llm.usage.completionTokens, latencyMs: b.llm.latencyMs, error: b.llm.error } });
    }
    relevantFiles(task) {
        if (!task.workdir || !fs.existsSync(task.workdir))
            return '';
        const out = [];
        let budget = 24000;
        const walk = (d, depth) => {
            if (depth > 3 || budget <= 0)
                return;
            for (const e of fs.readdirSync(d, { withFileTypes: true })) {
                if (['node_modules', '.git', 'dist', 'var', 'build', '.gradle', 'target'].includes(e.name) || e.name.startsWith('.env'))
                    continue;
                const p = path.join(d, e.name);
                if (e.isDirectory())
                    walk(p, depth + 1);
                else if (e.isFile() && /\.(ts|tsx|js|mjs|cjs|json|java|kt|kts|gradle|py|ps1|yml|yaml|properties|xml|md)$/.test(e.name) &&
                    fs.statSync(p).size < 12000 && budget > 0) {
                    const rel = path.relative(task.workdir, p).split(path.sep).join('/');
                    const c = fs.readFileSync(p, 'utf8');
                    const red = this.gate.redact(c).text;
                    out.push(`### ${rel}\n${red}`);
                    budget -= red.length;
                }
            }
        };
        walk(task.workdir, 0);
        return out.join('\n\n');
    }
};
exports.SelfFixLoopService = SelfFixLoopService;
exports.SelfFixLoopService = SelfFixLoopService = __decorate([
    (0, common_1.Injectable)(),
    __metadata("design:paramtypes", [rb_config_service_1.RbConfigService, branches_service_1.BranchesService, arbiter_service_1.ArbiterService,
        secret_gate_service_1.SecretGateService, sandbox_runner_service_1.SandboxRunnerService,
        metrics_service_1.MetricsService, gpu_sampler_service_1.GpuSamplerService])
], SelfFixLoopService);
/** Separates deadline expiry from policy denial and ordinary execution failures. */
class RunBudgetExceeded extends Error {
    constructor() { super('run_budget_exceeded'); }
}
//# sourceMappingURL=self-fix-loop.service.js.map