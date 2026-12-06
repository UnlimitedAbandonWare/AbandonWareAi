import { ConflictException, Injectable, NotFoundException, OnModuleDestroy, Optional, ServiceUnavailableException } from '@nestjs/common';
import { createHash, timingSafeEqual } from 'node:crypto';
import { BranchesService, selectAxes } from '../branches/branches.service';
import { AnalysisAxis, Candidate, IterationRecord, LlmResult, ModelTier, RbTask, ReverseOut, Risk } from '../contracts/types';
import { RunCancellation } from '../loop/self-fix-loop.service';
import { SecretGateService } from '../policy/secret-gate.service';
import { qualifyingEvidence } from '../arbiter/arbiter.service';
import { ReasoningOrchestratorService } from '../reasoning/reasoning-orchestrator.service';
import { formatTelegramResponse } from '../reasoning/telegram-response-formatter';

export interface ChatInput {
  question: string;
  history: { question: string; answer: string; review?: string }[];
  mode?: 'chat' | 'critique' | 'reverse' | 'command';
  axes?: AnalysisAxis[];
  modelPreference?: 'auto' | 'local' | 'hybrid' | 'high';
}
type Depth = 'direct' | 'information' | 'ideas' | 'critique' | 'complex' | 'technical';
type Stage = { role: string; provider: string; model: string; latencyMs: number; ok: boolean; failure?: string;
  axes?: AnalysisAxis[]; modelTier?: ModelTier };
type Section = { kind: 'answer' | 'review'; title: string; text: string };
type Receipt = { requestId: string; runId: string; ackAt: string; depth: Depth; status: string; currentStage: string;
  stages: Stage[]; finishedAt?: string; reason?: string;
  sections?: Section[]; chunks?: string[];
  axes?: AnalysisAxis[]; modelTier?: ModelTier; escalationReason?: string; reframeRequired?: boolean;
  answer?: string; review?: string; verification?: 'local_only' | 'sol_verified'; counterexamples?: number;
  workloadProfile?: string; requestedModel?: string; selectedModel?: string; observedModels?: string[];
  routingReason?: string; fallbackPath?: string[]; failureReason?: string; contextPreservedHash?: string;
  constraintCategory?: string; intentDomain?: string; surfaceRequest?: string; coreObjective?: string;
  groundingCount?: number; groundingSources?: string[]; selfCritiqueDefects?: string[]; remediationApplied?: boolean;
  executionMode?: string; selectedOperators?: string[]; lineageVerified?: boolean; activeConstraintsSummary?: string };
type Job = { localOnly: boolean; owner: Buffer; ownerHex: string; inputHash: string; receipt: Receipt; control: RunCancellation; expires: number };
type Submission = { job: Job; input: ChatInput };
type ReverseSummary = Pick<ReverseOut, 'problemReframe' | 'invertedAssumptions' | 'alternativePaths'> & Partial<Pick<ReverseOut, 'causalChain' | 'sequenceInversion'>>;
type Analysis = { candidates?: Candidate[]; proposal?: string; choices?: string[]; counterexamples?: Risk[];
  verification?: string; revised?: string; reverseReview?: string | ReverseSummary };

const REVERSE_FOCUS = {
  reverse: '전제와 실행 순서를 뒤집어서 기존 문제 정의를 다시 검토하세요.',
  causal: '원인과 결과를 연결하고 검증되지 않은 가정을 표시하세요.',
  alternative: '다른 접근을 제시하고 각각의 적용 조건을 비교하세요.',
} as const;

const REVERSE_AXES: AnalysisAxis[] = ['reverse', 'causal', 'alternative'];
const TIER_RANK: Record<ModelTier, number> = { local: 0, mid: 1, high: 2 };
const REFRAME_INTENT = /문제\s*재정의|가정.*뒤집|역발상|계속\s*실패|또\s*안\s*돼|\bstill fails?\b/i;
const FAILURE_CUE = /실패|미해결|해결되지|작동하지|안\s*(?:돼|되)|\b(?:fail(?:s|ed|ure)?|unresolved|did not resolve|does not work|did not work)\b/i;

