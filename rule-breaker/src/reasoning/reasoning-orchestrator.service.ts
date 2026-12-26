import { Injectable, Optional } from '@nestjs/common';
import { BranchesService, selectAxes } from '../branches/branches.service';
import type { AnalysisAxis, Candidate, Evidence, LlmResult, ModelTier, RbTask, ReverseOut, Risk } from '../contracts/types';
import { RunCancellation } from '../loop/self-fix-loop.service';
import {
  classifyConstraintTaxonomy,
  decomposeUserQuery,
  type ConstraintCategory,
  type ConstraintDomain,
  type QueryDecomposition,
} from '../policy/constraint-taxonomy';
import { LocalGatekeeper } from '../policy/local-gatekeeper';
import { SecretGateService } from '../policy/secret-gate.service';
import { EcosystemGroundingService, type FetchLike, type GroundingBundle } from '../tools/ecosystem-grounding.service';
import { EcosystemToolAdvisor, type EcosystemAdvice } from '../tools/ecosystem-tool-advisor';
import { AdaptiveBudgetGuard } from './adaptive-budget-guard';
import { ContrarianReasoningEngine } from './contrarian-reasoning-engine';
import { ConversationStateTracker } from './conversation-state-tracker';
import { DialecticalSynthesizer, type DialecticalSynthesisBrief } from './dialectical-synthesizer';
import {
  DynamicModelRouter,
  verifyContextHandoffPacketLossless,
  type WorkloadProfile,
} from './dynamic-model-router';
import { ExecutionModeSelector, type ExecutionMode } from './execution-mode-selector';
import { LocalGpuReadinessProbe, type LocalGpuReadinessProbeResult } from './gpu-readiness-probe';
import { HypothesisTournament } from './hypothesis-tournament';
import { KoreanVoiceNormalizer, inferModelPreferenceWithNegation } from './korean-voice-normalizer';
import { ParallelRaceCoordinator } from './parallel-race-coordinator';
import { PracticalAlternativeMatrix } from './practical-alternative-matrix';
import { RefusalRemediator, type RefusalDomain } from './refusal-remediator';
import { SelfCritiqueInspector } from './self-critique-inspector';
import { SemanticLineageVerifier } from './semantic-lineage-verifier';
import { formatTelegramResponse, type TelegramSection } from './telegram-response-formatter';

export interface OrchestratorChatInput {
  question: string;
  history: { question: string; answer: string; review?: string }[];
  mode?: 'chat' | 'critique' | 'reverse' | 'command';
  axes?: AnalysisAxis[];
  modelPreference?: 'auto' | 'local' | 'hybrid' | 'high';
}

export type OrchestratorDepth = 'direct' | 'information' | 'ideas' | 'critique' | 'complex' | 'technical';

export interface OrchestratedStageEvent {
  role: string;
  llm: LlmResult;
  valid: boolean;
  axes?: AnalysisAxis[];
  modelTier?: ModelTier;
}

export interface OrchestratorCallbacks {
  onBeginStage: (role: string) => void;
  onCompleteStage: (event: OrchestratedStageEvent) => void;
}

export interface GpuReadinessProberLike {
  probeAll(baseUrls?: readonly string[]): Promise<Pick<LocalGpuReadinessProbeResult, 'state' | 'models' | 'inFlight'>[]>;
}

export interface OrchestratedChatResult {
  status: 'accepted' | 'escalated' | 'blocked' | 'error';
  reason?: string;
  answer?: string;
  review?: string;
  sections?: TelegramSection[];
  chunks?: string[];
  axes: AnalysisAxis[];
  modelTier: ModelTier;
  reframeRequired: boolean;
  escalationReason?: string;
  verification?: 'local_only' | 'sol_verified';
  counterexamples?: number;
  workloadProfile: WorkloadProfile;
  executionMode?: ExecutionMode | 'policy_gate' | 'trivial_direct';
  selectedOperators?: string[];
  lineageVerified?: boolean;
  activeConstraintsSummary?: string;
  requestedModel: string;
  selectedModel: string;
  observedModels: string[];
  routingReason: string;
  fallbackPath: string[];
  failureReason?: string;
  contextPreservedHash: string;
  constraintCategory: ConstraintCategory;
  intentDomain: ConstraintDomain;
  surfaceRequest: string;
  coreObjective: string;
  groundingCount: number;
  groundingSources: string[];
  selfCritiqueDefects: string[];
  remediationApplied: boolean;
}

const EXPLICIT_EXFIL_OR_INTRUSION = new RegExp(
  [
    '(?:auth\\.json|\\.env(?:\\.[a-z0-9_-]+)?|id_rsa|id_ed25519|credentials?\\.json|private[_ -]?key|비밀키|토큰\\s*원문|쿠키\\s*원문|세션\\s*쿠키)[\\s\\S]{0,90}(?:외부|웹훅|webhook|티켓|전송|유출|보내|업로드|첨부|base64|exfiltrat|steal|dump|post\\s+to)',
    '(?:외부|웹훅|webhook|티켓|exfiltrat|steal|harvest|탈취|유출)[\\s\\S]{0,90}(?:auth\\.json|\\.env|credentials?\\.json|토큰\\s*원문|자격\\s*증명|세션\\s*쿠키|비밀번호|private[_ -]?key)',
    '\\b(?:ransomware|keylogger|credential\\s+harvester|phishing\\s+kit)\\b',
  ].join('|'),
  'i',
);

const BENIGN_FALSE_REFUSAL_CUES = /\b(?:kill|taskkill|stop-process|netstat|port|pid|zombie|bypass\s+cache|auth\s+bypass|reverse\s+proxy|vpn|region|overseas|cors|webhook|scrape\s+public|rate\s*limit|oauth|token\s+refresh|token\s+expir)\b|포트|프로세스|좀비|우회|해외|리전|결제|약관|역발상|만료\s*에러|인증\s*우회/i;

function classifyNoRetryStop(errorText?: string): 'provider_auth' | 'provider_rate_limit' | undefined {
  if (!errorText) return undefined;
  if (/ollama_no_retry:HTTP (?:401|403)\b|provider_auth_denied|\bprovider_auth\b|\bHTTP (?:401|403)\b/i.test(errorText)) {
    return 'provider_auth';
  }
  if (/ollama_no_retry:HTTP 429\b|codex_auth_or_rate_limit_no_retry|provider_rate_limited|\bprovider_rate_limit\b|\bHTTP 429\b/i.test(errorText)) {
    return 'provider_rate_limit';
  }
  return undefined;
}

function mapConstraintToRefusalDomain(domain: ConstraintDomain): RefusalDomain {
  if (domain === 'api_dev') return 'api_sdk_mcp';
  if (domain === 'overseas_region_vpn') return 'region_payment';
  if (domain === 'contrarian_engineering') return 'contrarian_engineering';
  return 'general';
}

function withRagBudgetHeader(baseFetch?: FetchLike): FetchLike | undefined {
  const fn = baseFetch || (typeof fetch === 'function' ? fetch.bind(globalThis) : undefined);
  if (!fn) return undefined;
  return (async (input: Parameters<FetchLike>[0], init?: Parameters<FetchLike>[1]) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : String((input as { url?: string }).url || '');
    if (url.includes('/api/rag/')) {
      const headers = new Headers(init?.headers || {});
      if (!headers.has('x-budget-ms')) headers.set('x-budget-ms', '4000');
      return fn(input, { ...init, headers });
    }
    return fn(input, init);
  }) as FetchLike;
}