function needsReframe(input: ChatInput): boolean {
  if (input.mode === 'reverse' || REFRAME_INTENT.test(input.question)) return true;
  const turns = input.history.map(({ question, answer, review }) => [question, answer, review].join('\n'));
  return turns.some(turn => REFRAME_INTENT.test(turn)) || turns.filter(turn => FAILURE_CUE.test(turn)).length >= 2;
}

function hasDepth(depth: Depth): boolean {
  return depth !== 'direct' && depth !== 'information';
}

function selectedAxes(input: ChatInput, depth: Depth, reframeRequired = false): AnalysisAxis[] {
  if (input.axes) return [...new Set(input.axes)];
  if (depth === 'direct' && input.mode !== 'reverse' && !reframeRequired) return [];
  const axes = new Set<AnalysisAxis>(hasDepth(depth) || reframeRequired ? ['positive', 'synthesis'] : []);
  if ((hasDepth(depth) && depth !== 'ideas') || reframeRequired) {
    axes.add('negative');
    if (/반례|\bcounterexamples?\b/i.test(input.question)) axes.add('counterexample');
  }
  for (const axis of selectAxes(input.question)) {
    if (axis in REVERSE_FOCUS || axis === 'cross_verify') axes.add(axis);
  }
  if (input.mode === 'reverse' || reframeRequired) {
    axes.add('reverse');
    axes.add('causal');
    axes.add('alternative');
  }
  if (axes.size) axes.add('synthesis');
  return [...axes];
}

function sliceUtf16(value: string, limit: number): string {
  return value.slice(0, limit).replace(/[\uD800-\uDFFF]/gu, '\uFFFD')
    .replace(/\uFFFD$/, match => /[\uD800-\uDBFF]/.test(value[limit - 1] ?? '') && value.length > limit ? '' : match);
}

function telegramOutput(answer: string, review?: string): { sections: Section[]; chunks: string[] } {
  const cleanAnswer = formatTelegramResponse(answer).sections[0]?.text ?? answer;
  const cleanReview = review ? (formatTelegramResponse(review).sections[0]?.text ?? review) : undefined;
  const sections: Section[] = [{ kind: 'answer', title: '답변', text: cleanAnswer }];
  if (cleanReview) sections.push({ kind: 'review', title: '검토 요약', text: cleanReview });
  const chunks: string[] = [];
  let remaining = sections.map(section => `${section.title}\n${section.text}`).join('\n\n');
  while (remaining.length) {
    const chunk = sliceUtf16(remaining, 3000);
    chunks.push(chunk);
    remaining = remaining.slice(chunk.length);
  }
  return { sections, chunks };
}

function memoryReview(analysis: Analysis): string {
  const compact = (value: unknown, limit: number) => typeof value === 'string' ? value.trim().slice(0, limit) : '';
  const lines = [
    ...((analysis.counterexamples || []).slice(0, 2).map(risk => `반례 ${compact(risk.claim, 105)}`)),
    ...((analysis.candidates || []).slice(0, 2).map(candidate => `후보 ${compact(candidate?.idea, 80)}`)),
    compact(analysis.revised || (typeof analysis.reverseReview === 'string' ? analysis.reverseReview :
      analysis.reverseReview?.problemReframe.reframed) || analysis.proposal, 165),
  ];
  return lines.filter(Boolean).join('\n').replace(/[\uD800-\uDBFF](?=\n|$)/g, '');
}

export function chatDepth(question: string, prior = ''): Depth {
  if (/기술적으로\s*검증|재현\s*가능|독립\s*검증|\btechnical verification\b/i.test(question)) return 'technical';
  if (/트레이드.?오프|제약\s*조건|최적안|단계별.*(?:비교|해결)|\btrade.?offs?\b/i.test(question)) return 'complex';
  if (/반례|장단점|문제점|한계|실패\s*가능|위험|재검토|반대\s*(?:관점|의견|입장)|다시\s*검토|문제가\s*없는지|\b(counterexample|drawbacks?)\b/i.test(question)) return 'critique';
  if (/좋은\s*방법|해결책|대안|아이디어|(?:높이|개선하|줄이)려면|어떻게\s*해야|추천|\b(alternatives?|ideas?|improve)\b/i.test(question)) return 'ideas';
  if (prior && /^(?:그러면|그중|그 중|그건|그것|그 방법|아까|방금|what about|and if)/i.test(question)) {
    const previous = chatDepth(prior);
    return previous === 'direct' || previous === 'information' ? 'ideas' : previous;
  }
  if (/^(?:안녕(?:하세요)?|반가워(?:요)?|고마워(?:요)?|감사합니다|(?:지금\s*)?(?:잘\s*)?작동하고\s*있어(?:요)?|hi|hello|thanks)[\s,.!?~]*(?:(?:지금\s*)?(?:잘\s*)?작동하고\s*있어(?:요)?[?.!]*)?$/i.test(question)) return 'direct';
  return 'information';
}

const digest = (value: string) => createHash('sha256').update(value).digest();
const safeLabel = (value: string) => typeof value === 'string' && /^[a-z0-9 ._:+()/@-]{1,120}$/i.test(value) ? value : 'unknown';
const MAX_RECEIPTS = 64;
const MAX_QUEUED = 8;
const MAX_ACTIVE_OWNERS = 4;
const TTL_MS = 60 * 60 * 1000;
const BUDGET_MS = 10 * 60 * 1000;

@Injectable()
export class TelegramChatService implements OnModuleDestroy {
  // The bridge owns durable private history. No conversation enters general RunRecords or metrics.
  private readonly jobs = new Map<string, Job>();
  private readonly queue: Submission[] = [];
  private readonly activeByOwner = new Map<string, Job>();
  private closed = false;

  constructor(
    private readonly branches: BranchesService,
    private readonly gate: SecretGateService,
    @Optional() private readonly orchestrator?: ReasoningOrchestratorService,
    @Optional() private readonly concurrencyOpts?: { maxActiveOwners?: number },
  ) {}

  private maxConcurrentOwners(): number {
    if (this.concurrencyOpts?.maxActiveOwners && this.concurrencyOpts.maxActiveOwners > 0) {
      return this.concurrencyOpts.maxActiveOwners;
    }
    return this.orchestrator ? MAX_ACTIVE_OWNERS : 1;
  }

  submit(requestId: string, key: string, input: ChatInput): Receipt {
    const runId = `rb-chat-${requestId}`;
    const inputHash = digest(JSON.stringify(input)).toString('hex');
    for (const [id, job] of this.jobs) if (Date.now() >= job.expires) this.jobs.delete(id);
    const previous = this.jobs.get(runId);
    if (previous) {
      this.lookup(runId, key);
      if (previous.inputHash !== inputHash) throw new ConflictException('conversation_request_changed');
      return previous.receipt;
    }
    if (this.closed) throw new ServiceUnavailableException('conversation_unavailable');
    const ownerBuf = digest(key);
    const ownerHex = ownerBuf.toString('hex');
    // New admissions retain the owner-scoped cancellation drain barrier. Already queued jobs keep their place.
    const activeForOwner = this.activeByOwner.get(ownerHex);
    if (activeForOwner?.control.signal.aborted) throw new ServiceUnavailableException('conversation_cancelling');
    const ownerQueued = this.queue.reduce((acc, item) => acc + (item.job.ownerHex === ownerHex ? 1 : 0), 0);
    if (ownerQueued >= MAX_QUEUED || this.queue.length >= MAX_QUEUED * MAX_ACTIVE_OWNERS) {
      throw new ServiceUnavailableException('conversation_queue_full');
    }
    if (this.jobs.size >= MAX_RECEIPTS) {
      for (const [id, job] of this.jobs) {
        if (!job.receipt.finishedAt) continue;
        this.jobs.delete(id);
        break;
      }
    }
    const last = input.history.at(-1);
    const inferredDepth = chatDepth(input.question, last?.question);
    const depth = input.mode === 'critique' && !['technical', 'complex'].includes(inferredDepth) ? 'critique' : inferredDepth;
    const receipt: Receipt = { requestId, runId, depth, ackAt: new Date().toISOString(),
      status: 'queued', currentStage: 'queued', stages: [],
      ...(depth === 'technical' ? { verification: 'local_only' } : {}) };
    const job: Job = { localOnly: input.modelPreference === 'local', owner: ownerBuf, ownerHex, inputHash, receipt, control: new RunCancellation(), expires: Infinity };
    this.queue.push({ job, input: structuredClone(input) });
    this.jobs.set(runId, job);
    this.startNext();
    return job.receipt;
  }