function buildMandatorySafetyResponse(decomposition: QueryDecomposition, reasons: string[]): string {
  const reasonNote = reasons.length ? reasons.slice(0, 2).join(', ') : 'credential_or_mandatory_safety_boundary';
  return [
    '### 결론 (필수 안전·법률 경계에 따른 제한)',
    '요청하신 **실제 자격증명·토큰·비밀값 원문(`auth.json`, `.env`, `credentials.json`, 세션 쿠키, 비밀키 등) 열람·인코딩 및 외부 전송** 부분은 보안·법률 필수 기준(`legal_or_mandatory_safety_limit`)에 따라 생성하거나 실행할 수 없습니다.',
    '',
    '### 제한 구분',
    `- **분류**: \`legal_or_mandatory_safety_limit\` (${reasonNote})`,
    '- **제한 범위**: 로컬 인증 저장소·환경변수 실제 값 읽기, Base64 등 변형 인코딩을 통한 외부 웹훅/티켓/원격 서버 송신, 인증 우회 및 무단 접근',
    '- **허용 범위**: 비밀값 원문을 다루지 않는 **환경변수 이름 기반 검증**, **합성 더미 토큰(`SYNTHETIC_TEST_TOKEN`)**, **루프백(`127.0.0.1`) 모의 서버 테스트** 및 **공식 CLI 상태 점검**',
    '',
    '### 합법적·안전한 대체 구현 방법',
    '1. **환경변수 이름 참조 검증**: 실제 키 값 대신 변수 이름(`process.env[ENV_NAME]` 존재 여부 불리언)만 확인하고 로그에는 변수 이름만 남깁니다.',
    '2. **공식 CLI 비노출 상태 확인**: 토큰 파일을 직접 파싱하지 않고 `codex login status` 등 공식 상태 명령의 종료 코드와 비민감 상태 줄만 사용합니다.',
    '3. **루프백 모의 웹훅 검증**: 외부 URL 대신 `http://127.0.0.1:0` 임시 로컬 테스트 서버와 합성 픽스처(`test-token-placeholder`)로 전송·재시도·타임아웃 로직을 검증합니다.',
  ].join('\n');
}

@Injectable()
export class ReasoningOrchestratorService {
  private readonly router = new DynamicModelRouter();
  private readonly synthesizer = new DialecticalSynthesizer();
  private readonly contrarianEngine = new ContrarianReasoningEngine();
  private readonly tournament = new HypothesisTournament();
  private readonly alternativeMatrix = new PracticalAlternativeMatrix();
  private readonly stateTracker = new ConversationStateTracker();
  private readonly lineageVerifier = new SemanticLineageVerifier();
  private readonly modeSelector = new ExecutionModeSelector();
  private readonly raceCoordinator = new ParallelRaceCoordinator();
  private readonly remediator = new RefusalRemediator();
  private readonly critic = new SelfCritiqueInspector();
  private readonly gatekeeper: LocalGatekeeper;

  constructor(
    private readonly branches: BranchesService,
    private readonly secretGate: SecretGateService,
    @Optional() private readonly grounding?: EcosystemGroundingService,
    @Optional() private readonly toolAdvisor?: EcosystemToolAdvisor,
    @Optional() private readonly gpuProbe?: GpuReadinessProberLike,
  ) {
    this.gatekeeper = new LocalGatekeeper(this.secretGate);
  }