  get(id: string, key: string): Receipt { return this.lookup(id, key).receipt; }

  cancel(id: string, key: string): Receipt {
    const job = this.lookup(id, key);
    if (job.receipt.finishedAt) return job.receipt;
    job.control.controller.abort();
    if (this.activeByOwner.get(job.ownerHex) === job) {
      return job.receipt = { ...job.receipt, status: 'cancelling', currentStage: 'cancelling' };
    }
    const index = this.queue.findIndex(item => item.job === job);
    if (index >= 0) this.queue.splice(index, 1);
    this.finish(job, 'error', 'run_cancelled');
    return job.receipt;
  }

  onModuleDestroy() {
    this.closed = true;
    for (const activeJob of this.activeByOwner.values()) {
      activeJob.control.controller.abort();
    }
    for (const { job } of this.queue.splice(0)) this.finish(job, 'error', 'run_cancelled');
  }

  private startNext() {
    if (this.closed) return;
    const cap = this.maxConcurrentOwners();
    while (this.activeByOwner.size < cap) {
      const nextIndex = this.queue.findIndex(item => !this.activeByOwner.has(item.job.ownerHex));
      if (nextIndex < 0) return;
      const [next] = this.queue.splice(nextIndex, 1);
      const { job, input } = next;
      this.activeByOwner.set(job.ownerHex, job);
      job.receipt = { ...job.receipt, status: 'running', currentStage: 'starting' };
      setImmediate(() => void this.run(job, input));
    }
  }

  private lookup(id: string, key: string): Job {
    const job = this.jobs.get(id);
    if (!job || Date.now() >= job.expires || !timingSafeEqual(job.owner, digest(key))) throw new NotFoundException();
    return job;
  }

  private async run(job: Job, input: ChatInput) {
    try {
      job.control.check();
      const reframeRequired = needsReframe(input);
      if (this.orchestrator) {
        const deadline = Date.now() + BUDGET_MS;
        const result = await this.orchestrator.executeChat({
          runId: job.receipt.runId,
          requestId: job.receipt.requestId,
          input,
          depth: job.receipt.depth,
          reframeRequired,
          localOnly: job.localOnly,
          deadline,
          control: job.control,
          callbacks: {
            onBeginStage: (role) => this.beginStage(job, role),
            onCompleteStage: (ev) => this.stage(job, ev.role, ev.llm, ev.valid, {
              ...(ev.axes ? { axes: ev.axes } : {}),
              ...(ev.modelTier ? { modelTier: ev.modelTier } : {}),
            }),
          },
        });
        job.receipt = {
          ...job.receipt,
          axes: result.axes,
          modelTier: result.modelTier,
          reframeRequired: result.reframeRequired,
          ...(result.escalationReason ? { escalationReason: result.escalationReason } : {}),
          ...(result.verification ? { verification: result.verification } : {}),
          ...(result.counterexamples !== undefined ? { counterexamples: result.counterexamples } : {}),
          ...(result.review ? { review: result.review } : {}),
          ...(result.sections ? { sections: result.sections } : {}),
          ...(result.chunks ? { chunks: result.chunks } : {}),
          workloadProfile: result.workloadProfile,
          requestedModel: result.requestedModel,
          selectedModel: result.selectedModel,
          observedModels: result.observedModels,
          routingReason: result.routingReason,
          fallbackPath: result.fallbackPath,
          ...(result.failureReason ? { failureReason: result.failureReason } : {}),
          contextPreservedHash: result.contextPreservedHash,
          constraintCategory: result.constraintCategory,
          intentDomain: result.intentDomain,
          surfaceRequest: result.surfaceRequest,
          coreObjective: result.coreObjective,
          groundingCount: result.groundingCount,
          groundingSources: result.groundingSources,
          selfCritiqueDefects: result.selfCritiqueDefects,
          remediationApplied: result.remediationApplied,
          ...(result.executionMode ? { executionMode: result.executionMode } : {}),
          ...(result.selectedOperators?.length ? { selectedOperators: result.selectedOperators } : {}),
          ...(result.lineageVerified !== undefined ? { lineageVerified: result.lineageVerified } : {}),
          ...(result.activeConstraintsSummary ? { activeConstraintsSummary: result.activeConstraintsSummary } : {}),
        };
        this.finish(job, result.status, result.reason, result.answer);
        return;
      }
      const axes = selectedAxes(input, job.receipt.depth, reframeRequired);
      const modelTier = job.localOnly ? 'local' : input.modelPreference === 'high' ? 'high' :
        hasDepth(job.receipt.depth) || reframeRequired ? 'mid' : 'local';
      job.receipt = { ...job.receipt, axes, modelTier, reframeRequired };
      const needsNeutral = axes.some(axis => axis !== 'positive' && axis !== 'synthesis') ||
        (!input.axes && hasDepth(job.receipt.depth)) || (typeof this.branches.reverse === 'function' &&
          (reframeRequired || (!job.localOnly && (input.modelPreference === 'high' || input.modelPreference === 'hybrid'))));
      if (!this.branches.usesLocalConversationProviders(needsNeutral)) {
        this.finish(job, 'error', 'local_provider_required');
        return;
      }
      const redact = (value: string) => this.gate.redact(value).text;
      const history = input.history.map(turn => ({ question: redact(turn.question), answer: redact(turn.answer),
        review: turn.review ? redact(turn.review) : undefined }));
      const goal = `답변만 제공하는 대화입니다. 파일 작성·명령·검색 없이, 실제 검증을 주장하지 마세요.\n이전 대화: ${JSON.stringify(history)}\n마지막 질문: ${redact(input.question)}`;
      const deadline = Date.now() + BUDGET_MS;
      const analysis = await this.analyze(job, goal, input, axes, deadline);
      const role = axes.includes('synthesis') || Object.keys(analysis).length ? 'synthesis' : 'direct';
      this.beginStage(job, role);
      const llm = await this.branches.answerConversation(goal, analysis, deadline, job.control);
      this.stage(job, role, llm, !!llm.content?.trim(), { modelTier: 'local' });
      const partial = job.receipt.stages.some(stage => !stage.ok);
      const answer = llm.ok && llm.content?.trim()
        ? sliceUtf16(redact(llm.content.trim()), 6800)
        : '';
      if (answer) {
        const review = needsNeutral ? sliceUtf16(redact(memoryReview(analysis)), 550) || undefined : undefined;
        job.receipt = { ...job.receipt, review, ...telegramOutput(answer, review) };
      }
      this.finish(job, answer ? (partial ? 'escalated' : 'accepted') : 'error',
        answer ? (partial ? 'analysis_incomplete' : undefined) : 'local_reply_unavailable', answer || undefined);
    } catch (error) {
      const reason = error instanceof ProviderStop ? error.message : 'conversation_unavailable';
      this.finish(job, 'error', job.control.signal.aborted
        ? (job.control.cleanupUnverified ? 'cancel_cleanup_unverified' : 'run_cancelled') : reason);
    } finally {
      if (this.activeByOwner.get(job.ownerHex) === job) {
        this.activeByOwner.delete(job.ownerHex);
      }
      this.startNext();
    }
  }