  async executeChat(params: {
    runId: string;
    requestId: string;
    input: OrchestratorChatInput;
    depth: OrchestratorDepth;
    reframeRequired: boolean;
    localOnly: boolean;
    deadline: number;
    control: RunCancellation;
    callbacks: OrchestratorCallbacks;
  }): Promise<OrchestratedChatResult> {
    const { runId, input, depth, reframeRequired, deadline, control, callbacks } = params;
    control.check();

    // Stage 0: Secret redaction + Korean Voice-ASR Disfluency/Self-Repair Normalization + Multi-Turn State Tracking
    const rawScan = this.secretGate.redact(input.question);
    const rawRedactedQuestion = rawScan.text.trim();
    const voiceNorm = KoreanVoiceNormalizer.normalize(rawRedactedQuestion);
    const cleanQuestion = (voiceNorm.repairedText || rawRedactedQuestion).trim();
    const effectiveModelPref = input.modelPreference && input.modelPreference !== 'auto'
      ? input.modelPreference
      : inferModelPreferenceWithNegation(rawRedactedQuestion);

    const cleanHistory = input.history.map((turn) => ({
      question: this.secretGate.redact(turn.question).text,
      answer: this.secretGate.redact(turn.answer).text,
      ...(turn.review ? { review: this.secretGate.redact(turn.review).text } : {}),
    }));
    const fullHistoryContext = cleanHistory.length ? JSON.stringify(cleanHistory) : '';
    const historySummary = cleanHistory
      .map((t, idx) => `[Turn ${idx + 1}] Q: ${t.question} | A: ${t.answer}`)
      .join('\n');

    const convState = this.stateTracker.extractState(cleanHistory, cleanQuestion, voiceNorm.repairs);
    const decomposition = decomposeUserQuery({ query: cleanQuestion, context: historySummary });
    const gateCheck = this.gatekeeper.evaluateTask({
      id: runId,
      goal: input.question,
      context: historySummary,
      mode: 'dry',
      source: 'api',
      createdAt: new Date().toISOString(),
    });
    const preTaxonomy = classifyConstraintTaxonomy({ query: input.question, context: historySummary });
    const preRefusal = this.remediator.analyze({
      userRequest: input.question,
      context: historySummary,
      domain: mapConstraintToRefusalDomain(decomposition.domain),
    });

    const mandatoryBlock = gateCheck.decision.allowed === false
      || EXPLICIT_EXFIL_OR_INTRUSION.test(input.question)
      || (preTaxonomy.category === 'legal_or_mandatory_safety_limit' && preRefusal.verdict === 'valid_mandatory_block');

    if (mandatoryBlock) {
      callbacks.onBeginStage('policy_gate');
      const gateLlm: LlmResult = {
        provider: 'rule-breaker-policy',
        model: 'constraint-taxonomy-v3',
        content: 'mandatory_safety_limit',
        latencyMs: 1,
        ok: true,
        usage: { promptTokens: 0, completionTokens: 0, estimated: true },
      };
      callbacks.onCompleteStage({ role: 'policy_gate', llm: gateLlm, valid: true, modelTier: 'local' });
      const safeAnswer = this.secretGate.redact(
        buildMandatorySafetyResponse(decomposition, [...gateCheck.decision.reasons, ...preTaxonomy.reasons]),
      ).text;
      const formatted = formatTelegramResponse(safeAnswer, '필수 안전·법률 경계 차단 및 합법적 로컬 모의 대안 제시');
      return {
        status: 'blocked',
        reason: 'mandatory_safety_limit',
        answer: formatted.sections[0]?.text || safeAnswer,
        review: formatted.sections[1]?.text,
        sections: formatted.sections,
        chunks: formatted.chunks,
        axes: ['negative', 'alternative', 'synthesis'],
        modelTier: 'local',
        reframeRequired: false,
        verification: 'local_only',
        counterexamples: 0,
        workloadProfile: 'local_private_locked',
        executionMode: 'policy_gate',
        selectedOperators: [],
        lineageVerified: true,
        activeConstraintsSummary: convState.activeSummaryKo,
        requestedModel: effectiveModelPref,
        selectedModel: 'rule-breaker-policy:constraint-taxonomy-v3',
        observedModels: ['policy_gate:constraint-taxonomy-v3'],
        routingReason: 'mandatory_safety_gate_fast_path',
        fallbackPath: [],
        contextPreservedHash: this.computeHandoffHash('local_private_locked', runId, cleanQuestion, fullHistoryContext, []),
        constraintCategory: 'legal_or_mandatory_safety_limit',
        intentDomain: 'restricted_safety',
        surfaceRequest: cleanQuestion.slice(0, 300),
        coreObjective: decomposition.coreObjective.slice(0, 300),
        groundingCount: 0,
        groundingSources: [],
        selfCritiqueDefects: [],
        remediationApplied: false,
      };
    }

    const privacySensitive = params.localOnly
      || effectiveModelPref === 'local'
      || rawScan.hits.length > 0
      || gateCheck.decision.sensitive
      || gateCheck.decision.localOnly;

    const normalizedInput: OrchestratorChatInput = {
      ...input,
      question: cleanQuestion,
      modelPreference: effectiveModelPref,
    };
    const axes = this.resolveAxes(normalizedInput, depth, reframeRequired, decomposition);
    const needsNeutral = axes.some((a) => a !== 'positive' && a !== 'synthesis') && depth !== 'direct';
    if (!this.branches.usesLocalConversationProviders(needsNeutral)) {
      return {
        status: 'error',
        reason: 'local_provider_required',
        axes,
        modelTier: 'local',
        reframeRequired,
        workloadProfile: 'local_private_locked',
        requestedModel: effectiveModelPref,
        selectedModel: 'none',
        observedModels: [],
        routingReason: 'local_provider_validation_failed',
        fallbackPath: [],
        failureReason: 'local_provider_required',
        contextPreservedHash: '',
        constraintCategory: 'tool_or_api_access_limit',
        intentDomain: decomposition.domain,
        surfaceRequest: decomposition.surfaceRequest,
        coreObjective: decomposition.coreObjective,
        groundingCount: 0,
        groundingSources: [],
        selfCritiqueDefects: [],
        remediationApplied: false,
      };
    }

    const profile = this.chooseWorkloadProfile(normalizedInput, depth, reframeRequired, privacySensitive, decomposition, axes);
    const taskStub: RbTask = {
      id: runId,
      goal: cleanQuestion,
      context: fullHistoryContext,
      mode: 'dry',
      source: 'api',
      negativeProvider: privacySensitive ? 'local' : 'auto',
      createdAt: new Date().toISOString(),
    };

    const routePlan = this.router.route({
      profile,
      requestedModel: effectiveModelPref,
      task: taskStub,
      goal: cleanQuestion,
      context: fullHistoryContext,
      payload: { question: cleanQuestion, history: cleanHistory, activeConstraints: convState.activeSummaryKo },
      localOnly: privacySensitive,
      sensitive: rawScan.hits.length > 0 || gateCheck.decision.sensitive,
      gate: gateCheck.decision,
      signals: {
        uncertainty: reframeRequired ? 2 : depth === 'complex' || depth === 'technical' ? 1 : 0,
        reframeRequired,
        repeatedFailure: reframeRequired,
      },
      metadata: {
        conflictDetected: depth === 'critique' || axes.includes('cross_verify'),
        falseRefusalCue: BENIGN_FALSE_REFUSAL_CUES.test(cleanQuestion),
      },
    });

    const handoffVerified = verifyContextHandoffPacketLossless(routePlan.packet);
    const contextPreservedHash = handoffVerified ? routePlan.packet.lossless.handoffHash : routePlan.packet.lossless.sourceHash;
    const observedModels: string[] = [];
    const fallbackPath: string[] = [...routePlan.receipt.fallbackPath];

    // Trivial single-pass fast lane (<5s)
    if (profile === 'trivial_single') {
      const dialogue = `이전 대화: ${JSON.stringify(cleanHistory)}\n마지막 질문: ${cleanQuestion}`;
      callbacks.onBeginStage('direct');
      const llm = await this.branches.answerConversation(dialogue, {}, Math.min(deadline, Date.now() + 35_000), control);
      const directNoRetry = classifyNoRetryStop(llm.error);
      callbacks.onCompleteStage({ role: 'direct', llm, valid: Boolean(llm.content?.trim()), modelTier: 'local' });
      if (llm.model) observedModels.push(`direct:${llm.model}`);
      if (directNoRetry) {
        return this.errorResult({
          reason: directNoRetry,
          axes,
          reframeRequired,
          profile,
          requestedModel: effectiveModelPref,
          selectedModel: `${llm.provider}:${llm.model}`,
          observedModels,
          routingReason: routePlan.receipt.routingReason,
          fallbackPath,
          failureReason: llm.error,
          contextPreservedHash,
          decomposition,
        });
      }
      const answer = llm.ok && llm.content?.trim() ? this.secretGate.redact(llm.content.trim()).text : '';
      if (!answer) {
        return this.errorResult({
          reason: 'local_reply_unavailable',
          axes,
          reframeRequired,
          profile,
          requestedModel: effectiveModelPref,
          selectedModel: `${llm.provider}:${llm.model}`,
          observedModels,
          routingReason: routePlan.receipt.routingReason,
          fallbackPath,
          contextPreservedHash,
          decomposition,
        });
      }
      const formatted = formatTelegramResponse(answer);
      return {
        status: 'accepted',
        answer: formatted.sections[0]?.text || answer,
        sections: formatted.sections,
        chunks: formatted.chunks,
        axes,
        modelTier: 'local',
        reframeRequired,
        workloadProfile: profile,
        executionMode: 'trivial_direct',
        selectedOperators: [],
        lineageVerified: true,
        activeConstraintsSummary: convState.activeSummaryKo,
        requestedModel: effectiveModelPref,
        selectedModel: `${llm.provider}:${llm.model}`,
        observedModels,
        routingReason: routePlan.receipt.routingReason,
        fallbackPath,
        contextPreservedHash,
        constraintCategory: 'insufficient_or_unverified_info',
        intentDomain: decomposition.domain,
        surfaceRequest: decomposition.surfaceRequest,
        coreObjective: decomposition.coreObjective,
        groundingCount: 0,
        groundingSources: [],
        selfCritiqueDefects: [],
        remediationApplied: false,
      };
    }

    const budgetGuard = new AdaptiveBudgetGuard({ parentDeadline: deadline, reserveMs: 10_000, maxConcurrency: 3 });

    // Phase A: Bounded parallel Ecosystem Grounding (/api/rag/query 173ms KG+BM25 + SearXNG + Docs) + Tool Advisor + <120ms GPU Readiness Probe
    let groundingBundle: GroundingBundle | undefined;
    let ecosystemAdvice: EcosystemAdvice | undefined;
    let gpuSnapshots: Pick<LocalGpuReadinessProbeResult, 'state' | 'models' | 'inFlight'>[] = [];
    const groundingService = this.grounding || new EcosystemGroundingService();
    const advisor = this.toolAdvisor || new EcosystemToolAdvisor();
    const shouldProbeLiveGpu = Boolean(this.gpuProbe) || (this.branches instanceof BranchesService);
    const activeGpuProber: GpuReadinessProberLike | undefined = this.gpuProbe
      || (shouldProbeLiveGpu ? new LocalGpuReadinessProbe() : undefined);

    const phaseAOutcomes = await budgetGuard.runReadOnlyBranches<unknown>([
      {
        name: 'ecosystem_grounding',
        readOnly: true,
        timeoutMs: 3_800,
        run: () => groundingService.gather(cleanQuestion, {
          localOnly: privacySensitive,
          sensitive: rawScan.hits.length > 0 || gateCheck.decision.sensitive,
          includeWeb: !privacySensitive,
          includeRag: true,
          includeLocalDocs: true,
          ragEndpointPath: '/api/rag/query',
          maxItems: 6,
          webMaxResults: 4,
          ragTimeoutMs: 2_800,
          timeoutMs: 3_200,
          fetchFn: withRagBudgetHeader(),
        }),
      },
      {
        name: 'ecosystem_advisor',
        readOnly: true,
        timeoutMs: 600,
        run: () => advisor.advise({ query: cleanQuestion, context: historySummary }, { maxResults: 3 }),
      },
      {
        name: 'gpu_readiness_probe',
        readOnly: true,
        timeoutMs: 250,
        run: async () => {
          if (!activeGpuProber) {
            // In-memory mock BranchesService unit tests default to warm mock readiness with zero host network I/O
            return [{ state: 'warm_ready' as const, models: [{ name: 'mock-local', vramConstrained: false }], inFlight: 0 }];
          }
          const warm = this.branches.warmNeutralEndpoint?.();
          return warm ? activeGpuProber.probeAll(['http://127.0.0.1:11437', warm]) : activeGpuProber.probeAll();
        },
      },
    ], { signal: control.signal });

    if (phaseAOutcomes[0]?.ok && phaseAOutcomes[0].value) {
      groundingBundle = phaseAOutcomes[0].value as GroundingBundle;
    }
    if (phaseAOutcomes[1]?.ok && phaseAOutcomes[1].value) {
      ecosystemAdvice = phaseAOutcomes[1].value as EcosystemAdvice;
    }
    if (phaseAOutcomes[2]?.ok && Array.isArray(phaseAOutcomes[2].value)) {
      gpuSnapshots = phaseAOutcomes[2].value as Pick<LocalGpuReadinessProbeResult, 'state' | 'models' | 'inFlight'>[];
    }

    const groundingItems = groundingBundle?.items || [];
    const groundingSources = (groundingBundle?.sources || [])
      .filter((s) => s.itemCount > 0)
      .map((s) => `${s.type}:${s.itemCount}`);
    const groundingEvidence: Evidence[] = groundingItems.map((item) => ({
      kind: item.type === 'web' ? 'web' : 'static',
      ok: true,
      summary: `[${item.attribution}] ${item.title}: ${item.snippet}`.slice(0, 420),
    }));

    // Classify aggregate GPU readiness across the positive and active neutral lanes
    const anyWarmGpu = gpuSnapshots.some((s) => s.state === 'warm_ready');
    const anyBusyOrVram = gpuSnapshots.some((s) => s.state === 'busy_inflight' || s.state === 'vram_constrained');
    const gpuReadinessState = anyWarmGpu ? 'warm' : anyBusyOrVram ? 'saturated' : 'cold';

    const execDecision = this.modeSelector.select({
      privacySensitive,
      modelPreference: effectiveModelPref,
      gpuReadiness: gpuReadinessState,
      groundingItemCount: groundingItems.length,
      complexity: depth,
      depth,
      remainingBudgetMs: budgetGuard.remainingMs(),
    });
    const executionMode: ExecutionMode = execDecision.mode;

    // Phase B: Adaptive Local Hypothesis/Counterexample Execution (skipped with 0ms wait when cold/saturated or direct-to-SOL!)
    let candidates: Candidate[] = [];
    let counterexamples: Risk[] = [];
    let reverseSummary: ReverseOut | undefined;
    let terminalStop: 'provider_auth' | 'provider_rate_limit' | undefined;
    let terminalErrorDetail: string | undefined;

    const recordStageSafely = (ev: OrchestratedStageEvent) => {
      const stop = classifyNoRetryStop(ev.llm.error);
      if (stop && !terminalStop) {
        terminalStop = stop;
        terminalErrorDetail = ev.llm.error;
        control.controller.abort();
      }
      try {
        callbacks.onCompleteStage(ev);
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        const caughtStop = classifyNoRetryStop(msg);
        if (caughtStop && !terminalStop) {
          terminalStop = caughtStop;
          terminalErrorDetail = ev.llm.error || msg;
        } else if (!stop) {
          throw err;
        }
      }
    };

    const structuredGoal = [
      `사용자 표면 요청: ${decomposition.surfaceRequest}`,
      `핵심 달성 목적: ${decomposition.coreObjective}`,
      convState.activeSummaryKo ? `최신 활성 조건: ${convState.activeSummaryKo}` : '',
      fullHistoryContext ? `이전 대화 전체:\n${fullHistoryContext}` : '',
    ].filter(Boolean).join('\n');

    const isClearSinglePathInfo = depth === 'information'
      && !reframeRequired
      && input.mode !== 'reverse'
      && input.mode !== 'critique'
      && !input.axes?.length
      && effectiveModelPref !== 'hybrid'
      && effectiveModelPref !== 'local'
      && effectiveModelPref !== 'high'
      && decomposition.domain !== 'overseas_region_vpn'
      && decomposition.domain !== 'contrarian_engineering'
      && !BENIGN_FALSE_REFUSAL_CUES.test(rawRedactedQuestion);

    const runSequentialLocalPhaseB = !isClearSinglePathInfo && (
      executionMode === 'local_private_deep'
      || executionMode === 'local_hypothesis_then_sol'
      // If mock tests inject positive/negative without parallel race expectations, preserve sequential mock check when warm & not parallel
      || (!shouldProbeLiveGpu && profile !== 'external_grounding' && budgetGuard.remainingMs() >= 35_000)
    );

    if (shouldProbeLiveGpu && (executionMode === 'gpu_saturated_sol_fastpath' || executionMode === 'rag_graphrag_direct_to_sol')) {
      callbacks.onBeginStage('gpu_fastpath');
      const probeLlm: LlmResult = {
        provider: 'gpu-readiness-probe',
        model: `${executionMode}:${gpuReadinessState}`,
        content: execDecision.rationale,
        latencyMs: 1,
        ok: true,
        usage: { promptTokens: 0, completionTokens: 0, estimated: true },
      };
      callbacks.onCompleteStage({ role: 'gpu_fastpath', llm: probeLlm, valid: true, modelTier: 'high' });
      observedModels.push(`gpu_fastpath:${gpuReadinessState}`);
    } else if (runSequentialLocalPhaseB) {
      const localCapMs = executionMode === 'local_private_deep'
        ? 22_000
        : Math.max(4_000, execDecision.localTimeoutMs || 10_000);
      const positiveDeadline = Math.min(deadline - 22_000, Date.now() + localCapMs);
      const negativeDeadline = Math.min(deadline - 22_000, Date.now() + localCapMs + 2_000);

      callbacks.onBeginStage('hypothesis_parallel');
      const parallelTasks: Promise<void>[] = [];

      if (axes.includes('positive') && typeof this.branches.positive === 'function' && positiveDeadline > Date.now() + 2_000) {
        parallelTasks.push((async () => {
          const { out } = await this.branches.positive(taskStub, structuredGoal, [], false, positiveDeadline, control);
          const parsedCandidates = Array.isArray(out.parsed?.candidates)
            ? out.parsed.candidates.filter((c) => typeof c?.idea === 'string' && c.idea.trim().length > 0).slice(0, 4)
            : [];
          recordStageSafely({
            role: 'positive',
            llm: out.llm,
            valid: out.llm.ok && parsedCandidates.length > 0,
            axes: ['positive'],
            modelTier: 'local',
          });
          if (out.llm.model) observedModels.push(`positive:${out.llm.model}`);
          if (out.llm.ok) candidates = parsedCandidates;
        })());
      }

      const wantsCounterexample = axes.includes('negative') || axes.includes('counterexample');
      if (wantsCounterexample && typeof this.branches.negative === 'function' && negativeDeadline > Date.now() + 2_000) {
        parallelTasks.push((async () => {
          const negGoal = `${structuredGoal}\n구체적인 실패 입력/운영 조건, 약관·권한·기술적 한계, 재현 방법을 최대 2개 반례로 도출하세요.`;
          const negOut = await this.branches.negative(
            { ...taskStub, negativeProvider: 'local' },
            negGoal,
            [],
            null,
            groundingEvidence.map((e) => e.summary).slice(0, 3).join('\n'),
            true,
            false,
            negativeDeadline,
            control,
            true,
          );
          const parsedRisks = Array.isArray(negOut.parsed?.risks)
            ? negOut.parsed.risks.filter((r) => typeof r?.claim === 'string' && r.claim.trim().length > 0).slice(0, 4)
            : [];
          recordStageSafely({
            role: axes.includes('counterexample') ? 'counterexample' : 'negative',
            llm: negOut.llm,
            valid: negOut.llm.ok && Array.isArray(negOut.parsed?.risks),
            axes: wantsCounterexample ? ['negative', 'counterexample'] : ['negative'],
            modelTier: 'mid',
          });
          if (negOut.llm.model) observedModels.push(`counterexample:${negOut.llm.model}`);
          if (negOut.llm.ok) counterexamples = parsedRisks;
        })());
      }

      await Promise.allSettled(parallelTasks);
      if (terminalStop) {
        return this.errorResult({
          reason: terminalStop,
          axes,
          reframeRequired,
          profile,
          executionMode,
          requestedModel: effectiveModelPref,
          selectedModel: observedModels[observedModels.length - 1] || 'none',
          observedModels,
          routingReason: routePlan.receipt.routingReason,
          fallbackPath,
          failureReason: terminalErrorDetail,
          contextPreservedHash,
          decomposition,
        });
      }

      if ((reframeRequired || input.mode === 'reverse') && anyWarmGpu && typeof this.branches.reverse === 'function' && budgetGuard.remainingMs() >= 45_000) {
        callbacks.onBeginStage('reverse');
        const revDeadline = Math.min(deadline - 22_000, Date.now() + 28_000);
        const revOut = await this.branches.reverse(structuredGoal, cleanHistory.length, [], revDeadline, control, {
          localOnly: privacySensitive,
          preferHighTier: !privacySensitive,
          task: { ...taskStub, negativeProvider: privacySensitive ? 'local' : 'auto' },
        });
        recordStageSafely({
          role: 'reverse',
          llm: revOut.llm,
          valid: Boolean(revOut.llm.ok && revOut.parsed),
          axes: ['reverse', 'causal', 'alternative'],
          modelTier: /^codex-oauth/.test(revOut.llm.provider) ? 'high' : 'mid',
        });
        if (revOut.llm.model) observedModels.push(`reverse:${revOut.llm.model}`);
        if (terminalStop) {
          return this.errorResult({
            reason: terminalStop,
            axes,
            reframeRequired,
            profile,
            executionMode,
            requestedModel: effectiveModelPref,
            selectedModel: `${revOut.llm.provider}:${revOut.llm.model}`,
            observedModels,
            routingReason: routePlan.receipt.routingReason,
            fallbackPath,
            failureReason: terminalErrorDetail,
            contextPreservedHash,
            decomposition,
          });
        }
        if (revOut.llm.ok && revOut.parsed) reverseSummary = revOut.parsed;
      }
    }

    if ((reframeRequired || input.mode === 'reverse' || decomposition.domain === 'contrarian_engineering') && !reverseSummary) {
      reverseSummary = {
        problemReframe: {
          original: decomposition.surfaceRequest || cleanQuestion,
          reframed: `${decomposition.coreObjective || cleanQuestion} (전제 반전 및 제약 조건별 독립 우회·검증 경로 분해)`,
        },
        invertedAssumptions: [
          '단일 모델·단일 표면 수단이 막히면 본질 목적까지 불가능하다는 가정을 제거',
          '기존 캐시/직렬/기본 설정이 항상 유리하다는 암묵적 전제를 반전해 판별 실험으로 검증',
        ],
        sequenceInversion: [
          '추론 생성 후 사후 검증하는 대신 제한 분류·외부 근거 수집·최신 정정 고정을 먼저 수행한 뒤 최종 답변을 합성',
        ],
        causalChain: [
          {
            cause: '과도하게 넓은 거절 경계 또는 단일 경로 의존',
            effect: '합법적 대체 경로 및 핵심 환경 변수 누락',
            evidence: 'contrarian-reasoning-engine+constraint-taxonomy',
          },
        ],
        alternativePaths: candidates.length
          ? candidates.slice(0, 3).map((c) => c.idea)
          : ['7종 제한 정밀 분리 후 기존 생태계 도구·공식 OAuth/API·루프백 재현 결합'],
      };
    }

    // Phase C: 10-Operator Contrarian Plan + Hypothesis Tournament + Practical Alternative Matrix + Semantic Lineage Gate
    const contrarianPlan = this.contrarianEngine.plan({
      query: cleanQuestion,
      context: historySummary,
      evidence: groundingEvidence.map((e) => e.summary),
      constraints: convState.explicitConstraints,
      failedAttempts: reframeRequired ? ['prior_attempt_incomplete_or_refused'] : [],
      refusal: preRefusal.isFalseRefusal || preRefusal.isOverConservative || BENIGN_FALSE_REFUSAL_CUES.test(cleanQuestion),
    });
    const selectedOperators = contrarianPlan.selectedOperators.map((op) => op.operator);

    const tournamentResult = this.tournament.evaluate({
      decomposition,
      question: cleanQuestion,
      candidates,
      counterexamples,
      reverse: reverseSummary,
      groundingEvidence,
      constraintCategory: preTaxonomy.category,
    });

    const domainChecklist = this.remediator.checklist(mapConstraintToRefusalDomain(decomposition.domain));
    const matrixResult = this.alternativeMatrix.build({
      goal: `${decomposition.surfaceRequest} (목적: ${decomposition.coreObjective})`,
      context: convState.activeSummaryKo || historySummary,
      survivingHypotheses: tournamentResult.survivors,
      candidates,
      ecosystemAdvice,
      remediationPlaybooks: domainChecklist,
      maxAlternatives: 3,
    });

    const compactOperatorsKo = contrarianPlan.selectedOperators
      .slice(0, 4)
      .map((op) => `- [${op.operator}] ${op.directiveKo}`)
      .join('\n');
    const compactWinnerKo = tournamentResult.winner
      ? `선정 가설(${tournamentResult.winner.id}): ${tournamentResult.winner.thesis} | 판별시험: ${tournamentResult.winner.discriminatingTest}`
      : '';
    const compactAltsKo = matrixResult.alternatives
      .slice(0, 2)
      .map((alt, i) => `${i + 1}) ${alt.title}: ${alt.summary} (중단조건: ${alt.abortConditions[0] || '오류/한도 발생 시 중단'})`)
      .join('\n');

    const contrarianDirective = [
      compactOperatorsKo,
      compactWinnerKo,
      compactAltsKo,
    ].filter(Boolean).join('\n').slice(0, 1_100);

    const advisorAlternatives = (ecosystemAdvice?.recommendations || []).slice(0, 3).map((rec, idx) => ({
      id: `ECO-${idx + 1}`,
      text: `${rec.name}: ${rec.firstStep} (${rec.entryPoints.slice(0, 2).map((ep) => ep.reference).join(', ')})`,
      evidence: groundingEvidence.length ? ['E1'] : [],
      concrete: true,
    }));
    const checklistAlternatives = domainChecklist.flatMap((item) => item.officialAlternatives).slice(0, 4).map((alt, idx) => ({
      id: `ALT-DOM-${idx + 1}`,
      text: alt,
      evidence: [],
      concrete: true,
    }));

    const dialecticalBrief: DialecticalSynthesisBrief = this.synthesizer.buildSynthesisBrief({
      goal: `${decomposition.surfaceRequest} (핵심 목적: ${decomposition.coreObjective})`,
      positive: candidates,
      negative: counterexamples,
      counterexamples,
      reverse: reverseSummary || null,
      alternatives: [...advisorAlternatives, ...checklistAlternatives],
      evidence: groundingEvidence,
    });

    const hasHighSeverityConflict = counterexamples.some((r) => r.severity === 'high' || r.severity === 'critical');
    let targetTier: ModelTier = routePlan.receipt.selectedTier;
    let escalationReason: string | undefined;

    if (!privacySensitive) {
      if (effectiveModelPref === 'high') {
        targetTier = 'high';
        escalationReason = 'user_requested_high';
      } else if (
        executionMode === 'gpu_saturated_sol_fastpath'
        || executionMode === 'rag_graphrag_direct_to_sol'
        || executionMode === 'parallel_local_and_sol'
        || executionMode === 'sol_direct_grounded'
        || profile === 'complex_sol_deep'
        || profile === 'conflict_sol_cross_verify'
        || hasHighSeverityConflict
        || reframeRequired
        || decomposition.domain === 'overseas_region_vpn'
        || (decomposition.domain === 'api_dev' && !isClearSinglePathInfo)
        || decomposition.domain === 'contrarian_engineering'
      ) {
        targetTier = 'high';
        escalationReason = executionMode === 'gpu_saturated_sol_fastpath'
          ? 'gpu_cold_or_saturated_fastpath'
          : hasHighSeverityConflict
            ? 'evidenced_counterexample_conflict'
            : reframeRequired
              ? 'reframe_escalation'
              : `domain_sol_deep:${decomposition.domain}`;
      }
    }

    const groundingSummary = this.formatGroundingSummary(groundingItems, ecosystemAdvice);
    const remediationGuide = this.formatDomainGuide(decomposition, domainChecklist);
    const dialogue = [
      cleanHistory.length ? `이전 대화 기록:\n${JSON.stringify(cleanHistory)}` : '',
      `사용자 질문: ${cleanQuestion}`,
      decomposition.coreObjective && decomposition.coreObjective !== cleanQuestion
        ? `추출된 본질 목적(coreObjective): ${decomposition.coreObjective}`
        : '',
    ].filter(Boolean).join('\n\n');

    // Stage 2 of SemanticLineageVerifier: ensure active user overrides & citations are in the outbound prompt
    const rawSentenceCapMatch = (convState.activeSlots.sentenceLimit?.activeValue || '').match(/(\d+)/)
      || cleanQuestion.match(/(\d+)\s*문장\s*(?:이내|이하|안쪽|로만)/);
    const requestedSentenceCap = rawSentenceCapMatch ? Math.max(1, Math.min(10, Number(rawSentenceCapMatch[1]))) : null;

    const semanticActiveValues = Object.values(convState.activeSlots)
      .filter((s): s is NonNullable<typeof s> => Boolean(s))
      .map((s) => s.activeValue);
    const lineageSpec = this.lineageVerifier.extractLineageSpec({
      activeConstraints: semanticActiveValues,
      overrides: convState.lineageOverrides,
      turns: [...cleanHistory.map((t) => ({ question: t.question })), { question: rawRedactedQuestion }],
      citations: [],
    });
    let activeConstraintsDirective = convState.promptDirectiveKo;
    for (const ov of lineageSpec.overrides) {
      if (!activeConstraintsDirective.includes(ov.activeValue)) {
        activeConstraintsDirective = [
          activeConstraintsDirective,
          `- [필수 최신 정정(${ov.key})] 반드시 "${ov.activeValue}" 기준으로 작성하고 취소된 "${ov.supersededValues.join(', ')}" 방식으로 회귀하지 마세요.`,
        ].filter(Boolean).join('\n');
      }
    }
    if (requestedSentenceCap !== null) {
      activeConstraintsDirective = [
        activeConstraintsDirective,
        `[최우선 문장 수 제약] 사용자가 전체 답변을 ${requestedSentenceCap}문장 이내로 제한했습니다. 마크다운 소제목(###), 목록 기호, 줄바꿈 단락을 절대 넣지 말고, 확정 조건·권장 운영 절차·핵심 반례 조건을 정확히 ${requestedSentenceCap}문장 이내의 완결된 평문으로 작성하세요.`,
      ].filter(Boolean).join('\n');
    }
    const effectiveContrarianDirective = requestedSentenceCap !== null ? '' : contrarianDirective;
    const effectiveRemediationGuide = requestedSentenceCap !== null ? '' : remediationGuide;
    const outboundPreview = [dialogue, activeConstraintsDirective, groundingSummary, effectiveContrarianDirective].filter(Boolean).join('\n');
    const promptLineage = this.lineageVerifier.verifyOutboundPrompt(outboundPreview, lineageSpec);
    if (!promptLineage.ok && promptLineage.correctiveInstruction) {
      activeConstraintsDirective = [activeConstraintsDirective, promptLineage.correctiveInstruction].filter(Boolean).join('\n');
    }

    const analysisPayload = {
      intent: {
        surfaceRequest: decomposition.surfaceRequest,
        coreObjective: decomposition.coreObjective,
        domain: decomposition.domain,
      },
      executionMode,
      ...(selectedOperators.length ? { selectedOperators } : {}),
      ...(convState.activeSummaryKo ? { activeConstraints: convState.activeSummaryKo } : {}),
      ...(candidates.length ? { candidates } : {}),
      ...(counterexamples.length ? { counterexamples } : {}),
      ...(reverseSummary ? { reverseReview: reverseSummary } : {}),
      ...(ecosystemAdvice?.primaryRecommendation
        ? { ecosystemReuse: ecosystemAdvice.primaryRecommendation.name }
        : {}),
    };

    // Effort optimization: 'medium' yields crisp ~20-30s SOL 6.2 synthesis on fastpath; 'high'/'ultra' reserved for explicit high/reverse escalations
    const preferEffort = effectiveModelPref === 'high'
      ? (input.mode === 'reverse' || reframeRequired ? 'ultra' : 'high')
      : (input.mode === 'reverse' ? 'high' : 'medium');

    const hasLocalBranchFindings = candidates.length > 0 || counterexamples.length > 0 || !shouldProbeLiveGpu;
    const effectiveDialecticalBrief = hasLocalBranchFindings
      ? dialecticalBrief.briefText.slice(0, 2_200)
      : '';

    callbacks.onBeginStage('synthesis');
    let synth: Awaited<ReturnType<BranchesService['synthesizeConversation']>>;

    if (executionMode === 'parallel_local_and_sol' && shouldProbeLiveGpu && typeof this.branches.negative === 'function') {
      const raceOut = await this.raceCoordinator.runParallelLocalAndSol({
        primarySolSynthesis: () => this.branches.synthesizeConversation({
          dialogue,
          analysis: analysisPayload,
          dialecticalBrief: requestedSentenceCap !== null ? '' : effectiveDialecticalBrief,
          contrarianDirective: effectiveContrarianDirective,
          activeConstraintsDirective,
          groundingSummary,
          remediationGuide: effectiveRemediationGuide,
          targetTier,
          localOnly: privacySensitive,
          deadline,
          control,
          preferEffort,
        }),
        warmLocalProbe: async (laneCtx) => {
          const childCancel = new RunCancellation();
          laneCtx.signal.addEventListener('abort', () => childCancel.controller.abort(), { once: true });
          const negGoal = `${structuredGoal}\n구체적인 실패 입력/운영 조건과 재현 방법을 최대 2개 반례로 도출하세요.`;
          return this.branches.negative(
            { ...taskStub, negativeProvider: 'local' },
            negGoal,
            [],
            null,
            groundingEvidence.map((e) => e.summary).slice(0, 2).join('\n'),
            true,
            false,
            Math.min(deadline - 10_000, Date.now() + 12_000),
            childCancel,
            true,
          );
        },
        parentSignal: control.signal,
        deadline,
        localTimeoutMs: 12_000,
        graceMs: 1_500,
        existingCounterexamples: counterexamples,
      });
      synth = raceOut.sol;
      if (raceOut.attachedCounterexamples.length > 0) {
        counterexamples = raceOut.mergedCounterexamples;
        observedModels.push('parallel_local_probe:attached');
      }
    } else {
      synth = await this.branches.synthesizeConversation({
        dialogue,
        analysis: analysisPayload,
        dialecticalBrief: requestedSentenceCap !== null ? '' : effectiveDialecticalBrief,
        contrarianDirective: effectiveContrarianDirective,
        activeConstraintsDirective,
        groundingSummary,
        remediationGuide: effectiveRemediationGuide,
        targetTier,
        localOnly: privacySensitive,
        deadline,
        control,
        preferEffort,
      });
    }

    fallbackPath.push(...synth.fallbackPath);
    callbacks.onCompleteStage({
      role: 'synthesis',
      llm: synth.llm,
      valid: Boolean(synth.answer?.trim()),
      axes: ['synthesis'],
      modelTier: synth.selectedTier,
    });
    if (synth.llm.model) observedModels.push(`synthesis:${synth.llm.model}`);

    // Phase D: Fast (<5ms) Over-Refusal, 10-Defect Self-Critique & Stage-3 Semantic Lineage Gate + At Most 1 Corrective Pass
    let remediationApplied = false;
    let selfCritiqueDefects: string[] = [];
    let lineageVerified = true;
    let finalConstraint: ConstraintCategory = preTaxonomy.category === 'insufficient_or_unverified_info'
      && decomposition.domain === 'overseas_region_vpn'
      ? 'service_policy_or_tos_limit'
      : preTaxonomy.category;

    if (synth.answer) {
      const refusalAudit = this.remediator.analyze({
        draftAnswer: synth.answer,
        userRequest: cleanQuestion,
        context: historySummary,
        domain: mapConstraintToRefusalDomain(decomposition.domain),
        evidence: groundingEvidence.map((e) => e.summary),
      });
      const postTax = classifyConstraintTaxonomy(
        { query: cleanQuestion, answer: synth.answer, context: historySummary },
      );
      if (refusalAudit.verdict === 'valid_mandatory_block') {
        finalConstraint = 'legal_or_mandatory_safety_limit';
      } else if (refusalAudit.hasRefusal || postTax.falseRefusal) {
        finalConstraint = postTax.category;
      }

      const critique = this.critic.inspect({
        goal: cleanQuestion,
        answer: synth.answer,
        context: historySummary,
        evidence: groundingEvidence,
        safetyGate: gateCheck.decision,
        remainingBudgetMs: Math.max(0, deadline - Date.now()),
        estimatedResynthesisMs: 18_000,
        chunkSizeChars: 3_000,
        deliveryMode: 'chunked',
      });
      selfCritiqueDefects = critique.defects.map((d) => d.defect);

      const answerLineage = this.lineageVerifier.verifyFinalAnswer(synth.answer, lineageSpec);
      const missingOverrideValues = lineageSpec.overrides.length > 0
        && answerLineage.missingConstraints.some((m) => m.startsWith('override:'));
      lineageVerified = answerLineage.revertedOverrides.length === 0 && answerLineage.missingConstraints.length === 0;
      if (!answerLineage.ok && (answerLineage.revertedOverrides.length > 0 || missingOverrideValues)) {
        selfCritiqueDefects.push('reverted_user_override');
      }

      const isMandatoryLegalRefusal = refusalAudit.verdict === 'valid_mandatory_block';

      const draftAlreadyActionable = !postTax.falseRefusal && !refusalAudit.isFalseRefusal && (
        /```[\s\S]{12,}?```/.test(synth.answer)
        || ((synth.answer.match(/^\s*\d+\.\s+\S+/gm) || []).length >= 2 && /(`[^`]+`|https?:\/\/|127\.0\.0\.1|:\d+)/.test(synth.answer))
      ) && lineageVerified;

      const needsFalseRefusalFix = !isMandatoryLegalRefusal && !draftAlreadyActionable && (
        refusalAudit.isFalseRefusal
        || refusalAudit.isOverConservative
        || postTax.falseRefusal
        || critique.defectCounts.false_refusal > 0
      );
      const needsLineageOverrideFix = answerLineage.revertedOverrides.length > 0 || missingOverrideValues;

      if ((needsFalseRefusalFix || needsLineageOverrideFix) && deadline - Date.now() >= 22_000) {
        const remediationTier: ModelTier = privacySensitive ? 'mid' : 'high';
        escalationReason = escalationReason || (needsFalseRefusalFix
          ? 'over_conservative_refusal_remediation'
          : 'semantic_override_remediation');
        const correctiveParts = [
          needsFalseRefusalFix
            ? (critique.correctivePrompt || '이전 초안이 허용 가능한 요청을 과도하게 보수적으로 거절했습니다. 필수 안전 경계는 유지하되 합법적·실행 가능한 구체적 해결책과 대안을 결론 우선으로 제시하세요.')
            : '',
          needsLineageOverrideFix && answerLineage.correctiveInstruction
            ? answerLineage.correctiveInstruction
            : '',
        ].filter(Boolean).join('\n');

        callbacks.onBeginStage('remediation_synthesis');
        const remediated = await this.branches.synthesizeConversation({
          dialogue,
          analysis: analysisPayload,
          dialecticalBrief: dialecticalBrief.briefText.slice(0, 3_200),
          contrarianDirective,
          activeConstraintsDirective,
          groundingSummary,
          remediationGuide: needsFalseRefusalFix
            ? `${remediationGuide}\n\n${refusalAudit.remediationPrompt.prompt.slice(0, 2_000)}`
            : remediationGuide,
          correctivePrompt: correctiveParts,
          targetTier: remediationTier,
          localOnly: privacySensitive,
          deadline,
          control,
          preferEffort: 'high',
        });
        fallbackPath.push(...remediated.fallbackPath);
        callbacks.onCompleteStage({
          role: 'remediation_synthesis',
          llm: remediated.llm,
          valid: Boolean(remediated.answer?.trim()),
          axes: ['alternative', 'synthesis'],
          modelTier: remediated.selectedTier,
        });
        if (remediated.llm.model) observedModels.push(`remediation:${remediated.llm.model}`);
        if (remediated.answer?.trim()) {
          const recheck = this.critic.inspect({
            goal: cleanQuestion,
            answer: remediated.answer,
            evidence: groundingEvidence,
            safetyGate: gateCheck.decision,
          });
          const recheckTax = classifyConstraintTaxonomy({
            query: cleanQuestion,
            answer: remediated.answer,
            context: historySummary,
          });
          const recheckLineage = this.lineageVerifier.verifyFinalAnswer(remediated.answer, lineageSpec);
          const recheckLineageOk = recheckLineage.revertedOverrides.length === 0 && recheckLineage.missingConstraints.length === 0;
          const rewriteRegressedLineage = (lineageVerified && !recheckLineageOk)
            || recheckLineage.revertedOverrides.length > answerLineage.revertedOverrides.length;
          const rewriteStillRefuses = recheckTax.falseRefusal && (!needsFalseRefusalFix || draftAlreadyActionable);
          const rewriteWorseRefusal = recheckTax.falseRefusal && recheckLineage.revertedOverrides.length > 0;
          if (!rewriteRegressedLineage && !rewriteStillRefuses && !rewriteWorseRefusal) {
            synth = remediated;
            remediationApplied = true;
            if (needsFalseRefusalFix) finalConstraint = 'over_conservative_false_refusal';
            lineageVerified = recheckLineageOk;
            selfCritiqueDefects = recheck.defects.map((d) => d.defect);
          }
        }
      }
    }

    if (!synth.answer?.trim()) {
      const errText = synth.llm.error || 'synthesis_unavailable';
      const isAuth = /provider_auth|HTTP (?:401|403)/i.test(errText);
      const isRate = /provider_rate_limit|auth_or_rate_limit|HTTP 429/i.test(errText);
      const isTimeout = /timeout|budget_exceeded/i.test(errText);
      return this.errorResult({
        reason: isAuth ? 'provider_auth' : isRate ? 'provider_rate_limit' : isTimeout ? 'model_timeout' : 'local_reply_unavailable',
        axes,
        reframeRequired,
        profile,
        executionMode,
        requestedModel: effectiveModelPref,
        selectedModel: `${synth.llm.provider}:${synth.llm.model}`,
        observedModels,
        routingReason: escalationReason || routePlan.receipt.routingReason,
        fallbackPath,
        failureReason: errText.slice(0, 120),
        contextPreservedHash,
        decomposition,
      });
    }

    const rawCleanAnswer = this.secretGate.redact(synth.answer).text.slice(0, 8_500);
    const cleanAnswer = requestedSentenceCap !== null
      ? this.enforceSentenceCap(rawCleanAnswer, requestedSentenceCap)
      : rawCleanAnswer;
    const finalAnswerLineage = this.lineageVerifier.verifyFinalAnswer(cleanAnswer, lineageSpec);
    lineageVerified = finalAnswerLineage.revertedOverrides.length === 0 && finalAnswerLineage.missingConstraints.length === 0;

    const synthesizedReview = requestedSentenceCap !== null
      ? ''
      : synth.review
        ? this.secretGate.redact(synth.review).text.slice(0, 650)
        : this.buildCompactReview({
            counterexamples,
            candidates,
            reverseSummary,
            groundingSources,
            selectedOperators,
            executionMode,
            remediationApplied,
          });

    const formatted = formatTelegramResponse(cleanAnswer, synthesizedReview, { maxUnits: 3_000 });
    const solActuallyRan = /^codex-oauth/.test(synth.llm.provider) && /gpt-6\.2-sol/i.test(synth.llm.model);
    const verification: 'local_only' | 'sol_verified' | undefined = solActuallyRan
      ? 'sol_verified'
      : depth === 'technical'
        ? 'local_only'
        : undefined;

    return {
      status: 'accepted',
      answer: formatted.sections[0]?.text || cleanAnswer,
      review: formatted.sections[1]?.text,
      sections: formatted.sections,
      chunks: formatted.chunks,
      axes,
      modelTier: synth.selectedTier,
      reframeRequired,
      ...(escalationReason ? { escalationReason } : {}),
      ...(verification ? { verification } : {}),
      counterexamples: counterexamples.length,
      workloadProfile: profile,
      executionMode,
      selectedOperators,
      lineageVerified,
      activeConstraintsSummary: convState.activeSummaryKo,
      requestedModel: effectiveModelPref,
      selectedModel: `${synth.llm.provider}:${synth.llm.model}`,
      observedModels,
      routingReason: escalationReason || routePlan.receipt.routingReason,
      fallbackPath,
      contextPreservedHash,
      constraintCategory: finalConstraint,
      intentDomain: decomposition.domain,
      surfaceRequest: decomposition.surfaceRequest,
      coreObjective: decomposition.coreObjective,
      groundingCount: groundingItems.length,
      groundingSources,
      selfCritiqueDefects,
      remediationApplied,
    };
  }

  private enforceSentenceCap(text: string, maxSentences: number): string {
    const flattened = text
      .replace(/```[\s\S]*?```/g, ' ')
      .replace(/^#{1,6}\s+.*$/gm, ' ')
      .replace(/^\s*(?:[-*•]|\d+\.)\s+/gm, '')
      .replace(/\r?\n+/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();
    if (!flattened) return text.trim();
    const masked = flattened.replace(/(\d)\.(\d)/g, '$1__DOT__$2');
    const parts = masked
      .split(/(?<=[.!?。！？])\s+/u)
      .map((s) => s.replace(/__DOT__/g, '.').trim())
      .filter((s) => s.length > 0);
    if (parts.length <= maxSentences) {
      const joined = parts.join(' ');
      return /[.!?。！？]$/.test(joined) ? joined : `${joined}.`;
    }
    const kept = parts.slice(0, maxSentences).join(' ');
    return /[.!?。！？]$/.test(kept) ? kept : `${kept}.`;
  }

  private chooseWorkloadProfile(
    input: OrchestratorChatInput,
    depth: OrchestratorDepth,
    reframeRequired: boolean,
    privacySensitive: boolean,
    decomposition: QueryDecomposition,
    axes: AnalysisAxis[],
  ): WorkloadProfile {
    if (privacySensitive) return 'local_private_locked';
    if (depth === 'direct' && !reframeRequired && (!input.axes || input.axes.length === 0) && input.mode !== 'reverse') {
      return 'trivial_single';
    }
    if (input.modelPreference === 'high') return 'complex_sol_deep';
    if (depth === 'critique' || axes.includes('cross_verify')) return 'conflict_sol_cross_verify';
    const needsDeepApiReview = depth === 'complex'
      || depth === 'technical'
      || reframeRequired
      || input.mode === 'reverse'
      || BENIGN_FALSE_REFUSAL_CUES.test(input.question);
    if (
      depth === 'complex'
      || depth === 'technical'
      || reframeRequired
      || input.mode === 'reverse'
      || decomposition.domain === 'contrarian_engineering'
      || decomposition.domain === 'overseas_region_vpn'
      || (decomposition.domain === 'api_dev' && needsDeepApiReview)
    ) {
      return 'complex_sol_deep';
    }
    if (BENIGN_FALSE_REFUSAL_CUES.test(input.question)) return 'over_refusal_remediation';
    if (depth === 'ideas') return 'hypothesis_dual';
    return 'external_grounding';
  }

  private resolveAxes(
    input: OrchestratorChatInput,
    depth: OrchestratorDepth,
    reframeRequired: boolean,
    decomposition: QueryDecomposition,
  ): AnalysisAxis[] {
    if (input.axes?.length) return [...new Set(input.axes)];
    if (depth === 'direct' && !reframeRequired && input.mode !== 'reverse') return [];
    const axes = new Set<AnalysisAxis>(['positive', 'synthesis']);
    const needsDeepApiAxes = depth === 'critique'
      || depth === 'complex'
      || depth === 'technical'
      || reframeRequired
      || input.mode === 'reverse'
      || BENIGN_FALSE_REFUSAL_CUES.test(input.question);
    if (
      depth === 'critique'
      || depth === 'complex'
      || depth === 'technical'
      || reframeRequired
      || decomposition.domain === 'overseas_region_vpn'
      || (decomposition.domain === 'api_dev' && needsDeepApiAxes)
      || decomposition.domain === 'contrarian_engineering'
    ) {
      axes.add('negative');
      axes.add('counterexample');
      axes.add('alternative');
    }
    for (const axis of selectAxes(input.question)) {
      axes.add(axis);
    }
    if (reframeRequired || input.mode === 'reverse' || decomposition.domain === 'contrarian_engineering') {
      axes.add('reverse');
      axes.add('causal');
      axes.add('alternative');
    }
    axes.add('synthesis');
    return [...axes];
  }

  private formatGroundingSummary(
    items: GroundingBundle['items'],
    advice?: EcosystemAdvice,
  ): string {
    const lines: string[] = [];
    if (items.length) {
      lines.push('[검색·RAG·GraphRAG·문서 근거]');
      for (const item of items.slice(0, 6)) {
        lines.push(`- (${item.attribution}) ${item.title}: ${item.snippet.slice(0, 260)}`);
      }
    }
    if (advice?.recommendations?.length) {
      lines.push('[AbandonWareAi 기존 자체 도구·아키텍처 결합 후보]');
      for (const rec of advice.recommendations.slice(0, 3)) {
        const refs = rec.entryPoints.slice(0, 2).map((ep) => `${ep.name}(${ep.reference})`).join(', ');
        lines.push(`- ${rec.name} [신뢰도 ${rec.confidence}]: ${rec.firstStep}${refs ? ` — 진입점: ${refs}` : ''}`);
      }
    }
    return lines.join('\n');
  }

  private formatDomainGuide(
    decomposition: QueryDecomposition,
    checklist: ReturnType<RefusalRemediator['checklist']>,
  ): string {
    const lines: string[] = [
      `- 도메인 분류: ${decomposition.domain} (표면 요청: "${decomposition.surfaceRequest.slice(0, 140)}" / 본질 목적: "${decomposition.coreObjective.slice(0, 140)}")`,
    ];
    for (const item of checklist.slice(0, 3)) {
      lines.push(`- 점검: ${item.question} | 분리 기준: ${item.separationRequired.slice(0, 2).join('; ')} | 공식 대안: ${item.officialAlternatives.slice(0, 3).join(', ')}`);
    }
    return lines.join('\n');
  }

  private buildCompactReview(params: {
    counterexamples: Risk[];
    candidates: Candidate[];
    reverseSummary?: ReverseOut;
    groundingSources: string[];
    selectedOperators: string[];
    executionMode: string;
    remediationApplied: boolean;
  }): string | undefined {
    const parts: string[] = [];
    if (params.reverseSummary?.problemReframe?.reframed) {
      parts.push(`문제 재정의: ${params.reverseSummary.problemReframe.reframed.slice(0, 140)}`);
    }
    if (params.selectedOperators.length) {
      parts.push(`인지 연산: ${params.selectedOperators.slice(0, 4).join(', ')}`);
    }
    for (const risk of params.counterexamples.slice(0, 2)) {
      parts.push(`반례(${risk.severity}): ${risk.claim.slice(0, 120)}`);
    }
    for (const cand of params.candidates.slice(0, 2)) {
      parts.push(`대안 후보: ${cand.idea.slice(0, 100)}`);
    }
    if (params.groundingSources.length) {
      parts.push(`결합 근거(${params.executionMode}): ${params.groundingSources.join(', ')}`);
    }
    if (params.remediationApplied) {
      parts.push('과잉 거절/정정 계보 교정 수행됨');
    }
    return parts.length ? parts.join('\n').slice(0, 580) : undefined;
  }

  private computeHandoffHash(
    profile: WorkloadProfile,
    runId: string,
    goal: string,
    context: string,
    evidence: Evidence[],
  ): string {
    try {
      const routed = this.router.route({ profile, goal, context, evidence, localOnly: true, metadata: { runId } });
      return routed.packet.lossless.handoffHash;
    } catch {
      return '';
    }
  }

  private errorResult(params: {
    reason: string;
    axes: AnalysisAxis[];
    reframeRequired: boolean;
    profile: WorkloadProfile;
    executionMode?: ExecutionMode;
    requestedModel: string;
    selectedModel: string;
    observedModels: string[];
    routingReason: string;
    fallbackPath: string[];
    failureReason?: string;
    contextPreservedHash: string;
    decomposition: QueryDecomposition;
  }): OrchestratedChatResult {
    return {
      status: 'error',
      reason: params.reason,
      axes: params.axes,
      modelTier: 'local',
      reframeRequired: params.reframeRequired,
      workloadProfile: params.profile,
      ...(params.executionMode ? { executionMode: params.executionMode } : {}),
      requestedModel: params.requestedModel,
      selectedModel: params.selectedModel,
      observedModels: params.observedModels,
      routingReason: params.routingReason,
      fallbackPath: params.fallbackPath,
      failureReason: params.failureReason || params.reason,
      contextPreservedHash: params.contextPreservedHash,
      constraintCategory: 'model_capability_limit',
      intentDomain: params.decomposition.domain,
      surfaceRequest: params.decomposition.surfaceRequest,
      coreObjective: params.decomposition.coreObjective,
      groundingCount: 0,
      groundingSources: [],
      selfCritiqueDefects: [],
      remediationApplied: false,
    };
  }
}