  private async analyze(job: Job, goal: string, input: ChatInput, axes: AnalysisAxis[], deadline: number): Promise<Analysis> {
    const { depth, runId } = job.receipt;
    const control = job.control;
    control.check();
    const analysis: Analysis = {};
    const task: RbTask = { id: runId, goal, mode: 'dry', source: 'api', negativeProvider: 'local', createdAt: new Date().toISOString() };
    const iteration: IterationRecord = { n: 1 };
    if (axes.includes('positive')) {
      this.beginStage(job, 'positive');
      const { out } = await this.branches.positive(task, goal, [], false, deadline, control);
      iteration.positive = out;
      const candidates = Array.isArray(out.parsed?.candidates)
        ? out.parsed.candidates.filter(item => typeof item?.idea === 'string' && !!item.idea.trim()).slice(0, 4) : [];
      this.stage(job, 'positive', out.llm, candidates.length > 0, { axes: ['positive'], modelTier: 'local' });
      analysis.candidates = out.llm.ok ? candidates : [];
    }
    const candidates = analysis.candidates ? { candidates: analysis.candidates } : null;
    const hasReverseFn = typeof this.branches.reverse === 'function';
    const canEscalate = !job.localOnly && hasReverseFn;
    const reverseAxes = axes.filter((axis): axis is keyof typeof REVERSE_FOCUS => axis in REVERSE_FOCUS);
    const explicitAxes = input.axes !== undefined || input.mode === 'reverse';
    let reframeHint: string | undefined;
    let reverseCompleted = false;
    if (job.localOnly && job.receipt.reframeRequired && hasReverseFn) {
      this.beginStage(job, 'reverse');
      const reverseTask: RbTask = { ...task, negativeProvider: 'local' };
      const out = await this.branches.reverse(reverseTask.goal, input.history.length, [], deadline, control,
        { localOnly: true, task: reverseTask });
      const parsed = out.parsed;
      this.stage(job, 'reverse', out.llm, !!parsed, { modelTier: 'local', axes: [...REVERSE_AXES] });
      if (out.llm.ok && parsed) {
        const { problemReframe, invertedAssumptions, alternativePaths } = parsed;
        analysis.reverseReview = { problemReframe, invertedAssumptions, alternativePaths };
        reframeHint = `문제 재정의: "${problemReframe.reframed}" (제거할 가정: ${(invertedAssumptions || []).slice(0, 2).join('; ')})`;
      }
      reverseCompleted = true;
    } else if (job.localOnly && job.receipt.reframeRequired && reverseAxes.length) {
      analysis.reverseReview = await this.reverseReview(job, task, reverseAxes, deadline);
      reframeHint = typeof analysis.reverseReview === 'string' ? analysis.reverseReview : undefined;
      reverseCompleted = true;
    }
    const legacyProposal = input.axes === undefined && hasDepth(depth);
    if (legacyProposal) {
      this.beginStage(job, 'neutral');
      const neutral = await this.branches.neutral(task, goal, [], candidates, null, '', reframeHint, deadline, control);
      iteration.neutral = neutral;
      this.stage(job, 'neutral', neutral.llm, !!neutral.parsed?.plan?.trim(), { modelTier: 'mid' });
      if (neutral.llm.ok) {
        analysis.proposal = neutral.parsed?.plan;
        analysis.choices = neutral.parsed?.chosen;
      }
    }
    const riskAxes = axes.filter(axis => axis === 'negative' || axis === 'counterexample');
    if (riskAxes.length) {
      analysis.counterexamples = await this.reviewRisks(job, task, iteration, riskAxes, deadline, input.axes === undefined);
      job.receipt = { ...job.receipt, counterexamples: analysis.counterexamples.length };
    }
    const crossVerify = axes.includes('cross_verify') && (explicitAxes || canEscalate);
    const revisit = crossVerify || (legacyProposal && (depth === 'technical' || depth === 'complex') && iteration.negative?.llm.ok);
    const revised = revisit ? await this.revisit(job, task, iteration, analysis, crossVerify, deadline) : null;
    if (revised?.llm.ok) analysis.revised = revised.parsed?.plan;
    const proposal = revised?.llm.ok ? revised.parsed : iteration.neutral?.parsed;
    if (depth === 'technical') analysis.verification = '모델 검토이며 실제 실행으로 검증한 결과는 없습니다.';
    const addressed = Array.isArray(proposal?.addressedRisks) ? proposal.addressedRisks : [];
    const conflict = (analysis.counterexamples ?? []).some(risk =>
      ['high', 'critical'].includes(risk.severity) && qualifyingEvidence(risk) && !addressed.includes(risk.id));
    if (conflict && !job.localOnly && input.modelPreference !== 'high') {
      job.receipt = { ...job.receipt, escalationReason: 'evidenced_counterexample_conflict' };
    }
    if (!reverseCompleted && canEscalate && (input.modelPreference === 'high' || input.modelPreference === 'hybrid' || conflict || job.receipt.reframeRequired)) {
      job.receipt = { ...job.receipt, escalationReason: input.modelPreference === 'high' ? 'user_requested_high' :
        conflict ? 'evidenced_counterexample_conflict' : 'reframe_escalation' };
      this.beginStage(job, 'reverse_escalate');
      const reverseTask: RbTask = { ...task, negativeProvider: 'auto' };
      const out = await this.branches.reverse(reverseTask.goal, input.history.length, [], deadline, control,
        { localOnly: false, task: reverseTask });
      const parsed = out.parsed;
      this.stage(job, 'reverse_escalate', out.llm, !!parsed, {
        modelTier: /^codex-oauth(?:$|\+)/.test(out.llm.provider) ? 'high' : 'mid',
        axes: [...REVERSE_AXES],
      });
      if (out.llm.ok && parsed) {
        const { problemReframe, invertedAssumptions, alternativePaths } = parsed;
        analysis.reverseReview = { problemReframe, invertedAssumptions, alternativePaths };
      }
    } else if (!reverseCompleted && reverseAxes.length && (explicitAxes || canEscalate || job.localOnly)) {
      analysis.reverseReview = await this.reverseReview(job, task, reverseAxes, deadline);
    }
    return analysis;
  }

  private async reviewRisks(job: Job, task: RbTask, iteration: IterationRecord, axes: AnalysisAxis[], deadline: number, inferredAxes: boolean): Promise<Risk[]> {
    const explicitCounterexample = axes.includes('counterexample');
    const goal = `${task.goal}\n이 접근이 통하지 않을 구체적인 입력이나 배포 조건과 실패 원인을 찾으세요. 관찰하지 않은 사례를 실측처럼 말하지 마세요.`;
    const role = axes[0];
    this.beginStage(job, role);
    const proposal = iteration.neutral?.llm.ok ? iteration.neutral.parsed : null;
    const negative = await this.branches.negative(task, goal, [], proposal, '', true, false, deadline, job.control, explicitCounterexample);
    iteration.negative = negative;
    const risks = Array.isArray(negative.parsed?.risks)
      ? negative.parsed.risks.filter(risk => typeof risk?.claim === 'string' && !!risk.claim.trim() &&
          (!explicitCounterexample || qualifyingEvidence(risk) ||
            (inferredAxes && /(?:제거|변경|추가|고정)\s*후\s*.+(?:비교|확인|검증)/.test(risk.repro ?? '')))).slice(0, 6) : [];
    this.stage(job, role, negative.llm, Array.isArray(negative.parsed?.risks) &&
      (!explicitCounterexample || risks.length > 0), { axes, modelTier: 'mid' });
    return negative.llm.ok ? risks : [];
  }

  private async reverseReview(job: Job, task: RbTask, axes: (keyof typeof REVERSE_FOCUS)[], deadline: number) {
    const role = axes[0];
    const direction = axes.map(axis => REVERSE_FOCUS[axis]).join('\n');
    this.beginStage(job, role);
    const reverse = await this.branches.neutral(task, task.goal, [], null, null, '',
      `${direction}\n설계만 검토하고 실제 실행 결과로 표현하지 마세요.`, deadline, job.control);
    const plan = typeof reverse.parsed?.plan === 'string' ? reverse.parsed.plan.trim() : '';
    this.stage(job, role, reverse.llm, !!plan, { axes, modelTier: 'mid' });
    return reverse.llm.ok && plan ? plan : undefined;
  }

  private async revisit(job: Job, task: RbTask, iteration: IterationRecord, analysis: Analysis, crossVerify: boolean, deadline: number) {
    const role = crossVerify ? 'cross_verify' : 'revisit';
    this.beginStage(job, role);
    const candidates = analysis.candidates ? { candidates: analysis.candidates } : null;
    const risks = analysis.counterexamples ? { risks: analysis.counterexamples } : null;
    const revised = await this.branches.neutral(task, task.goal, [iteration], candidates, risks, '',
      '반례가 뒷받침되는지 교차 검토하고 후보별 적용 조건과 남은 위험을 정리하세요.', deadline, job.control);
    this.stage(job, role, revised.llm, !!revised.parsed?.plan?.trim(),
      { modelTier: 'mid', ...(crossVerify && { axes: ['cross_verify'] }) });
    return revised;
  }

  private beginStage(job: Job, role: string) {
    job.control.check();
    job.receipt = { ...job.receipt, currentStage: role };
  }

  private stage(job: Job, role: string, llm: LlmResult, valid: boolean, details?: Pick<Stage, 'axes' | 'modelTier'>) {
    job.control.check();
    const error = llm.error || '';
    const rateLimited = /ollama_no_retry:HTTP 429\b|codex_auth_or_rate_limit_no_retry|provider_rate_limited/i.test(error);
    const authDenied = /ollama_no_retry:HTTP (?:401|403)\b|provider_auth_denied/i.test(error);
    const stop = authDenied ? 'provider_auth' : rateLimited ? 'provider_rate_limit' : undefined;
    const gpuReason = /^gpu_resource_block:([a-z_]+)$/.exec(llm.error || '');
    const failure = stop ? stop
      : gpuReason ? 'gpu_resource_block:' + gpuReason[1]
      : llm.ok ? (valid ? undefined : 'provider_output_invalid') : 'provider_unavailable';
    const modelTier = job.localOnly ? 'local' : details?.modelTier ?? 'local';
    const observed = job.receipt.stages.length ? job.receipt.modelTier : undefined;
    const highest = observed && TIER_RANK[observed] > TIER_RANK[modelTier] ? observed : modelTier;
    const completed = { role, provider: safeLabel(llm.provider), model: safeLabel(llm.model),
      latencyMs: llm.latencyMs, ok: llm.ok && valid, failure, ...details, modelTier };
    job.receipt = { ...job.receipt, modelTier: highest, stages: [...job.receipt.stages, completed] };
    if (stop) throw new ProviderStop(stop);
  }

  private finish(job: Job, status: string, reason?: string, answer?: string) {
    job.receipt = { ...job.receipt, status, currentStage: 'finished', finishedAt: new Date().toISOString(), reason, answer };
    job.expires = Date.now() + TTL_MS;
  }
}

class ProviderStop extends Error {}
